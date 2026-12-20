# -*- coding: utf-8 -*-
from django.urls import path

from . import views

app_name = "chat"

urlpatterns = [
    path("notifications/", views.notifications, name="notifications"),
    path("<int:pk>/", views.conversation, name="conversation"),
]
