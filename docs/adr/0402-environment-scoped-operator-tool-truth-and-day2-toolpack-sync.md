---
status: active
---

# 402. 按环境收口管家工具能力真源与 Day-2 升级工具包闭环同步

日期：2026-12-02  
状态：已采纳（Accepted）；承接 [ADR-0181](0181-a-tool-is-a-declaration.md)、[ADR-0188](0188-the-gateway-may-not-run-ahead-of-the-node.md)、[ADR-0363](0363-customer-gateway-oci-container-distribution.md)、[ADR-0381](0381-automate-tool-ingress-sync-and-declare-tool-schema-probes.md) 与 [ADR-0401](0401-operator-tool-contract-disclosure-and-sop-baseline.md)，解决已上线客户环境经 Day-2 升级后在管家工作台勾选新增工具发布触发 `403 (CPMS tool missing from node template)` 的结构性断层。

## 上下文

当客户环境在较早版本开通（如 `v1.43.17`，仅含 11 个管家工具），后续随新版本新增工具（如 `v1.44.0` 引入 `cpms_order_settlement` / `cpms_order_settlement_check` 共 13 工具）并执行 Day-2 升级后，在管理台勾选新增工具并点击「发布到管家」会失败并抛出底层英文错误 `403 (CPMS tool missing from node template)`。从第一性原理追溯五跳执行链，暴露出两处叠加的根因：

1. **工具能力真源在控制面与目标环境之间割裂（谎报 + 远端校验不对称）**：
   - `SelfService.operator_studio()` 无条件把控制面最新的全量 13 工具返回为「可勾选」，忽视目标环境实际部署的 `operator-manifest.json` 模板与执行节点能力，导致运营/产品先编辑并勾选必然失败的选项，直到发布瞬间才被 `node_publication.py` 拒绝；
   - 本机 `41` 发布调用了 `node_capabilities.require_compatible(...)` 核验实时节点 `tools_sha256`，而远端 `remote_publish_operator_studio()` 未校验远端 `gateway.db` 的 `execution_node_capabilities`——若有人绕过模板校验或仅手改 `operator-manifest.json`，将破坏 [ADR-0188](0188-the-gateway-may-not-run-ahead-of-the-node.md) 并在生产运行期引发静默 404/未知工具崩溃。
2. **Day-2 客户环境升级的工具包生命周期断链**：
   - 一个管家只读工具在远端客户环境跑通需要五处同步：① 客户机 Gateway 容器镜像；② 客户机 `aiops-tool-ingress.conf`；③ 客户机 `/etc/aiops-access-<env>/runtime/operator-manifest.json`；④ `41` 侧该环境共享 Java 执行节点 `/opt/aiops-node-runtime/environments/<env>/` 的 `operator_tools.json`；⑤ `41` 侧出口代理 `/etc/aiops-node-runtime/environments/<env>/callback.conf`；
   - 既有 Day-2 升级（[ADR-0363](0363-customer-gateway-oci-container-distribution.md) / [ADR-0381](0381-automate-tool-ingress-sync-and-declare-tool-schema-probes.md)）仅同步了 ① 与 ②，③、④、⑤ 永久停留在 Day-0 开通快照。

## 决定

