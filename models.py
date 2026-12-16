# -*- coding: utf-8 -*-
"""站内通知模型（P1）：关键事件持久化通知，不替代业务状态。"""
from django.conf import settings
from django.db import models


class Notification(models.Model):
    EVENT_INQUIRY = "inquiry"
    EVENT_DEAL_MARK = "deal_mark"
    EVENT_DEALED = "dealed"
    EVENT_OFFLINE = "offline"
    EVENT_REVIEW = "review"
    EVENT_CHOICES = [
        (EVENT_INQUIRY, "新咨询"),
        (EVENT_DEAL_MARK, "卖家标记成交"),
        (EVENT_DEALED, "交易完成"),
        (EVENT_OFFLINE, "商品下架"),
        (EVENT_REVIEW, "审核结果"),
    ]

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications",
        verbose_name="接收人",
    )
    event_type = models.CharField("事件类型", max_length=16, choices=EVENT_CHOICES)
    title = models.CharField("标题", max_length=80)
    content = models.TextField("内容", blank=True)
    item_code = models.CharField("关联商品编号", max_length=16, blank=True, db_index=True)
    is_read = models.BooleanField("已读", default=False)
    created_at = models.DateTimeField("时间", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "站内通知"
        verbose_name_plural = "站内通知"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.recipient} {self.get_event_type_display()}"
