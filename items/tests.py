# -*- coding: utf-8 -*-
"""商品与交易模块测试。

覆盖：编号生成与号段耗尽、发布与快照、原始信息锁定、浏览与详情可见范围、
补充说明、成交双方确认与退回、下架与下架申请审核、违规下架、评价与隐藏、
推荐位调整、审计日志不可覆盖、管理端统计口径、HTTP 方法与越权。
"""
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import shutil
import tempfile
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image as PillowImage

from accounts.models import User

from .models import (
    CATEGORY_OTHER,
    CATEGORY_TEXTBOOK,
    CONDITION_GOOD,
    CONSULTING,
    DEAL_MARK,
    DEAL_REJECT,
    LOG_ACTION_CHOICES,
    LOG_RATING_HIDE,
    LOG_RECOMMEND,
    ON_SALE,
    PENDING_CONFIRM,
    REQUEST_APPROVED,
    REQUEST_PENDING,
    REQUEST_REJECTED,
    SOLD,
    STATUS_CHOICES,
    VIOLATION,
    Item,
    ItemImage,
    InvalidTransition,
    ItemImmutableError,
    ItemInputError,
    ItemLog,
    ItemNumberExhausted,
    ItemSequence,
    Rating,
)

PHONE_SEQ = {"n": 0}


def make_user(username, role=User.ROLE_BUYER, audit_status=User.STATUS_ACTIVE, **extra):
    PHONE_SEQ["n"] += 1
    phone = extra.pop("phone", f"1380000{PHONE_SEQ['n']:04d}")
    defaults = {
        "password": "pass12345",
        "phone": phone,
        "email": f"{username}@example.com",
        "nickname": extra.pop("nickname", username),
        "college": extra.pop("college", "计算机2401"),
        "contact": extra.pop("contact", phone),
        "role": role,
        "audit_status": audit_status,
    }
    defaults.update(extra)
    return User.objects.create_user(username=username, **defaults)


class BaseItemTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seller = make_user("seller1", User.ROLE_SELLER)
        cls.buyer = make_user("buyer1", User.ROLE_BUYER)
        cls.other_buyer = make_user("buyer2", User.ROLE_BUYER)
        cls.admin = make_user("admin1", User.ROLE_ADMIN)

    def publish(self, seller=None, **overrides):
        fields = {
            "title": "高等数学教材",
            "description": "九成新，无笔记，含习题册",
            "price": Decimal("25.00"),
            "category": CATEGORY_TEXTBOOK,
            "category_other": "",
            "condition": CONDITION_GOOD,
            "trade_method": "meet",
            "contact": "13800000001",
        }
        fields.update(overrides)
        return Item.publish(seller=seller or self.seller, **fields)

    def set_status(self, item, status):
        item.status = status
        item.save(update_fields=["status"])
        return item

    def consult(self, item, buyer=None):
        item.inquire(buyer or self.buyer)
        return item

    def pending_confirm(self, item):
        self.consult(item)
        item.mark_deal(self.seller, "价格 25 元，图书馆门口面交")
        return item

    def sold(self, item):
        self.pending_confirm(item)
        item.confirm_deal(self.buyer)
        return item


class ItemNumberTests(BaseItemTestCase):
    def test_number_format_and_daily_sequence(self):
        first = self.publish()
        second = self.publish(title="台灯")
        today = timezone.localdate().strftime("%Y%m%d")
        self.assertRegex(first.item_no, r"^SP\d{12}$")
        self.assertEqual(first.item_no, f"SP{today}0001")
        self.assertEqual(second.item_no, f"SP{today}0002")

    def test_sequence_restarts_when_day_changes(self):
        yesterday = timezone.localdate() - timedelta(days=1)
        ItemSequence.objects.create(day=yesterday, last_value=5)
        item = self.publish()
        self.assertTrue(item.item_no.endswith("0001"))

    def test_exhausted_range_reports_error_and_creates_nothing(self):
        ItemSequence.objects.create(day=timezone.localdate(), last_value=9999)
        with self.assertRaises(ItemNumberExhausted):
            self.publish()
        self.assertEqual(Item.objects.count(), 0)
        self.assertEqual(
            ItemSequence.objects.get(day=timezone.localdate()).last_value, 9999
        )

    def test_item_no_unique_constraint(self):
        item = self.publish()
        with self.assertRaises(IntegrityError):
            Item.objects.create(
                item_no=item.item_no,
                title="重复编号",
                description="用于验证唯一约束",
                price=Decimal("1.00"),
                category=CATEGORY_TEXTBOOK,
                contact="13800000001",
                seller=self.seller,
            )

    def test_failure_leaves_no_partial_data(self):
        seller = make_user("seller_nocontact", User.ROLE_SELLER, contact="")
        with self.assertRaises(ItemInputError):
            self.publish(seller=seller, title="失败商品", contact="")
        self.assertEqual(Item.objects.count(), 0)
        self.assertFalse(ItemSequence.objects.exists())

    def test_log_failure_rolls_back_item_and_sequence(self):
        with mock.patch.object(ItemLog, "save", side_effect=RuntimeError("log failed")):
            with self.assertRaises(RuntimeError):
                self.publish()
        self.assertEqual(Item.objects.count(), 0)
        self.assertFalse(ItemSequence.objects.exists())


