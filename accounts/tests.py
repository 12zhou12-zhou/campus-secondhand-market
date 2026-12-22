# -*- coding: utf-8 -*-
"""账号模块测试：注册校验、角色限制、登录状态、找回密码。"""
import re

from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from . import security
from .models import User


class RegisterTests(TestCase):
    def test_buyer_register_ok(self):
        resp = self.client.post(reverse("accounts:register"), {
            "username": "buyer1", "role": User.ROLE_BUYER, "phone": "13800000001",
            "email": "buyer1@example.com", "nickname": "买家一", "college": "计算机2401",
            "contact": "13800000001", "password": "pass12345", "confirm": "pass12345",
        })
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(User.objects.filter(username="buyer1").exists())

    def test_admin_cannot_register(self):
        resp = self.client.post(reverse("accounts:register"), {
            "username": "adminx", "role": User.ROLE_ADMIN, "phone": "13800000002",
            "email": "adminx@example.com", "password": "pass12345", "confirm": "pass12345",
        })
        form = resp.context["form"]
        self.assertFormError(form, "role", "管理员不开放注册")

    def test_duplicate_phone_rejected(self):
        User.objects.create_user(username="u1", phone="13800000003", email="u1@example.com", password="x")
        resp = self.client.post(reverse("accounts:register"), {
            "username": "u2", "role": User.ROLE_BUYER, "phone": "13800000003",
            "email": "u2@example.com", "password": "pass12345", "confirm": "pass12345",
        })
        form = resp.context["form"]
        self.assertFormError(form, "phone", "该手机号已注册")


class LoginTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="seller1", role=User.ROLE_SELLER, phone="13800000004",
            email="s1@example.com", password="pass12345",
        )

    def test_pending_user_cannot_enter_business(self):
        resp = self.client.post(reverse("accounts:login"), {
            "username": "seller1", "password": "pass12345",
        })
        self.assertFalse(resp.wsgi_request.user.is_authenticated)


class LoginLockoutTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="lock1", role=User.ROLE_BUYER, phone="13800000009",
            email="lock1@example.com", password="pass12345",
            audit_status=User.STATUS_ACTIVE,
        )

    def test_five_failures_lock_account(self):
        for _ in range(5):
            self.client.post(reverse("accounts:login"), {"username": "lock1", "password": "wrong"})
        # 第 6 次即使密码正确也应被锁定
        resp = self.client.post(reverse("accounts:login"), {"username": "lock1", "password": "pass12345"})
        self.assertFalse(resp.wsgi_request.user.is_authenticated)
        messages = [m.message for m in resp.context["messages"]]
        self.assertTrue(any("锁定" in m for m in messages))


