# -*- coding: utf-8 -*-
"""登录失败锁定（NFR-SEC-002）。

采用本地缓存记录失败次数与锁定截止时间：
- 15 分钟内连续失败达到 5 次，锁定该账号 15 分钟；
- 成功登录后计数清零；
- 锁定与解锁状态可在测试中通过缓存直接断言。
"""
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

FAIL_KEY = "login_fail:{username}"
LOCK_KEY = "login_lock:{username}"
RESET_KEY = "pwd_reset:{email}"


def _window() -> int:
    return settings.LOGIN_FAIL_WINDOW_MINUTES * 60


def is_locked(username: str) -> bool:
    locked_until = cache.get(LOCK_KEY.format(username=username))
    if not locked_until:
        return False
    if timezone.now() >= locked_until:
        cache.delete(LOCK_KEY.format(username=username))
        cache.delete(FAIL_KEY.format(username=username))
        return False
    return True


def record_failure(username: str) -> int:
    """记录一次失败，返回当前窗口内失败次数；达到阈值则写入锁定。"""
    key = FAIL_KEY.format(username=username)
    count = cache.get(key, 0) + 1
    cache.set(key, count, timeout=_window())
    if count >= settings.LOGIN_FAIL_LIMIT:
        locked_until = timezone.now() + timezone.timedelta(minutes=settings.LOGIN_LOCK_MINUTES)
        cache.set(LOCK_KEY.format(username=username), locked_until, timeout=settings.LOGIN_LOCK_MINUTES * 60)
    return count


def clear_failure(username: str) -> None:
    cache.delete(FAIL_KEY.format(username=username))
    cache.delete(LOCK_KEY.format(username=username))


def allow_password_reset(email: str) -> bool:
    """同一邮箱在窗口期内最多发起 3 次重置申请（NFR-SEC-002 延伸）。

    超限时静默返回 False：调用方仍跳转到同一个“已发送”提示页，
    既限制邮件轰炸，也不向提交者暴露该邮箱是否注册。
    """
    key = RESET_KEY.format(email=email.strip().lower())
    count = cache.get(key, 0)
    if count >= settings.PASSWORD_RESET_LIMIT:
        return False
    cache.set(key, count + 1, timeout=settings.PASSWORD_RESET_WINDOW_MINUTES * 60)
    return True
