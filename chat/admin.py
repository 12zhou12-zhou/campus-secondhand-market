# -*- coding: utf-8 -*-
from django.contrib import admin

from .models import Message, Notification

admin.site.register(Message)
admin.site.register(Notification)
