# 配置参考：环境变量与 Settings 类的归属

**读者**：需要确认"某个环境变量喂给哪个进程"的工程师。**用途**：配置面按进程分侧，
同一变量名不会跨进程生效；改动配置键前先用本表定位消费方。
权威键清单是根目录 `.env.example`（随代码评审更新），本表是它的索引导航，不逐键重复。

## 进程与配置类对照

| 进程/入口 | 主配置类（文件） | 变量前缀 | 说明 |
|---|---|---|---|
| `aiops-gateway serve`（FastAPI 网关） | `GatewayServerSettings`（`gateway/gateway_config.py` + 分组与双角色视图 `gateway/gateway_config_groups.py`） | `AIOPS_GATEWAY_*` | 网关全部对外与内部路由；按 `http` / `caller_auth` / `dify` / `knowledge` / `onboarding` 五组强类型子配置分段校验，经 `AIOPS_GATEWAY_ROLE` 与只读 `role_profile`（`GatewayRoleProfile`，ADR-0386）执行双角色启动期边界校验，并通过 `load_data_sources()` 衔接 `DataSourcesConfig`（`common/config.py::Settings`） |
| `aiops-tdengine-proxy` | `ProxySettings`（`tdengine_proxy.py`） | `AIOPS_TD_PROXY_*` | 独立 `ThreadingHTTPServer` 只读 TDengine 代理；该进程键**不在 `.env.example`**，按其 systemd 单元与本表管理 |
| 登录代理（`services/dify-login-proxy/dify_login_proxy/server.py`，经 `ops/dify-login-proxy` 部署） | `LoginProxySettings`（同文件） | `AIOPS_LOGIN_PROXY_*` | 公司账号进 Dify 控制台的唯一入口；另读 `AIOPS_LOGIN_PROXY_ENVIRONMENT*` |
| 控制台桥（`services/dify-console-bridge/dify_console_bridge/bridge.py`，经 `ops/dify-console-bridge` 部署） | `BridgeSettings`（同文件） | `AIOPS_CONSOLE_BRIDGE_*`（优先读 `AIOPS_CONSOLE_BRIDGE_PUBLISH_API_KEY`/`AIOPS_CONSOLE_BRIDGE_TRIAL_API_KEY`，兼容旧部署的 `AIOPS_GATEWAY_DIFY_PUBLISH_API_KEY`/`AIOPS_GATEWAY_DIFY_TRIAL_API_KEY`） | `__aiops/*` 浏览器回调，转发网关；新部署统一使用 `AIOPS_CONSOLE_BRIDGE_*` 前缀，过渡/回滚窗口内须在 `bridge.env` 保留旧 `AIOPS_GATEWAY_DIFY_*` 键直至不再回退旧版桥制品 |
| `aiops-admin` 及诊断/数据路径 | `Settings` / `DataSourcesConfig`（`common/config.py`，组合 `MySQLSettings`/`TDengineSettings`/`RedisSettings`/`UpmsSettings`/`SSHSettings`/`SafetySettings`/`AgentSettings`） | `AIOPS_*`（无前缀层） | `AIOPS_CONFIG_FILE`/`AIOPS_CONFIG_HOME`/`AIOPS_HOME` 定位配置与数据根；网关内可通过 `GatewayServerSettings.load_data_sources()` 读取 |

## 双角色最小配置 Profile（`control-plane` vs `customer-edge` vs `compat`，ADR-0386）

同一份 `aiops-gateway` 制品通过 `AIOPS_GATEWAY_ROLE`（`file=True`，进程环境优先于 `production.env`，未知值或显式空串在 `validate()` 启动期 fail-closed 拒启）区分两类部署安全边界，并默认保持现役 100% 向后兼容：

