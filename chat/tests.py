# -*- coding: utf-8 -*-
"""沟通与通知模块测试。

覆盖：参与者权限（卖家 / 咨询买家 / 无关用户 / 管理员）、匿名跳转、
账号审核未通过拦截、商品终止与下架待审核只读、卖家回复（缺陷回归）、
“待买家确认”阶段可继续沟通、消息内容校验、消息只追加、
新消息通知的接收人 / 去重 / 已读、通知列表隔离、全部已读、
成交确认 48 小时催办与 3 次上限。
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from items.models import (
    CATEGORY_TEXTBOOK,
    CONDITION_GOOD,
    CONSULTING,
    OFFLINE,
    PENDING_CONFIRM,
    SOLD,
    Item,
)

from .models import (
    MAX_MESSAGE_LENGTH,
    ChatImmutableError,
    ChatInputError,
    ChatPermissionDenied,
    ChatStateError,
    Message,
    Notification,
    can_view_conversation,
)

PHONE_SEQ = {"n": 0}


def make_user(username, role=User.ROLE_BUYER, audit_status=User.STATUS_ACTIVE, **extra):
    PHONE_SEQ["n"] += 1
    phone = extra.pop("phone", f"1390000{PHONE_SEQ['n']:04d}")
    return User.objects.create_user(
        username=username,
        password="pass12345",
        phone=phone,
        email=f"{username}@example.com",
        nickname=extra.pop("nickname", username),
        college=extra.pop("college", "软件工程2402"),
        contact=extra.pop("contact", phone),
        role=role,
        audit_status=audit_status,
        **extra,
    )


class BaseChatTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seller = make_user("chat_seller", User.ROLE_SELLER)
        cls.buyer = make_user("chat_buyer", User.ROLE_BUYER)
        cls.other = make_user("chat_other", User.ROLE_BUYER)
        cls.admin = make_user("chat_admin", User.ROLE_ADMIN)

    def publish(self, seller=None, **overrides):
        fields = {
            "title": "数据结构教材",
            "description": "九成新，无笔记",
            "price": Decimal("30.00"),
            "category": CATEGORY_TEXTBOOK,
            "category_other": "",
            "condition": CONDITION_GOOD,
            "trade_method": "meet",
            "contact": "13900000001",
        }
        fields.update(overrides)
        return Item.publish(seller=seller or self.seller, **fields)

    def consult(self, item, buyer=None):
        item.inquire(buyer or self.buyer)
        return item

    def pending_confirm(self, item):
        self.consult(item)
        item.mark_deal(self.seller, "30 元，图书馆门口面交")
        return item

    def url(self, item):
        return reverse("chat:conversation", args=[item.pk])


class ParticipantTests(BaseChatTestCase):
    def test_buyer_first_message_moves_item_to_consulting(self):
        item = self.publish()
        self.client.force_login(self.buyer)
        resp = self.client.post(self.url(item), {"content": "书还在吗？"})
        self.assertEqual(resp.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, CONSULTING)
        self.assertEqual(item.buyer_id, self.buyer.pk)
        self.assertEqual(item.chat_messages.count(), 1)

    def test_seller_can_reply_after_consulting(self):
        """缺陷回归：旧模板只给买家渲染输入框，卖家永远无法回复。"""
        item = self.consult(self.publish())
        self.client.force_login(self.seller)
        resp = self.client.post(self.url(item), {"content": "在的，随时可看"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(item.chat_messages.count(), 1)
        self.assertEqual(item.chat_messages.first().sender_id, self.seller.pk)

    def test_seller_page_shows_input_after_consulting(self):
        item = self.consult(self.publish())
        self.client.force_login(self.seller)
        resp = self.client.get(self.url(item))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context["can_send"])
        self.assertContains(resp, "发送")

    def test_outsider_cannot_view_or_send(self):
        item = self.consult(self.publish())
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url(item)).status_code, 403)
        self.assertEqual(
            self.client.post(self.url(item), {"content": "我想要"}).status_code, 403
        )
        self.assertEqual(item.chat_messages.count(), 0)

    def test_admin_cannot_join_conversation(self):
        item = self.consult(self.publish())
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url(item)).status_code, 403)

    def test_anonymous_is_redirected_to_login_with_next(self):
        item = self.publish()
        resp = self.client.get(self.url(item))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("accounts:login"), resp["Location"])
        self.assertIn("next=", resp["Location"])

    def test_buyer_can_open_conversation_before_consulting(self):
        """在售商品：买家先进入沟通页，页面提示“首条消息即发起咨询”并给出输入框。"""
        item = self.publish()
        self.client.force_login(self.buyer)
        resp = self.client.get(self.url(item))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context["can_send"])
        self.assertIn("发起咨询", resp.context["readonly_reason"])
        self.assertContains(resp, "发送")

    def test_unapproved_account_is_blocked(self):
        pending_seller = make_user(
            "chat_pending", User.ROLE_SELLER, audit_status=User.STATUS_PENDING
        )
        item = self.publish(seller=pending_seller)
        self.client.force_login(pending_seller)
        self.assertEqual(self.client.get(self.url(item)).status_code, 403)

    def test_domain_permission_requires_approved_account(self):
        """领域函数自身也拦未审核账号，避免其他调用方漏掉账号可用性校验。"""
        item = self.publish()
        pending_buyer = make_user(
            "chat_pending_buyer", User.ROLE_BUYER, audit_status=User.STATUS_PENDING
        )
        self.assertFalse(can_view_conversation(item, pending_buyer))
        self.assertTrue(can_view_conversation(item, self.buyer))


class ReadonlyStateTests(BaseChatTestCase):
    def test_terminal_item_is_read_only(self):
        item = self.pending_confirm(self.publish())
        item.confirm_deal(self.buyer)
        item.refresh_from_db()
        self.assertEqual(item.status, SOLD)

        self.client.force_login(self.buyer)
        resp = self.client.post(self.url(item), {"content": "还能便宜点吗？"})
        self.assertEqual(resp.status_code, 302)  # 表单被拒绝，重定向回会话页
        self.assertEqual(item.chat_messages.count(), 0)
        page = self.client.get(self.url(item))
        self.assertEqual(page.status_code, 200)
        self.assertFalse(page.context["can_send"])

    def test_offline_item_is_read_only(self):
        item = self.publish()
        item.request_offline(self.seller, "不卖了")
        item.refresh_from_db()
        self.assertEqual(item.status, OFFLINE)
        self.client.force_login(self.seller)
        page = self.client.get(self.url(item))
        self.assertEqual(page.status_code, 200)
        self.assertFalse(page.context["can_send"])

    def test_offline_pending_freezes_messages(self):
        item = self.consult(self.publish())
        item.request_offline(self.seller, "已有人预定")
        item.refresh_from_db()
        self.assertTrue(item.offline_pending)

        self.client.force_login(self.buyer)
        self.client.post(self.url(item), {"content": "还能交易吗？"})
        self.assertEqual(item.chat_messages.count(), 0)
        page = self.client.get(self.url(item))
        self.assertFalse(page.context["can_send"])

    def test_pending_confirm_stage_allows_chat(self):
        """缺陷回归：旧实现每轮都调用 inquire，待买家确认阶段会抛状态冲突。"""
        item = self.pending_confirm(self.publish())
        item.refresh_from_db()
        self.assertEqual(item.status, PENDING_CONFIRM)

        self.client.force_login(self.buyer)
        self.client.post(self.url(item), {"content": "明天下午三点可以吗？"})
        self.assertEqual(item.chat_messages.count(), 1)
        item.refresh_from_db()
        self.assertEqual(item.status, PENDING_CONFIRM)  # 状态未被聊天改写

    def test_seller_without_buyer_cannot_send(self):
        item = self.publish()
        self.client.force_login(self.seller)
        page = self.client.get(self.url(item))
        self.assertFalse(page.context["can_send"])
        self.assertIn("尚无买家发起咨询", page.context["readonly_reason"])


class MessageRuleTests(BaseChatTestCase):
    def setUp(self):
        self.item = self.consult(self.publish())

    def test_empty_message_is_rejected(self):
        with self.assertRaises(ChatInputError):
            Message.post(self.item, self.buyer, "   ")

    def test_too_long_message_is_rejected(self):
        with self.assertRaises(ChatInputError):
            Message.post(self.item, self.buyer, "字" * (MAX_MESSAGE_LENGTH + 1))

    def test_outsider_cannot_post(self):
        with self.assertRaises(ChatPermissionDenied):
            Message.post(self.item, self.other, "你好")

    def test_terminal_state_raises_state_error(self):
        item = self.pending_confirm(self.publish(title="台灯"))
        item.confirm_deal(self.buyer)
        item.refresh_from_db()
        with self.assertRaises(ChatStateError):
            Message.post(item, self.buyer, "补充一句")

    def test_message_is_append_only(self):
        message = Message.post(self.item, self.buyer, "书还在吗？")
        message.content = "改一下"
        with self.assertRaises(ChatImmutableError):
            message.save()


class NotificationTests(BaseChatTestCase):
    def setUp(self):
        self.item = self.publish()

    def test_seller_receives_notification_on_buyer_message(self):
        self.client.force_login(self.buyer)
        self.client.post(self.url(self.item), {"content": "书还在吗？"})
        notice = Notification.objects.get(recipient=self.seller)
        self.assertEqual(notice.kind, Notification.KIND_MESSAGE)
        self.assertEqual(notice.item_id, self.item.pk)
        self.assertFalse(notice.is_read)
        # 通知不改变业务状态
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, CONSULTING)

    def test_unread_message_notifications_are_merged(self):
        self.client.force_login(self.buyer)
        self.client.post(self.url(self.item), {"content": "第一条"})
        self.client.post(self.url(self.item), {"content": "第二条"})
        notices = Notification.objects.filter(
            recipient=self.seller, kind=Notification.KIND_MESSAGE
        )
        self.assertEqual(notices.count(), 1)
        self.assertIn("第二条", notices.first().content)

    def test_sender_gets_no_notification(self):
        self.client.force_login(self.buyer)
        self.client.post(self.url(self.item), {"content": "书还在吗？"})
        self.assertFalse(Notification.objects.filter(recipient=self.buyer).exists())

    def test_opening_conversation_marks_item_notifications_read(self):
        self.client.force_login(self.buyer)
        self.client.post(self.url(self.item), {"content": "书还在吗？"})
        self.client.force_login(self.seller)
        self.client.get(self.url(self.item))
        self.assertTrue(
            Notification.objects.filter(recipient=self.seller).first().is_read
        )

    def test_notification_list_is_private(self):
        Notification.objects.create(
            recipient=self.seller, title="仅卖家可见", kind=Notification.KIND_SYSTEM
        )
        self.client.force_login(self.buyer)
        resp = self.client.get(reverse("chat:notifications"))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "仅卖家可见")

    def test_mark_all_read(self):
        for title in ("A", "B"):
            Notification.objects.create(
                recipient=self.seller, title=title, kind=Notification.KIND_SYSTEM
            )
        self.client.force_login(self.seller)
        resp = self.client.post(reverse("chat:read_notifications"))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(
            Notification.objects.filter(recipient=self.seller, is_read=False).count(), 0
        )

    def test_unread_badge_count_in_context(self):
        Notification.objects.create(
            recipient=self.seller, title="未读一条", kind=Notification.KIND_SYSTEM
        )
        self.client.force_login(self.seller)
        resp = self.client.get(reverse("items:home"))
        self.assertEqual(resp.context["unread_notice_count"], 1)

    def test_stale_pending_notice_limited_to_three(self):
        from .models import notify_pending_deal

        item = self.pending_confirm(self.publish(title="显示器"))
        Item.objects.filter(pk=item.pk).update(
            pending_confirm_at=timezone.now() - timedelta(hours=49)
        )
        item.refresh_from_db()
        for _ in range(4):
            notify_pending_deal(item)
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.seller, kind=Notification.KIND_DEAL_PENDING
            ).count(),
            3,
        )

    def test_stale_pending_notice_skips_fresh_item(self):
        from .models import notify_pending_deal

        item = self.pending_confirm(self.publish(title="耳机"))
        self.assertIsNone(notify_pending_deal(item))


class RealtimePollingTests(BaseChatTestCase):
    """短轮询接口：增量消息、参与者权限与匿名拦截。"""

    def test_messages_json_incremental_and_permissions(self):
        item = self.publish()
        self.consult(item)
        message = Message.post(item, self.buyer, "教材还在吗？")
        url = reverse("chat:messages", args=[item.pk])

        self.client.force_login(self.buyer)
        data = self.client.get(url, {"after": 0}).json()
        self.assertEqual(len(data["messages"]), 1)
        self.assertEqual(data["messages"][0]["id"], message.id)
        self.assertTrue(data["messages"][0]["is_mine"])
        self.assertEqual(data["messages"][0]["content"], "教材还在吗？")

        self.client.force_login(self.seller)
        data = self.client.get(url, {"after": message.id}).json()
        self.assertEqual(data["messages"], [])
        self.assertEqual(data["item_status"], CONSULTING)

        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 403)

        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 401)

    def test_conversation_page_has_polling_markup(self):
        item = self.publish()
        self.consult(item)
        self.client.force_login(self.buyer)
        resp = self.client.get(reverse("chat:conversation", args=[item.pk]))
        html = resp.content.decode()
        self.assertIn("data-poll-url", html)
        self.assertIn("chat-live-state", html)
        self.assertIn(reverse("chat:messages", args=[item.pk]), html)
