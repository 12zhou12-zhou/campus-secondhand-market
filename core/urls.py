# -*- coding: utf-8 -*-
"""项目主路由：聚合 accounts / items / locations / chat。"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", RedirectView.as_view(pattern_name="items:home", permanent=False)),
    path("accounts/", include("accounts.urls")),
    path("items/", include("items.urls")),
    path("locations/", include("locations.urls")),
    path("chat/", include("chat.urls")),
]

if settings.DEBUG:
    # 开发环境由 Django 托管上传的图片；生产环境应由 Nginx 等前端代理 MEDIA_ROOT。
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
