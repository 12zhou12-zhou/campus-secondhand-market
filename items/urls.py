# -*- coding: utf-8 -*-
"""商品与交易路由。

命名与 templates/items/、templates/base.html、templates/chat/ 中已有的
{% url 'items:xxx' %} 引用保持一致。
"""
from django.urls import path

from . import views

app_name = "items"

urlpatterns = [
    path("", views.home, name="home"),
    path("create/", views.create, name="create"),
    path("manage/", views.manage, name="manage"),
    path("offline-requests/<int:pk>/review/", views.review_offline, name="review_offline"),
    path("ratings/<int:pk>/hide/", views.hide_rating, name="hide_rating"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/inquire/", views.inquire, name="inquire"),
    path("<int:pk>/note/", views.add_note, name="add_note"),
    path("<int:pk>/deal/", views.mark_deal, name="mark_deal"),
    path("<int:pk>/confirm/", views.confirm_deal, name="confirm_deal"),
    path("<int:pk>/reject/", views.reject_deal, name="reject_deal"),
    path("<int:pk>/offline/", views.offline, name="offline"),
    path("<int:pk>/rating/", views.add_rating, name="add_rating"),
    path("<int:pk>/violation/", views.violation, name="violation"),
    path("<int:pk>/recommend/", views.recommend, name="recommend"),
]