class PublishTests(BaseItemTestCase):
    def create_payload(self, **overrides):
        payload = {
            "category": CATEGORY_TEXTBOOK,
            "category_other": "",
            "title": "高等数学教材",
            "description": "九成新，无笔记，含习题册",
            "price": "25.00",
            "condition": CONDITION_GOOD,
            "trade_method": "meet",
            "contact": "13800000001",
        }
        payload.update(overrides)
        return payload

    def test_publish_creates_on_sale_item_with_snapshot_and_log(self):
        self.client.force_login(self.seller)
        resp = self.client.post(reverse("items:create"), self.create_payload())
        self.assertEqual(resp.status_code, 302)
        item = Item.objects.get()
        self.assertEqual(item.status, ON_SALE)
        self.assertEqual(item.seller, self.seller)
        self.assertEqual(item.snapshot_nickname, "seller1")
        self.assertEqual(item.snapshot_college, "计算机2401")
        self.assertIsNotNone(item.created_at)
        self.assertTrue(ItemLog.objects.filter(item=item, action="create").exists())
        detail = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertContains(detail, item.item_no)

    def test_snapshot_not_changed_by_profile_update(self):
        item = self.publish()
        self.seller.nickname = "改名后的昵称"
        self.seller.college = "软件2402"
        self.seller.save()
        item.refresh_from_db()
        self.assertEqual(item.snapshot_nickname, "seller1")
        self.assertEqual(item.snapshot_college, "计算机2401")

    def test_anonymous_redirected_to_login(self):
        resp = self.client.get(reverse("items:create"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("accounts:login"), resp["Location"])

    def test_buyer_cannot_publish(self):
        self.client.force_login(self.buyer)
        resp = self.client.post(reverse("items:create"), self.create_payload())
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(Item.objects.count(), 0)

    def test_unapproved_seller_cannot_publish(self):
        seller = make_user("seller_pending", User.ROLE_SELLER, User.STATUS_PENDING)
        self.client.force_login(seller)
        resp = self.client.post(reverse("items:create"), self.create_payload())
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(Item.objects.count(), 0)

    def test_seller_without_profile_cannot_publish(self):
        seller = make_user("seller_nocollege", User.ROLE_SELLER, college="")
        self.client.force_login(seller)
        resp = self.client.post(reverse("items:create"), self.create_payload())
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(Item.objects.count(), 0)

    def test_category_other_requires_description(self):
        self.client.force_login(self.seller)
        resp = self.client.post(
            reverse("items:create"),
            self.create_payload(category=CATEGORY_OTHER, category_other=""),
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFormError(resp.context["form"], "category_other", "选择“其他”时必须填写分类说明")
        self.assertEqual(Item.objects.count(), 0)

    def test_category_other_saved_and_displayed(self):
        self.client.force_login(self.seller)
        resp = self.client.post(
            reverse("items:create"),
            self.create_payload(category=CATEGORY_OTHER, category_other="乐器"),
        )
        self.assertEqual(resp.status_code, 302)
        item = Item.objects.get()
        self.assertEqual(item.category_display, "其他（乐器）")

    def test_missing_title_and_bad_price_rejected(self):
        self.client.force_login(self.seller)
        resp = self.client.post(
            reverse("items:create"), self.create_payload(title="", price="0")
        )
        self.assertEqual(resp.status_code, 200)
        form = resp.context["form"]
        self.assertIn("title", form.errors)
        self.assertIn("price", form.errors)
        self.assertEqual(Item.objects.count(), 0)

    def test_other_category_text_cleared_when_not_other(self):
        self.client.force_login(self.seller)
        resp = self.client.post(
            reverse("items:create"),
            self.create_payload(category=CATEGORY_TEXTBOOK, category_other="残留内容"),
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Item.objects.get().category_other, "")

    def test_form_prefills_contact_from_profile(self):
        self.client.force_login(self.seller)
        resp = self.client.get(reverse("items:create"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, f'value="{self.seller.contact}"')


class ImmutableItemTests(BaseItemTestCase):
    def test_original_fields_cannot_be_overwritten(self):
        item = self.publish()
        for field, value in [
            ("title", "改标题"),
            ("description", "改描述内容"),
            ("price", Decimal("1.00")),
            ("category", "daily"),
        ]:
            item.refresh_from_db()
            setattr(item, field, value)
            with self.assertRaises(ItemImmutableError):
                item.save()
            item.refresh_from_db()
            self.assertEqual(getattr(item, field), {
                "title": "高等数学教材",
                "description": "九成新，无笔记，含习题册",
                "price": Decimal("25.00"),
                "category": CATEGORY_TEXTBOOK,
            }[field])

    def test_status_change_is_allowed(self):
        item = self.publish()
        item.status = CONSULTING
        item.save(update_fields=["status"])
        item.refresh_from_db()
        self.assertEqual(item.status, CONSULTING)


class HomeAndDetailTests(BaseItemTestCase):
    def test_home_shows_only_public_statuses(self):
        on_sale = self.publish(title="在售商品")
        consulting = self.publish(title="咨询中商品")
        self.set_status(consulting, CONSULTING)
        offline = self.publish(title="下架商品")
        self.set_status(offline, "offline")
        violation = self.publish(title="违规商品")
        self.set_status(violation, VIOLATION)
        sold = self.publish(title="已成交商品")
        self.set_status(sold, SOLD)

        resp = self.client.get(reverse("items:home"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, on_sale.title)
        self.assertContains(resp, consulting.title)
        self.assertNotContains(resp, offline.title)
        self.assertNotContains(resp, violation.title)
        self.assertNotContains(resp, sold.title)

    def test_home_keyword_and_filters(self):
        book = self.publish(title="高等数学教材")
        lamp = self.publish(title="宿舍台灯", category="daily")
        resp = self.client.get(reverse("items:home"), {"q": book.item_no})
        self.assertContains(resp, "高等数学教材")
        self.assertNotContains(resp, "宿舍台灯")
        resp = self.client.get(reverse("items:home"), {"q": "台灯"})
        self.assertContains(resp, "宿舍台灯")
        resp = self.client.get(reverse("items:home"), {"category": "daily"})
        self.assertContains(resp, lamp.title)
        self.assertNotContains(resp, book.title)

    def test_anonymous_can_view_public_detail_but_contact_hidden(self):
        item = self.publish()
        resp = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, item.title)
        self.assertContains(resp, "登录后可见")
        self.assertNotContains(resp, "13800000001")
        self.assertNotContains(resp, "可执行操作")

    def test_logged_in_user_sees_contact(self):
        item = self.publish()
        self.client.force_login(self.other_buyer)
        resp = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertContains(resp, "13800000001")

    def test_hidden_item_is_404_for_unrelated_users(self):
        item = self.publish()
        self.set_status(item, "offline")
        self.assertEqual(
            self.client.get(reverse("items:detail", args=[item.pk])).status_code, 404
        )
        self.client.force_login(self.other_buyer)
        self.assertEqual(
            self.client.get(reverse("items:detail", args=[item.pk])).status_code, 404
        )
        self.client.force_login(self.seller)
        self.assertEqual(
            self.client.get(reverse("items:detail", args=[item.pk])).status_code, 200
        )
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.get(reverse("items:detail", args=[item.pk])).status_code, 200
        )

    def test_nonexistent_item_is_404(self):
        self.assertEqual(
            self.client.get(reverse("items:detail", args=[99999])).status_code, 404
        )

    def test_seller_mine_list_shows_all_own_statuses(self):
        self.publish(title="我的在售教材")
        self.sold(self.publish(title="我的已成交台灯"))
        other_seller = make_user("seller_other", User.ROLE_SELLER)
        self.publish(title="别人的耳机", seller=other_seller)
        self.client.force_login(self.seller)
        resp = self.client.get(reverse("items:home"), {"mine": "1"})
        self.assertContains(resp, "我的在售教材")
        self.assertContains(resp, "我的已成交台灯")
        self.assertNotContains(resp, "别人的耳机")
        resp = self.client.get(reverse("items:home"), {"mine": "1", "status": SOLD})
        self.assertContains(resp, "我的已成交台灯")
        self.assertNotContains(resp, "我的在售教材")
        # 买家使用该入口只能看到自己发布的商品（为空），不会看到他人商品
        self.client.force_login(self.buyer)
        resp = self.client.get(reverse("items:home"), {"mine": "1"})
        self.assertNotContains(resp, "我的在售教材")

    def test_detail_shows_only_allowed_buttons(self):
        item = self.publish()
        self.client.force_login(self.other_buyer)
        resp = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertContains(resp, reverse("items:inquire", args=[item.pk]))
        self.assertNotContains(resp, reverse("items:add_note", args=[item.pk]))
        self.client.force_login(self.seller)
        resp = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertContains(resp, reverse("items:add_note", args=[item.pk]))
        self.assertNotContains(resp, reverse("items:inquire", args=[item.pk]))

    def test_detail_offers_chat_entry_with_state_specific_label(self):
        """沟通入口与 chat 权限同口径：在售可先联系，咨询后进入会话；他人已咨询、管理员与未审核账号不显示。"""
        item = self.publish()
        chat_url = reverse("chat:conversation", args=[item.pk])

        self.client.force_login(self.other_buyer)
        resp = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertContains(resp, chat_url)
        self.assertContains(resp, "联系卖家（发送首条消息即发起咨询）")

        self.consult(item, self.other_buyer)
        resp = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertContains(resp, "进入商品沟通")

        # 商品已有咨询买家时，另一位买家看不到沟通入口（与 chat 视图 403 一致）
        self.client.force_login(self.buyer)
        resp = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertNotContains(resp, chat_url)

        self.client.force_login(self.admin)
        resp = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertNotContains(resp, chat_url)

        pending_buyer = make_user(
            "pending_buyer1", User.ROLE_BUYER, audit_status=User.STATUS_PENDING
        )
        self.client.force_login(pending_buyer)
        resp = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertNotContains(resp, chat_url)


class NoteTests(BaseItemTestCase):
    def test_seller_adds_note_append_only(self):
        item = self.publish()
        self.client.force_login(self.seller)
        resp = self.client.post(reverse("items:add_note", args=[item.pk]), {"content": "价格可小刀"})
        self.assertEqual(resp.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, ON_SALE)
        self.assertEqual(item.title, "高等数学教材")
        self.assertEqual(item.notes.count(), 1)
        self.assertTrue(ItemLog.objects.filter(item=item, action="add_note").exists())
        detail = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertContains(detail, "价格可小刀")

    def test_other_user_cannot_add_note(self):
        item = self.publish()
        self.client.force_login(self.buyer)
        resp = self.client.post(reverse("items:add_note", args=[item.pk]), {"content": "代改"})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(item.notes.count(), 0)

    def test_note_rejected_when_not_on_sale(self):
        item = self.publish()
        self.consult(item)
        self.client.force_login(self.seller)
        resp = self.client.post(reverse("items:add_note", args=[item.pk]), {"content": "补充"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(item.notes.count(), 0)

    def test_blank_note_rejected(self):
        item = self.publish()
        self.client.force_login(self.seller)
        resp = self.client.post(reverse("items:add_note", args=[item.pk]), {"content": "  "})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(item.notes.count(), 0)

    def test_anonymous_note_redirects(self):
        item = self.publish()
        resp = self.client.post(reverse("items:add_note", args=[item.pk]), {"content": "x"})
        self.assertEqual(resp.status_code, 302)


class DealFlowTests(BaseItemTestCase):
    def test_full_deal_flow(self):
        item = self.publish()
        self.client.force_login(self.buyer)
        resp = self.client.post(reverse("items:inquire", args=[item.pk]))
        self.assertEqual(resp.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, CONSULTING)
        self.assertEqual(item.buyer, self.buyer)

        self.client.force_login(self.seller)
        resp = self.client.post(
            reverse("items:mark_deal", args=[item.pk]), {"note": "25 元图书馆面交"}
        )
        self.assertEqual(resp.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, PENDING_CONFIRM)
        self.assertIsNotNone(item.pending_confirm_at)

        self.client.force_login(self.buyer)
        resp = self.client.post(reverse("items:confirm_deal", args=[item.pk]))
        self.assertEqual(resp.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, SOLD)
        actions = list(item.deals.values_list("action", flat=True))
        self.assertEqual(actions, [DEAL_MARK, "confirm"])
        self.assertEqual(item.logs.count(), 4)

    def test_inquire_rules(self):
        item = self.publish()
        self.client.force_login(self.seller)
        self.assertEqual(
            self.client.post(reverse("items:inquire", args=[item.pk])).status_code, 403
        )
        self.client.force_login(self.buyer)
        self.consult(item)
        resp = self.client.post(reverse("items:inquire", args=[item.pk]))
        self.assertEqual(resp.status_code, 302)  # 同一买家重复咨询直接返回详情
        self.client.force_login(self.other_buyer)
        resp = self.client.post(reverse("items:inquire", args=[item.pk]))
        self.assertEqual(resp.status_code, 409)
        item.refresh_from_db()
        self.assertEqual(item.buyer, self.buyer)

    def test_mark_deal_requires_consulting_and_note(self):
        item = self.publish()
        self.client.force_login(self.seller)
        resp = self.client.post(reverse("items:mark_deal", args=[item.pk]), {"note": "说明"})
        self.assertEqual(resp.status_code, 409)
        self.consult(item)
        resp = self.client.post(reverse("items:mark_deal", args=[item.pk]), {"note": ""})
        self.assertEqual(resp.status_code, 400)
        item.refresh_from_db()
        self.assertEqual(item.status, CONSULTING)

    def test_only_consulting_buyer_can_confirm(self):
        item = self.pending_confirm(self.publish())
        self.client.force_login(self.other_buyer)
        self.assertEqual(
            self.client.post(reverse("items:confirm_deal", args=[item.pk])).status_code, 404
        )
        self.client.force_login(self.seller)
        self.assertEqual(
            self.client.post(reverse("items:confirm_deal", args=[item.pk])).status_code, 403
        )
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.post(reverse("items:confirm_deal", args=[item.pk])).status_code, 403
        )
        item.refresh_from_db()
        self.assertEqual(item.status, PENDING_CONFIRM)

    def test_reject_deal_returns_to_consulting_and_keeps_note(self):
        item = self.pending_confirm(self.publish())
        self.client.force_login(self.buyer)
        resp = self.client.post(reverse("items:reject_deal", args=[item.pk]), {"reason": ""})
        self.assertEqual(resp.status_code, 400)
        resp = self.client.post(
            reverse("items:reject_deal", args=[item.pk]), {"reason": "实物与描述不符"}
        )
        self.assertEqual(resp.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, CONSULTING)
        self.assertEqual(item.deal_note, "价格 25 元，图书馆门口面交")
        self.assertIsNone(item.pending_confirm_at)
        self.assertEqual(
            list(item.deals.values_list("action", flat=True)), [DEAL_MARK, DEAL_REJECT]
        )
        # 退回后可再次标记成交、再次确认
        item.mark_deal(self.seller, "重新协商为 22 元")
        item.confirm_deal(self.buyer)
        item.refresh_from_db()
        self.assertEqual(item.status, SOLD)

    def test_confirm_twice_conflicts(self):
        item = self.sold(self.publish())
        self.client.force_login(self.buyer)
        resp = self.client.post(reverse("items:confirm_deal", args=[item.pk]))
        self.assertEqual(resp.status_code, 409)

    def test_offline_pending_blocks_deal_actions(self):
        item = self.consult(self.publish())
        item.request_offline(self.seller, "不想卖了")
        with self.assertRaises(Exception):
            item.mark_deal(self.seller, "成交说明")
        item.refresh_from_db()
        self.assertEqual(item.status, CONSULTING)
        self.assertTrue(item.offline_pending)

    def test_supplement_user_blocked_from_actions(self):
        user = make_user("buyer_supp", User.ROLE_BUYER, User.STATUS_SUPPLEMENT)
        item = self.publish()
        self.client.force_login(user)
        resp = self.client.post(reverse("items:inquire", args=[item.pk]))
        self.assertEqual(resp.status_code, 403)


class OfflineTests(BaseItemTestCase):
    def test_on_sale_offline_immediately(self):
        item = self.publish()
        self.client.force_login(self.seller)
        resp = self.client.post(reverse("items:offline", args=[item.pk]), {"reason": "已线下卖出"})
        self.assertEqual(resp.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, "offline")
        request = item.offline_requests.get()
        self.assertEqual(request.status, REQUEST_APPROVED)
        self.assertEqual(request.reason, "已线下卖出")
        self.assertFalse(item.offline_pending)
        self.assertTrue(ItemLog.objects.filter(item=item, action="offline").exists())

    def test_offline_requires_reason(self):
        item = self.publish()
        self.client.force_login(self.seller)
        resp = self.client.post(reverse("items:offline", args=[item.pk]), {"reason": ""})
        self.assertEqual(resp.status_code, 400)
        item.refresh_from_db()
        self.assertEqual(item.status, ON_SALE)

    def test_consulting_offline_creates_pending_request(self):
        item = self.consult(self.publish())
        self.client.force_login(self.seller)
        resp = self.client.post(reverse("items:offline", args=[item.pk]), {"reason": "暂时不出"})
        self.assertEqual(resp.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, CONSULTING)
        self.assertTrue(item.offline_pending)
        request = item.offline_requests.get(status=REQUEST_PENDING)
        self.assertEqual(request.reason, "暂时不出")
        self.assertEqual(request.applicant, self.seller)

    def test_duplicate_request_conflicts(self):
        item = self.consult(self.publish())
        self.client.force_login(self.seller)
        self.client.post(reverse("items:offline", args=[item.pk]), {"reason": "第一次"})
        resp = self.client.post(reverse("items:offline", args=[item.pk]), {"reason": "第二次"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(item.offline_requests.count(), 1)

    def test_seller_only_can_offline(self):
        item = self.publish()
        self.client.force_login(self.buyer)
        resp = self.client.post(reverse("items:offline", args=[item.pk]), {"reason": "买家下架"})
        self.assertEqual(resp.status_code, 403)
        item.refresh_from_db()
        self.assertEqual(item.status, ON_SALE)

    def test_pending_confirm_cannot_offline(self):
        item = self.pending_confirm(self.publish())
        self.client.force_login(self.seller)
        resp = self.client.post(reverse("items:offline", args=[item.pk]), {"reason": "不卖了"})
        self.assertEqual(resp.status_code, 409)
        item.refresh_from_db()
        self.assertEqual(item.status, PENDING_CONFIRM)

    def test_terminal_item_rejects_further_actions(self):
        item = self.publish()
        item.request_offline(self.seller, "不卖了")
        self.client.force_login(self.seller)
        resp = self.client.post(reverse("items:offline", args=[item.pk]), {"reason": "再下架"})
        self.assertEqual(resp.status_code, 409)
        resp = self.client.post(reverse("items:add_note", args=[item.pk]), {"content": "补充"})
        self.assertEqual(resp.status_code, 409)
        resp = self.client.post(reverse("items:mark_deal", args=[item.pk]), {"note": "成交"})
        self.assertEqual(resp.status_code, 409)


class ReviewOfflineTests(BaseItemTestCase):
    def setUp(self):
        self.item = self.consult(self.publish())
        self.item.request_offline(self.seller, "暂时不出")
        self.request = self.item.offline_requests.get(status=REQUEST_PENDING)

    def test_manage_lists_pending_request(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("items:manage"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "暂时不出")
        self.assertContains(resp, reverse("items:review_offline", args=[self.request.pk]))

    def test_approve_offline(self):
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("items:review_offline", args=[self.request.pk]),
            {"action": "approve", "review_note": "同意下架"},
        )
        self.assertEqual(resp.status_code, 302)
        self.item.refresh_from_db()
        self.request.refresh_from_db()
        self.assertEqual(self.item.status, "offline")
        self.assertFalse(self.item.offline_pending)
        self.assertEqual(self.request.status, REQUEST_APPROVED)
        self.assertEqual(self.request.reviewer, self.admin)
        self.assertIsNotNone(self.request.reviewed_at)
        self.assertTrue(ItemLog.objects.filter(item=self.item, action="offline_approve").exists())

    def test_reject_requires_note(self):
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("items:review_offline", args=[self.request.pk]),
            {"action": "reject", "review_note": ""},
        )
        self.assertEqual(resp.status_code, 400)
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, REQUEST_PENDING)

    def test_reject_restores_consulting(self):
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("items:review_offline", args=[self.request.pk]),
            {"action": "reject", "review_note": "已有买家咨询，暂不下架"},
        )
        self.assertEqual(resp.status_code, 302)
        self.item.refresh_from_db()
        self.request.refresh_from_db()
        self.assertEqual(self.item.status, CONSULTING)
        self.assertFalse(self.item.offline_pending)
        self.assertEqual(self.request.status, REQUEST_REJECTED)
        self.assertEqual(self.request.review_note, "已有买家咨询，暂不下架")
        # 驳回后可继续正常成交
        self.item.mark_deal(self.seller, "继续交易")
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, PENDING_CONFIRM)

    def test_review_twice_conflicts(self):
        self.request.review(self.admin, True, "同意")
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("items:review_offline", args=[self.request.pk]),
            {"action": "approve", "review_note": "再次审核"},
        )
        self.assertEqual(resp.status_code, 409)

    def test_only_admin_can_review(self):
        self.client.force_login(self.seller)
        resp = self.client.post(
            reverse("items:review_offline", args=[self.request.pk]),
            {"action": "approve", "review_note": "卖家自己批"},
        )
        self.assertEqual(resp.status_code, 403)
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, REQUEST_PENDING)

    def test_review_page_viewable_by_admin(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("items:review_offline", args=[self.request.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "暂时不出")


class ViolationTests(BaseItemTestCase):
    def test_admin_violation_offline(self):
        item = self.publish()
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("items:violation", args=[item.pk]), {"reason": "疑似虚假信息"}
        )
        self.assertEqual(resp.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, VIOLATION)
        log = item.logs.get(action="violation")
        self.assertEqual(log.operator, self.admin)
        self.assertEqual(log.note, "疑似虚假信息")

    def test_violation_requires_reason(self):
        item = self.publish()
        self.client.force_login(self.admin)
        resp = self.client.post(reverse("items:violation", args=[item.pk]), {"reason": ""})
        self.assertEqual(resp.status_code, 400)
        item.refresh_from_db()
        self.assertEqual(item.status, ON_SALE)

    def test_violation_rejects_pending_confirm_and_terminal(self):
        pending = self.pending_confirm(self.publish())
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("items:violation", args=[pending.pk]), {"reason": "违规"}
        )
        self.assertEqual(resp.status_code, 409)
        pending.refresh_from_db()
        self.assertEqual(pending.status, PENDING_CONFIRM)

        offline = self.publish(title="已下架商品")
        offline.request_offline(self.seller, "不卖了")
        with self.assertRaises(InvalidTransition):
            offline.mark_violation(self.admin, "已终止后再违规下架")

    def test_violation_closes_pending_offline_request(self):
        item = self.consult(self.publish())
        item.request_offline(self.seller, "不想卖了")
        self.client.force_login(self.admin)
        self.client.post(reverse("items:violation", args=[item.pk]), {"reason": "违规"})
        item.refresh_from_db()
        self.assertEqual(item.status, VIOLATION)
        self.assertFalse(item.offline_pending)
        request = item.offline_requests.get()
        self.assertEqual(request.status, REQUEST_REJECTED)
        self.assertEqual(request.reviewer, self.admin)

    def test_only_admin_can_violation_offline(self):
        item = self.publish()
        self.client.force_login(self.seller)
        resp = self.client.post(reverse("items:violation", args=[item.pk]), {"reason": "自己下"})
        self.assertEqual(resp.status_code, 403)

    def test_violation_is_not_reversible_or_editable(self):
        item = self.publish()
        item.mark_violation(self.admin, "违规")
        item.refresh_from_db()
        self.assertEqual(item.status, VIOLATION)
        with self.assertRaises(Exception):
            item.add_note(self.seller, "申诉")
        with self.assertRaises(Exception):
            item.request_offline(self.seller, "申请下架")
        with self.assertRaises(Exception):
            item.set_recommend(self.admin, 5, "想推荐")


