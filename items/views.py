# -*- coding: utf-8 -*-
"""商品与交易视图。

视图层只做三件事：取参与鉴权入口（未登录跳转、审核状态拦截）、调用表单与模型
领域方法、把结果渲染或映射为 HTTP 状态码（400 输入不合法 / 403 越权 / 404 隐藏对象 /
409 状态冲突）。状态流转规则与对象归属判断集中在 models.Item 内。
"""
from datetime import timedelta
from urllib.parse import quote

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from accounts.models import User

from . import forms
from .models import (
    CATEGORY_CHOICES,
    CONSULTING,
    ON_SALE,
    PENDING_CONFIRM,
    REQUEST_PENDING,
    SOLD,
    STATUS_CHOICES,
    STATUS_LABELS,
    Item,
    ItemError,
    ItemImmutableError,
    ItemInputError,
    ItemNumberExhausted,
    ItemPermissionDenied,
    InvalidTransition,
    OfflineRequest,
    Rating,
    save_item_images,
    validate_item_images,
)


# ---------------------------------------------------------------------------
# 公共辅助
# ---------------------------------------------------------------------------


def _login_redirect(request):
    return redirect(f"{reverse('accounts:login')}?next={quote(request.get_full_path())}")


def _render_error(request, title, message, status):
    return render(
        request, "items/error.html", {"title": title, "message": message}, status=status
    )


def _error_response(request, exc):
    """领域异常 -> HTTP 状态码与可理解的中文提示。"""
    if isinstance(exc, ItemPermissionDenied):
        return _render_error(request, "无权限操作", str(exc), 403)
    if isinstance(exc, (InvalidTransition, ItemImmutableError, ItemNumberExhausted)):
        return _render_error(request, "操作未被允许", str(exc), 409)
    if isinstance(exc, ItemInputError):
        return _render_error(request, "输入有误", str(exc), 400)
    raise exc


def _actor(request):
    """返回 (已登录且审核通过的账号, None) 或 (None, 响应)。

    未登录重定向到登录页；账号尚未通过审核或处于待补充/未通过状态时返回 403。
    """
    user = request.user
    if not user.is_authenticated:
        return None, _login_redirect(request)
    if not user.can_business:
        return None, _render_error(
            request,
            "账号暂不可用",
            f"账号当前状态为“{user.get_audit_status_display()}”，暂不能进入业务系统，请按审核说明处理后再试。",
            403,
        )
    return user, None


def _form_error_text(form):
    parts = []
    for field, errors in form.errors.items():
        if field in form.fields:
            label = form.fields[field].label or field
            parts.extend(f"{label}：{error}" for error in errors)
        else:
            parts.extend(str(error) for error in errors)
    return "；".join(parts) or "提交内容不合法"


def _profile_complete(user):
    """卖家发布前需完善的资料：昵称、学院或年级、联系方式、手机号。"""
    return all(
        (value or "").strip()
        for value in (user.nickname, user.college, user.contact, user.phone)
    )


def _notify(recipient, title, content="", item=None):
    """写入站内通知（领域异常在 chat.models 中定义，此处延迟导入避免模块环）。"""
    if recipient is None:
        return None
    from chat.models import notify

    return notify(recipient, title, content, item=item)


def _notify_admins(title, content="", item=None):
    """向全部管理员发送站内通知（如新的下架申请待审核）。"""
    for admin_user in User.objects.filter(role=User.ROLE_ADMIN):
        _notify(admin_user, title, content, item=item)


# ---------------------------------------------------------------------------
# 浏览与详情
# ---------------------------------------------------------------------------


