# -*- coding: utf-8 -*-
"""商品内文字沟通与站内通知（chat 应用）。

- ``Message``：商品沟通记录，只追加；商品进入终止状态后不再允许新增消息。
- ``Notification``：站内通知，仅接收人可见，可标记已读，按 ``kind`` 区分触发场景。

设计口径与《架构与数据模型说明》一致：

1. 商品主状态只由 ``items`` 应用修改，聊天与通知**不得**直接改写状态；
2. 聊天只允许在非终止、非“下架申请待审核”状态下追加消息；
3. 买家首条消息触发咨询由 ``Message.post`` 调用 ``items.Item.inquire`` 完成，
   且只在商品处于“在售”时触发，避免“待买家确认”阶段被咨询规则挡住；
4. 沟通可见范围：当前卖家与当前咨询买家；管理员可查看商品但不进入沟通；
5. 通知由业务事件产生（新消息、成交确认超时催办），只做持久化留存，
   不改变任何业务状态（对应 AC-P1-07）。
"""
from datetime import timedelta

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone

from items.models import ON_SALE, PENDING_CONFIRM, Item

#: 单条消息最大长度（与补充说明 500 字保持同一量级，避免超长内容拖垮页面）
MAX_MESSAGE_LENGTH = 500


# ---------------------------------------------------------------------------
# 领域异常：视图据此映射 HTTP 状态码（400 / 403 / 409）
# ---------------------------------------------------------------------------


class ChatError(Exception):
    """沟通与通知领域业务异常基类。"""


class ChatPermissionDenied(ChatError):
    """非沟通参与方或账号不可用（对应 403）。"""


class ChatInputError(ChatError):
    """消息内容不合法（对应 400）。"""


class ChatStateError(ChatError):
    """商品当前状态只读（对应 409）。"""


class ChatImmutableError(ChatError):
    """沟通记录只追加，不允许修改或删除。"""


# ---------------------------------------------------------------------------
# 参与方与可发送判定（视图与模板共用同一口径，避免规则散落）
# ---------------------------------------------------------------------------


def is_participant(item, user) -> bool:
    """是否为该商品沟通的参与方：当前卖家或当前咨询买家。"""
    return bool(getattr(user, "is_authenticated", False)) and (
        item.is_seller(user) or item.is_buyer(user)
    )


def can_view_conversation(item, user) -> bool:
    """能否打开沟通页：沟通参与方，或在售商品上准备发起咨询的登录买家。

    管理员可查看商品详情，但不进入买卖双方的沟通内容。
    """
    if not getattr(user, "is_authenticated", False):
        return False
    # 待审核 / 待补充 / 未通过账号不进入业务沟通（与 items 视图 can_business 口径一致）
    if not getattr(user, "can_business", False):
        return False
    if getattr(user, "is_admin", False):
        return False
    if is_participant(item, user):
        return True
    # 在售商品：登录买家可先进入沟通页，发送首条消息时同时发起咨询。
    return item.status == ON_SALE and not item.is_seller(user)


def can_send(item, user) -> bool:
    """能否发送新消息：可进入沟通页 + 商品未终止 + 无待审核下架申请。

    卖家在尚无咨询买家时不开放输入框（无人可对话），只提示等待咨询。
    """
    if not can_view_conversation(item, user):
        return False
    if item.is_terminal or item.offline_pending:
        return False
    if item.is_seller(user) and item.buyer_id is None:
        return False
    return True


def readonly_reason(item, user):
    """只读或不可发送的原因文案，模板直接展示，避免模板里重复判断。"""
    if item.is_terminal:
        return "商品已终止（已成交、已下架或违规下架），沟通记录只读保留。"
    if item.offline_pending:
        return "下架申请待审核期间暂停新增消息，请等待管理员审核结果。"
    if item.is_seller(user) and item.buyer_id is None:
        return "尚无买家发起咨询，咨询开始后可在此回复。"
    if not is_participant(item, user):
        if item.status == ON_SALE:
            return "发送第一条消息即同时发起咨询，商品进入“咨询中”并记录你为咨询买家。"
        return "该商品已有其他买家咨询，暂不能参与沟通。"
    return ""


