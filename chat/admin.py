# -*- coding: utf-8 -*-
from django.contrib import admin

from .models import Message, Notification


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    """沟通消息按审计资料管理：只读，不支持后台新增或修改。"""

    list_display = ("item", "sender", "created_at")
    list_filter = ("created_at",)
    search_fields = ("item__item_no", "item__title", "sender__username", "content")
    ordering = ("-created_at",)
    readonly_fields = ("item", "sender", "content", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("recipient", "kind", "title", "item", "is_read", "created_at")
    list_filter = ("kind", "is_read", "created_at")
    search_fields = ("recipient__username", "title", "content", "item__item_no")
    ordering = ("-created_at",)
    readonly_fields = ("created_at", "updated_at")
