# -*- coding: utf-8 -*-
"""商品内文字沟通与站内通知（chat 应用）。

- ``Message``：商品沟通记录，只追加；商品进入终止状态后不再允许新增消息。
- ``Notification``：站内通知，仅接收人可见，可标记已读。

聊天只追加消息，不直接改写商品主状态；买家首条消息触发咨询由视图调用
``items.Item.inquire(user)`` 完成。
"""
from django.conf import settings
from django.db import models

from items.models import Item


class Message(models.Model):
    """商品沟通消息。"""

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

    def __str__(self):
        return f"{self.item.item_no} 沟通消息"


class Notification(models.Model):
    """站内通知。"""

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
    title = models.CharField("标题", max_length=80)
    content = models.TextField("内容", blank=True)
    is_read = models.BooleanField("已读", default=False)
    created_at = models.DateTimeField("时间", auto_now_add=True)

    class Meta:
        verbose_name = "站内通知"
        verbose_name_plural = "站内通知"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.recipient} {self.title}"
