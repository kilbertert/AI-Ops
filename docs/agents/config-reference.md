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

## 单租户跨主机原生问答试点

`AIOPS_GATEWAY_NATIVE_RELAY_FILE` 默认为空。留空不注册回合入口，不启动跨主机请求；客户边缘仍不能直接调用模型。仅在已明确登记的试点安装私有配置。两个 Gateway 各读自己的 `0600` JSON，服务身份应能读取；不要把配置、密钥、请求正文或断言放入日志、验收材料和版本库。

| 文件内的字段 | 两端如何配对 |
|---|---|
| `environment`、`tenant_id` | 两端都填写同一**客户环境与租户**，不是控制面自己的环境。边缘必须是显式 `customer-edge`；中心必须是显式 `control-plane`。 |
| `callback_secret` | 两端各自安全注入同一个试点专用随机值，至少 32 个 URL 安全字符。它只认证中心回访边缘，必须与已有单跳工具 HMAC 分开，各环境独立。 |
| 边缘：`control_url`、`issuer`、`kid`、`private_key_file` | 控制面固定 HTTPS 地址、边缘签发者、本次密钥编号和本地专用 RSA 私钥文件路径。只把公钥交给中心。 |
| 中心：`trust_file`、`consumer_spec`、`operator_spec` | 私有信任文件沿用来源证明的 `environment/issuer/keys` 形状；公钥须与边缘签发者和编号匹配。后两项是两端已核准发布版本的 AgentSpec 指纹，不接受请求者自报的工具列表或模型。中心还会检查自己的模型许可。 |

中心从受管环境目录读试点的 `gateway_url`，检查登记的租户仍启用；部署时核对两个方向的 TLS 与精确来源限制。现有边缘工具 HMAC、数据源、正式路由与用户登录都要照常有效。仅本机隔离测试可用回环 HTTP。

- **边缘 → 中心**：`POST /v1/internal/native-turns` 只接收最多 1 KiB 的任务引用和专用 `X-AIOps-Native-Assertion`。不转发用户登录头。没有确认回执时不重试；边缘 HTTP 读超时 300 秒，不延长业务 run 的原有有效期。
- **中心 → 边缘**：`POST /v1/internal/native-turns/callback` 带 `X-AIOps-Native-Peer`，只允许领取同一活动回合、复核授权及回传进度。首次领取使用试点凭据与本次签名断言摘要组合的值，不能把 A 的领取请求用于 B；响应回显完整运行引用并发放不可持久化的随机租约。后续回访与工具都在同一个头里发送 `<试点凭据>.<本轮租约>`，不能把 A 回合的租约用于 B。每批回访 HTTP 读超时 15 秒。上述两条路径不跟随重定向；回访正文和两条路径的响应上限为 1 MiB。它们是内部 JSON 接口；客户端继续从边缘原问答 SSE 入口收取事件。
- **中心 → 边缘取证**：`POST /v1/internal/remote-tools/execute` 仍要原时间窗令牌、完整载荷签名与作用域信封。试点还要透传 `X-AIOps-Native-Peer`；试点签名密钥由原工具密钥对固定用途与本轮完整回访凭据做 HMAC-SHA256 派生，不另发密钥。漏转专用头会导致签名被拒；若本机回合已消失，专用请求不退回旧的无状态取证路径。保留原请求 64 KiB、响应 512 KiB 上限和 30 秒读超时。

边缘先按既有异步流程接受公开问答。若随后中心配额已满，中心对内部请求返回 `429`，边缘已接受的 QA 则进入失败终态，SSE 保留限流码与重试提示；它不是边缘公开入口同步返回中心的 `429`。断开后中心摘除仍排队的任务，运行中的任务在下一个取消检查或回访处停止；已发出的阻塞模型调用可能等到上游响应或超时，但迟到的回答不能写回。试点只处理已发布版本，不接草稿预览。附件回合明确拒绝（`NATIVE_RELAY_ATTACHMENTS_UNSUPPORTED`），不上传图片、文件名或提取文本。客户设备定位只用于边缘本地的附近站点和客服查询。传给中心的本轮提问与有限历史先按既有脱敏规则处理联系方式等个人信息；需保留的订单号在边缘重新核权，不发送用户名与权限清单。

本变更不由配置自动放开公网入口、改写租户路由或清退旧引擎。更新已钉扎的发布版本前须同步核准新指纹。停用时先停止新流量、保留或恢复兼容路由、确认在途任务结束，再移除专用配置、收回双向入口和回访密钥；不可在仍有远端 native 路由时单独移除中心能力。