class RatingTests(BaseItemTestCase):
    def test_buyer_rates_sold_item_once(self):
        item = self.sold(self.publish())
        self.client.force_login(self.buyer)
        resp = self.client.post(
            reverse("items:add_rating", args=[item.pk]), {"score": 5, "comment": "教材很新"}
        )
        self.assertEqual(resp.status_code, 302)
        rating = Rating.objects.get()
        self.assertEqual(rating.score, 5)
        self.assertEqual(rating.rater, self.buyer)
        self.assertTrue(ItemLog.objects.filter(item=item, action="rating").exists())
        resp = self.client.post(
            reverse("items:add_rating", args=[item.pk]), {"score": 4, "comment": "再评一次"}
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(Rating.objects.count(), 1)

    def test_rating_only_after_sold(self):
        item = self.pending_confirm(self.publish())
        self.client.force_login(self.buyer)
        resp = self.client.post(reverse("items:add_rating", args=[item.pk]), {"score": 5})
        self.assertEqual(resp.status_code, 409)

    def test_only_buyer_can_rate(self):
        item = self.sold(self.publish())
        for user in (self.seller, self.other_buyer, self.admin):
            self.client.force_login(user)
            resp = self.client.post(reverse("items:add_rating", args=[item.pk]), {"score": 5})
            self.assertIn(resp.status_code, (403, 404))
        self.assertEqual(Rating.objects.count(), 0)

    def test_invalid_score_rejected(self):
        item = self.sold(self.publish())
        self.client.force_login(self.buyer)
        resp = self.client.post(reverse("items:add_rating", args=[item.pk]), {"score": 6})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Rating.objects.count(), 0)

    def test_ratings_private_to_unrelated_students(self):
        item = self.sold(self.publish())
        item.add_rating(self.buyer, 4, "书角有折痕")
        self.client.force_login(self.seller)
        resp = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertContains(resp, "书角有折痕")
        self.client.force_login(self.other_buyer)
        resp = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_admin_hides_rating_with_reason(self):
        item = self.sold(self.publish())
        rating = item.add_rating(self.buyer, 1, "包含不当用语")
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("items:hide_rating", args=[rating.pk]), {"reason": "包含人身攻击"}
        )
        self.assertEqual(resp.status_code, 302)
        rating.refresh_from_db()
        self.assertTrue(rating.is_hidden)
        self.assertEqual(rating.hidden_by, self.admin)
        self.assertEqual(rating.score, 1)
        self.assertEqual(rating.comment, "包含不当用语")
        log = ItemLog.objects.get(action=LOG_RATING_HIDE)
        self.assertEqual(log.payload.get("rating_id"), rating.pk)

        # 卖家界面不再显示被隐藏的评语
        self.client.force_login(self.seller)
        resp = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertNotContains(resp, "包含不当用语")
        # 管理员界面仍可看到原文与隐藏理由
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertContains(resp, "包含不当用语")
        self.assertContains(resp, "包含人身攻击")

    def test_hide_requires_reason_and_admin(self):
        item = self.sold(self.publish())
        rating = item.add_rating(self.buyer, 2, "一般")
        self.client.force_login(self.admin)
        resp = self.client.post(reverse("items:hide_rating", args=[rating.pk]), {"reason": ""})
        self.assertEqual(resp.status_code, 400)
        self.client.force_login(self.seller)
        resp = self.client.post(
            reverse("items:hide_rating", args=[rating.pk]), {"reason": "卖家想隐藏"}
        )
        self.assertEqual(resp.status_code, 403)
        rating.refresh_from_db()
        self.assertFalse(rating.is_hidden)

    def test_hide_twice_conflicts(self):
        item = self.sold(self.publish())
        rating = item.add_rating(self.buyer, 2, "一般")
        rating.hide(self.admin, "不当")
        with self.assertRaises(Exception):
            rating.hide(self.admin, "再次隐藏")


