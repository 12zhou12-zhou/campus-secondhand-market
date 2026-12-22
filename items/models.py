# -*- coding: utf-8 -*-
"""商品与交易领域模型。

设计要点（对应《软件需求规格说明书》FR-TKT / FR-MNT / FR-CAN / FR-ASG / FR-RAT / FR-TRF）：

- 商品主状态（在售 / 咨询中 / 待买家确认 / 已成交 / 已下架 / 违规下架）与
  “下架申请待审核”附加标记分离，主状态不因申请下架而改变；
- 状态流转与对象级权限集中在模型方法内实现，视图只负责取参与结果渲染，
  模板通过视图给出的布尔标记决定按钮是否出现，避免规则散落；
- 商品编号由服务端在事务内生成，格式 ``SP+YYYYMMDD+当日4位流水号``；
- 发布后原始信息（标题、描述、价格、分类、成色等）不允许被覆盖，更正一律追加
  ``ItemNote``（补充说明）；发布时保存卖家昵称、学院年级等快照；
- 状态变化、下架审核、违规下架、推荐位调整与评价隐藏写入不可覆盖的 ``ItemLog``。
"""
import os
from decimal import Decimal
from uuid import uuid4

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import IntegrityError, models, transaction
from django.db.models import Q
from django.utils import timezone
from PIL import Image, UnidentifiedImageError

# ---------------------------------------------------------------------------
# 状态与字典常量（跨模块引用时直接 import 这些常量，避免魔法字符串）
# ---------------------------------------------------------------------------

ON_SALE = "on_sale"
CONSULTING = "consulting"
PENDING_CONFIRM = "pending_confirm"
SOLD = "sold"
OFFLINE = "offline"
VIOLATION = "violation"

STATUS_CHOICES = [
    (ON_SALE, "在售"),
    (CONSULTING, "咨询中"),
    (PENDING_CONFIRM, "待买家确认"),
    (SOLD, "已成交"),
    (OFFLINE, "已下架"),
    (VIOLATION, "违规下架"),
]
STATUS_LABELS = dict(STATUS_CHOICES)

#: 终止状态：不再进入正常交易流程，历史记录只读
TERMINAL_STATUSES = frozenset({SOLD, OFFLINE, VIOLATION})
#: 公开状态：未登录用户与无关用户均可浏览
PUBLIC_STATUSES = frozenset({ON_SALE, CONSULTING})

CATEGORY_TEXTBOOK = "textbook"
CATEGORY_DAILY = "daily"
CATEGORY_DIGITAL = "digital"
CATEGORY_CLOTHING = "clothing"
CATEGORY_OTHER = "other"
CATEGORY_CHOICES = [
    (CATEGORY_TEXTBOOK, "二手教材"),
    (CATEGORY_DAILY, "生活用品"),
    (CATEGORY_DIGITAL, "数码配件"),
    (CATEGORY_CLOTHING, "服饰鞋帽"),
    (CATEGORY_OTHER, "其他"),
]

CONDITION_NEW = "new"
CONDITION_LIKE_NEW = "like_new"
CONDITION_GOOD = "good"
CONDITION_FAIR = "fair"
CONDITION_WORN = "worn"
CONDITION_CHOICES = [
    (CONDITION_NEW, "全新"),
    (CONDITION_LIKE_NEW, "九成新"),
    (CONDITION_GOOD, "八成新"),
    (CONDITION_FAIR, "七成新"),
    (CONDITION_WORN, "有明显使用痕迹"),
]

TRADE_MEET = "meet"
TRADE_PICKUP = "pickup"
TRADE_ANY = "any"
TRADE_METHOD_CHOICES = [
    (TRADE_MEET, "面交"),
    (TRADE_PICKUP, "自提"),
    (TRADE_ANY, "面交或自提"),
]

DEAL_MARK = "mark"
DEAL_CONFIRM = "confirm"
DEAL_REJECT = "reject"
DEAL_ACTION_CHOICES = [
    (DEAL_MARK, "卖家标记成交"),
    (DEAL_CONFIRM, "买家确认已成交"),
    (DEAL_REJECT, "买家反馈未成交"),
]

REQUEST_PENDING = "pending"
REQUEST_APPROVED = "approved"
REQUEST_REJECTED = "rejected"
REQUEST_STATUS_CHOICES = [
    (REQUEST_PENDING, "待审核"),
    (REQUEST_APPROVED, "已批准"),
    (REQUEST_REJECTED, "已驳回"),
]

