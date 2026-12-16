# -*- coding: utf-8 -*-
"""基础资料应用：商品分类、成色标准、交易方式的维护与停用。"""
from django.apps import AppConfig


class LocationsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "locations"
    verbose_name = "基础资料"
