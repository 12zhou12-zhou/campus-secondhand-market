# -*- coding: utf-8 -*-
"""项目主路由：聚合 accounts / items / locations / chat。"""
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