class PasswordResetTests(TestCase):
    """找回密码：发信、令牌一次性、限频、锁定解除。"""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            username="reset1", role=User.ROLE_BUYER, phone="13800000021",
            email="Reset1@Example.com", password="oldpass123",
            audit_status=User.STATUS_ACTIVE,
        )

    def _request_reset(self, email="reset1@example.com"):
        return self.client.post(reverse("accounts:password_reset"), {"email": email})

    def _reset_path(self):
        body = mail.outbox[-1].body
        match = re.search(r"http://testserver(/accounts/password-reset/[^\s]+/)", body)
        return match.group(1)

    def test_known_email_sends_mail(self):
        resp = self._request_reset()
        self.assertRedirects(resp, reverse("accounts:password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("找回密码", mail.outbox[0].subject)
        self.assertIn("reset1", mail.outbox[0].body)

    def test_email_match_is_case_insensitive(self):
        self._request_reset("RESET1@example.com")
        self.assertEqual(len(mail.outbox), 1)

    def test_unknown_email_gets_same_redirect_without_mail(self):
        resp = self._request_reset("nobody@example.com")
        self.assertRedirects(resp, reverse("accounts:password_reset_done"))
        self.assertEqual(len(mail.outbox), 0)

    def test_inactive_user_receives_no_mail(self):
        self.user.is_active = False
        self.user.save()
        self._request_reset()
        self.assertEqual(len(mail.outbox), 0)

    def test_reset_link_sets_new_password(self):
        self._request_reset()
        resp = self.client.get(self._reset_path(), follow=True)
        self.assertEqual(resp.status_code, 200)
        post_url = resp.request["PATH_INFO"]
        resp = self.client.post(post_url, {
            "new_password1": "newpass456", "new_password2": "newpass456",
        })
        self.assertRedirects(resp, reverse("accounts:password_reset_complete"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("newpass456"))
        self.assertTrue(self.client.login(username="reset1", password="newpass456"))

    def test_weak_new_password_rejected(self):
        self._request_reset()
        resp = self.client.get(self._reset_path(), follow=True)
        post_url = resp.request["PATH_INFO"]
        resp = self.client.post(post_url, {"new_password1": "123", "new_password2": "123"})
        self.assertEqual(resp.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("oldpass123"))

    def test_link_cannot_be_reused(self):
        self._request_reset()
        path = self._reset_path()
        resp = self.client.get(path, follow=True)
        post_url = resp.request["PATH_INFO"]
        self.client.post(post_url, {"new_password1": "newpass456", "new_password2": "newpass456"})
        resp = self.client.get(path, follow=True)
        self.assertContains(resp, "无效或已过期")

    def test_expired_token_rejected(self):
        self._request_reset()
        with self.settings(PASSWORD_RESET_TIMEOUT=-1):
            resp = self.client.get(self._reset_path(), follow=True)
        self.assertContains(resp, "无效或已过期")

    def test_request_is_throttled_per_email(self):
        for _ in range(3):
            self._request_reset()
        resp = self._request_reset()
        self.assertEqual(resp.status_code, 429)
        self.assertContains(resp, "过于频繁", status_code=429)
        # 超限不发信，前 3 次的邮件不受影响
        self.assertEqual(len(mail.outbox), 3)

    def test_reset_clears_login_lock(self):
        for _ in range(settings.LOGIN_FAIL_LIMIT):
            security.record_failure("reset1")
        self.assertTrue(security.is_locked("reset1"))

        self._request_reset()
        resp = self.client.get(self._reset_path(), follow=True)
        post_url = resp.request["PATH_INFO"]
        self.client.post(post_url, {"new_password1": "newpass456", "new_password2": "newpass456"})
        self.assertFalse(security.is_locked("reset1"))

    def test_login_page_links_to_reset(self):
        resp = self.client.get(reverse("accounts:login"))
        self.assertContains(resp, reverse("accounts:password_reset"))

class RuntimeFixTests(TestCase):
    """管理员初始化、登录回跳、找回邮件内容与审核通知的回归测试。"""

    def test_create_superuser_sets_admin_role_and_active(self):
        admin = User.objects.create_superuser(
            username="rootadmin", email="root@example.com", password="pass12345", phone="13800000077"
        )
        self.assertEqual(admin.role, User.ROLE_ADMIN)
        self.assertEqual(admin.audit_status, User.STATUS_ACTIVE)
        self.assertTrue(admin.is_staff and admin.is_superuser and admin.can_business)

    def test_create_superuser_requires_phone(self):
        with self.assertRaises(ValueError):
            User.objects.create_superuser(
                username="rootadmin2", email="root2@example.com", password="pass12345"
            )

    def test_login_redirects_to_safe_next(self):
        User.objects.create_user(
            username="nextuser", role=User.ROLE_SELLER, phone="13800000078",
            email="next@example.com", password="pass12345",
            audit_status=User.STATUS_ACTIVE,
        )
        target = reverse("items:create")
        resp = self.client.post(reverse("accounts:login") + "?next=" + target, {
            "username": "nextuser", "password": "pass12345", "next": target,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], target)
        self.client.logout()
        resp = self.client.post(reverse("accounts:login") + "?next=https://evil.example.com", {
            "username": "nextuser", "password": "pass12345", "next": "https://evil.example.com",
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], reverse("items:home"))

    def test_reset_mail_shows_valid_minutes_and_site_name(self):
        User.objects.create_user(
            username="mailuser", role=User.ROLE_BUYER, phone="13800000079",
            email="mailuser@example.com", password="pass12345",
            audit_status=User.STATUS_ACTIVE,
        )
        self.client.post(reverse("accounts:password_reset"), {"email": "mailuser@example.com"})
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertIn("60 分钟", body)
        self.assertIn("校园闲置物品交易平台", body)

    def test_audit_result_creates_notification(self):
        from chat.models import Notification

        admin = User.objects.create_user(
            username="auditadmin", role=User.ROLE_ADMIN, phone="13800000080",
            email="auditadmin@example.com", password="pass12345",
            audit_status=User.STATUS_ACTIVE,
        )
        target = User.objects.create_user(
            username="audittarget", role=User.ROLE_SELLER, phone="13800000081",
            email="audittarget@example.com", password="pass12345",
        )
        self.client.force_login(admin)
        resp = self.client.post(
            reverse("accounts:audit_detail", args=[target.pk]),
            {"result": User.STATUS_ACTIVE, "note": ""},
        )
        self.assertEqual(resp.status_code, 302)
        notice = Notification.objects.filter(recipient=target, title="账号审核结果").first()
        self.assertIsNotNone(notice)
        self.assertIn("已通过", notice.content)
