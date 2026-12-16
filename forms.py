# -*- coding: utf-8 -*-
"""基础资料表单。"""
from django import forms

from .models import Category, Condition, TradeMode


class MasterDataForm(forms.Form):
    """管理员维护基础资料的合并表单（分类 / 成色 / 交易方式均可新增或停用）。"""

    category = forms.ModelChoiceField(queryset=Category.objects.all(), required=False, label="分类")
    category_name = forms.CharField(max_length=30, required=False, label="新增分类名称")
    condition = forms.ModelChoiceField(queryset=Condition.objects.all(), required=False, label="成色")
    condition_name = forms.CharField(max_length=30, required=False, label="新增成色名称")
    trade_mode = forms.ModelChoiceField(queryset=TradeMode.objects.all(), required=False, label="交易方式")
    trade_mode_name = forms.CharField(max_length=30, required=False, label="新增交易方式")

    def clean(self):
        cleaned = super().clean()
        # 至少需要填写一项新增名称或选择一项停用对象。
        if not any(cleaned.get(k) for k in ("category_name", "condition_name", "trade_mode_name")):
            if not any(cleaned.get(k) for k in ("category", "condition", "trade_mode")):
                raise forms.ValidationError("请选择要停用的资料，或填写要新增的资料名称")
        return cleaned
