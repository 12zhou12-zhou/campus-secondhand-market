# campus-secondhand-market

面向校内学生的二手物品发布、浏览与交易沟通平台。卖家发布闲置商品，买家浏览检索、咨询并确认成交，管理员审核用户、处理举报、违规下架并维护基础资料。

## 技术栈

- 语言：Python 3.12（兼容 3.11/3.13 开发环境）
- 后端框架：Django 5.2
- 数据库：SQLite（第一版）
- 前端：服务端模板 + 原生 JavaScript
- 实时沟通：P1，当前为站内文字消息（短轮询/页面刷新即可查看）

## 目录结构

```
campus-secondhand-market/
├── core/              # 公共配置、主路由、权限辅助
├── accounts/          # 注册、登录、退出、个人资料、身份审核、登录失败锁定
├── locations/         # 商品分类、成色标准、交易方式维护与种子数据
├── items/             # 商品发布、浏览检索、详情、补充说明、成交确认、下架、评价、审计
├── chat/              # 商品内文字沟通、站内通知
├── templates/          # 服务端模板
├── tests/             # 测试说明
├── docs/              # 交付文档
├── manage.py
├── requirements.txt
├── .env.example
└── README.md
```

## 环境准备

1. 安装 Python 3.12 或兼容版本。
2. 克隆仓库：

```bash
git clone https://github.com/12zhou12-zhou/campus-secondhand-market.git
cd campus-secondhand-market
```

3. 创建虚拟环境并安装依赖：

```bash
python -m venv venv
# Windows PowerShell
venv\Scripts\Activate.ps1
# macOS / Linux
# source venv/bin/activate

pip install -r requirements.txt
```

4. 复制环境变量样例（本地开发可直接使用默认值）：

```bash
cp .env.example .env
```

> `.env` 不提交到仓库；其中的密钥、数据库口令、邮箱授权码等只能通过环境变量提供。

## 初始化与运行

```bash
# 执行数据库迁移（含分类 / 成色 / 交易方式种子数据）
python manage.py migrate

# 创建管理员账号（按提示设置用户名与密码）
python manage.py createsuperuser

# 启动开发服务器
python manage.py runserver
```

浏览器访问终端输出的地址（默认 `http://127.0.0.1:8000/`）。

## 测试与质量检查

```bash
# Django 系统检查
python manage.py check

# 迁移是否遗漏
python manage.py makemigrations --check --dry-run

# 后端自动化测试
python manage.py test
```

测试覆盖：注册校验、角色限制、登录失败锁定、商品发布权限、编号唯一、完整成交闭环、双方确认、下架与申请审核、违规下架、越权访问、评价唯一性。

## 配置说明

| 配置项 | 说明 | 是否必填 |
| --- | --- | --- |
| `SECRET_KEY` | Django 密钥，生产环境必须使用随机长密钥 | 是 |
| `DEBUG` | 调试模式，生产环境必须为 `False` | 是 |
| `ALLOWED_HOSTS` | 允许访问的主机名 | 是 |
| `EMAIL_HOST` / `EMAIL_PORT` / `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` / `EMAIL_USE_TLS` | 可选密码重置邮件 SMTP 配置 | 否 |

## 第一版范围（P0 / P1 / P2）

- **P0（已落地主干）**：注册登录与角色识别、资料与身份审核、商品发布与编号、浏览检索、咨询留言、成交标记与双方确认、上下架与申请审核、违规下架、业务审计、对象级权限、登录失败锁定。
- **P1（部分预留 / 待增强）**：商品图片上传与鉴权查看、商品内实时文字沟通增强、推荐位调整、服务评价内容隐藏、持久化通知中心、管理端统计概览、超 48 小时未成交催办。
- **P2（后续扩展，不在第一版验收阻断项）**：自动推荐匹配、证件联网核验、短信/邮件/微信通知、统一身份认证、在线支付与担保交易、跨区域管理员、统计数据导出。

## 角色

- **卖家**：发布并管理本人闲置商品，回复咨询并标记成交。
- **买家**：浏览检索商品、咨询卖家并确认成交、评价。
- **管理员**：审核用户、维护基础数据、处理下架申请、违规下架与推荐位管理。
- **系统维护者**：部署、备份、恢复与排查系统问题，不等同于业务管理员。

## 交付与版本

- 使用 Git Tag 和 Release 标记可验收版本，并附 Release Notes。
- 课程平台如需压缩包，从对应 Release 导出；不得包含 `.git`、虚拟环境、运行数据库、真实上传材料或秘密配置。
- 演示数据使用虚构信息，不得使用真实学生、卖家或管理员的敏感材料。
