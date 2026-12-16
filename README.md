# 测试目录说明

## 后端测试

- 位置：各应用目录下的 `tests.py`（`accounts/tests.py`、`items/tests.py`）。
- 运行：

```bash
python manage.py test
```

- 覆盖范围：注册校验、角色限制、登录失败锁定、发布权限、编号唯一、完整成交闭环、双方确认、下架与申请审核、违规下架、越权访问、评价唯一性。

## 质量门禁（合并前至少运行）

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
```

## 测试记录

功能与权限测试记录见 `../docs/功能与权限测试记录.md`；性能指标见 `../docs/性能测试报告.md`。
