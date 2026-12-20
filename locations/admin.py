# -*- coding: utf-8 -*-
from django.contrib import admin

from .models import Category, Condition, TradeMode

admin.site.register(Category)
admin.site.register(Condition)
admin.site.register(TradeMode)