LOG_CREATE = "create"
LOG_ADD_NOTE = "add_note"
LOG_INQUIRE = "inquire"
LOG_MARK_DEAL = "mark_deal"
LOG_CONFIRM_DEAL = "confirm_deal"
LOG_REJECT_DEAL = "reject_deal"
LOG_OFFLINE = "offline"
LOG_OFFLINE_REQUEST = "offline_request"
LOG_OFFLINE_APPROVE = "offline_approve"
LOG_OFFLINE_REJECT = "offline_reject"
LOG_VIOLATION = "violation"
LOG_RECOMMEND = "recommend"
LOG_RATING = "rating"
LOG_RATING_HIDE = "rating_hide"
LOG_ACTION_CHOICES = [
    (LOG_CREATE, "创建商品"),
    (LOG_ADD_NOTE, "追加补充说明"),
    (LOG_INQUIRE, "买家发起咨询"),
    (LOG_MARK_DEAL, "标记成交"),
    (LOG_CONFIRM_DEAL, "买家确认成交"),
    (LOG_REJECT_DEAL, "买家反馈未成交"),
    (LOG_OFFLINE, "主动下架"),
    (LOG_OFFLINE_REQUEST, "申请下架"),
    (LOG_OFFLINE_APPROVE, "批准下架申请"),
    (LOG_OFFLINE_REJECT, "驳回下架申请"),
    (LOG_VIOLATION, "违规下架"),
    (LOG_RECOMMEND, "调整推荐位"),
    (LOG_RATING, "买家评价"),
    (LOG_RATING_HIDE, "隐藏不当评语"),
]

MAX_DAILY_SERIAL = 9999


# ---------------------------------------------------------------------------
# 领域异常：视图据此映射 HTTP 状态码（403 / 409 / 400）
# ---------------------------------------------------------------------------


class ItemError(Exception):
    """商品领域业务异常基类。"""


class ItemPermissionDenied(ItemError):
    """角色或对象归属不允许该操作（对应 403）。"""


class InvalidTransition(ItemError):
    """当前状态不允许该操作（对应 409）。"""


class ItemInputError(ItemError):
    """输入内容不合法（对应 400）。"""


class ItemImmutableError(ItemError):
    """发布后原始商品信息不允许被覆盖（对应 409）。"""


class ItemNumberExhausted(ItemError):
    """当日商品编号号段耗尽或并发分配失败（对应 409）。"""


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def _is_admin(user):
    return bool(getattr(user, "is_admin", False))


def _is_authenticated(user):
    return bool(getattr(user, "is_authenticated", False))


def _require_text(value, field_label, max_length=200):
    text = (value or "").strip()
    if not text:
        raise ItemInputError(f"{field_label}不能为空")
    if len(text) > max_length:
        raise ItemInputError(f"{field_label}不能超过 {max_length} 个字")
    return text


class ImmutableRecordMixin:
    """已写入的历史记录不允许被修改或删除（业务审计基线）。"""

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ItemImmutableError("历史记录不可修改")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ItemImmutableError("历史记录不可删除")


# ---------------------------------------------------------------------------
# 商品编号流水
# ---------------------------------------------------------------------------


class ItemSequence(models.Model):
    """每日商品编号流水：按日从 0001 重新计数。"""

    day = models.DateField("日期", unique=True)
    last_value = models.PositiveSmallIntegerField("当日已用最大流水号", default=0)

    class Meta:
        verbose_name = "商品编号流水"
        verbose_name_plural = "商品编号流水"

    def __str__(self):
        return f"{self.day} 已用 {self.last_value}"


def _next_item_no(day):
    """在调用方事务内分配当日下一个流水号，号段耗尽时抛 ItemNumberExhausted。"""
    sequence, _ = ItemSequence.objects.select_for_update().get_or_create(day=day)
    if sequence.last_value >= MAX_DAILY_SERIAL:
        raise ItemNumberExhausted("当日商品编号号段已耗尽，请稍后再发布")
    sequence.last_value += 1
    sequence.save(update_fields=["last_value"])
    return f"SP{day:%Y%m%d}{sequence.last_value:04d}"


