# -*- coding: utf-8 -*-
from django.urls import path

from . import views

app_name = "locations"

urlpatterns = [
    path("", views.master_data, name="master_data"),
]
