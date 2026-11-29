# v1.46.0 / v1.46.1 双角色切换、单跳签名只读端点与优链充 `engine="native"` 实网灰度签收回执（2026-11-29）

- **适用版本与合入脉络**：
  - `v1.46.0` @ `origin/main` `d79968d08a8d33276dbf2a1cbc0d5b537401f3ef`（PR [#1862](https://github.com/kilbertert/AI-Ops/pull/1862) `fcb57c82`、[ADR-0387](../adr/0387-customer-edge-signed-remote-tool-endpoint-and-managed-role-units.md) 单跳签名只读工具服务端点与双角色模板；PR [#1863](https://github.com/kilbertert/AI-Ops/pull/1863) 发版；GitHub Release [`v1.46.0`](https://github.com/kilbertert/AI-Ops/releases/tag/v1.46.0)；客户机 OCI `qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:0a9e385d6a9b555cc927b758740c31a604f9dc771b73160866cc1b8f3947c6df`）。
  - `v1.46.1` @ `origin/main` `aa0eac9c2d16ce07a201b212f62936d6713c2a95`（PR [#1864](https://github.com/kilbertert/AI-Ops/pull/1864)，[ADR-0385](../adr/0385-unified-declarative-agent-spec-and-scoped-agent-runner.md) 原生运行器 `ScopedAgentRunner` 对齐 OpenAI Responses API 推理+输出合并 `max_output_tokens` 下限 `8192`；GitHub Release [`v1.46.1`](https://github.com/kilbertert/AI-Ops/releases/tag/v1.46.1)；客户机 OCI `qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:a3bf87dece065b72dea93d11de912292f3acccecfb59511fe8e26d4f581b0f58`）。
- **适用环境与范围**：
  - 中心控制面与网关宿主机 `41`（`aiops-41`，内网 `172.18.0.1:8788` / 公网 `https://api.mall.qushiyun.com`）：升级至 **`1.46.1+aa0eac9c2d16`**，显式切换 `AIOPS_GATEWAY_ROLE=control-plane`，仅试点租户**优链充**（`1941847786056323072`）灰度启用 `engine="native"`；对照组租户 **Ulink**（`1942105476598861824`）保持原 `dify` / `node` 路由零改动。
  - 客户边缘机 **`jiejia`**（公网 `https://api.juxichongdian.cn`，租户 `1990990768688599040`）：经受管升级至 **`1.46.0+d79968d08a8d`**，显式切换 `AIOPS_GATEWAY_ROLE=customer-edge` 并上线单跳签名只读端点 `POST /v1/internal/remote-tools/execute`（边缘机不调用模型，无需升 `v1.46.1`）。
  - 停用环境 `95` / `124` 与 `36` Dify 控制台 31 条管理路由、OpenAPI 公开契约、SQLite schema（`VERSION = 4`）全程零改动。
- **业务准确率签收与边界声明（严格按实测边界记账）**：
  - **已签收范围**：2026-11-29 人工工程师基于下方 4 组真实大模型公网 HTTPS 问答回放与独立只读 MySQL / CPMS 事实对照表，**确认签收 `41` 试点租户优链充（`1941847786056323072`）上述 C1 / C2 / B1 / B2 四组核验场景的业务结论准确**（`business_accuracy="confirmed"`，仅限于本试点租户该 4 场景；并显式保留 B2 首行查询窗口将 UTC `17:29` 标为「北京时间」的微瑕记录）。
  - **未宣称 / 仍为 `unconfirmed` 范围**：对照组 Ulink、客户边缘机 `jiejia` 真实跨主机 `native` 问答、商城结算模式 1/2 及附加费/溢出分支、全租户/任意自然语言泛化准确率，以及银行实际打款到账。全程保持 `business_mutations: disabled`，未执行任何业务写操作。

## 一、三步维护窗口上线与核验清单

### 步骤 1：`41` 中心控制面发布与显式 `AIOPS_GATEWAY_ROLE=control-plane` 切换

| 核验项 | 实测事实与产物摘要 | 结论 |
|---|---|---|
| 升级前排空与全量备份 | `41` `/var/lib/aiops-41/gateway/gateway.db` 在飞任务 `0`；事前在线 `.backup()` 与配置备份存至 `/var/backups/aiops-41/pre-v1.46.0-20261130-001844/`（`gateway.db.bak` SHA-256 `3d68c057f6144390d881155a50edb0d8d701834e146f00a0ee885fd7c5131320`、`gateway.env.bak` SHA-256 `7e1acd920899e8271d5d6af8ef1d18b7585311c70e532d2f35d9a026a83dab39`，权限 `0600 root:root`） | 通过 |
| 标准 `cd.yml` 发布 | `v1.46.0` Run [`46283979474`](https://github.com/kilbertert/AI-Ops/actions/runs/46283979474)（3/3 job `SUCCESS`）；`v1.46.1` Run [`46288798359`](https://github.com/kilbertert/AI-Ops/actions/runs/46288798359)（`deploy-41` 33s、`release-notes` 21s、`release-gateway-image` 56s，3/3 `SUCCESS`） | 通过 |
| 显式角色切换与进程环境 | 通过 `dev-host write 41` 原子写入 `/etc/aiops-41/gateway.env`（`7e1acd92…` → `fb72c455d41fa7e80930ae39f424ae6313b9487a6ef2d301bffac6b07723086a`，`0600 aiops41:aiops41`，同步补记 [`deploy/manual-deploys.md`](../../deploy/manual-deploys.md)）；`v1.46.1` 重启后核验 `MainPID=2238756 active`，`/proc/2238756/environ` 含 `AIOPS_GATEWAY_ROLE=control-plane` 与 `AIOPS_GATEWAY_ENVIRONMENT=41`；`GET http://172.18.0.1:8788/health` 返回 `1.46.1+aa0eac9c2d16`、`business_mutations: disabled` | 通过 |
| 控制面硬拒边缘端点（纵深防御） | 对 `POST http://172.18.0.1:8788/v1/internal/remote-tools/execute` 分别发送匿名请求与持有真实内部密钥的合法 HMAC 签名请求，均返回 **`HTTP 404 REMOTE_TOOL_DISABLED`** | 通过 |

### 步骤 2：捷佳客户边缘机（`jiejia`）受管升级至 `v1.46.0`（`customer-edge` + 单跳签名只读端点）

| 核验项 | 实测事实与产物摘要 | 结论 |
|---|---|---|
| 受管探针与滚动升级 | `41` 执行 `release_probe`（`wizjob_0862e3496f07b981523a5405`）刷新 `v1.46.0` 制品目录；执行 `environment_upgrade`（`wizjob_5b176373d36451a99686fe2e`）5/5 子步 `PASSED`（`1.43.23+c4dfba594c69` → `1.46.0+d79968d08a8d`，`nginx_changed=true`、`tool_nginx_changed=true`、`untouched_config_verified=true`、`smoke_passed=true`） | 通过 |
| 角色隔离与凭据零变动 | `jiejia` systemd 单元与运行容器核验 `AIOPS_GATEWAY_ROLE=customer-edge`、`AIOPS_CODEX_KEY_DIR=None`（零模型 API Key）；`/etc/aiops-access-jiejia/production.env` SHA-256 维持 `03e595e6639e60b1321dfeeeeef62ffa26484cf6386dad88dc30b13bf3457947` 零变动；`aiops-tool-ingress.conf` 在保留既有节点回调与客服工具路由的基础上，新增精确匹配 `location = /v1/internal/remote-tools/execute`（HTTPS + 控制面 IP 白名单，`nginx -t` 通过） | 通过 |
| `41 → jiejia` 跨主机公网 HTTPS 实测 | 以 `aiops41` 身份直连 `https://api.juxichongdian.cn/v1/internal/remote-tools/execute`：匿名 → **`401`**；篡改载荷 → **`401`**；错误环境（`41`）→ **`403 REMOTE_TOOL_WRONG_ENVIRONMENT`**；越权工具（`consumer` 调 `cpms_device_offline`）→ **`403 TOOL_NOT_ALLOWED`**；合法签名调用 `support`（租户 `1990990768688599040`）与完整 `SignedRemoteToolExecutor + HttpRemoteToolClient` 往返 → **`200`**、`Cache-Control: no-store`、`status="found"`，零凭据泄露 | 通过 |

### 步骤 3：优链充 `engine="native"` 灰度排障（`v1.46.0 → v1.46.1`）与 4 场景真实 HTTPS 核验

#### 3.1 `v1.46.0` 灰度发现与 `v1.46.1` 闭环记录（保留原始失败事实）

1. 在 `41` `v1.46.0+d79968d08a8d` 上通过 `SelfService.publish` 无损补齐优链充 `agent_spec`（C 端 `v2→v3`，B 端 `v3→v4`）并切至 `engine="native"`。
2. 首轮 4 组实测中，C2（`qa_9c2a41e61dec4cdf806b66eaea6bfc2a`）与 B2（`qa_dedb33ab50ea4b92a36cd42576b5f6e0`）成功完成，C1（`qa_77444c3f9f184673a4a9b58ba23a9de0`）与 B1（`qa_d41371d2e68a4664a6fa7534921eeab2`）失败于 **`MODEL_OUTPUT_TRUNCATED`**。
3. 现场排障确认根因：`41` 默认模型提供方 `baoyun` 使用 OpenAI Responses API（`wire_api="responses"`，`/v1/responses`），将推理 token（reasoning tokens）与可见输出合并计入 `max_output_tokens`（实测 `deepseek-v4-flash` 一条 510 字结算回复消耗 `1973` output tokens），而原 `ScopedAgentRunner` 缺省值仅 `2048` 且 C 端承接了 Dify Chat Completions 遗留 `max_tokens=1000`。
4. 立即经 `SelfService.change_version` 将优链充一键回退至 `consumer v2`（`dify`, `rev=4`）与 `operator v3`（`node`, `rev=5`），现场实证原生模式回退旧引擎无需重启网关；随后通过 PR [#1864](https://github.com/kilbertert/AI-Ops/pull/1864) 发布 `v1.46.1`（`DEFAULT_MAX_OUTPUT_TOKENS = 8192`、`MIN_RESPONSES_MAX_OUTPUT_TOKENS = 8192`）并经 `cd.yml` 部署 `41`。

#### 3.2 `v1.46.1+aa0eac9c2d16` 重启灰度后 4 场景真实 HTTPS 问答 vs 独立只读 SQL 核对表

重切优链充至 `consumer v3`（`native`, `rev=5`）与 `operator v4`（`native`, `rev=6`），在 `41` 发起真实公网 `POST https://api.mall.qushiyun.com/v1/assistant/questions` + SSE `/events` 订阅 + `agent_runs` 审计回读（C 端复用测试账号有效 `app:3rd_session`，B 端走原生 `tenant-app` 无图形验证码登录；订单号按前 4 后 4 脱敏，全程零明文凭据落盘或打印）：

| 场景 | `qa_id` / `run_id` / 耗时 / 调用工具 | 运行引擎与 SSE 证据 | 真实模型回复核心结论（脱敏） | 独立只读 MySQL / CPMS 事实对照 | 核对与签收判定 |
|---|---|---|---|---|---|
| **C1：C 端本人订单状态与费用**（`2028***3041`） | `qa_1a37d3efe5214ab0ae3fc54200f681c9`<br>`run_OK7pDRKTuGcIKJLHsEjcgjY9sS9w5dlh7MzJUC4vVpg`<br>`26.27s` · `status`, `billing` | `202→200 completed`；`state=succeeded`；`expected/actual_node_id=native-inproc`；`ver=1.46.1+aa0eac9c2d16`；SSE `91` delta + `2` tool steps | 账务记录正常；受控异常结束；创建 `2026-03-03 10:34:52`、停止 `10:39:28`（4 分钟）；电量 `0.165000` 度；电费 `0.99` + 服务费 `0.99` = `1.98`，实付 `1.98`；明示增值税费/分时明细未提供、非故障诊断结论 | `ch_order_info`: `status=5`, `electricity=0.165000`, `electricity_fee=0.99`, `service_fee=0.99`, `total_amount=1.98`, `pay_amount=1.98`, `created_time=2026-03-03 10:34:52`；`qumall_mall.order_info`: `sales_price=1.98`, `payment_price=1.98` | **通过（已签收）**：全部数值与状态逐字一致 |
| **C2：C 端知识库检索 + 客服指引** | `qa_adf3c278f0b1491ba69ec170bd782682`<br>`run_noUfiIz2-eXIUSARDLj49TQZHqxO7IIFFB_PzLYFLzo`<br>`11.66s` · `knowledge`, `support` | `202→200 completed`；`state=succeeded`；`native-inproc`；`ver=1.46.1+aa0eac9c2d16`；SSE `134` delta + `2` tool steps；`6` blocks | 命中 5 段官方 FAQ（`新能源汽车充电服务平台_RAG知识库FAQ问答库_纯文本版.docx`），给出拔枪检查/急停复位/P 档解锁/静置重试排查顺序、App 内「联系客服」路径及冒烟起火撤离拨打 119 警示 | 检索状态 `found`，5 条引用均来自本租户已授权 RAGFlow FAQ 知识库 | **通过（已签收）**：检索引用与客服路径完整准确 |
| **B1：管家端真实已支付单详情 + 金额 + 商城结算 6 规则**（`2126***5521`） | `qa_e336577b99d54964a59da3b8c7189d16`<br>`run_3YWmEl5_pcwW5EITOJRHe91zcJzO35409w2y29ztYXE`<br>`68.47s` · 8 工具全链路（含 `cpms_order_detail`/`_tariff`/`_billing`/`_settlement`/`_charging_samples`/`_charging_timeline`/`_amount_check`/`_settlement_check`） | `202→200 completed`；`state=succeeded`；`native-inproc`；`ver=1.46.1+aa0eac9c2d16`；SSE `503` delta + `8` tool steps + `8` citations | APP 远程停止（码 64，28 秒），`0.375` 度，电费 `2.25` + 服务费 `2.25` = `4.50`，实付 `4.50`；商城「电费单独结算」6 规则全通过：场站结算 `2.24`（`2.25-0.01`）、启动费服务费 `0`、实付一致 `4.50`、支付通道费 `0.02`（`0.01+0.01`）、平台服务费 `0.01`、分佣基数 `2.23`；诚实披露缺独立服务费折扣、`tx_data` 原始报文、费率无历史快照及账面一致≠银行打款 | `ch_order_info`: `electricity=0.375000`, `electricity_fee=2.25`, `service_fee=2.25`, `pay_amount=4.50`；`qumall_mall.order_info`: `settlement_amount=2.24`, `fee_of_pay_channel=0.02`, `service_fee=0.01`, `payment_price=4.50`；`order_item`: 电费项 `settlement=2.24 / rate=0.01`，服务费项 `service_fee=0.01 / rate=0.01 / commission_base=2.23` | **通过（已签收）**：金额与 6 规则清分数字逐分一致，只读边界清晰 |
| **B2：管家端近 7 天设备离线核查** | `qa_7ad9b0ff88a14a60a113a1069c36ad4b`<br>`run_XsqCYmr_AdK8Ll978eDiX0RNEECdZynv416WH0lOko8`<br>`18.30s` · `cpms_device_offline` | `202→200 completed`；`state=succeeded`；`native-inproc`；`ver=1.46.1+aa0eac9c2d16`；SSE `228` delta + `1` tool step + `1` citation | 窗口内授权活跃设备未恢复离线共 `42` 台（`2` 起新增 + `40` 台持续未恢复）；重点列明 2 起新增：`20260611010121`（`2026-11-26 17:00 UTC`）与 `12345678910112`（`2026-11-28 04:08 UTC`），均位于「小趋充电-华景充电站点」；明示平台记录窗口≠物理断网、覆盖度为部分 | `iot_device_offline_monitor` 近 7 天新增恰好 2 条：`20260611010121`（`2026-11-27 01:00:12 CST` = `11-26 17:00 UTC`）与 `12345678910112`（`2026-11-28 12:08:02 CST` = `11-28 04:08 UTC`），`recover_time IS NULL`；授权站点活跃口径 `42` 台一致（原表含已删/未绑站共 `53` 行） | **通过（已签收，附微瑕记录）**：设备与数量一致；回复首行将窗口时间戳 `17:29`（UTC）误标成「北京时间」，2 条事件明细均正确标为 UTC，后续提示词微调可顺带收敛 |

## 二、维护窗口结束后的现役状态与回滚路径

1. **现役路由与版本（按人工签收决策保留优链充在线运行 `native`）**：
   - **`41` 控制面**：`1.46.1+aa0eac9c2d16`（`AIOPS_GATEWAY_ROLE=control-plane`），优链充（`1941847786056323072`）保持 `consumer v3`（`native`, `rev=5`）与 `operator v4`（`native`, `rev=6`）在线运行；对照组 Ulink（`1942105476598861824`）保持 `consumer_own_order_status v18`（`node`, `rev=1`）、`consumer_service v36`（`dify`, `rev=1`）、`operator_order_diagnosis v37`（`node`, `rev=2`）零改动。
   - **捷佳客户边缘机（`jiejia`）**：`1.46.0+d79968d08a8d`（`AIOPS_GATEWAY_ROLE=customer-edge`），单跳签名只读工具端点就绪，`production.env` 零改动。
2. **回滚路径（区分已实网演练与已备步骤）**：
   - 优链充回退旧引擎（**已实网演练**）：调用 `SelfService.change_version` 切回 `consumer v2`（`dify`）与 `operator v3`（`node`），已在 `v1.46.0 → v1.46.1` 间隙实网验证秒级回退且零重启。
   - `41` 角色回退（**已备恢复材料，本窗口未实跑回滚**）：还原 `/var/backups/aiops-41/pre-v1.46.0-20261130-001844/gateway.env.bak` 并重启 `aiops-gateway-41.service`。
   - `jiejia` 回退（**已备回滚机制与单测覆盖，本窗口未实跑回滚**）：经 `host_release_agent.py` 回滚至 `1.43.23+c4dfba594c69`（含 `unit_backup_path` 与 Nginx 片段对称恢复）。