# ---------------------------------------------------------------------------
# 商品
# ---------------------------------------------------------------------------


class ItemQuerySet(models.QuerySet):
    def public(self):
        """公开可见：在售与咨询中。"""
        return self.filter(status__in=PUBLIC_STATUSES)

    def visible_to(self, user):
        """按角色与对象归属限定可见范围（管理员全部，本人发布或本人咨询）。"""
        if not _is_authenticated(user):
            return self.public()
        if _is_admin(user):
            return self
        return self.filter(
            Q(status__in=PUBLIC_STATUSES) | Q(seller_id=user.pk) | Q(buyer_id=user.pk)
        ).distinct()


class Item(models.Model):
    """商品：交易闭环的核心对象。"""

    # 编号与基本信息
    item_no = models.CharField("商品编号", max_length=16, unique=True, db_index=True)
    title = models.CharField("标题", max_length=80)
    description = models.TextField("描述")
    price = models.DecimalField(
        "价格", max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    category = models.CharField("分类", max_length=16, choices=CATEGORY_CHOICES)
    category_other = models.CharField("其他分类说明", max_length=30, blank=True)
    condition = models.CharField("成色", max_length=16, choices=CONDITION_CHOICES, blank=True)
    trade_method = models.CharField(
        "交易方式", max_length=16, choices=TRADE_METHOD_CHOICES, blank=True
    )
    contact = models.CharField("联系方式", max_length=50)

    # 归属与发布快照（发布时写入，之后不可覆盖）
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="items",
        verbose_name="当前卖家",
    )
    snapshot_nickname = models.CharField("卖家昵称快照", max_length=30, blank=True)
    snapshot_college = models.CharField("学院年级快照", max_length=50, blank=True)

    # 交易状态
    status = models.CharField(
        "状态", max_length=20, choices=STATUS_CHOICES, default=ON_SALE, db_index=True
    )
    offline_pending = models.BooleanField("下架申请待审核", default=False)
    buyer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="consulted_items",
        verbose_name="咨询买家",
    )
    deal_note = models.CharField("最近成交说明", max_length=200, blank=True)
    pending_confirm_at = models.DateTimeField("进入待确认时间", null=True, blank=True)

    # P1 推荐位：数值越大越靠前，0 表示未推荐
    recommend_rank = models.PositiveSmallIntegerField("推荐位序号", default=0)

    created_at = models.DateTimeField("提交时间", auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField("最后更新时间", auto_now=True)

    objects = ItemQuerySet.as_manager()

    #: 发布后不可覆盖的原始信息字段
    LOCKED_FIELDS = (
        "item_no",
        "title",
        "description",
        "price",
        "category",
        "category_other",
        "condition",
        "trade_method",
        "contact",
        "seller_id",
        "snapshot_nickname",
        "snapshot_college",
    )

    class Meta:
        verbose_name = "商品"
        verbose_name_plural = "商品"
        ordering = ["-recommend_rank", "-created_at", "-id"]
        indexes = [
            models.Index(fields=["status", "created_at"], name="items_item_status_time_idx"),
            models.Index(fields=["seller", "status"], name="items_item_seller_status_idx"),
            models.Index(fields=["created_at"], name="items_item_created_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(price__gt=0), name="items_item_price_positive"
            ),
        ]

    def __str__(self):
        return f"{self.item_no} {self.title}"

    # ----- 展示辅助 -------------------------------------------------------

    @property
    def category_display(self):
        label = self.get_category_display()
        if self.category == CATEGORY_OTHER and self.category_other:
            return f"{label}（{self.category_other}）"
        return label

    @property
    def is_terminal(self):
        return self.status in TERMINAL_STATUSES

    @property
    def is_public(self):
        return self.status in PUBLIC_STATUSES

    @property
    def can_violation(self):
        """与 Item.mark_violation 的允许状态一致：仅“在售”“咨询中”可违规下架。"""
        return self.status in (ON_SALE, CONSULTING)

    @property
    def pending_offline_request(self):
        return self.offline_requests.filter(status=REQUEST_PENDING).first()

    # ----- 权限判定 -------------------------------------------------------

    def can_view(self, user):
        """对象级查看权限：公开状态任何人可看，非公开状态仅卖家、咨询买家和管理员。"""
        if self.status in PUBLIC_STATUSES:
            return True
        if not _is_authenticated(user):
            return False
        return _is_admin(user) or user.pk == self.seller_id or self.buyer_id == user.pk

    def can_view_contact(self, user):
        """联系方式只对已登录用户展示（匿名用户仅能看到“登录后可见”）。"""
        return _is_authenticated(user)

    def can_view_ratings(self, user):
        """评价仅买家、相关卖家和管理员可见，不向其他学生公开。"""
        if not _is_authenticated(user):
            return False
        return _is_admin(user) or user.pk == self.seller_id or self.buyer_id == user.pk

    def is_seller(self, user):
        return _is_authenticated(user) and user.pk == self.seller_id

    def is_buyer(self, user):
        return _is_authenticated(user) and self.buyer_id is not None and user.pk == self.buyer_id

    # ----- 内部校验 -------------------------------------------------------

    def _ensure_seller(self, actor):
        if not self.is_seller(actor):
            raise ItemPermissionDenied("只有当前卖家可以执行该操作")

    def _ensure_buyer(self, actor):
        if not self.is_buyer(actor):
            raise ItemPermissionDenied("只有该商品的咨询买家可以执行该操作")

    def _ensure_admin(self, actor):
        if not _is_admin(actor):
            raise ItemPermissionDenied("只有管理员可以执行该操作")

    def _ensure_status(self, *allowed):
        if self.status not in allowed:
            allowed_text = "、".join(STATUS_LABELS[s] for s in allowed)
            raise InvalidTransition(
                f"商品当前状态为“{STATUS_LABELS[self.status]}”，只有“{allowed_text}”状态可以执行该操作"
            )

    def _ensure_not_offline_pending(self):
        if self.offline_pending:
            raise InvalidTransition("下架申请待审核期间暂停该操作，请等待管理员审核结果")

    def _log(self, action, actor, note="", **payload):
        return ItemLog.objects.create(
            item=self, action=action, operator=actor, note=note, payload=payload
        )

    # ----- 创建 -----------------------------------------------------------

    @classmethod
    def publish(cls, *, seller, **fields):
        """创建商品：事务内生成编号、写入快照并记录审计日志，失败不留半成品。"""
        contact = (fields.get("contact") or "").strip() or seller.contact
        if not contact:
            raise ItemInputError("联系方式不能为空，请先在个人信息中填写联系方式")
        snapshot = {
            "contact": contact,
            "snapshot_nickname": seller.nickname or seller.username,
            "snapshot_college": seller.college,
        }
        payload = {**fields, **snapshot}
        with transaction.atomic():
            item = cls._create_with_number(seller=seller, **payload)
            item._log(LOG_CREATE, seller, note=item.item_no)
        return item

    @classmethod
    def _create_with_number(cls, *, seller, **fields):
        day = timezone.localdate()
        last_error = None
        for _ in range(3):
            try:
                with transaction.atomic():
                    item_no = _next_item_no(day)
                    return cls.objects.create(item_no=item_no, seller=seller, **fields)
            except IntegrityError as exc:  # 并发下编号冲突，回滚后重试
                last_error = exc
        raise ItemNumberExhausted("商品编号分配失败，请稍后重试") from last_error

    def save(self, *args, **kwargs):
        if not self._state.adding:
            original = (
                Item.objects.filter(pk=self.pk).values(*self.LOCKED_FIELDS).first()
            )
            if original is not None:
                for field in self.LOCKED_FIELDS:
                    current = self.seller_id if field == "seller_id" else getattr(self, field)
                    if original[field] != current:
                        raise ItemImmutableError(
                            "商品发布后原始信息不可覆盖，如需更正请追加补充说明"
                        )
        return super().save(*args, **kwargs)

    # ----- 卖家操作 -------------------------------------------------------

    def add_note(self, actor, content):
        """在售商品追加补充说明，不覆盖原始信息、不改变主状态。"""
        self._ensure_seller(actor)
        self._ensure_not_offline_pending()
        self._ensure_status(ON_SALE)
        content = _require_text(content, "补充说明内容", 500)
        with transaction.atomic():
            note = ItemNote.objects.create(item=self, author=actor, content=content)
            self._log(LOG_ADD_NOTE, actor, note=content[:200])
        return note

    def mark_deal(self, actor, note):
        """卖家标记成交：咨询中 -> 待买家确认，必须填写成交说明。"""
        self._ensure_seller(actor)
        self._ensure_not_offline_pending()
        self._ensure_status(CONSULTING)
        if self.buyer_id is None:
            raise InvalidTransition("该商品尚无咨询买家，不能标记成交")
        note = _require_text(note, "成交说明", 200)
        with transaction.atomic():
            DealRecord.objects.create(item=self, action=DEAL_MARK, actor=actor, note=note)
            self.deal_note = note
            self.status = PENDING_CONFIRM
            self.pending_confirm_at = timezone.now()
            self.save(
                update_fields=["deal_note", "status", "pending_confirm_at", "updated_at"]
            )
            self._log(LOG_MARK_DEAL, actor, note=note)
        return self

    def request_offline(self, actor, reason):
        """下架：在售直接下架；咨询中创建待审核申请并打附加标记。"""
        self._ensure_seller(actor)
        reason = _require_text(reason, "下架原因", 200)
        if self.status == ON_SALE:
            with transaction.atomic():
                OfflineRequest.objects.create(
                    item=self,
                    applicant=actor,
                    reason=reason,
                    status=REQUEST_APPROVED,
                    reviewed_at=timezone.now(),
                )
                self.status = OFFLINE
                self.offline_pending = False
                self.save(update_fields=["status", "offline_pending", "updated_at"])
                self._log(LOG_OFFLINE, actor, note=reason)
            return None
        if self.status == CONSULTING:
            if self.offline_pending or self.offline_requests.filter(status=REQUEST_PENDING).exists():
                raise InvalidTransition("该商品已有待审核的下架申请，请勿重复提交")
            with transaction.atomic():
                offline_request = OfflineRequest.objects.create(
                    item=self, applicant=actor, reason=reason, status=REQUEST_PENDING
                )
                self.offline_pending = True
                self.save(update_fields=["offline_pending", "updated_at"])
                self._log(LOG_OFFLINE_REQUEST, actor, note=reason)
            return offline_request
        if self.status == PENDING_CONFIRM:
            raise InvalidTransition("待买家确认的商品只能由买家确认已成交或反馈未成交，不能下架")
        raise InvalidTransition("已成交、已下架或违规下架的商品不再执行下架操作")

    # ----- 买家操作 -------------------------------------------------------

    def inquire(self, actor):
        """买家发起咨询：在售 -> 咨询中，并记录为该商品的咨询买家。"""
        if not _is_authenticated(actor):
            raise ItemPermissionDenied("请先登录后再发起咨询")
        if actor.pk == self.seller_id:
            raise ItemPermissionDenied("卖家不能以买家身份咨询本人商品")
        if self.status == CONSULTING and self.buyer_id == actor.pk:
            return self
        if self.status != ON_SALE:
            raise InvalidTransition(
                f"商品当前状态为“{STATUS_LABELS[self.status]}”，暂不能发起新的咨询"
            )
        with transaction.atomic():
            self.buyer = actor
            self.status = CONSULTING
            self.save(update_fields=["buyer", "status", "updated_at"])
            self._log(LOG_INQUIRE, actor, note=self.title)
        return self

    def confirm_deal(self, actor):
        """买家确认已成交：待买家确认 -> 已成交。管理员不得代为确认。"""
        if _is_admin(actor) and not self.is_buyer(actor):
            raise ItemPermissionDenied("管理员不能代替买卖双方确认成交")
        self._ensure_buyer(actor)
        self._ensure_not_offline_pending()
        self._ensure_status(PENDING_CONFIRM)
        with transaction.atomic():
            DealRecord.objects.create(item=self, action=DEAL_CONFIRM, actor=actor)
            self.status = SOLD
            self.save(update_fields=["status", "updated_at"])
            self._log(LOG_CONFIRM_DEAL, actor, note=self.deal_note)
        return self

    def reject_deal(self, actor, reason):
        """买家反馈未成交：待买家确认 -> 咨询中，必须填写原因，保留此前说明与记录。"""
        if _is_admin(actor) and not self.is_buyer(actor):
            raise ItemPermissionDenied("管理员不能代替买卖双方反馈成交结果")
        self._ensure_buyer(actor)
        self._ensure_not_offline_pending()
        self._ensure_status(PENDING_CONFIRM)
        reason = _require_text(reason, "未成交原因", 200)
        with transaction.atomic():
            DealRecord.objects.create(item=self, action=DEAL_REJECT, actor=actor, note=reason)
            self.status = CONSULTING
            self.pending_confirm_at = None
            self.save(update_fields=["status", "pending_confirm_at", "updated_at"])
            self._log(LOG_REJECT_DEAL, actor, note=reason)
        return self

    def add_rating(self, actor, score, comment=""):
        """买家对已成交商品评价：仅限咨询买家、仅已成交状态、仅一次。"""
        if _is_admin(actor) and not self.is_buyer(actor):
            raise ItemPermissionDenied("管理员不能代替买家提交评价")
        self._ensure_buyer(actor)
        self._ensure_status(SOLD)
        if Rating.objects.filter(item=self, rater=actor).exists():
            raise InvalidTransition("该商品已经评价过，不能重复评价")
        try:
            score = int(score)
        except (TypeError, ValueError):
            raise ItemInputError("评分必须是 1 到 5 的整数")
        if score < 1 or score > 5:
            raise ItemInputError("评分必须是 1 到 5 的整数")
        comment = (comment or "").strip()
        if len(comment) > 300:
            raise ItemInputError("评语不能超过 300 个字")
        with transaction.atomic():
            rating = Rating.objects.create(
                item=self, rater=actor, score=score, comment=comment
            )
            self._log(LOG_RATING, actor, note=f"{score} 星", rating_id=rating.pk)
        return rating

    # ----- 管理员操作 -----------------------------------------------------

    def mark_violation(self, actor, reason):
        """管理员违规下架：仅在售或咨询中可执行，必须填写原因，之后不可撤销。"""
        self._ensure_admin(actor)
        reason = _require_text(reason, "违规下架原因", 200)
        self._ensure_status(ON_SALE, CONSULTING)
        with transaction.atomic():
            pending = self.offline_requests.filter(status=REQUEST_PENDING)
            if pending.exists():
                pending.update(
                    status=REQUEST_REJECTED,
                    reviewer=actor,
                    review_note="商品已由管理员违规下架，下架申请自动终止",
                    reviewed_at=timezone.now(),
                )
            previous = self.status
            self.status = VIOLATION
            self.offline_pending = False
            self.save(update_fields=["status", "offline_pending", "updated_at"])
            self._log(LOG_VIOLATION, actor, note=reason, before_status=previous)
        return self

    def set_recommend(self, actor, rank, reason):
        """管理员调整推荐位：记录调整前后值与原因，终止状态不可调整。"""
        self._ensure_admin(actor)
        reason = _require_text(reason, "调整原因", 200)
        try:
            rank = int(rank)
        except (TypeError, ValueError):
            raise ItemInputError("推荐位序号必须是 0 到 99 的整数")
        if rank < 0 or rank > 99:
            raise ItemInputError("推荐位序号必须是 0 到 99 的整数")
        if self.is_terminal:
            raise InvalidTransition("已终止的商品不能调整推荐位")
        with transaction.atomic():
            before = self.recommend_rank
            self.recommend_rank = rank
            self.save(update_fields=["recommend_rank", "updated_at"])
            self._log(
                LOG_RECOMMEND,
                actor,
                note=reason,
                before_rank=before,
                after_rank=rank,
            )
        return self


# ---------------------------------------------------------------------------
# 补充说明 / 成交记录 / 下架申请 / 评价 / 审计日志
# ---------------------------------------------------------------------------


class ItemNote(models.Model):
    """商品补充说明：追加记录，不覆盖原始信息。"""

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="notes", verbose_name="商品")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="item_notes",
        verbose_name="提交人",
    )
    content = models.TextField("内容")
    created_at = models.DateTimeField("提交时间", auto_now_add=True)

    class Meta:
        verbose_name = "商品补充说明"
        verbose_name_plural = "商品补充说明"
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.item.item_no} 补充说明"


