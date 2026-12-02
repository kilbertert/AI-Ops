---
status: active
---

# 401. 管家端工具只读契约透传、商城结算 SOP 补齐与官方 SOP 基准对照

日期：2026-12-02  
状态：已采纳（Accepted）；承接 [ADR-0181](0181-a-tool-is-a-declaration.md)、[ADR-0374](0374-operator-mall-settlement-verification.md)、[ADR-0377](0377-invert-console-host-and-move-operator-studio-to-aiops-console.md) 与 [ADR-0381](0381-automate-tool-ingress-sync-and-declare-tool-schema-probes.md)，解决管理台启用新增管家诊断工具时「看不到工具入参/出参结构、无法判断是否需要同步更新 SOP」的闭环断层。

## 上下文

[ADR-0374](0374-operator-mall-settlement-verification.md) 已落地商城订单结算取证工具 `cpms_order_settlement` 与 6 大规则确定性验算工具 `cpms_order_settlement_check`，并在 `operator_tools.json`（`aiops-operator-tools/1`）声明了完整入参、`evidence_fields` 与前置依赖。但在管理台（`services/aiops-console/`）实际编排与配置快捷指令时，暴露出三处结构性断层：

1. **工具契约黑盒化**：`SelfService.available_operator_tools()` 仅向前端透出 `name`、`title`、`description`（简短英文）、`category` 四个字段，剥离了入参定义、参数来源（模型提取 vs 系统注入）、出参字段树与中文业务释义，导致产品与运营无法核对字段含义（尤其容易混淆同名异义字段，如 `settlement.rateOfPayment` 为通道费率比例，而 `items[].rateOfPayment` 为按比例分摊后的商户通道费金额）。
2. **旧租户 SOP 冻结与新版指引脱节**：已发布租户长期保留历史冻结的 `published_prompt`（发版不会自动覆盖以防破坏定制提示词）；但工作台此前既未透传服务端最新版官方 `operator_sop.md` 基准，也未在勾选新工具后提示当前草稿是否缺失对应 SOP 指引，且 `operator_sop.md` 中对商城结算 6 大清分规则、通道费溢出扣减、电损扣减与逐条 `"待验证"` 降级边界的说明偏简略，容易与车主实付计费核对（`cpms_order_amount_check`）混淆。
3. **前置工具依赖不可见**：`cpms_order_settlement_check` 运行期强依赖 `cpms_order_detail` 与 `cpms_order_settlement`，但管理台工具卡片此前不展示 `requires_tools`，允许用户单选校验工具导致运行时才报 `OPERATOR_EVIDENCE_MISSING`。

## 决定

1. **不改 `operator_tools.json` 字节，新增 `S1b` 伴生权威文档模块 `operator_tool_docs.py`**：
   - 保持 `src/aiops_diagnostics/operator/operator_tools.json`（`aiops-operator-tools/1`）零修改，避免触发 Java 执行节点清单指纹变更与跨主机同步抖动；
   - 在 `src/aiops_diagnostics/operator/operator_tool_docs.py`（纯 `S1b` 模块，仅依赖标准库与 `operator_tools.py`，零正则表达式字面量）基于 `operator_tools.json` 合并生成全量 13 个工具的结构化中文契约元数据：`summary`、`applies_to`、`requires_tools`、`inputs`（含 `name`/`description`/`type`/`source`/`required`）、`outputs`（含 `path`/`type`/`description`，覆盖全部工具顶层 `evidence_fields` 及 `cpms_order_settlement` / `cpms_order_settlement_check` 全部嵌套叶子路径）、`output_shape`、`limitations` 与简洁的 `sop_guidance`；
   - 通过 `validate_docs_against_declaration()` 与双向单测锁强制保证：`operator_tool_docs.py` 与 `operator_tools.json` 严格 1:1 对应（增删工具或增删 `evidence_fields` 未同步即 CI 失败），且禁止透出内部 `path_template`、HTTP/SQL 实现细节、凭据或本机路径。
