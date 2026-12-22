# -*- coding: utf-8 -*-
"""商品与交易表单。

表单只负责字段与基础格式校验；状态流转与对象归属校验统一在模型层实现，
视图据此把业务异常映射为 400 / 403 / 409。
"""
from decimal import Decimal

from django import forms
from locations.models import Category, Condition, TradeMode

from .models import (
    CATEGORY_OTHER,
    Item,
)


class MultipleImageInput(forms.FileInput):
    """允许多选的原生文件输入框（Django 的 ClearableFileInput 在 5.x 禁止多选）。"""

    allow_multiple_selected = True


class MultipleImageField(forms.FileField):
    """多图字段：只做“非空文件、文件名长度”这类基础校验，业务校验在模型层。"""

    widget = MultipleImageInput

    def clean(self, data, initial=None):
        if not isinstance(data, (list, tuple)):
            data = [] if data in self.empty_values else [data]
        cleaned = []
        for item in data:
            value = super(MultipleImageField, self).clean(item, initial)
            if value:
                cleaned.append(value)
        return cleaned


class ItemForm(forms.ModelForm):
    """商品发布表单：分类、标题、描述、价格、成色、交易方式、联系方式与图片。

    ``images`` 不是模型字段：多文件上传在视图里用 ``request.FILES.getlist`` 取，
    格式、体积与数量校验交给 ``models.validate_item_images``，避免与
    ``Item.publish`` 的关键字参数混在一起。
    """

    images = MultipleImageField(
        label="商品图片",
        required=False,
        widget=MultipleImageInput(attrs={"accept": "image/*"}),
        help_text="可不传；最多 6 张，单张不超过 5MB，支持 JPG、PNG、WEBP",
    )

    price = forms.DecimalField(
        label="价格（元）",
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        max_value=Decimal("9999999.99"),
        error_messages={"min_value": "价格必须大于 0"},
    )

    class Meta:
        model = Item
        fields = [
            "category",
            "category_other",
            "title",
            "description",
            "price",
            "condition",
            "trade_method",
            "contact",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 5, "placeholder": "说明成色、使用情况、配件和转让原因"}),
            "category_other": forms.TextInput(attrs={"placeholder": "选择“其他”时必填，如：乐器、运动器材"}),
            "contact": forms.TextInput(attrs={"placeholder": "手机号 / 微信 / QQ，默认带入个人资料中的联系方式"}),
        }
        labels = {
            "category": "商品分类",
            "category_other": "其他分类说明",
            "title": "商品标题",
            "description": "商品描述",
            "condition": "成色",
            "trade_method": "交易方式",
            "contact": "联系方式",
        }
        help_texts = {
            "title": "简要概括商品名称和成色，不超过 80 个字",
            "contact": "发布后作为快照保存，不随个人资料修改而变化",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 分类 / 成色 / 交易方式统一读取 locations 中启用的基础资料，
        # 管理员新增或停用后发布页即时生效；取值使用 slug / code，与模型常量对齐。
        categories = Category.objects.filter(is_active=True).order_by("sort_order", "id")
        conditions = Condition.objects.filter(is_active=True).order_by("sort_order", "id")
        trade_modes = TradeMode.objects.filter(is_active=True).order_by("id")
        self.fields["category"].choices = [("", "请选择分类")] + [
            (obj.slug, obj.name) for obj in categories
        ]
        self.fields["condition"].choices = [("", "未标注")] + [
            (obj.code, obj.name) for obj in conditions
        ]
        self.fields["trade_method"].choices = [("", "未标注")] + [
            (obj.code, obj.name) for obj in trade_modes
        ]
        self.fields["condition"].required = False
        self.fields["trade_method"].required = False
        self.fields["category_other"].required = False

    def clean_title(self):
        title = (self.cleaned_data.get("title") or "").strip()
        if len(title) < 2:
            raise forms.ValidationError("标题至少填写 2 个字")
        return title

    def clean_description(self):
        description = (self.cleaned_data.get("description") or "").strip()
        if len(description) < 5:
            raise forms.ValidationError("描述至少填写 5 个字，便于买家了解商品情况")
        return description

    def clean_contact(self):
        contact = (self.cleaned_data.get("contact") or "").strip()
        if not contact:
            raise forms.ValidationError("联系方式不能为空，请先在个人信息中填写联系方式")
        if len(contact) > 50:
            raise forms.ValidationError("联系方式不能超过 50 个字")
        return contact

    def clean_category_other(self):
        return (self.cleaned_data.get("category_other") or "").strip()

    def clean(self):
        cleaned = super().clean()
        category = cleaned.get("category")
        other = cleaned.get("category_other", "")
        if category == CATEGORY_OTHER:
            if not other:
                self.add_error("category_other", "选择“其他”时必须填写分类说明")
        else:
            cleaned["category_other"] = ""
        return cleaned


class EmptyForm(forms.Form):
    """无输入字段的表单：用于发起咨询、确认成交等只依赖状态与角色的动作。"""


class NoteForm(forms.Form):
    content = forms.CharField(
        label="补充说明",
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "如价格调整、配件赠送、面交地点等"}),
    )


class DealForm(forms.Form):
    note = forms.CharField(
        label="成交说明",
        max_length=200,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "说明成交价格、交易方式与面交时间地点"}),
    )


class RejectDealForm(forms.Form):
    reason = forms.CharField(
        label="未成交原因",
        max_length=200,
        widget=forms.TextInput(attrs={"placeholder": "请说明未成交原因"}),
    )


class OfflineForm(forms.Form):
    reason = forms.CharField(
        label="下架原因",
        max_length=200,
        widget=forms.TextInput(attrs={"placeholder": "在售时直接下架；咨询中需提交管理员审核"}),
    )


class ViolationForm(forms.Form):
    reason = forms.CharField(
        label="违规原因",
        max_length=200,
        widget=forms.TextInput(attrs={"placeholder": "违规原因（必填）"}),
    )


class ReviewOfflineForm(forms.Form):
    action = forms.ChoiceField(
        label="审核结果",
        choices=[("approve", "批准下架"), ("reject", "拒绝申请")],
    )
    review_note = forms.CharField(
        label="审核说明",
        max_length=200,
        required=False,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "拒绝时必须填写原因"}),
    )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("action") == "reject" and not (cleaned.get("review_note") or "").strip():
            self.add_error("review_note", "驳回下架申请必须填写原因")
        return cleaned


class RatingForm(forms.Form):
    score = forms.TypedChoiceField(
        label="星级",
        choices=[(i, f"{i} 星") for i in range(5, 0, -1)],
        coerce=int,
        empty_value=None,
    )
    comment = forms.CharField(
        label="评语（选填）",
        max_length=300,
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class RatingHideForm(forms.Form):
    reason = forms.CharField(
        label="隐藏理由",
        max_length=200,
        widget=forms.TextInput(attrs={"placeholder": "隐藏理由（必填）"}),
    )


class RecommendForm(forms.Form):
    recommend_rank = forms.IntegerField(
        label="推荐位序号",
        min_value=0,
        max_value=99,
        help_text="数值越大越靠前，0 表示取消推荐",
    )
    reason = forms.CharField(
        label="调整原因",
        max_length=200,
        widget=forms.TextInput(attrs={"placeholder": "调整原因（必填）"}),
    )