class RecommendTests(BaseItemTestCase):
    def test_admin_sets_recommend_and_logs_before_after(self):
        item1 = self.publish(title="普通商品")
        item2 = self.publish(title="推荐商品")
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("items:recommend", args=[item2.pk]), {"recommend_rank": 5, "reason": "首页推荐"}
        )
        self.assertEqual(resp.status_code, 302)
        item2.refresh_from_db()
        self.assertEqual(item2.recommend_rank, 5)
        log = ItemLog.objects.get(action=LOG_RECOMMEND)
        self.assertEqual(log.payload, {"before_rank": 0, "after_rank": 5})
        self.assertEqual(log.note, "首页推荐")

        home = self.client.get(reverse("items:home"))
        titles = [i.title for i in home.context["items"]]
        self.assertEqual(titles[0], "推荐商品")

        # 调整回 0 后仍保留历史记录
        self.client.post(
            reverse("items:recommend", args=[item2.pk]), {"recommend_rank": 0, "reason": "取消推荐"}
        )
        self.assertEqual(ItemLog.objects.filter(action=LOG_RECOMMEND).count(), 2)
        item1.refresh_from_db()

    def test_recommend_validation_and_permission(self):
        item = self.publish()
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("items:recommend", args=[item.pk]), {"recommend_rank": 3, "reason": ""}
        )
        self.assertEqual(resp.status_code, 400)
        resp = self.client.post(
            reverse("items:recommend", args=[item.pk]), {"recommend_rank": 120, "reason": "越界"}
        )
        self.assertEqual(resp.status_code, 400)
        self.client.force_login(self.seller)
        resp = self.client.post(
            reverse("items:recommend", args=[item.pk]), {"recommend_rank": 3, "reason": "自荐"}
        )
        self.assertEqual(resp.status_code, 403)
        item.refresh_from_db()
        self.assertEqual(item.recommend_rank, 0)

    def test_terminal_item_cannot_be_recommended(self):
        item = self.publish()
        item.request_offline(self.seller, "不卖了")
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("items:recommend", args=[item.pk]), {"recommend_rank": 2, "reason": "推荐"}
        )
        self.assertEqual(resp.status_code, 409)