# ---------------------------------------------------------------------------
# 沟通消息
# ---------------------------------------------------------------------------


class Message(models.Model):
    """商品沟通消息：只追加，不允许修改或删除。"""

    item = models.ForeignKey(
        Item,
        on_delete=models.CASCADE,
        related_name="chat_messages",
        verbose_name="商品",
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="sent_chat_messages",
        verbose_name="发送人",
    )
    content = models.TextField("消息内容")
    created_at = models.DateTimeField("发送时间", auto_now_add=True)

    class Meta:
        verbose_name = "沟通消息"
        verbose_name_plural = "沟通消息"
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["item", "created_at"], name="chat_message_item_time_idx")]

    def __str__(self):
        return f"{self.item.item_no} 沟通消息"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ChatImmutableError("沟通记录只追加，不允许修改")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ChatImmutableError("沟通记录只追加，不允许删除")

    # ----- 领域方法 -------------------------------------------------------

    @classmethod
    def post(cls, item, sender, content):
        """发送一条沟通消息。

        - 校验参与方、商品状态与内容长度；
        - 买家在“在售”商品上发送首条消息时先触发 ``inquire``（在售 -> 咨询中）；
        - 消息写入与状态变更在同一事务内完成，任一步失败都不留半成品。
        """
        if not can_view_conversation(item, sender):
            raise ChatPermissionDenied("只有该商品的卖家或咨询买家可以发送消息")
        if item.is_terminal:
            raise ChatStateError("商品已终止，沟通记录只读")
        if item.offline_pending:
            raise ChatStateError("下架申请待审核期间不能发送新消息")
        if item.is_seller(sender) and item.buyer_id is None:
            raise ChatStateError("尚无买家发起咨询，暂不能发送消息")
        if not item.is_seller(sender) and item.buyer_id not in (None, sender.pk):
            raise ChatPermissionDenied("该商品已有其他买家咨询，暂不能参与沟通")

        text = (content or "").strip()
        if not text:
            raise ChatInputError("消息内容不能为空")
        if len(text) > MAX_MESSAGE_LENGTH:
            raise ChatInputError(f"单条消息不能超过 {MAX_MESSAGE_LENGTH} 个字")

        with transaction.atomic():
            # 只有“在售”状态才需要发起咨询；咨询中、待买家确认阶段直接追加消息。
            if item.status == ON_SALE and not item.is_seller(sender):
                item.inquire(sender)
            message = cls.objects.create(item=item, sender=sender, content=text)
            # 有来有往即视为该商品重新进入沟通活跃状态，仅更新会话时间戳。
            Item.objects.filter(pk=item.pk).update(updated_at=timezone.now())
        return message


# ---------------------------------------------------------------------------
# 站内通知
# ---------------------------------------------------------------------------