| 维度 | `compat`（默认） | `control-plane`（中心控制面，如 `41`） | `customer-edge`（客户边缘只读接入面，如 `95` / `jiejia`） |
|---|---|---|---|
| **定位与启用** | 未设置 `AIOPS_GATEWAY_ROLE` 时的默认模式，与现役 `41`/`jiejia`/`95` 启动校验逐字一致 | 中心控制与 Dify 管理/编排网关，承载工作区开户、应用发布、知识治理与中心原生 `ScopedAgentRunner` | 客户侧最小只读接入网关，承载本地鉴权、只读业务取数、受限知识委派与本环境受管路由 |
| **部署身份 `AIOPS_GATEWAY_ENVIRONMENT`** | 仅 `serve()` 起监听时必填 | `validate()` 即强制非空且符合规范格式 | `validate()` 即强制非空且符合规范格式 |
| **中心管理面锚点与自洽** | 不作角色级附加约束 | 至少配置一项：`DIFY_PUBLISH_API_KEY` / `DIFY_CONSOLE_BASE_URL` / `DIFY_INNER_API_BASE_URL` / `ENVIRONMENT_MANAGEMENT_REGISTRY_FILE` / `ENVIRONMENT_ONBOARDING_FILE`；`DIFY_INNER_API_*` 与 `RAGFLOW_EMBEDDING_*` 须成对配置 | **禁止全部中心管理字段**（25 项：Dify 控制台/发布/内网/工作区模型/外接知识/调试/试运行、RAGFlow 加密/embedding/控制台、中心多环境目录/开通/安装清单） |
| **纯边缘知识委派 `KNOWLEDGE_DELEGATION_FILE`** | 按既有规则（与 `KB_SERVICE_BASE_URL` 互斥） | **启动期禁止配置**（中心面不应向自身委派知识） | **允许配置**（跨环境只读知识委派标准配置） |
| **外联模型推理 API Key** | 允许（仅中心面实际配置） | 允许（`AIOPS_CODEX_*` / `AIOPS_PROVIDERS` / 私有 key 文件） | **启动期 fail-closed 禁止**（静态核查进程环境与私有 `production.env` 中的 `AIOPS_CODEX_API_KEY`、`AIOPS_CODEX_API_KEY_FILE`、`AIOPS_CODEX_KEY_DIR`、`AIOPS_MODEL_KEY` 及 `AIOPS_CODEX_API_KEY_ENV` / `AIOPS_PROVIDERS` 间接引用键名；报错绝不输出密钥明文） |
| **秒级回滚方式** | 保持默认即可 | 改回 `AIOPS_GATEWAY_ROLE=compat` 或移除该行并重启 | 改回 `AIOPS_GATEWAY_ROLE=compat` 或移除该行并重启 |

### 典型最小配置清单

- **中心控制面（`AIOPS_GATEWAY_ROLE=control-plane`，如 `41`）**：
  - 进程环境（`gateway.env`）：`AIOPS_GATEWAY_DATA_HOME`、`AIOPS_GATEWAY_DATABASE_FILE`、`AIOPS_GATEWAY_SERVER_CONFIG_FILE`、`AIOPS_GATEWAY_BIND`、`AIOPS_GATEWAY_PORT`、`AIOPS_GATEWAY_LOG_LEVEL`
  - 私有配置（`production.env`）：`AIOPS_GATEWAY_ROLE=control-plane`、`AIOPS_GATEWAY_ENVIRONMENT=41`、`AIOPS_GATEWAY_PUBLIC_BASE_URL`、`AIOPS_GATEWAY_INTERNAL_TOKEN_SECRET`、`AIOPS_GATEWAY_DIFY_CONSOLE_BASE_URL` + `AIOPS_GATEWAY_DIFY_CONSOLE_API_KEY`、`AIOPS_GATEWAY_DIFY_PUBLISH_API_KEY`（按需补齐 `AIOPS_GATEWAY_DIFY_INNER_API_*`、`AIOPS_GATEWAY_DIFY_WORKSPACE_MODEL_API_KEY`、`AIOPS_GATEWAY_RAGFLOW_*`、`AIOPS_GATEWAY_KB_SERVICE_BASE_URL`、`AIOPS_GATEWAY_ENVIRONMENT_MANAGEMENT_REGISTRY_FILE` / `AIOPS_GATEWAY_ENVIRONMENT_ONBOARDING_FILE`、`AIOPS_CODEX_*` / `AIOPS_PROVIDERS` 与本地数据源/鉴权键）