@require_http_methods(["GET"])
def home(request):
    """首页 / 我的商品。

    - 默认：只展示公开状态（在售、咨询中）的商品，供买家与匿名用户浏览检索；
    - ``?mine=1``：登录卖家查看本人全部商品（含已成交、已下架与争议标识），
      对应 SRS 5.4 卖家端“我的商品”。
    """
    keyword = (request.GET.get("q") or "").strip()
    status = (request.GET.get("status") or "").strip()
    category = (request.GET.get("category") or "").strip()
    mine = request.GET.get("mine") == "1" and request.user.is_authenticated

    if mine:
        queryset = Item.objects.filter(seller=request.user).select_related("seller").prefetch_related("images")
        status_choices = STATUS_CHOICES
        if status in STATUS_LABELS:
            queryset = queryset.filter(status=status)
    else:
        queryset = Item.objects.public().select_related("seller").prefetch_related("images")
        status_choices = [
            (ON_SALE, STATUS_LABELS[ON_SALE]),
            (CONSULTING, STATUS_LABELS[CONSULTING]),
        ]
        if status in (ON_SALE, CONSULTING):
            queryset = queryset.filter(status=status)

    if keyword:
        queryset = queryset.filter(
            Q(title__icontains=keyword)
            | Q(description__icontains=keyword)
            | Q(item_no__iexact=keyword)
        )
    if category in dict(CATEGORY_CHOICES):
        queryset = queryset.filter(category=category)

    return render(
        request,
        "items/home.html",
        {
            "items": queryset,
            "keyword": keyword,
            "status": status,
            "category": category,
            "mine": mine,
            "status_choices": status_choices,
            "category_choices": CATEGORY_CHOICES,
        },
    )


def _detail_context(request, item, error=None):
    user = request.user
    is_admin = bool(getattr(user, "is_admin", False))
    is_seller = item.is_seller(user)
    is_buyer = item.is_buyer(user)
    authenticated = user.is_authenticated
    can_view_ratings = item.can_view_ratings(user)

    ratings = Rating.objects.none()
    hidden_ratings = []
    if can_view_ratings:
        all_ratings = list(item.ratings.select_related("rater", "hidden_by").order_by("created_at"))
        ratings = [r for r in all_ratings if not r.is_hidden]
        if is_admin:
            hidden_ratings = [r for r in all_ratings if r.is_hidden]

    pending_request = item.pending_offline_request

    return {
        "item": item,
        "notes": item.notes.select_related("author").order_by("created_at"),
        "deals": item.deals.select_related("actor").order_by("created_at"),
        "offline_requests": item.offline_requests.select_related("applicant", "reviewer").order_by("-created_at"),
        "pending_request": pending_request,
        "ratings": ratings,
        "hidden_ratings": hidden_ratings,
        "error": error,
        # 操作可用标记：模板只按标记渲染按钮，不重复实现权限规则
        "show_contact": item.can_view_contact(user),
        "can_view_ratings": can_view_ratings,
        "can_note": is_seller and item.status == ON_SALE and not item.offline_pending,
        "can_mark_deal": (
            is_seller
            and item.status == CONSULTING
            and not item.offline_pending
            and item.buyer_id is not None
        ),
        "can_offline": (
            is_seller
            and item.status in (ON_SALE, CONSULTING)
            and not item.offline_pending
        ),
        "can_inquire": (
            authenticated
            and getattr(user, "can_business", False)
            and item.status == ON_SALE
            and not is_seller
        ),
        "can_confirm": is_buyer and item.status == PENDING_CONFIRM,
        "can_reject": is_buyer and item.status == PENDING_CONFIRM,
        "can_rate": (
            is_buyer
            and item.status == SOLD
            and not item.ratings.filter(rater_id=user.pk).exists()
        ),
        # 与 chat.models.can_view_conversation 同一口径：参与方可进入；
        # 在售商品上尚无咨询买家的登录用户也可先进入沟通页，首条消息即发起咨询。
        "can_chat": (
            authenticated
            and getattr(user, "can_business", False)
            and not is_admin
            and not item.is_terminal
            and (
                is_seller
                or is_buyer
                or (item.status == ON_SALE and item.buyer_id is None)
            )
        ),
        # 入口文案区分“进入已有沟通”与“首条消息即发起咨询”
        "can_start_chat": (
            authenticated
            and getattr(user, "can_business", False)
            and not is_admin
            and item.status == ON_SALE
            and not is_seller
            and item.buyer_id is None
        ),
        "note_form": forms.NoteForm(),
        "reject_form": forms.RejectDealForm(),
        "deal_form": forms.DealForm(),
        "offline_form": forms.OfflineForm(),
        "rating_form": forms.RatingForm(),
        "hide_form": forms.RatingHideForm(),
    }


