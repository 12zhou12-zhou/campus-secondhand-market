# -*- coding: utf-8 -*-
from django.urls import path

from . import views

app_name = "chat"

urlpatterns = [
    path("notifications/", views.notifications, name="notifications"),
    path("notifications/read/", views.read_notifications, name="read_notifications"),
    path("<int:pk>/messages/", views.messages_json, name="messages"),
    path("<int:pk>/", views.conversation, name="conversation"),
]