class AuditLogTests(BaseItemTestCase):
    def test_log_is_append_only(self):
        item = self.publish()
        log = item.logs.first()
        log.note = "被篡改"
        with self.assertRaises(ItemImmutableError):
            log.save()
        with self.assertRaises(ItemImmutableError):
            log.delete()
        self.assertEqual(item.logs.count(), 1)

    def test_all_actions_recorded_with_known_choices(self):
        item = self.publish()
        item.add_note(self.seller, "补充")
        self.consult(item)
        item.mark_deal(self.seller, "成交说明")
        item.reject_deal(self.buyer, "还没想好")
        item.request_offline(self.seller, "不想卖了")
        item.offline_requests.first().review(self.admin, False, "请继续交易")
        item.refresh_from_db()
        item.mark_deal(self.seller, "再次成交")
        item.confirm_deal(self.buyer)
        item.add_rating(self.buyer, 5, "很好")
        valid = {value for value, _ in LOG_ACTION_CHOICES}
        actions = list(item.logs.values_list("action", flat=True))
        self.assertTrue(set(actions).issubset(valid))
        self.assertEqual(actions[0], "create")
        self.assertIn("rating", actions)
        self.assertIn("offline_reject", actions)


class ManageTests(BaseItemTestCase):
    def test_stats_total_equals_sum_of_statuses(self):
        self.publish()
        self.consult(self.publish(title="咨询中"))
        self.sold(self.publish(title="已成交"))
        offline = self.publish(title="已下架")
        self.set_status(offline, "offline")
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("items:manage"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["total"], 4)
        self.assertEqual(sum(count for _, count in resp.context["status_stats"]), 4)
        self.assertEqual(
            {value: resp.context["status_stats"][i][1] for i, (value, _) in enumerate(STATUS_CHOICES)},
            {ON_SALE: 1, CONSULTING: 1, PENDING_CONFIRM: 0, SOLD: 1, "offline": 1, VIOLATION: 0},
        )
        self.assertEqual(sum(count for _, count in resp.context["category_stats"]), 4)

    def test_manage_only_for_admin(self):
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(reverse("items:manage")).status_code, 403)
        self.client.logout()
        resp = self.client.get(reverse("items:manage"))
        self.assertEqual(resp.status_code, 302)

    def test_stale_pending_confirm_filter(self):
        stale = self.pending_confirm(self.publish(title="超48小时"))
        Item.objects.filter(pk=stale.pk).update(
            pending_confirm_at=timezone.now() - timedelta(hours=49)
        )
        recent = self.pending_confirm(self.publish(title="刚标记"))
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("items:manage"), {"stale": "1"})
        self.assertEqual(resp.context["stale_count"], 1)
        titles = [i.title for i in resp.context["items"]]
        self.assertEqual(titles, ["超48小时"])
        self.assertNotIn(recent.title, titles)

    def test_keyword_and_status_filter(self):
        item = self.publish(title="宿舍台灯", category="daily")
        self.publish(title="高数教材")
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("items:manage"), {"q": "台灯"})
        self.assertEqual([i.pk for i in resp.context["items"]], [item.pk])
        resp = self.client.get(reverse("items:manage"), {"status": ON_SALE})
        self.assertEqual(resp.context["items"].count(), 2)


