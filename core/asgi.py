# -*- coding: utf-8 -*-
"""ASGI 入口（预留，P1 实时沟通如采用 WebSocket 时使用）。"""
import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")

application = get_asgi_application()
