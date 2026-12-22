# 校园闲置物品交易平台

面向校内学生的二手物品发布、浏览、咨询与交易沟通平台。服务端使用 Python 3.12（3.10 及以上均可）、Django 5.2，数据库默认 SQLite，浏览器直接访问，无需安装客户端。

- 仓库地址：https://github.com/12zhou12-zhou/campus-secondhand-market

## 功能概览

- 账号：注册、登录、退出、资料维护、管理员身份审核、登录失败锁定（15 分钟内 5 次失败锁定 15 分钟，成功清零）、邮箱一次性链接找回密码（1 小时有效、10 分钟限 3 次）。
- 商品：发布（服务端事务内生成 `SP+YYYYMMDD+4 位流水号` 唯一编号）、多图上传（每件最多 6 张、单张不超过 5MB、JPG/PNG/WEBP 实际类型校验，详情与首页展示）、浏览检索、详情快照、追加补充说明。
- 交易：咨询、卖家标记成交、买家确认 / 反馈未成交、在售下架、咨询中申请下架与管理员审核、违规下架、一次评价、业务审计记录。
- 沟通：商品内文字消息（终止状态只读）、沟通页每 2 秒短轮询自动刷新新消息、站内通知（未读角标、全部已读、待买家确认 48 小时催办）。
- 管理：用户审核、基础资料（分类 / 成色 / 交易方式）维护并与发布表单联动、商品管理、推荐位调整、评语隐藏、状态与分类统计。

## 目录结构

```
.
├── manage.py                 # Django 管理入口
├── requirements.txt          # 固定版本依赖
├── .env.example              # 环境变量样例（复制为 .env 后填写）
├── accounts/                 # 账号、会话、角色与身份审核
├── locations/                # 基础资料：分类、成色、交易方式
├── items/                    # 商品与交易闭环（状态机、权限、审计）
├── chat/                     # 商品沟通消息与站内通知
├── core/                     # 公共配置、主路由、权限辅助
├── templates/                # 页面模板（按应用分组）
└── docs/                     # 架构说明、路由清单、测试记录等交付文档
```

## 快速开始

```bash
# 1. 进入项目目录后创建虚拟环境
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate

# 2. 安装依赖
pip install -r requirements.txt

# 3. （可选）复制环境变量样例并填写；程序启动时会自动读取项目根目录的 .env
# copy .env.example .env   # Windows
# cp .env.example .env     # macOS/Linux

# 4. 执行数据库迁移（含内置默认分类、成色、交易方式种子数据）
python manage.py migrate

# 5. 启动开发服务器
python manage.py runserver 127.0.0.1:8000
```

启动后访问 http://127.0.0.1:8000/ 。管理员账号不能自行注册，需在部署时创建：

```bash
python manage.py createsuperuser
# 交互式输入用户名、邮箱、手机号与密码（至少 8 位）；手机号必填且唯一
# 非交互方式：
# DJANGO_SUPERUSER_PASSWORD=你的密码 DJANGO_SUPERUSER_PHONE=13800000000 \
#   python manage.py createsuperuser --noinput --username admin --email admin@example.com
```

通过 `createsuperuser` 创建的账号会自动设置 `role=admin`、`audit_status=active`，可直接登录业务后台（商品管理 / 用户审核 / 基础资料）与 `/admin/`。

## 质量门禁（合并前至少运行）

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
```

## 测试

后端测试位于各应用的 `tests.py`（当前 143 项：items 92、accounts 21、chat 30），覆盖注册校验、角色限制、登录锁定、找回密码、发布权限、编号唯一、图片上传校验与展示、完整成交闭环、双方确认、下架与申请审核、违规下架、聊天短轮询与通知、基础资料联动、越权访问与评价唯一性。

```bash
python manage.py test
```

## 说明

- 站内消息、持久化站内通知（含未读角标、全部已读与“待买家确认”48 小时催办）已实现；消息采用 2 秒短轮询自动刷新（满足 p95 3 秒内呈现），未使用 WebSocket；催办可由 `python manage.py notify_stale_pending` 每日执行（支持 `--dry-run`）。
- 商品图片上传（AC-P1-01）已实现：发布时最多上传 6 张 JPG/PNG/WEBP，单张不超过 5MB，服务端用 Pillow 校验真实图片格式，详情页与首页展示图片；开发环境由 Django 托管 `/media/`，生产环境应改由 Nginx 或鉴权文件接口提供。
- 找回密码走邮箱一次性链接：默认控制台邮件后端（链接打印在服务端控制台），生产环境需在 `.env` 配置 SMTP；链接 1 小时内有效，同一邮箱 10 分钟内最多申请 3 次。
- `.env` 由 `core/settings.py` 自动读取（KEY=VALUE，支持引号与 `#` 注释，不覆盖已有环境变量）。
- 时区为 Asia/Shanghai，界面语言为简体中文。
