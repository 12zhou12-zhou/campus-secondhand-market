# -*- coding: utf-8 -*-
"""沟通应用配置。"""
from django.apps import AppConfig


class ChatConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "chat"
    verbose_name = "站内沟通"
