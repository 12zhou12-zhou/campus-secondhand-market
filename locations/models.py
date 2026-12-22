# -*- coding: utf-8 -*-
"""基础资料模型：分类、成色、交易方式。

分类采用固定选项加“其他”；选择“其他”时由卖家在商品描述中补充说明。
基础资料停用不改变历史商品快照。
"""
from django.db import models


class Category(models.Model):
    """商品分类（二手教材 / 生活用品 / 数码配件 / 服饰鞋帽 / 其他）。"""

    name = models.CharField("分类名称", max_length=30, unique=True)
    slug = models.SlugField("标识", max_length=30, unique=True)
    is_active = models.BooleanField("启用", default=True)
    sort_order = models.PositiveIntegerField("排序", default=0)

    class Meta:
        verbose_name = "商品分类"
        verbose_name_plural = "商品分类"
        ordering = ["sort_order", "id"]

    def __str__(self):
        return self.name


class Condition(models.Model):
    """成色标准，如全新、九成新、八成新、七成新、有明显使用痕迹。"""

    name = models.CharField("成色名称", max_length=30, unique=True)
    code = models.CharField("标识", max_length=16, unique=True)
    is_active = models.BooleanField("启用", default=True)
    sort_order = models.PositiveIntegerField("排序", default=0)

    class Meta:
        verbose_name = "成色标准"
        verbose_name_plural = "成色标准"
        ordering = ["sort_order", "id"]

    def __str__(self):
        return self.name


class TradeMode(models.Model):
    """交易方式偏好，如面交、自提、面交或自提。"""

    name = models.CharField("交易方式", max_length=30, unique=True)
    code = models.CharField("标识", max_length=16, unique=True)
    is_active = models.BooleanField("启用", default=True)

    class Meta:
        verbose_name = "交易方式"
        verbose_name_plural = "交易方式"

    def __str__(self):
        return self.name
