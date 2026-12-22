# -*- coding: utf-8 -*-
"""账号视图：注册、登录退出、找回密码、资料、身份审核。"""
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import (
    PasswordResetConfirmView,
    PasswordResetDoneView,
    PasswordResetView,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods

from . import security
from .forms import (
    AuditForm,
    LoginForm,
    PasswordResetRequestForm,
    ProfileForm,
    RegisterForm,
    SetNewPasswordForm,
)
from .models import AuditRecord, User

logger = logging.getLogger(__name__)


@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated:
        return redirect("items:home")
    form = RegisterForm(request.POST or None)
    if form.is_valid():
        form.save()
        messages.success(request, "注册成功，请等待管理员审核后登录。")
        return redirect("accounts:login")
    return render(request, "accounts/register.html", {"form": form})


@require_http_methods(["GET", "POST"])
def user_login(request):
    if request.user.is_authenticated:
        return redirect("items:home")
    form = LoginForm(request, data=request.POST or None)
    username = (request.POST.get("username") or "").strip()
    next_value = (request.POST.get("next") or request.GET.get("next") or "").strip()
    context = {"form": form, "next": next_value}

    # 已处于锁定状态：直接拦截，不再校验密码。
    if request.method == "POST" and username and security.is_locked(username):
        messages.error(request, "账号因连续登录失败已被锁定，请 15 分钟后再试。")
        return render(request, "accounts/login.html", context)

    if form.is_valid():
        user = form.get_user()
        if not user.is_active:
            messages.error(request, "账号已停用，请联系管理员。")
            return render(request, "accounts/login.html", context)
        if not user.can_business:
            messages.warning(request, f"账号当前状态：{user.get_audit_status_display()}，暂不能进入业务系统。")
            return render(request, "accounts/login.html", context)
        security.clear_failure(username)
        login(request, user)
        # 校验 next 为站内安全地址后回跳，否则回首页。
        if next_value and url_has_allowed_host_and_scheme(
            next_value, {request.get_host()}, require_https=request.is_secure()
        ):
            return redirect(next_value)
        return redirect("items:home")

    # 登录失败：累计失败次数，达到阈值则写入锁定。
    if request.method == "POST" and username:
        security.record_failure(username)
        if security.is_locked(username):
            messages.error(request, "连续失败次数过多，账号已锁定 15 分钟。")
    return render(request, "accounts/login.html", context)


@require_http_methods(["POST"])
@login_required
def user_logout(request):
    logout(request)
    return redirect("items:home")


class PasswordResetRequestView(PasswordResetView):
    """找回密码第一步：提交注册邮箱，发送一次性重置链接。

    无论邮箱是否注册都跳转到同一提示页；同一邮箱限频 3 次/10 分钟。
    开发环境默认控制台邮件后端，链接直接打印在服务端控制台。
    """

    template_name = "accounts/password_reset_form.html"
    email_template_name = "accounts/password_reset_email.txt"
    subject_template_name = "accounts/password_reset_subject.txt"
    from_email = settings.DEFAULT_FROM_EMAIL
    form_class = PasswordResetRequestForm
    success_url = reverse_lazy("accounts:password_reset_done")

    def form_valid(self, form):
        email = form.cleaned_data["email"]
        if not security.allow_password_reset(email):
            # 超限返回 429：不执行发信，也不透露该邮箱是否注册。
            form.add_error(None, "重置邮件申请过于频繁，请 10 分钟后再试。")
            return self.render_to_response(
                self.get_context_data(form=form), status=429
            )
        # 发信失败（SMTP 不可达等）也照常跳转到统一提示页：否则未注册邮箱“不报错”、
        # 已注册邮箱“报 500”，等于把邮箱是否注册暴露出去。异常只写日志。
        try:
            return super().form_valid(form)
        except Exception:
            logger.exception("密码重置邮件发送失败，已按统一提示页兜底")
            return redirect(self.get_success_url())

    # Django 5.2 的 PasswordResetView 读取类属性 ``extra_email_context``
    # （不再调用 get_extra_email_context 方法），必须写成类属性才能传入模板。
    extra_email_context = {
        "site_name": "校园闲置物品交易平台",
        "ttl_minutes": settings.PASSWORD_RESET_TIMEOUT // 60,
    }


class PasswordResetSentView(PasswordResetDoneView):
    """找回密码第二步：统一提示“若邮箱已注册则邮件已发出”。"""

    template_name = "accounts/password_reset_done.html"


class PasswordResetConfirmPageView(PasswordResetConfirmView):
    """找回密码第三步：校验链接令牌后设置新密码，成功后解除登录锁定。"""

    template_name = "accounts/password_reset_confirm.html"
    form_class = SetNewPasswordForm
    success_url = reverse_lazy("accounts:password_reset_complete")
    post_reset_login = False

    def form_valid(self, form):
        response = super().form_valid(form)
        security.clear_failure(self.user.username)
        return response


@login_required
def profile(request):
    user = request.user
    form = ProfileForm(request.POST or None, instance=user)
    if form.is_valid():
        form.save()
        messages.success(request, "资料已保存。")
        return redirect("accounts:profile")
    return render(request, "accounts/profile.html", {"form": form})


@login_required
def audit_list(request):
    if not request.user.is_admin:
        messages.error(request, "无权限访问。")
        return redirect("items:home")
    users = User.objects.exclude(role=User.ROLE_ADMIN).order_by("-created_at")
    return render(request, "accounts/audit_list.html", {"users": users})


@login_required
@require_http_methods(["GET", "POST"])
def audit_detail(request, pk):
    if not request.user.is_admin:
        messages.error(request, "无权限访问。")
        return redirect("items:home")
    target = get_object_or_404(User, pk=pk)
    form = AuditForm(request.POST or None)
    if form.is_valid():
        result = form.cleaned_data["result"]
        note = form.cleaned_data["note"]
        target.audit_status = result
        target.audit_note = note
        target.save()
        AuditRecord.objects.create(
            user=target, auditor=request.user, result=result, note=note
        )
        # 审核结果变化触发站内通知（对应 UC-19 通知事件）
        from chat.models import notify
        notify(
            target,
            "账号审核结果",
            f"你的账号审核结果为“{target.get_audit_status_display()}”"
            + (f"，说明：{note}" if note else "") + "。",
        )
        messages.success(request, "审核结果已保存。")
        return redirect("accounts:audit_list")
    records = target.audit_records.all()
    return render(request, "accounts/audit_detail.html", {
        "target": target, "form": form, "records": records,
    })