2. **补齐官方 `operator_sop.md` 商城结算模块并由 Studio 接口增量透传**：
   - 扩展 `src/aiops_diagnostics/operator/operator_sop.md`，在核查路径中明确分流「车主实付账单核对（`cpms_order_amount_check`）」与「场站/商户商城清分核对（`cpms_order_settlement` + `cpms_order_settlement_check`）」，补全规则 1–6、通道费溢出扣减、电损承担与逐条 `"待验证"` 降级规则；
   - `SelfService.available_operator_tools()` 统一委托 `operator_tool_docs.describe_operator_tools()`（消除 `managed_apps.py` 中手工维护的重复工具元数据表），在保留原有 4 字段向后兼容的前提下增量返回结构化契约；
   - `SelfService.operator_studio()` 增量返回只读字段 `default_sop`（服务端当前最新版 `operator_sop.md`），绝不自动改写或覆盖租户已发布的 `published_prompt`。
3. **在 `aiops-console` 管家工作台提供脱敏只读契约弹窗、防 Prompt 膨胀引导与官方 SOP 基准对照**：
   - 拆出独立组件 [`studio-tool-contract-panel.tsx`](../../services/aiops-console/src/components/studio-tool-contract-panel.tsx)，每张工具卡片独立提供「查看接口结构」入口（不误触工具勾选框），展示中文摘要、局限边界、前置依赖状态（支持一键补选缺失前置工具）、入参来源表（`模型提取` / `系统注入`）、可检索输出字段解析表、折叠只读 JSON 结构示例，以及带幂等与 16,000 字符上限保护的「追加推荐 SOP 要点」；
   - 在契约弹窗内明确提示「只写业务规则、不要整段复制英文字段表进提示词」，避免 Prompt 膨胀稀释模型注意力或诱导回答泄露内部字段名；
   - 当勾选工具缺失前置依赖或草稿尚未包含对应 SOP 指引时显示温和提示，并提供「查看官方 SOP 基准」只读弹窗与二次确认门禁的「载入官方基准到草稿」（仅改草稿，须经预览后再显式发布）。

## 被否掉的替代形态

1. **直接在 `operator_tools.json` 中塞入大段中文释义、嵌套字段表与 `sop_guidance`**：
   - *最强理由*：物理文件只有一份，无需伴生校验函数。
   - *否决原因*：`operator_tools.json` 同时作为 Java 执行节点清单、Dify/OpenAPI 声明与工具入站白名单的机器契约；直接混入大段中文 UI 文档会改变清单 SHA-256、放大运行时传输载荷，并在每次润色中文说明时引发不必要的节点清单漂移。采用「`operator_tools.json` 守机器契约 + `operator_tool_docs.py` 守人类可读文档 + 双向单测防漂移」可兼顾单一真源与运行时零扰动。
2. **直接把生产运行态工具返回的原始 JSON 全量透传到前端给产品查看**：
   - *最强理由*：产品可以直接看到某张真实订单的所有字段值。
   - *否决原因*：违背只读脱敏边界（可能暴露租户敏感数据或未登记的临时上游字段），且单张订单样例无法覆盖 6 大结算规则与条件分支（如无电损或无通道费溢出时对应字段为空），极易误导提示词编写；静态权威脱敏契约加受控试运行预览更安全、覆盖更全。
3. **发版时自动用新版 `operator_sop.md` 覆盖所有已发布租户的 `published_prompt`**：
   - *最强理由*：所有租户一步拿到最新商城结算 SOP，无需人工操作。
   - *否决原因*：会静默抹掉客户定制的行业口径、免责声明与运营规则，引发不可预期的线上行为回退；提供 `default_sop` 只读对照、未同步温和提醒与二次确认载入草稿，既解决老租户「看不到新版 SOP」的问题，又守住发布可控与可回滚底线。

## 影响与演进约束

- **跨主机与灰度兼容**：服务端字段均为增量扩展；旧版前端忽略新增键，新版前端面对未升级的远端控制面/边缘节点时自动回退至基础 4 字段展示（不显示空契约弹窗或空基准按钮），无耦合升级门禁。
- **长期维护成本**：后续任何新增管家工具或扩展 `evidence_fields`，均由 `tests/operations/test_operator_tool_docs.py` 自动阻断漏写文档，避免静态文档随代码迭代悄然失鲜。