@require_http_methods(["GET"])
def detail(request, pk):
    """商品详情：按角色与对象归属限定可见范围，越权或隐藏对象返回 404。"""
    item = get_object_or_404(
        Item.objects.visible_to(request.user).select_related("seller", "buyer").prefetch_related("images"), pk=pk
    )
    return render(request, "items/detail.html", _detail_context(request, item))


# ---------------------------------------------------------------------------
# 发布
# ---------------------------------------------------------------------------


@require_http_methods(["GET", "POST"])
def create(request):
    actor, error = _actor(request)
    if error:
        return error
    if not actor.is_seller:
        return _render_error(
            request, "无权发布", "只有卖家账号可以发布商品，买家账号不开放发布入口。", 403
        )
    if not _profile_complete(actor):
        return _render_error(
            request,
            "资料未完善",
            "发布商品前请先完善个人资料中的昵称、学院或年级和联系方式。",
            403,
        )

    if request.method == "POST":
        form = forms.ItemForm(request.POST)
        if form.is_valid():
            data = dict(form.cleaned_data)
            data.pop("images", None)  # 图片不是模型字段，走下面的独立校验与写入
            uploads = request.FILES.getlist("images")
            try:
                uploads = validate_item_images(uploads)
                with transaction.atomic():
                    item = Item.publish(seller=actor, **data)
                    save_item_images(item, uploads)
            except ItemError as exc:
                return _error_response(request, exc)
            photo_note = f"，已上传 {len(uploads)} 张图片" if uploads else ""
            messages.success(
                request, f"商品发布成功，商品编号 {item.item_no}，当前状态为在售{photo_note}。"
            )
            return redirect("items:detail", pk=item.pk)
    else:
        form = forms.ItemForm(initial={"contact": actor.contact})
    return render(request, "items/form.html", {"form": form, "title": "发布闲置商品"})


# ---------------------------------------------------------------------------
# 交易动作（POST）
# ---------------------------------------------------------------------------


def _run_action(request, pk, form, handler, success_message):
    """执行需要登录的商品动作：取参 -> 鉴权 -> 表单校验 -> 领域方法 -> 重定向。"""
    actor, error = _actor(request)
    if error:
        return error
    item = get_object_or_404(Item.objects.visible_to(actor), pk=pk)
    if not form.is_valid():
        return _render_error(request, "输入有误", _form_error_text(form), 400)
    try:
        result = handler(item, actor, form.cleaned_data)
    except ItemError as exc:
        return _error_response(request, exc)
    messages.success(request, result or success_message)
    return redirect("items:detail", pk=item.pk)


@require_http_methods(["POST"])
def inquire(request, pk):
    """买家发起咨询：在售 -> 咨询中。"""
    def handler(item, actor, data):
        item.inquire(actor)
        buyer_name = actor.nickname or actor.username
        _notify(item.seller, "有买家发起咨询",
                f"{buyer_name} 咨询了你的商品《{item.title}》（{item.item_no}），请及时回复。", item=item)

    return _run_action(request, pk, forms.EmptyForm(request.POST), handler, "已发起咨询，商品进入咨询中。")


@require_http_methods(["POST"])
def add_note(request, pk):
    """卖家追加补充说明。"""
    def handler(item, actor, data):
        item.add_note(actor, data["content"])

    return _run_action(request, pk, forms.NoteForm(request.POST), handler, "补充说明已添加。")


@require_http_methods(["POST"])
def mark_deal(request, pk):
    """卖家标记成交：咨询中 -> 待买家确认。"""
    def handler(item, actor, data):
        item.mark_deal(actor, data["note"])
        _notify(item.buyer, "卖家已标记成交，请确认",
                f"卖家已将《{item.title}》（{item.item_no}）标记为成交，请进入商品详情确认或反馈未成交。", item=item)

    return _run_action(
        request, pk, forms.DealForm(request.POST), handler, "已标记成交，等待买家确认。"
    )