- **客户边缘只读接入面（`AIOPS_GATEWAY_ROLE=customer-edge`，如 `95` / `jiejia`）**：
  - 进程环境（`gateway.env`）：`AIOPS_GATEWAY_DATA_HOME`、`AIOPS_GATEWAY_DATABASE_FILE`、`AIOPS_GATEWAY_SERVER_CONFIG_FILE`、`AIOPS_GATEWAY_BIND`、`AIOPS_GATEWAY_PORT`、`AIOPS_GATEWAY_ENVIRONMENT=<env>`、`AIOPS_GATEWAY_LOG_LEVEL`
  - 私有配置（`production.env`）：`AIOPS_GATEWAY_ROLE=customer-edge`、`AIOPS_GATEWAY_EXECUTION_ENVIRONMENT=<env>`、`AIOPS_GATEWAY_PUBLIC_BASE_URL`、`AIOPS_GATEWAY_CHARGING_STATUS_BASE_URL`、调用方鉴权（`AIOPS_GATEWAY_COMPANY_SOURCE_KEY` + `AIOPS_GATEWAY_COMPANY_JWT_KEY` 或 `COMPANY_CHECK_TOKEN_URL`/`CLIENT_*`、`AIOPS_GATEWAY_THIRD_SESSION_SERVICE_TOKEN`、`AIOPS_GATEWAY_COMPANY_GATEWAY_TRUST_FILE`）、单环境目录与受限委派（`AIOPS_GATEWAY_ENVIRONMENT_REGISTRY_FILE`、`AIOPS_GATEWAY_KNOWLEDGE_DELEGATION_FILE`、`AIOPS_GATEWAY_MEDIA_SIGNING_SECRET`、`AIOPS_GATEWAY_DIFY_CHAT_BASE_URL`、`AIOPS_GATEWAY_CHAT_ROUTE_BINDINGS_FILE`、`AIOPS_GATEWAY_CHAT_DIFY_KEY_DIR`、`AIOPS_GATEWAY_OPERATOR_PROFILES_FILE`、`AIOPS_GATEWAY_CONSUMER_PUBLICATION_TARGETS_FILE`、`AIOPS_GATEWAY_ENVIRONMENT_TASK_KEY`）及本环境只读 MySQL/Redis/UPMS 连接；**严禁出现任何中心 Dify/RAGFlow 管理键、多环境管理目录键或模型推理 API Key**。

## 嵌套 Settings：不直接读环境变量

以下类由调用方用主配置的字段构造（如 `GatewayServerSettings.dify_console_base_url`
→ `ConsoleApiSettings`），它们自身不读环境：

| 类 | 定义处 | 由谁构造（例） |
|---|---|---|
| `ConsoleApiSettings` | `dify/dify_console_admin.py` | 网关字段 `dify_console_*` → `environment_management`、`self_service_prepare`、`admin_cli` |
| `InnerApiSettings` | `dify/dify_inner_api.py` | 网关字段 `dify_inner_api_*`；登录代理字段 `inner_api_*` |
| `CompanyAuthSettings` | `services/dify-login-proxy/dify_login_proxy/company.py` | `LoginProxySettings`（`AIOPS_LOGIN_PROXY_COMPANY_*`） |
| `DifyConsoleSettings` | `services/dify-login-proxy/dify_login_proxy/provision.py` | `LoginProxySettings`（`AIOPS_LOGIN_PROXY_DIFY_*`） |
| `ThirdSessionSettings` | `identity/third_session_auth.py` | `onboarding/candidate_trial.py` 等（网关字段 `third_session_*`） |
| `CompanyTokenSettings` | `identity/company_token_auth.py` | 网关字段 `company_token_*` |
| `IntrospectionSettings` | `identity/caller_auth.py` | 网关字段 `introspection_*` |
| `ReadySettings` | `dify/dify_workspace_ready.py` | 网关字段 `dify_console_*`/`dify_workspace_*` |

## 读法约定

- 找"某变量在哪生效"：先按前缀定进程，再在对应 Settings 类里查字段名；`.env.example`
  中的注释按核心角色、客户边缘只读面与中心控制面分侧组织。
- 两套配置根并存：`GatewayServerSettings`（网关 HTTP 侧）与
  `common.config.Settings`（诊断/CLI 侧，dotenv+文件合并）。网关进程内后者经
  `GatewayRuntime.from_settings` 按 `server_config_file` 加载——`create_gateway_app`
  的 `runtime` 参数接收的是运行时对象而非 `Settings`，两者不要互替。
- 环境注入的运行模式（不产生 `--help` 可见开关）：`M2LIVE_ISOLATION_ROOT` 等
  `M2LIVE_*`（`gateway/isolation_guard.py`）、`AIOPS_GATEWAY_DIFY_DEBUG_*`
  （`dify/dify_debug_identity.py`）。

本表按 2026-11-29 源码快照整理；再生成：`grep -rn 'class \w*Settings' src/` 与
`grep -oh '"AIOPS_[A-Z_]*"' src/aiops_diagnostics/<file>`。