class DealRecord(models.Model):
    """成交记录：保留每一次标记、确认与未成交反馈，含旧说明。"""

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="deals", verbose_name="商品")
    action = models.CharField("动作", max_length=16, choices=DEAL_ACTION_CHOICES)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="deal_records",
        verbose_name="操作人",
    )
    note = models.TextField("说明", blank=True)
    created_at = models.DateTimeField("时间", auto_now_add=True)

    class Meta:
        verbose_name = "成交记录"
        verbose_name_plural = "成交记录"
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.item.item_no} {self.get_action_display()}"


class OfflineRequest(models.Model):
    """下架申请：在售主动下架也留一条已批准记录，咨询中下架需管理员审核。"""

    item = models.ForeignKey(
        Item, on_delete=models.CASCADE, related_name="offline_requests", verbose_name="商品"
    )
    applicant = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="offline_requests",
        verbose_name="申请人",
    )
    reason = models.TextField("下架原因")
    status = models.CharField(
        "审核结果", max_length=10, choices=REQUEST_STATUS_CHOICES, default=REQUEST_PENDING
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_offline_requests",
        verbose_name="审核人",
    )
    review_note = models.TextField("审核说明", blank=True)
    created_at = models.DateTimeField("申请时间", auto_now_add=True)
    reviewed_at = models.DateTimeField("审核时间", null=True, blank=True)

    class Meta:
        verbose_name = "下架申请"
        verbose_name_plural = "下架申请"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["item"],
                condition=Q(status="pending"),
                name="uniq_pending_offline_request_per_item",
            )
        ]

    def __str__(self):
        return f"{self.item.item_no} 下架申请（{self.get_status_display()}）"

    def review(self, reviewer, approve, note=""):
        """管理员审核下架申请：批准则进入已下架，驳回则恢复原状态可操作范围。"""
        if not _is_admin(reviewer):
            raise ItemPermissionDenied("只有管理员可以审核下架申请")
        note = (note or "").strip()
        if not note and not approve:
            raise ItemInputError("驳回下架申请必须填写原因")
        if len(note) > 200:
            raise ItemInputError("审核说明不能超过 200 个字")
        if self.status != REQUEST_PENDING:
            raise InvalidTransition("该下架申请已处理，不能重复审核")
        with transaction.atomic():
            item = Item.objects.get(pk=self.item_id)
            if item.status != CONSULTING:
                raise InvalidTransition("商品当前状态不允许审核下架申请")
            self.status = REQUEST_APPROVED if approve else REQUEST_REJECTED
            self.reviewer = reviewer
            self.review_note = note
            self.reviewed_at = timezone.now()
            self.save(update_fields=["status", "reviewer", "review_note", "reviewed_at"])
            item.offline_pending = False
            if approve:
                item.status = OFFLINE
                item.save(update_fields=["status", "offline_pending", "updated_at"])
                item._log(LOG_OFFLINE_APPROVE, reviewer, note=note or self.reason, request_id=self.pk)
            else:
                item.save(update_fields=["offline_pending", "updated_at"])
                item._log(LOG_OFFLINE_REJECT, reviewer, note=note, request_id=self.pk)
        return self