@require_http_methods(["POST"])
def confirm_deal(request, pk):
    """买家确认已成交：待买家确认 -> 已成交。"""
    def handler(item, actor, data):
        item.confirm_deal(actor)
        _notify(item.seller, "买家已确认成交",
                f"买家已确认《{item.title}》（{item.item_no}）成交，交易完成。", item=item)

    return _run_action(
        request, pk, forms.EmptyForm(request.POST), handler, "已确认成交，商品进入已成交状态。"
    )


@require_http_methods(["POST"])
def reject_deal(request, pk):
    """买家反馈未成交：待买家确认 -> 咨询中。"""
    def handler(item, actor, data):
        item.reject_deal(actor, data["reason"])
        _notify(item.seller, "买家反馈未成交",
                f"买家反馈《{item.title}》（{item.item_no}）未成交，原因：{data['reason']}。商品已退回咨询中。", item=item)

    return _run_action(
        request,
        pk,
        forms.RejectDealForm(request.POST),
        handler,
        "已反馈未成交，商品退回咨询中，可继续协商。",
    )


@require_http_methods(["POST"])
def offline(request, pk):
    """卖家下架：在售直接下架，咨询中提交申请待管理员审核。"""
    def handler(item, actor, data):
        offline_request = item.request_offline(actor, data["reason"])
        if offline_request is None:
            return "商品已下架，不再公开展示。"
        _notify_admins(
            "新的下架申请待审核",
            f"商品《{item.title}》（{item.item_no}）申请下架，原因：{data['reason']}，请到商品管理审核。",
            item=item,
        )
        return "已提交下架申请，等待管理员审核；审核期间暂停成交操作。"

    return _run_action(request, pk, forms.OfflineForm(request.POST), handler, "")


@require_http_methods(["POST"])
def add_rating(request, pk):
    """买家对已成交商品评价一次。"""
    def handler(item, actor, data):
        item.add_rating(actor, data["score"], data.get("comment", ""))

    return _run_action(request, pk, forms.RatingForm(request.POST), handler, "评价已提交。")


# ---------------------------------------------------------------------------
# 管理端
# ---------------------------------------------------------------------------


@require_http_methods(["GET"])
def manage(request):
    """管理端商品管理：下架申请待审核、全部商品、状态与分类统计。"""
    actor, error = _actor(request)
    if error:
        return error
    if not actor.is_admin:
        return _render_error(request, "无权限访问", "只有管理员可以进入商品管理。", 403)

    queryset = Item.objects.all().select_related("seller", "buyer")
    keyword = (request.GET.get("q") or "").strip()
    status = (request.GET.get("status") or "").strip()
    stale = request.GET.get("stale") == "1"

    if keyword:
        queryset = queryset.filter(
            Q(item_no__icontains=keyword) | Q(title__icontains=keyword) | Q(description__icontains=keyword)
        )
    if status in STATUS_LABELS:
        queryset = queryset.filter(status=status)
    if stale:
        threshold = timezone.now() - timedelta(hours=48)
        queryset = queryset.filter(status=PENDING_CONFIRM, pending_confirm_at__lte=threshold)

    pending = OfflineRequest.objects.filter(status=REQUEST_PENDING).select_related(
        "item", "applicant"
    )
    status_counts = {row["status"]: row["total"] for row in Item.objects.values("status").annotate(total=Count("id"))}
    category_counts = {row["category"]: row["total"] for row in Item.objects.values("category").annotate(total=Count("id"))}
    total = sum(status_counts.values())

    return render(
        request,
        "items/manage.html",
        {
            "pending": pending,
            "items": queryset,
            "keyword": keyword,
            "status": status,
            "stale": stale,
            "status_choices": STATUS_CHOICES,
            "total": total,
            "status_stats": [
                (label, status_counts.get(value, 0)) for value, label in STATUS_CHOICES
            ],
            "category_stats": [
                (label, category_counts.get(value, 0)) for value, label in CATEGORY_CHOICES
            ],
            "stale_count": Item.objects.filter(
                status=PENDING_CONFIRM,
                pending_confirm_at__lte=timezone.now() - timedelta(hours=48),
            ).count(),
        },
    )


