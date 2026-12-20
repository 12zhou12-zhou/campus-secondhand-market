# -*- coding: utf-8 -*-
"""公共权限与业务状态辅助函数。"""


def is_profile_complete(user) -> bool:
    """资料是否完善：昵称、学院或年级、联系方式均非空（未完善不能发布商品）。"""
    return bool(
        user.is_authenticated
        and (user.nickname or "").strip()
        and (user.college or "").strip()
        and (user.contact or "").strip()
    )


def can_view_item(user, item) -> bool:
    """判断登录用户是否有权查看商品详情与附件。

    - 管理员可查看全部；
    - 当前卖家可查看本人商品；
    - 普通用户可查看未终止的公开商品；
    - 终止商品仅卖家、管理员及参与过沟通的买家可查看。
    """
    if not user.is_authenticated:
        return False
    if user.is_admin or user.pk == item.seller_id:
        return True
    if not item.is_terminal:
        return True
    # 终止商品：参与过该商品沟通的买家可查看历史记录。
    return item.chat_messages.filter(sender=user).exists()
