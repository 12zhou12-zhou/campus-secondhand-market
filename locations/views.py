# -*- coding: utf-8 -*-
"""基础资料视图：仅管理员可维护，普通用户只读启用项。"""
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils.text import slugify
from django.views.decorators.http import require_http_methods

from .forms import MasterDataForm
from .models import Category, Condition, TradeMode


def _require_admin(user):
    return getattr(user, "is_admin", False)


def _unique_code(model, field, name, prefix):
    """为新资料生成 16 位以内的唯一标识（与 Item 的 category/condition/trade_method 取值对齐）。"""
    base = (slugify(name) or prefix)[:12]
    candidate = base
    while model.objects.filter(**{field: candidate}).exists():
        candidate = f"{base[:11]}-{uuid.uuid4().hex[:4]}"
    return candidate[:16]


def _add_or_reactivate(model, name, extra_defaults):
    """新增资料；同名已存在时仅重新启用，避免重复插入与唯一约束冲突。"""
    obj = model.objects.filter(name=name).first()
    if obj is not None:
        if not obj.is_active:
            obj.is_active = True
            obj.save(update_fields=["is_active"])
        return obj
    return model.objects.create(name=name, **extra_defaults)


@login_required
@require_http_methods(["GET", "POST"])
def master_data(request):
    if not _require_admin(request.user):
        messages.error(request, "无权限访问。")
        return redirect("items:home")

    form = MasterDataForm(request.POST or None)
    if form.is_valid():
        cd = form.cleaned_data
        # 新增分类 / 成色 / 交易方式（自动生成唯一标识，停用项同名重新启用）
        if cd.get("category_name"):
            name = cd["category_name"].strip()
            _add_or_reactivate(
                Category, name,
                {"slug": _unique_code(Category, "slug", name, "cat"), "is_active": True},
            )
        if cd.get("condition_name"):
            name = cd["condition_name"].strip()
            _add_or_reactivate(
                Condition, name,
                {"code": _unique_code(Condition, "code", name, "cond"), "is_active": True},
            )
        if cd.get("trade_mode_name"):
            name = cd["trade_mode_name"].strip()
            _add_or_reactivate(
                TradeMode, name,
                {"code": _unique_code(TradeMode, "code", name, "mode"), "is_active": True},
            )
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
