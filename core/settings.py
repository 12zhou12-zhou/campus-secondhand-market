# -*- coding: utf-8 -*-
"""Django 项目公共配置。

敏感配置（SECRET_KEY、数据库口令、邮箱授权码等）优先从环境变量读取；
本地开发可在项目根目录放置 .env（不提交仓库），由 .env.example 提供样例。
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """加载项目根目录的 .env（KEY=VALUE 行，支持引号与 # 注释）。

    已存在的环境变量优先，不会被 .env 覆盖；文件不存在或无法读取时忽略。
    这样不额外引入依赖即可让 README 中的 ``cp .env.example .env`` 真正生效。
    """
    try:
        if not path.is_file():
            return
        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError:
        return


_load_dotenv(BASE_DIR / ".env")


def _env(key: str, default: str = "") -> str:
    """读取配置：环境变量（含 .env 加载结果）优先，否则回退默认值。"""
    return os.environ.get(key, default)


# 开发密钥：生产环境必须通过环境变量 SECRET_KEY 覆盖，禁止提交真实密钥。
SECRET_KEY = _env(
    "SECRET_KEY",
    "django-insecure-dev-only-key-replace-in-production-0000000000000000",
)

DEBUG = _env("DEBUG", "true").lower() in ("1", "true", "yes")

ALLOWED_HOSTS = [h.strip() for h in _env("ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts",
    "locations",
    "items",
    "chat",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "core.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                # 导航栏未读通知角标（chat 应用）
                "chat.context_processors.unread_notifications",
            ],
        },
    },
]

WSGI_APPLICATION = "core.wsgi.application"

# 第一版使用 SQLite；备份须采用一致性备份方式，不得直接复制写入中的数据库文件。
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 6}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# 会话与登录
LOGIN_URL = "accounts:login"
SESSION_COOKIE_AGE = 60 * 60 * 8  # 8 小时

# 登录失败锁定：15 分钟内连续失败 5 次，锁定 15 分钟（对应 NFR-SEC-002）。
LOGIN_FAIL_WINDOW_MINUTES = 15
LOGIN_FAIL_LIMIT = 5
LOGIN_LOCK_MINUTES = 15

# 上传文件限制（对应 NFR-SEC-003 与文件接口）。
MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 单文件 5MB
MAX_ITEM_IMAGES = 6

# 可选 SMTP：本地开发使用控制台邮件后端，不实际发送。
EMAIL_BACKEND = _env("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = _env("EMAIL_HOST", "")
EMAIL_PORT = int(_env("EMAIL_PORT", "25") or "25")
EMAIL_HOST_USER = _env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = _env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = _env("EMAIL_USE_TLS", "false").lower() in ("1", "true", "yes")
DEFAULT_FROM_EMAIL = _env("DEFAULT_FROM_EMAIL", "no-reply@campus.local")

# 找回密码：重置链接 1 小时内有效且只能使用一次（对齐需求 AC-P0-18）；同一邮箱 10 分钟内最多申请 3 次。
PASSWORD_RESET_TIMEOUT = 60 * 60
PASSWORD_RESET_WINDOW_MINUTES = 10
PASSWORD_RESET_LIMIT = 3

# 日志：运行与安全日志至少保留 90 天（保留周期由运维策略执行，此处仅关闭敏感信息记录）。
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "simple"},
    },
    "loggers": {
        "django": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "market": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}
