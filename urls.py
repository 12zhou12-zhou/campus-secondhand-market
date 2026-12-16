# -*- coding: utf-8 -*-
from django.urls import path

from . import views

app_name = "chat"

urlpatterns = [
    path("item/<int:pk>/", views.conversation, name="conversation"),
    path("notifications/", views.notifications, name="notifications"),
]
