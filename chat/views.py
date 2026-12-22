# -*- coding: utf-8 -*-
"""沟通与通知视图。

视图只做四件事：登录与账号可用性拦截、取参与对象、调用领域方法、渲染或映射错误码
（400 输入不合法 / 403 越权 / 409 状态不允许）。沟通权限、可发送判定与通知写入集中在
``chat.models`` 内，模板只消费视图给出的布尔标记，避免规则在三处各写一遍。
"""
from urllib.parse import quote

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from items.models import Item, ItemError

from .models import (
    MAX_MESSAGE_LENGTH,
    ChatError,
    ChatInputError,
    ChatPermissionDenied,
    ChatStateError,
    Message,
    Notification,
    can_send,
    can_view_conversation,
    notify_new_message,
    readonly_reason,
)


def _login_redirect(request):
    """未登录跳转登录页，并带上 ``next`` 以便登录后回到原页面。"""
    return redirect(f"{reverse('accounts:login')}?next={quote(request.get_full_path())}")


def _render_error(request, title, message, status):
    return render(
        request, "items/error.html", {"title": title, "message": message}, status=status
    )


def _actor(request):
    """返回 (可用账号, None) 或 (None, 响应)。

    未登录跳转登录；账号未通过审核（待审核 / 待补充 / 未通过）时返回 403，
    与 items 视图的 ``can_business`` 口径保持一致。
    """
    user = request.user
    if not user.is_authenticated:
        return None, _login_redirect(request)
    if not getattr(user, "can_business", False):
        return None, _render_error(
            request,
            "账号暂不可用",
            f"账号当前状态为“{user.get_audit_status_display()}”，暂不能使用沟通与通知功能。",
            403,
        )
    return user, None


@require_http_methods(["GET", "POST"])
def conversation(request, pk):
    """商品沟通会话：参与者查看历史消息并追加新消息，终止状态只读。"""
    actor, error = _actor(request)
    if error:
        return error

    item = get_object_or_404(
        Item.objects.visible_to(actor).select_related("seller", "buyer"), pk=pk
    )

    if not can_view_conversation(item, actor):
        return _render_error(
            request,
            "无权限访问",
            "只有该商品的卖家或咨询买家可以查看沟通记录；管理员不参与买卖双方沟通。",
            403,
        )

    if request.method == "POST":
        try:
            message = Message.post(item, actor, request.POST.get("content"))
        except ChatInputError as exc:
            messages.error(request, str(exc))
        except ChatStateError as exc:
            messages.error(request, str(exc))
        except ChatPermissionDenied as exc:
            messages.error(request, str(exc))
        except (ChatError, ItemError) as exc:
            # 领域层兜底：例如商品在发送瞬间被管理员违规下架。
            messages.error(request, str(exc))
        else:
            notify_new_message(message)
            messages.success(request, "消息已发送。")
        return redirect("chat:conversation", pk=item.pk)

    # 打开会话即视为已读：该商品相关未读通知一并置为已读。
    Notification.mark_item_read(actor, item)

    message_list = list(
        item.chat_messages.select_related("sender").order_by("created_at", "id")
    )
    last_message_id = max((m.id for m in message_list), default=0)
    return render(
        request,
        "chat/conversation.html",
        {
            "item": item,
            "message_list": message_list,
            "last_message_id": last_message_id,
            "is_owner": item.is_seller(actor),
            "can_send": can_send(item, actor),
            "readonly_reason": readonly_reason(item, actor),
            "max_length": MAX_MESSAGE_LENGTH,
        },
    )


@require_http_methods(["GET"])
def messages_json(request, pk):
    """短轮询接口：返回 ``after`` 之后的新消息，供沟通页自动刷新（UC-16）。

    默认 2 秒轮询一次，满足“双方在线且服务端成功时 p95 不超过 3 秒”的要求；
    只返回参与者可读的消息，不改变任何业务状态。
    """
    user = request.user
    if not user.is_authenticated:
        return JsonResponse({"detail": "请先登录"}, status=401)
    if not getattr(user, "can_business", False):
        return JsonResponse({"detail": "账号暂不可用"}, status=403)
    item = get_object_or_404(
        Item.objects.visible_to(user).select_related("seller", "buyer"), pk=pk
    )
    if not can_view_conversation(item, user):
        return JsonResponse(
            {"detail": "只有该商品的卖家或咨询买家可以查看沟通记录"}, status=403
        )
    try:
        after = int(request.GET.get("after") or 0)
    except (TypeError, ValueError):
        after = 0
    new_messages = item.chat_messages.filter(id__gt=after).select_related("sender").order_by("id")
    payload = [
        {
            "id": message.id,
            "sender": message.sender.nickname or message.sender.username,
            "is_mine": message.sender_id == user.pk,
            "time": timezone.localtime(message.created_at).strftime("%m-%d %H:%M"),
            "content": message.content,
        }
        for message in new_messages
    ]
    return JsonResponse(
        {
            "messages": payload,
            "item_status": item.status,
            "status_label": item.get_status_display(),
            "can_send": can_send(item, user),
            "readonly_reason": readonly_reason(item, user),
            "server_time": timezone.localtime().strftime("%H:%M:%S"),
        }
    )


@require_http_methods(["GET"])
def notifications(request):
    """当前用户的站内通知列表：仅接收人本人可见。"""
    actor, error = _actor(request)
    if error:
        return error
    notice_list = (
        Notification.objects.filter(recipient=actor)
        .select_related("item")
        .order_by("-updated_at", "-id")
    )
    return render(
        request,
        "chat/notifications.html",
        {
            "notifications": notice_list,
            "unread_count": notice_list.filter(is_read=False).count(),
        },
    )


@require_http_methods(["POST"])
def read_notifications(request):
    """把当前用户的未读通知全部标记已读。"""
    actor, error = _actor(request)
    if error:
        return error
    count = Notification.mark_all_read(actor)
    if count:
        messages.success(request, f"已将 {count} 条通知标记为已读。")
    else:
        messages.info(request, "没有未读通知。")
    return redirect("chat:notifications")
