# -*- coding: utf-8 -*-
"""站内沟通视图：商品内文字消息、通知列表。"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from items.models import AuditLog, Item, ItemMessage


@login_required
@require_http_methods(["GET", "POST"])
def conversation(request, pk):
    item = get_object_or_404(Item, pk=pk)
    user = request.user

    # 权限：管理员、卖家可查看；买家须参与过沟通或商品未终止。
    if not (user.is_admin or user.pk == item.seller_id or not item.is_terminal):
        messages.error(request, "无权查看该商品沟通。")
        return redirect("items:home")

    if request.method == "POST":
        content = (request.POST.get("content") or "").strip()
        # 发送权限：买家或当前卖家；终止后只读；下架待审核期间不可发新消息。
        if item.is_terminal:
            messages.error(request, "商品已终止，沟通记录只读。")
        elif item.offline_pending:
            messages.error(request, "下架申请待审核期间不可发送新消息。")
        elif user.pk == item.seller_id:
            messages.error(request, "卖家请在买家咨询后回复；请选择要回复的咨询会话。")
        elif not content:
            messages.error(request, "消息内容不能为空。")
        else:
            receiver = item.seller
            ItemMessage.objects.create(
                item=item, sender=user, receiver=receiver, content=content,
            )
            # 首次咨询将商品由在售推进到咨询中。
            if item.status == Item.STATUS_ON_SALE:
                item.status = Item.STATUS_INQUIRY
                item.save(update_fields=["status", "updated_at"])
                AuditLog.objects.create(
                    item=item, actor=user, action=AuditLog.ACTION_SUPPLEMENT,
                    detail="买家发起咨询，商品进入咨询中",
                )
            messages.success(request, "消息已发送。")
        return redirect("chat:conversation", pk=pk)

    messages_list = item.messages.select_related("sender", "receiver")
    return render(request, "chat/conversation.html", {
        "item": item, "messages": messages_list, "is_owner": user.pk == item.seller_id,
    })


@login_required
def notifications(request):
    qs = request.user.notifications.all()
    return render(request, "chat/notifications.html", {"notifications": qs})
