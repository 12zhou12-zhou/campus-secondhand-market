# -*- coding: utf-8 -*-
"""基础资料视图：仅管理员可维护，普通用户只读启用项。"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .forms import MasterDataForm
from .models import Category, Condition, TradeMode


def _require_admin(user):
    return getattr(user, "is_admin", False)


@login_required
@require_http_methods(["GET", "POST"])
def master_data(request):
    if not _require_admin(request.user):
        messages.error(request, "无权限访问。")
        return redirect("items:home")

    form = MasterDataForm(request.POST or None)
    if form.is_valid():
        cd = form.cleaned_data
        # 新增分类
        if cd.get("category_name"):
            Category.objects.get_or_create(
                name=cd["category_name"].strip(),
                defaults={"slug": cd["category_name"].strip()},
            )
        if cd.get("condition_name"):
            Condition.objects.get_or_create(name=cd["condition_name"].strip())
        if cd.get("trade_mode_name"):
            TradeMode.objects.get_or_create(name=cd["trade_mode_name"].strip())
        # 停用既有资料
        if cd.get("category"):
            cd["category"].is_active = False
            cd["category"].save()
        if cd.get("condition"):
            cd["condition"].is_active = False
            cd["condition"].save()
        if cd.get("trade_mode"):
            cd["trade_mode"].is_active = False
            cd["trade_mode"].save()
        messages.success(request, "基础资料已更新。")
        return redirect("locations:master_data")

    context = {
        "form": form,
        "categories": Category.objects.all(),
        "conditions": Condition.objects.all(),
        "trade_modes": TradeMode.objects.all(),
    }
    return render(request, "locations/master_data.html", context)