class Rating(models.Model):
    """服务评价：买家对已成交商品评价一次，管理员可隐藏不当评语并留痕。"""

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="ratings", verbose_name="商品")
    rater = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="ratings",
        verbose_name="评价人",
    )
    score = models.PositiveSmallIntegerField("星级")
    comment = models.TextField("评语", blank=True)
    is_hidden = models.BooleanField("已隐藏", default=False)
    hidden_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="hidden_ratings",
        verbose_name="隐藏操作人",
    )
    hidden_reason = models.TextField("隐藏理由", blank=True)
    hidden_at = models.DateTimeField("隐藏时间", null=True, blank=True)
    created_at = models.DateTimeField("提交时间", auto_now_add=True)

    class Meta:
        verbose_name = "评价"
        verbose_name_plural = "评价"
        ordering = ["created_at", "id"]
        constraints = [
            models.UniqueConstraint(fields=["item", "rater"], name="uniq_rating_per_item_rater"),
            models.CheckConstraint(
                condition=Q(score__gte=1) & Q(score__lte=5), name="rating_score_1_to_5"
            ),
        ]

    def __str__(self):
        return f"{self.item.item_no} {self.score} 星"

    def hide(self, actor, reason):
        """管理员隐藏不当评语：只置隐藏标记，原始评分与评语保留不变。"""
        if not _is_admin(actor):
            raise ItemPermissionDenied("只有管理员可以隐藏评语")
        reason = _require_text(reason, "隐藏理由", 200)
        if self.is_hidden:
            raise InvalidTransition("该评价已被隐藏")
        with transaction.atomic():
            self.is_hidden = True
            self.hidden_by = actor
            self.hidden_reason = reason
            self.hidden_at = timezone.now()
            self.save(update_fields=["is_hidden", "hidden_by", "hidden_reason", "hidden_at"])
            ItemLog.objects.create(
                item=self.item,
                action=LOG_RATING_HIDE,
                operator=actor,
                note=reason,
                payload={"rating_id": self.pk, "score": self.score},
            )
        return self