@require_http_methods(["GET", "POST"])
def review_offline(request, pk):
    """管理员审核下架申请：批准则进入已下架，驳回则恢复咨询中可操作。"""
    actor, error = _actor(request)
    if error:
        return error
    if not actor.is_admin:
        return _render_error(request, "无权限访问", "只有管理员可以审核下架申请。", 403)

    offline_request = get_object_or_404(
        OfflineRequest.objects.select_related("item", "applicant", "reviewer"), pk=pk
    )
    form = forms.ReviewOfflineForm(request.POST or None)
    if request.method == "POST":
        if not form.is_valid():
            return _render_error(request, "输入有误", _form_error_text(form), 400)
        approved = form.cleaned_data["action"] == "approve"
        try:
            offline_request.review(actor, approved, form.cleaned_data.get("review_note", ""))
        except ItemError as exc:
            return _error_response(request, exc)
        result_text = "已通过" if approved else "已驳回"
        note = form.cleaned_data.get("review_note", "")
        _notify(
            offline_request.item.seller,
            f"下架申请{result_text}",
            f"商品《{offline_request.item.title}》（{offline_request.item.item_no}）的下架申请{result_text}"
            + (f"，审核说明：{note}" if note else ""),
            item=offline_request.item,
        )
        messages.success(request, "下架申请审核完成。")
        return redirect("items:manage")
    return render(
        request,
        "items/review_offline.html",
        {"req": offline_request, "item": offline_request.item, "form": form},
    )


@require_http_methods(["POST"])
def violation(request, pk):
    """管理员违规下架：必须填写原因，仅在售或咨询中可执行，不可撤销。"""
    actor, error = _actor(request)
    if error:
        return error
    if not actor.is_admin:
        return _render_error(request, "无权限访问", "只有管理员可以违规下架商品。", 403)
    item = get_object_or_404(Item.objects.select_related("seller"), pk=pk)
    form = forms.ViolationForm(request.POST)
    if not form.is_valid():
        return _render_error(request, "输入有误", _form_error_text(form), 400)
    try:
        item.mark_violation(actor, form.cleaned_data["reason"])
    except ItemError as exc:
        return _error_response(request, exc)
    _notify(item.seller, "商品已被违规下架",
            f"商品《{item.title}》（{item.item_no}）因“{form.cleaned_data['reason']}”被管理员违规下架，状态终止不可恢复。",
            item=item)
    messages.success(request, "商品已违规下架，状态终止且不可撤销。")
    return redirect("items:manage")


@require_http_methods(["POST"])
def recommend(request, pk):
    """管理员调整推荐位：必须填写原因，记录前后值。"""
    actor, error = _actor(request)
    if error:
        return error
    if not actor.is_admin:
        return _render_error(request, "无权限访问", "只有管理员可以调整推荐位。", 403)
    item = get_object_or_404(Item.objects.select_related("seller"), pk=pk)
    form = forms.RecommendForm(request.POST)
    if not form.is_valid():
        return _render_error(request, "输入有误", _form_error_text(form), 400)
    try:
        item.set_recommend(actor, form.cleaned_data["recommend_rank"], form.cleaned_data["reason"])
    except ItemError as exc:
        return _error_response(request, exc)
    _notify(item.seller, "商品推荐位已调整",
            f"商品《{item.title}》（{item.item_no}）的推荐位已调整为 {item.recommend_rank}。", item=item)
    messages.success(request, f"推荐位已调整为 {item.recommend_rank}。")
    return redirect("items:manage")


@require_http_methods(["POST"])
def hide_rating(request, pk):
    """管理员隐藏不当评语：必须填写理由，原始评分与评语保留。"""
    actor, error = _actor(request)
    if error:
        return error
    if not actor.is_admin:
        return _render_error(request, "无权限访问", "只有管理员可以隐藏评语。", 403)
    rating = get_object_or_404(Rating.objects.select_related("item"), pk=pk)
    form = forms.RatingHideForm(request.POST)
    if not form.is_valid():
        return _render_error(request, "输入有误", _form_error_text(form), 400)
    try:
        rating.hide(actor, form.cleaned_data["reason"])
    except ItemError as exc:
        return _error_response(request, exc)
    messages.success(request, "评语已隐藏，原始评分与评语仍保留在审计记录中。")
    return redirect("items:detail", pk=rating.item_id)
