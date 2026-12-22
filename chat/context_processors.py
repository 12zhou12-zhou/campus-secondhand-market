# -*- coding: utf-8 -*-
"""模板上下文：导航栏未读通知角标。

只在用户已登录时查询一次 ``Notification`` 未读数，避免每个页面模板各查一遍。
"""
from .models import Notification


def unread_notifications(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"unread_notice_count": 0}
    return {"unread_notice_count": Notification.unread_count(user)}