class HttpMethodTests(BaseItemTestCase):
    def test_post_only_routes_reject_get(self):
        item = self.publish()
        self.client.force_login(self.seller)
        for name in ("add_note", "mark_deal", "confirm_deal", "reject_deal", "offline", "inquire"):
            resp = self.client.get(reverse(f"items:{name}", args=[item.pk]))
            self.assertEqual(resp.status_code, 405, name)
        item.refresh_from_db()
        self.assertEqual(item.status, ON_SALE)

    def test_admin_routes_reject_get(self):
        item = self.publish()
        self.client.force_login(self.admin)
        for name in ("violation", "recommend"):
            resp = self.client.get(reverse(f"items:{name}", args=[item.pk]))
            self.assertEqual(resp.status_code, 405, name)

    def test_rating_hide_rejects_get(self):
        item = self.sold(self.publish())
        rating = item.add_rating(self.buyer, 5, "好")
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("items:hide_rating", args=[rating.pk]))
        self.assertEqual(resp.status_code, 405)


# ---------------------------------------------------------------------------
# 商品图片上传（AC-P1-01）
# ---------------------------------------------------------------------------

TEST_MEDIA_ROOT = tempfile.mkdtemp(prefix="campus-media-")


@override_settings(MEDIA_ROOT=TEST_MEDIA_ROOT)
class MasterDataLinkageTests(BaseItemTestCase):
    """基础资料联动：发布表单读取 locations 启用项，管理端可新增并即时生效。"""

    def test_publish_form_reads_active_master_data(self):
        from locations.models import Category, Condition, TradeMode

        from .forms import ItemForm

        Category.objects.create(name="运动器材", slug="sports", is_active=True)
        Category.objects.filter(slug="clothing").update(is_active=False)
        Condition.objects.create(name="十成新", code="brand_new", is_active=True)
        TradeMode.objects.create(name="快递", code="express", is_active=True)

        form = ItemForm()
        category_values = [v for v, _ in form.fields["category"].choices]
        self.assertIn("sports", category_values)
        self.assertNotIn("clothing", category_values)
        condition_values = [v for v, _ in form.fields["condition"].choices]
        self.assertIn("brand_new", condition_values)
        self.assertIn("八成新", [label for _, label in form.fields["condition"].choices])
        self.assertIn("express", [v for v, _ in form.fields["trade_method"].choices])

    def test_admin_added_category_appears_on_publish_page(self):
        from locations.models import Category

        admin = make_user("mdadmin", User.ROLE_ADMIN)
        self.client.force_login(admin)
        resp = self.client.post(reverse("locations:master_data"), {"category_name": "运动器材"})
        self.assertEqual(resp.status_code, 302)
        cat = Category.objects.get(name="运动器材")
        self.assertTrue(cat.slug and len(cat.slug) <= 16)

        seller = make_user("mdseller", User.ROLE_SELLER)
        self.client.force_login(seller)
        html = self.client.get(reverse("items:create")).content.decode()
        self.assertIn("运动器材", html)
        self.assertIn(f'value="{cat.slug}"', html)

    def test_violation_button_hidden_for_pending_confirm(self):
        item = self.publish()
        self.pending_confirm(item)
        admin = make_user("vadm", User.ROLE_ADMIN)
        self.client.force_login(admin)
        html = self.client.get(reverse("items:manage")).content.decode()
        self.assertIn("当前状态不可执行违规下架", html)
        self.assertNotIn(reverse("items:violation", args=[item.pk]), html)


