# 41 依赖环境更新回执：v1.56.0 引入 reportlab

- **日期**：2026-12-04（UTC）
- **目标版本与基线提交**：`v1.56.0`（`58981b75f07819bda0e91b2c19db810017642d41`，含 ADR-0408 / #1959 新增 `reportlab>=4.4,<5`）
- **备份路径**：`/var/backups/aiops-41/deps-20261204-034558`
- **清单校验摘要**：
  - `pyproject.toml` SHA-256：`ec34cae986891d2821f47d5fcb294667de4c365441b8ee01cc236c81c10c3ceb`
  - `uv.lock` SHA-256：`c9ef80ff0803586183a5ba01cfc1f6b2de8938c5c874265fe055fdcb2c832e94`
- **同步摘要**：在 `/opt/aiops-41` 执行 `/opt/aiops-41/.venv/bin/uv sync --active --frozen --no-progress --no-dev`，安装 `reportlab==4.5.1`、`charset-normalizer==3.5.3`，并执行 `chmod -R a+rX /opt/aiops-41/.venv`。
- **Editable 守卫**：
  - 依赖同步后执行 `deploy/check-41-editable.sh`：`editable guard passed`（`aiops_diagnostics` 与 `gateway_api` 均解析至 `/opt/aiops-41/src`，`site-packages` 无 `__init__.py`）。
  - CD 部署 `v1.56.0`（Run `47261828389`）完成后复跑 `deploy/check-41-editable.sh`：`editable guard passed`。
- **健康核验**：
  - `systemctl is-active aiops-gateway-41.service` → `active`
  - `GET http://172.18.0.1:8788/health` → `{"ok":true,"service":"aiops-gateway","version":"1.56.0+58981b75f078","api_version":"v1","platform":"linux","business_mutations":"disabled"}`