1. **控制面与管理台按目标环境真实能力如实展示并 Fail-Closed 拦截（Layer A）**：
   - `app_bundle.py` 的 `app-state` 为管家端增量返回只读 `node_capabilities`（读取目标 `gateway.db` 最新 `execution_node_capabilities`，旧库缺表时平稳返回 `None`）；`remote_status` 与本机 `_operator_status` 统一透出目标模板的 `template_tools`；
   - `SelfService.operator_studio()` 为每条工具声明增量标注 `supported_by_environment` 与中文 `unavailable_reason`，并返回 `environment_supported_tools`、`environment_tool_sync_required`；未发布新应用仅以 `environment_supported_tools` 初始化默认勾选；
   - 本地与远端发布在工具超出目标模板时统一返回稳定错误码 `OPERATOR_TOOL_NOT_SUPPORTED_BY_ENVIRONMENT`（前端映射为可操作中文提示）；当目标模板已声明全量最新工具且 `node_capabilities.tools_sha256` 明确不匹配当前 `operator_tools.json` 摘要时，远端发布同步 Fail-Closed 返回 `SETUP_EXECUTOR_INCOMPATIBLE`，同时**绝不阻断未升级旧环境仅修改 SOP 提示词并保留既有工具子集的正常发布**；
   - `aiops-console` 管家工作台自动禁用 `supported_by_environment === false` 工具的勾选框并标注「需升级环境节点」，顶部显示明确升级引导横幅，「全选可用」与「一键补选前置工具」严格跳过环境未支持的工具，同时保持「查看接口结构」只读可查阅。
2. **补齐 Day-2 升级中的工具包全链同步与自动回滚（Layer B）**：
   - `release_governance.py` 新增 `render_operator_tool_defs_from_json`（复用 `operator_tools._parse` 零重复解析）与 `render_node_egress_callback_conf`（与 `render_node_callback.py::render_egress` 规则一致）；
   - `host_release_agent.py` 在 `cmd_switch` 中原子更新客户机 `operator-manifest.json` 的 `tools` 字段（保留其余模型/系统配置不变、维持 `0600` 与属主），备份旧模板至 `bak_dir`，并在升级失败 `_auto_rollback` 及 `cmd_rollback` 中联动恢复；
   - `release_worker.py` 在 `execute_environment_upgrade_job` 中随目标修订分阶段推送 `operator-tools-defs.json`，并在客户机切换通过后幂等同步 `41` 侧对应环境的共享执行节点（`operator_tools.json`、`callback.conf` 与节点运行环境配置，并重启 `aiops-environment-node@<env>.service`，仅当该环境在 `41` 存在节点配置时执行）。

## 被否掉的替代形态

1. **在 `node_publication.py` 放宽或移除 `set(allowed).issubset(template)` 校验，直接用控制面全局工具列表编译发布**：
   - *最强理由*：改动只有几行，点击「发布到管家」立刻返回 200。
   - *否决原因*：直接击穿 [ADR-0188](0188-the-gateway-may-not-run-ahead-of-the-node.md) 防线；客户环境在 `41` 侧的 Java 节点与 `callback.conf` 仍停留在旧工具集，线上调用新增工具必然 404 或报未知工具错误，将编译期确定性拦截恶化为生产运行期隐蔽故障。
2. **直接从 `available_tools` 中隐藏目标环境不支持的新工具**：
   - *最强理由*：界面上完全看不到不可选卡片，不需要禁用态样式。
   - *否决原因*：产品和运维无法得知平台已经具备商城结算等新工具、也无法预先查看接口契约评估是否需要安排客户环境升级，反而会产生「为什么 41 有这两个工具、捷佳却凭空消失了」的新困惑。保留卡片只读可见 + 禁用勾选 + 给出明确升级路径兼顾可发现性与防误触。
3. **仅通过人工 SSH 临时修补单个客户环境，不把模板与共享节点纳入 Day-2 升级流水线**：
   - *最强理由*：短期最快让单个客户跑通。
   - *否决原因*：每次后续新增工具或新接入客户环境都会重复出现完全相同的断层，长期运维成本随客户数量线性膨胀。

## 影响与演进约束

- **零破坏向后兼容**：新增响应字段均为增量键；旧版客户机 `app_bundle` 未返回 `node_capabilities` 时控制面平稳降级至 `template_tools` 校验；旧环境仅修改 SOP 提示词、不启用未同步工具时不受任何阻断。
- **单一真源不漂移**：仍保持 `operator_tools.json` 为唯一声明真源；Day-2 升级按指定 `target_rev` 渲染工具定义与 `callback.conf`，保证客户机 Gateway、客户机工具白名单、客户机模板、`41` 节点与 `41` 回调白名单五处始终同版本对齐。