class ItemLog(ImmutableRecordMixin, models.Model):
    """业务审计记录：不可覆盖、不可删除，随业务数据保留。"""

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="logs", verbose_name="商品")
    action = models.CharField("操作", max_length=24, choices=LOG_ACTION_CHOICES)
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="item_logs",
        verbose_name="操作人",
    )
    note = models.TextField("说明", blank=True)
    payload = models.JSONField("附加数据", default=dict, blank=True)
    created_at = models.DateTimeField("时间", auto_now_add=True)

    class Meta:
        verbose_name = "业务审计记录"
        verbose_name_plural = "业务审计记录"
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["item", "action"], name="items_log_item_action_idx")]

    def __str__(self):
        return f"{self.item.item_no} {self.get_action_display()}"

# ---------------------------------------------------------------------------
# 商品图片（AC-P1-01）：发布时可上传多张，服务端校验格式、体积与数量
# ---------------------------------------------------------------------------

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}


def _image_limits():
    """读取上传限制；配置缺项时给保守默认值，避免 None 参与比较导致 500。"""
    max_images = int(getattr(settings, "MAX_ITEM_IMAGES", 6) or 6)
    max_bytes = int(getattr(settings, "MAX_UPLOAD_BYTES", 5 * 1024 * 1024) or 5 * 1024 * 1024)
    return max(1, max_images), max(1, max_bytes)


