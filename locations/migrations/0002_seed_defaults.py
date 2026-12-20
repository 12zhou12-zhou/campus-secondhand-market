# -*- coding: utf-8 -*-
"""种子数据：默认商品分类、成色标准与交易方式。"""
from django.db import migrations


def seed_defaults(apps, schema_editor):
    Category = apps.get_model("locations", "Category")
    Condition = apps.get_model("locations", "Condition")
    TradeMode = apps.get_model("locations", "TradeMode")

    categories = [
        ("二手教材", "textbook", 1),
        ("生活用品", "daily", 2),
        ("数码配件", "digital", 3),
        ("服饰鞋帽", "clothes", 4),
        ("其他", "other", 5),
    ]
    for name, slug, order in categories:
        Category.objects.get_or_create(
            slug=slug, defaults={"name": name, "sort_order": order, "is_active": True}
        )

    conditions = ["全新", "九成新", "七成新", "有使用痕迹"]
    for name in conditions:
        Condition.objects.get_or_create(name=name, defaults={"is_active": True})

    for name in ["面交", "自提", "均可"]:
        TradeMode.objects.get_or_create(name=name, defaults={"is_active": True})


class Migration(migrations.Migration):

    dependencies = [
        ("locations", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_defaults, migrations.RunPython.noop),
    ]