class ItemImageTests(BaseItemTestCase):
    """图片上传：保存与排序、数量/体积/格式校验、详情与首页渲染。"""

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEST_MEDIA_ROOT, ignore_errors=True)

    def image(self, name="photo.png", fmt="PNG", color=(180, 40, 40), size=(12, 12), noise=False):
        buffer = BytesIO()
        if noise:
            # 噪点图压缩率低，用来构造“体积超限”的真实图片
            PillowImage.effect_noise(size, 64).convert("RGB").save(buffer, format=fmt)
        else:
            PillowImage.new("RGB", size, color).save(buffer, format=fmt)
        return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")

    def payload(self, **overrides):
        data = {
            "category": CATEGORY_TEXTBOOK,
            "category_other": "",
            "title": "高等数学教材",
            "description": "九成新，无笔记，含习题册",
            "price": "25.00",
            "condition": CONDITION_GOOD,
            "trade_method": "meet",
            "contact": "13800000001",
        }
        data.update(overrides)
        return data

    def post_with_images(self, files):
        self.client.force_login(self.seller)
        return self.client.post(reverse("items:create"), {**self.payload(), "images": files})

    def test_publish_saves_images_in_submit_order(self):
        resp = self.post_with_images([self.image("a.png"), self.image("b.png", color=(20, 20, 180))])
        self.assertEqual(resp.status_code, 302)
        item = Item.objects.get()
        photos = list(item.images.all())
        self.assertEqual(len(photos), 2)
        self.assertEqual([photo.position for photo in photos], [0, 1])
        for photo in photos:
            # 文件名被重写为 uuid，避免重名覆盖与路径穿越
            self.assertTrue(photo.image.name.startswith(f"items/{item.item_no}/"))
            self.assertTrue(photo.image.name.endswith(".png"))
            self.assertTrue(Path(photo.image.path).exists())
        detail = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertContains(detail, "/media/items/")

    def test_publish_without_images_keeps_working(self):
        self.client.force_login(self.seller)
        resp = self.client.post(reverse("items:create"), self.payload())
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Item.objects.get().images.count(), 0)

    def test_more_than_six_images_rejected_without_creating_item(self):
        resp = self.post_with_images([self.image(f"{index}.png") for index in range(7)])
        self.assertEqual(resp.status_code, 400)
        self.assertContains(resp, "最多上传 6 张图片", status_code=400)
        self.assertEqual(Item.objects.count(), 0)
        self.assertEqual(ItemImage.objects.count(), 0)

    def test_oversize_image_rejected(self):
        with self.settings(MAX_UPLOAD_BYTES=1024):
            resp = self.post_with_images([self.image(size=(64, 64), noise=True)])
        self.assertEqual(resp.status_code, 400)
        self.assertContains(resp, "上限", status_code=400)
        self.assertEqual(Item.objects.count(), 0)

    def test_fake_image_content_rejected(self):
        fake = SimpleUploadedFile("fake.jpg", b"this is not a real image", content_type="image/jpeg")
        resp = self.post_with_images([fake])
        self.assertEqual(resp.status_code, 400)
        self.assertContains(resp, "不是有效的图片", status_code=400)
        self.assertEqual(Item.objects.count(), 0)

    def test_unsupported_extension_rejected(self):
        upload = self.image("photo.gif", fmt="GIF")
        resp = self.post_with_images([upload])
        self.assertEqual(resp.status_code, 400)
        self.assertContains(resp, "格式不支持", status_code=400)
        self.assertEqual(Item.objects.count(), 0)

    def test_detail_page_renders_uploaded_image(self):
        item = self.publish()
        ItemImage.objects.create(item=item, image=self.image("cover.png"), position=0)
        resp = self.client.get(reverse("items:detail", args=[item.pk]))
        self.assertContains(resp, f"/media/items/{item.item_no}/")

    def test_home_lists_cover_thumbnail(self):
        item = self.publish()
        ItemImage.objects.create(item=item, image=self.image("cover.png"), position=0)
        resp = self.client.get(reverse("items:home"))
        self.assertContains(resp, f"/media/items/{item.item_no}/")
