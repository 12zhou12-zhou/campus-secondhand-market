# -*- coding: utf-8 -*-
"""商品沟通与站内通知视图。

权限口径：只有该商品的卖家或咨询买家可以查看与发送沟通消息；终止状态、下架申请
待审核期间只读。通知仅接收人本人可见。
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from items.models import Item, ItemError

from .models import Message, Notification


def _is_participant(item, user):
    """是否为参与该商品沟通的卖家或咨询买家。"""
    return item.is_seller(user) or item.is_buyer(user)


@require_http_methods(["GET", "POST"])
def conversation(request, pk):
    """商品沟通会话页：展示历史消息，参与者可追加新消息。"""
    item = get_object_or_404(
        Item.objects.visible_to(request.user).select_related("seller", "buyer"),
        pk=pk,
    )
    user = request.user
    if not user.is_authenticated:
        return redirect("accounts:login")
    if not _is_participant(item, user):
        return render(
            request,
            "items/error.html",
            {"title": "无权限访问", "message": "只有该商品的卖家或咨询买家可以查看沟通记录。"},
            status=403,
        )

    message_list = item.chat_messages.select_related("sender").order_by("created_at")

    if request.method == "POST":
        if item.is_terminal or item.offline_pending:
            messages.error(request, "当前商品状态下不能发送新消息。")
        else:
            content = (request.POST.get("content") or "").strip()
            if not content:
                messages.error(request, "消息内容不能为空。")
            elif not _is_participant(item, user):
                messages.error(request, "无权限发送消息。")
            else:
                try:
                    # 买家首条消息先发起咨询：在售 -> 咨询中并记录咨询买家；
                    # 卖家回复不触发咨询。领域规则由 items.Item.inquire 校验。
                    if not item.is_seller(user):
                        item.inquire(user)
                    Message.objects.create(item=item, sender=user, content=content)
                    messages.success(request, "消息已发送。")
                except ItemError as exc:
                    messages.error(request, str(exc))
        return redirect("chat:conversation", pk=item.pk)

    return render(
        request,
        "chat/conversation.html",
        {"item": item, "message_list": message_list, "is_owner": item.is_seller(user)},
    )


@login_required
@require_http_methods(["GET"])
def notifications(request):
    """当前用户的站内通知列表。"""
    notice_list = (
        Notification.objects.filter(recipient=request.user)
        .select_related("item")
        .order_by("-created_at")
    )
    return render(request, "chat/notifications.html", {"notifications": notice_list})