def item_image_path(instance, filename):
    """生成安全文件名：只认白名单后缀，主体名改成 uuid，杜绝路径穿越与重名覆盖。"""
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in IMAGE_EXTENSIONS:
        ext = ".jpg"
    return f"items/{instance.item.item_no}/{uuid4().hex}{ext}"


class ItemImage(models.Model):
    """商品图片：一件商品最多 MAX_ITEM_IMAGES 张，按 position 顺序展示。"""

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="images", verbose_name="商品")
    image = models.ImageField("图片", upload_to=item_image_path, max_length=255)
    position = models.PositiveSmallIntegerField("排序", default=0)
    created_at = models.DateTimeField("上传时间", auto_now_add=True)

    class Meta:
        verbose_name = "商品图片"
        verbose_name_plural = "商品图片"
        ordering = ["position", "id"]

    def __str__(self):
        return f"{self.item.item_no} 第 {self.position + 1} 张"


def validate_item_images(files):
    """校验待上传图片；不通过抛 ItemInputError（视图统一映射为 400）。"""
    uploads = [f for f in (files or []) if f]
    if not uploads:
        return []
    max_images, max_bytes = _image_limits()
    if len(uploads) > max_images:
        raise ItemInputError(f"最多上传 {max_images} 张图片，本次提交了 {len(uploads)} 张")
    limit_mb = max_bytes / (1024 * 1024)
    for upload in uploads:
        name = getattr(upload, "name", "") or "未命名文件"
        if os.path.splitext(name)[1].lower() not in IMAGE_EXTENSIONS:
            raise ItemInputError(f"图片 {name} 格式不支持，只接受 JPG、PNG、WEBP")
        if upload.size > max_bytes:
            raise ItemInputError(f"图片 {name} 超过单张 {limit_mb:g}MB 的上限")
        fmt = None
        try:
            upload.seek(0)
            with Image.open(upload) as image:
                fmt = image.format
                image.verify()
        except (UnidentifiedImageError, OSError, ValueError):
            raise ItemInputError(f"文件 {name} 不是有效的图片，请重新选择")
        finally:
            upload.seek(0)
        if fmt not in IMAGE_FORMATS:
            raise ItemInputError(f"图片 {name} 的实际格式是 {fmt or '未知'}，只接受 JPG、PNG、WEBP")
    return uploads


def save_item_images(item, files):
    """把已通过校验的图片写入 ItemImage，展示顺序与提交顺序一致。"""
    return [
        ItemImage.objects.create(item=item, image=upload, position=position)
        for position, upload in enumerate(files)
    ]
