# -*- coding: utf-8 -*-
"""商品与交易后台配置。

约定：业务审计记录与成交/下架记录只读，不允许在后台改写或删除；
商品原始信息在业务层已锁定，后台同样不提供整表编辑入口。
"""
from django.contrib import admin

from .models import (
    DealRecord,
    Item,
    ItemImage,
    ItemLog,
    ItemNote,
    ItemSequence,
    OfflineRequest,
    Rating,
)


class ItemNoteInline(admin.TabularInline):
    model = ItemNote
    extra = 0
    can_delete = False
    readonly_fields = ("author", "content", "created_at")

    def has_add_permission(self, request, obj=None):
        return False


class ItemLogInline(admin.TabularInline):
    model = ItemLog
    extra = 0
    can_delete = False
    readonly_fields = ("action", "operator", "note", "payload", "created_at")

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class ItemImageInline(admin.TabularInline):
    """商品图片只读展示：图片由卖家在发布时上传，后台不提供增删改。"""

    model = ItemImage
    extra = 0
    can_delete = False
    readonly_fields = ("image", "position", "created_at")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = (
        "item_no",
        "title",
        "category",
        "price",
        "seller",
        "status",
        "offline_pending",
        "recommend_rank",
        "created_at",
    )
    list_filter = ("status", "category", "condition", "offline_pending")
    search_fields = ("item_no", "title", "description", "seller__username")
    date_hierarchy = "created_at"
    list_select_related = ("seller",)
    readonly_fields = (
        "item_no",
        "seller",
        "snapshot_nickname",
        "snapshot_college",
        "created_at",
        "updated_at",
    )
    fields = (
        "item_no",
        "title",
        "description",
        "price",
        "category",
        "category_other",
        "condition",
        "trade_method",
        "contact",
        "seller",
        "snapshot_nickname",
        "snapshot_college",
        "status",
        "offline_pending",
        "buyer",
        "deal_note",
        "pending_confirm_at",
        "recommend_rank",
        "created_at",
        "updated_at",
    )
    inlines = [ItemImageInline, ItemNoteInline, ItemLogInline]

    def has_add_permission(self, request):
        # 商品必须通过发布流程生成编号与快照，后台不直接新增
        return False

    def has_delete_permission(self, request, obj=None):
        # 交易记录与审计日志随商品保留，后台不提供删除
        return False


@admin.register(OfflineRequest)
class OfflineRequestAdmin(admin.ModelAdmin):
    list_display = ("item", "applicant", "status", "created_at", "reviewer", "reviewed_at")
    list_filter = ("status",)
    search_fields = ("item__item_no", "item__title", "reason")
    readonly_fields = ("item", "applicant", "reason", "created_at", "reviewer", "review_note", "reviewed_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Rating)
class RatingAdmin(admin.ModelAdmin):
    list_display = ("item", "rater", "score", "is_hidden", "hidden_by", "created_at")
    list_filter = ("score", "is_hidden")
    search_fields = ("item__item_no", "comment")
    readonly_fields = (
        "item",
        "rater",
        "score",
        "comment",
        "created_at",
        "hidden_by",
        "hidden_reason",
        "hidden_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(DealRecord)
class DealRecordAdmin(admin.ModelAdmin):
    list_display = ("item", "action", "actor", "created_at")
    list_filter = ("action",)
    search_fields = ("item__item_no", "note")
    readonly_fields = ("item", "action", "actor", "note", "created_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ItemLog)
class ItemLogAdmin(admin.ModelAdmin):
    list_display = ("item", "action", "operator", "note", "created_at")
    list_filter = ("action",)
    search_fields = ("item__item_no", "note")
    readonly_fields = ("item", "action", "operator", "note", "payload", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ItemImage)
class ItemImageAdmin(admin.ModelAdmin):
    list_display = ("item", "position", "image", "created_at")
    search_fields = ("item__item_no", "item__title")
    readonly_fields = ("item", "image", "position", "created_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ItemSequence)
class ItemSequenceAdmin(admin.ModelAdmin):
    list_display = ("day", "last_value")
    readonly_fields = ("day", "last_value")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