class Notification(models.Model):
    """站内通知：仅接收人可见，可标记已读；不改变任何业务状态。"""

    KIND_MESSAGE = "message"
    KIND_DEAL_PENDING = "deal_pending"
    KIND_SYSTEM = "system"
    KIND_CHOICES = [
        (KIND_MESSAGE, "新沟通消息"),
        (KIND_DEAL_PENDING, "成交确认提醒"),
        (KIND_SYSTEM, "系统通知"),
    ]

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
        verbose_name="接收人",
    )
    item = models.ForeignKey(
        Item,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notifications",
        verbose_name="关联商品",
    )
    kind = models.CharField(
        "通知类型", max_length=16, choices=KIND_CHOICES, default=KIND_SYSTEM, db_index=True
    )
    title = models.CharField("标题", max_length=80)
    content = models.TextField("内容", blank=True)
    is_read = models.BooleanField("已读", default=False, db_index=True)
    created_at = models.DateTimeField("时间", auto_now_add=True)
    updated_at = models.DateTimeField("最后更新时间", auto_now=True)

    class Meta:
        verbose_name = "站内通知"
        verbose_name_plural = "站内通知"
        # 合并后的未读消息通知会刷新 updated_at，按它排序可让新的提醒排在前面
        ordering = ["-updated_at", "-id"]
        indexes = [
            models.Index(fields=["recipient", "is_read"], name="chat_notice_recipient_read_idx"),
        ]

    def __str__(self):
        return f"{self.recipient} {self.title}"

    # ----- 领域方法 -------------------------------------------------------

    def mark_read(self):
        """标记已读：幂等，已读时直接返回，不重复写库。"""
        if self.is_read:
            return self
        self.is_read = True
        self.save(update_fields=["is_read", "updated_at"])
        return self

    @classmethod
    def unread_count(cls, user) -> int:
        if not getattr(user, "is_authenticated", False):
            return 0
        return cls.objects.filter(recipient=user, is_read=False).count()

    @classmethod
    def mark_all_read(cls, user) -> int:
        """当前用户的未读通知全部标记已读，返回受影响条数。"""
        if not getattr(user, "is_authenticated", False):
            return 0
        return cls.objects.filter(recipient=user, is_read=False).update(
            is_read=True, updated_at=timezone.now()
        )

    @classmethod
    def mark_item_read(cls, user, item):
        """打开某个商品的沟通页后，把该商品相关未读通知标记已读。"""
        if not getattr(user, "is_authenticated", False):
            return 0
        return cls.objects.filter(
            recipient=user, item=item, is_read=False
        ).update(is_read=True, updated_at=timezone.now())


def notify(recipient, title, content="", *, item=None, kind=Notification.KIND_SYSTEM):
    """写入一条站内通知（持久化留存，不改动业务状态）。"""
    return Notification.objects.create(
        recipient=recipient,
        item=item,
        kind=kind,
        title=title,
        content=content,
    )


def notify_new_message(message):
    """新消息通知对方；同一商品未读消息通知只保留一条，避免刷屏。"""
    item = message.item
    recipient = item.seller if message.sender_id == item.buyer_id else item.buyer
    if recipient is None or recipient.pk == message.sender_id:
        return None

    sender_name = message.sender.nickname or message.sender.username
    preview = message.content[:60]
    existing = Notification.objects.filter(
        recipient=recipient,
        item=item,
        kind=Notification.KIND_MESSAGE,
        is_read=False,
    ).first()
    if existing is not None:
        existing.title = f"{sender_name} 发来新消息"
        existing.content = f"{item.title}（{item.item_no}）：{preview}"
        existing.save(update_fields=["title", "content", "updated_at"])
        return existing
    return notify(
        recipient,
        f"{sender_name} 发来新消息",
        f"{item.title}（{item.item_no}）：{preview}",
        item=item,
        kind=Notification.KIND_MESSAGE,
    )


def notify_pending_deal(item, *, max_times=3):
    """对“待买家确认”超过 48 小时的商品提醒卖家催办，最多 3 次。

    返回新建的通知；未达到条件、已达到次数上限或商品状态已变化时返回 None。
    次数口径：同一商品同一接收人的 ``KIND_DEAL_PENDING`` 通知条数。
    """
    if item.status != PENDING_CONFIRM or item.pending_confirm_at is None:
        return None
    if item.pending_confirm_at > timezone.now() - timedelta(hours=48):
        return None
    sent = Notification.objects.filter(
        recipient=item.seller, item=item, kind=Notification.KIND_DEAL_PENDING
    ).count()
    if sent >= max_times:
        return None
    return notify(
        item.seller,
        f"成交确认超时提醒（第 {sent + 1} 次）",
        f"商品 {item.title}（{item.item_no}）已标记成交超过 48 小时，"
        f"买家尚未确认，请通过商品沟通提醒买家。",
        item=item,
        kind=Notification.KIND_DEAL_PENDING,
    )
