# -*- coding: utf-8 -*-
"""成交确认超时催办：给“待买家确认”超过 48 小时的卖家写站内通知。

对应《架构与数据模型说明》A-6：items 只提供 ``pending_confirm_at`` 与 ``?stale=1``
筛选，真正的催办发送由 chat 通知模块承担，同一商品最多提醒 3 次。

用法（可交给定时任务每日执行一次）：
    python manage.py notify_stale_pending
    python manage.py notify_stale_pending --dry-run
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from datetime import timedelta

from chat.models import notify_pending_deal
from items.models import PENDING_CONFIRM, Item


class Command(BaseCommand):
    help = "为待买家确认超过 48 小时的商品向卖家写入催办通知（每件最多 3 次）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true", help="只统计不写入通知"
        )

    def handle(self, *args, **options):
        threshold = timezone.now() - timedelta(hours=48)
        queryset = (
            Item.objects.filter(status=PENDING_CONFIRM, pending_confirm_at__lte=threshold)
            .select_related("seller")
            .order_by("pending_confirm_at")
        )

        created = 0
        skipped = 0
        for item in queryset:
            if options["dry_run"]:
                self.stdout.write(f"[dry-run] 将提醒：{item.item_no} {item.title}")
                continue
            notice = notify_pending_deal(item)
            if notice is None:
                skipped += 1
                continue
            created += 1
            self.stdout.write(f"已提醒：{item.item_no} {item.title} -> {item.seller.username}")

        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("dry-run 模式未写入任何通知"))
            return
        self.stdout.write(
            self.style.SUCCESS(f"完成：新建催办通知 {created} 条，跳过 {skipped} 件（已达 3 次上限）")
        )
