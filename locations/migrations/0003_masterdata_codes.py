# -*- coding: utf-8 -*-
"""为基础资料补充稳定标识 code，并修正/补齐默认成色与交易方式种子数据。

- Category 已有 slug（发布表单使用 slug 作为存储值）；
- Condition / TradeMode 新增 code 字段，与 items 模型中的常量取值（new / like_new ...
  meet / pickup ...）对齐；
- 补齐默认成色“八成新”，统一“有明显使用痕迹”“面交或自提”的名称口径，
  使发布表单从 locations 读取启用项时与需求中的成色、交易方式一致。
"""
from django.db import migrations, models


CONDITION_CANON = [
    ("全新", "new", 1),
    ("九成新", "like_new", 2),
    ("八成新", "good", 3),
    ("七成新", "fair", 4),
    ("有明显使用痕迹", "worn", 5),
]

TRADE_CANON = [
    ("面交", "meet"),
    ("自提", "pickup"),
    ("面交或自提", "any"),
]


def set_codes(apps, schema_editor):
    Condition = apps.get_model("locations", "Condition")
    TradeMode = apps.get_model("locations", "TradeMode")

    # 旧名称迁移：有使用痕迹 -> 有明显使用痕迹；均可 -> 面交或自提
    old_cond = Condition.objects.filter(name="有使用痕迹").first()
    if old_cond is not None and not Condition.objects.filter(name="有明显使用痕迹").exists():
        old_cond.name = "有明显使用痕迹"
        old_cond.save(update_fields=["name"])

    old_mode = TradeMode.objects.filter(name="均可").first()
    if old_mode is not None and not TradeMode.objects.filter(name="面交或自提").exists():
        old_mode.name = "面交或自提"
        old_mode.save(update_fields=["name"])

    for name, code, order in CONDITION_CANON:
        obj, _ = Condition.objects.get_or_create(name=name, defaults={"code": ""})
        Condition.objects.filter(pk=obj.pk).update(code=code, sort_order=order, is_active=True)

    for name, code in TRADE_CANON:
        obj, _ = TradeMode.objects.get_or_create(name=name, defaults={"code": ""})
        TradeMode.objects.filter(pk=obj.pk).update(code=code, is_active=True)

    # 管理员自行新增过的资料：没有对应 code 的按主键补一个唯一占位标识
    for obj in Condition.objects.filter(code=""):
        Condition.objects.filter(pk=obj.pk).update(code=f"cond{obj.pk}")
    for obj in TradeMode.objects.filter(code=""):
        TradeMode.objects.filter(pk=obj.pk).update(code=f"mode{obj.pk}")


class Migration(migrations.Migration):

    dependencies = [
        ("locations", "0002_seed_defaults"),
    ]

    operations = [
        migrations.AddField(
            model_name="condition",
            name="code",
            field=models.CharField(default="", max_length=16, verbose_name="标识"),
        ),
        migrations.AddField(
            model_name="trademode",
            name="code",
            field=models.CharField(default="", max_length=16, verbose_name="标识"),
        ),
        migrations.RunPython(set_codes, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="condition",
            name="code",
            field=models.CharField(max_length=16, unique=True, verbose_name="标识"),
        ),
        migrations.AlterField(
            model_name="trademode",
            name="code",
            field=models.CharField(max_length=16, unique=True, verbose_name="标识"),
        ),
    ]
