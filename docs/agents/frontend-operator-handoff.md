# 管家端前端与测试交接

更新：2026-11-25（新增充电桩后台 AI 抽屉后端接口契约，见 PRD #1704 / ADR-0337）。原管家H5与Java节点已经部署并有真实链路验收；
后来首页新增入口撤回，已有聊天页仍可由URL访问。见
[退役与页面验收](../validation/2026-10-29-runtime-retirement-live.md)、
[入口撤回](../validation/2026-11-03-operator-h5-entry-withdrawal.md)及
[当前范围](current-delivery-state.md)。原生安装包与完整业务准确率不在通过结论内。

部署方法见[管家 H5 部署与恢复](operator-h5-deployment.md)。

## 充电桩后台 AI 抽屉对接要点（#1704）

后台右侧 AI 抽屉与原管家 H5 共用同一套公司个人 Bearer + `X-Business-Entry: operator` 鉴权模型，并严格保持只读排查边界（不执行退款/重算/改配置/写业务工单/重启设备）：

1. **首屏与智能体预留**：先调用 `GET /v1/assistant/agents`（首期固定返回 `operator_main`）和 `GET /v1/assistant/starters?agent_id=operator_main`，渲染欢迎语、能力副标题、结构化推荐问题与免责声明；提问与会话列表预留可选 `agent_id` 字段。
2. **附件上传与预览**：`POST /v1/assistant/files`（`multipart/form-data`，支持 JPG/PNG/WEBP ≤ 10MB、PDF/DOCX/DOC ≤ 20MB，单轮最多 5 个、总计 ≤ 50MB）同步完成纯 Python 有界解析并向公司下载中心导入列表（`exportType=3101`, `direction=1`, `fileType=doc`）登记台账；图片缩略图走 `GET /v1/assistant/files/{file_id}/preview`，响应绝不暴露 OSS 直链。
3. **实时路径 + 流式正文（SSE）**：`POST /v1/assistant/questions` 返回 `202` + `stream_url`，前端订阅 `GET /v1/assistant/questions/{qa_id}/events`（支持 `Last-Event-ID` / `after_seq` 断线续传与 15 秒 `ping` 心跳）。事件顺序为 `run_started` → `step_started`/`step_finished` → `message_delta` →（如需复核替换或仅证据交付）`message_replace` → `citations` → `message_done`/`run_failed`/`run_cancelled`。收到 `message_replace` 时须整段替换已渲染草稿正文；若网络不支持 SSE，可无缝退回 `GET /v1/assistant/questions/{qa_id}` 轮询 `progress.steps`。
4. **下载中心联动（零公司代码改造）**：点击引用附件下载或导出排查报告时，分别调用 `POST /v1/assistant/files/{file_id}/download-task` 或 `POST /v1/assistant/questions/{qa_id}/export`（`{"format":"docx"|"md"}`），后端写入公司文件中心导出列表（`exportType=10086`, `direction=-1`）并返回 `notify_file_center: true`；前端只需触发既有后台通知 `notifyAndOpenFileCenter(-1)` 引导用户前往下载中心下载。
5. **反馈、历史重命名与原地重生成**：
   - 点赞/点踩/撤销：`POST /v1/assistant/questions/{qa_id}/feedback`（幂等 upsert）。
   - 历史列表/回读/重命名/删除：`GET /v1/conversations`、`GET/PATCH/DELETE /v1/conversations/{conversation_id}`。
   - 重新生成：仅允许对会话最后一轮已完成回答调用 `POST /v1/assistant/questions/{qa_id}/regenerate`（非最后一轮返回 `409 REGENERATE_NOT_ALLOWED`，并发生成返回 `409 CONVERSATION_BUSY`）。
6. **验证边界声明**：
   - **已实证通过（本地 + 41 生产双公网入口全量接口）**：本地自动化与 `verify-aiops-gateway` 已验证 API 契约、鉴权隔离、附件解析、SSE/断线续传/复核替换、下载中心零改码协议与 Nginx 白名单；2026-11-25 41 宿主机真实联调（见[抽屉后端上线与联调回执](../validation/2026-11-25-operator-ai-drawer-live.md)）已穿过 `ulinkmanage.h5.mall.qushiyun.com` 与 `api.mall.qushiyun.com` 双公网入口完整实测全部 15 个前端公开端点：公司管家个人密码登录（`tenant-app` Bearer）、Nacos/UPMS 上传配置、全 6 格式（JPG/PNG/WEBP/PDF/DOCX/DOC）附件上传与 `fileType=doc` 零水印 OSS 落盘（SHA-256 逐字节一致）、附件正向查询与缩略图预览、实时 SSE 与 Java 节点增量流/`Last-Event-ID` 续传/取消、下载中心导单（`3101/direction=1` 与 `10086/direction=-1`）及 `.docx`/`.md` 导出、会话列表（含 `agent_id` 筛选）/重命名/删除/反馈/原地重生成与双租户 8 路资源操作 404 隔离（跨租户列表不含他租户会话）。
   - **仍待人工/前端联调验收（由 #1714 跟踪）**：前端抽屉 UI 落地后的浏览器端联调（含打字机渲染、调用公司前端既有 `notifyAndOpenFileCenter(-1)` 触发「导出中心」弹窗并人工点击下载）、同租户普通员工站点权限变更撤权实测、20MB 边界压测，以及工程师独立确认的真实故障业务准确率。

## 身份与请求

公司App正常密码登录取得个人Bearer，请求带`X-Business-Entry: operator`；不要携带consumer的third-session、
共享AI-Ops服务令牌或模型凭据。Gateway按公司主体和当前授权范围判定；模型/前端不能自报更大范围。
入口头是路由选择，不是权限。租户主账号的合法all范围与普通员工站点集合按公司既有规则区分。

```http
POST /v1/assistant/questions
Authorization: Bearer <当前公司个人令牌>
X-Business-Entry: operator
Accept-Language: zh
Content-Type: application/json

{"question":"请检查选定订单","order_no":"<本人管理范围内的订单>"}
```

选单列表必须使用公司当前管家权限端点，不从消费者getOrderUserPage推导管理范围。
收到202后只轮询本次qa_id；completed才渲染结果，failed/cancelled/retracted等终态保留真实提示，不自动重发。
order_no是可选的明确选单；无单问题也进入Java的SOP模型循环，工具按发布清单开放。
需要订单事实时才提议并授权对象，监测为空须提示缺证，不能推断设备正常。
首次POST可自动创建conversation_id，后续普通提问复用该ID，新对话清空；历史不能替代当前权限和实时取数。

## 运维周期可用报告：同一份报告，两种下载入口

点击已发布的 `periodic_availability_report` 或任何 `requires_period: true` 的动作时，打开周/月日期选择器，不发送聊天问题。按业务时区把含结束日的日期转为左闭右开区间 `[startDate 00:00+TZ, endDate+1d 00:00+TZ)`；未选场站时省略 `site_ids`，使用全部管辖场站。弹窗默认 .docx，可切换 .xlsx 或 .pdf。

向 `POST /v1/site-ops/availability-reports` 提交 `period_type`、`window_start`、`window_end`，并在请求体用 `timezone` 显式传入所选业务 IANA 时区（如 `Asia/Bangkok`）。窗口的数字偏移用于确定统计起止时刻，不会自动选定展示时区。未传 `timezone` 时可用 `Timezone` 请求头；请求体优先，两者皆未提供或仅有无效请求头时回退到 `Asia/Shanghai`。无效请求体时区返回 422。PC 需要自动投递时同时传 `export_format`。

例如，曼谷 7 月 1 日至 7 日（含结束日）的周报：

```json
{
  "period_type": "weekly",
  "window_start": "2026-07-01T00:00:00+07:00",
  "window_end": "2026-07-08T00:00:00+07:00",
  "timezone": "Asia/Bangkok"
}
```

用返回的 `report_id` 轮询，完成后直接渲染 `summary_card`。展示时区在建单时锁定，轮询、直链下载及下载中心导出不会因后续请求头或设备时区而改变；旧报告缺少该字段时回退到 `Asia/Shanghai`。详见 [ADR-0409](../adr/0409-periodic-report-11-language-i18n-and-bundled-pdf-fonts.md)。

- 标题区显示 `date_range` 和 `site_name`，正文使用 `summary`；若有 `cutoff_note`，照原样显示，不按本机时间重算。
- 从 `metrics` 依次取 `gun_time_availability`、`fault_free_order_rate`、`unrecovered_hardware_faults`、`continuous_offline_piles`，分别展示枪口时间可用率、无故障订单率、未恢复硬件故障数和持续离线桩数。百分比已格式化；“—”表示没有分母。按 `metric_statuses` 的同名键着色：`normal` 绿、`warning` 黄、`critical` 红、`unknown` 中性。
- 按原序展示 `priority_actions`，空数组不显示建议区。
- **三层渐进入口（摘要卡 → 五屏交互式快速预览 → 页底按需下载详情）**：
  - 聊天摘要卡保留既有 `report_file` 向后兼容，新增 `summary_card.preview`（`url`、11 语种 `action_label`、`schema_version`）。新版前端将卡片底部主按钮文案绑定为 `summary_card.preview.action_label`（中文为“查看交互式预览报告”），点击后导航至前端宿主承接的五屏交互预览页。
  - 预览页携带同一管家令牌（`Authorization: Bearer` + `X-Business-Entry: operator`）请求 `GET /v1/site-ops/availability-reports/{report_id}?view=preview`（不拉取重型 `result`/`report_markdown`），直接获得：
    - `preview_data`（完整对齐产品五屏契约 `meta / overview / dispatch / focus / insights / assets_and_actions / report_file`；当 `meta.site_count === 1` 时第 3 屏自动渲染 `focus.single_site_detail` 逐桩视图）；
    - 区域筛选直接使用站点项的 `region`：新报告由站点区划码解析为省级短名（如“广西”），历史报告回退地址省市；空串不显示区域。派单、高危与假在线列表及离线 HTML 使用同一解析结果，非中文语种不输出中文区域名；站名猜区域仅保留为旧后端无 `preview_data` 时的客户端兜底。
    - `locale`（如 `zh-CN`、`zh-Hant`、`en`、`de`、`fr`、`es`、`pt`、`vi`、`mn`、`th`、`km`）与 `ui_i18n`（该激活语种的完整 130+ 键 UI 壳子词典，前端可直接注入 `window.REPORT_I18N[locale] = ui_i18n`，无需手工维护 11 语种界面翻译）；
    - `export.file_download_urls`（含 `docx`、`xlsx`、`pdf`、`html` 四种受鉴权直链）。
  - 预览页交互由前端宿主接管：一键复制微信派单调用宿主剪贴板（小程序用 `wx.setClipboardData`，Web 用 Clipboard API）；滑至第 5 屏底部点击下载完整详情报告时，**不要用裸 `<a download>` 直接跳转**，而是由宿主带同一管家令牌触发下方对应端的下载/导出链路。详见 [ADR-0414](../adr/0414-periodic-report-interactive-preview-and-html-export.md)。

- **PC**：在预览页底部下载或建单自动投递完整报告时，支持 Word / Excel / PDF 走 `POST /v1/site-ops/availability-reports/{report_id}/export`（当 `export.notify_file_center` 为真时调用 `notifyAndOpenFileCenter(-1)` 打开导出列表）；也支持通过 `GET /v1/site-ops/availability-reports/{report_id}/file?format=html` 带原管家令牌导出**零外链离线单文件交互式 HTML**供离线留档与转发（下载中心不接受 `.html`）。若环境未配置下载中心（`export.status="direct_only"`），直接使用 `export.file_download_urls` 带原管家令牌下载，保留服务端文件名。
- **移动端 H5/小程序**：聊天摘要卡点击进入五屏预览页（拉取 `?view=preview` 渲染）；用户在预览页底部选择下载完整详情报告时，带同一管家身份请求 `GET /v1/site-ops/availability-reports/{report_id}/file?format=pdf|docx|xlsx`（小程序用 `wx.downloadFile` + `wx.openDocument`），按附件响应保存。不缓存文件地址，不向外部浏览器透传令牌。旧客户端误把动作发到助手时，根据 `clarification.submit_url` 打开日期选择器。

## 页面与配置

快捷动作读取服务端列表，按 `jump_path` 导航、`requires_order` 弹选单器、`requires_period` 弹周期可用报告选择器，不把固定按钮当完整目录。
新建/切换对话后迟到响应不能写回旧气泡；取消只操作当前作业。公司源码修改按公司流程构建发布，
不得从开发候选目录直接覆盖正式静态文件。
Dify试用使用运营个人会话与独立凭据交换，不等同App密码登录；没有有效会话时不能运行旧Python替身。

## 发布后必须补的验收

1. 确认公司构建修订、正式URL和实际静态文件一致，正常登录后能进入聊天页（2026-11-03 起首页不再有入口，按 `/aiPackage/pages/chat/chat` 直达）。
2. 选择权限范围内历史订单，POST→Java按SOP选工具→GET→页面回答，同一QA与快照对应。
3. 另一主体/越权单、取消/撤回/过期拒交付，不把数据源缺失报成正常。
4. 实际Dify保存/试用/发布/全关/恢复改变节点工具权限；再核旧provider引用及退役条件。
5. 在获准测试环境的 PC/H5 跑一份非上海时区报告：确认建单携带 `timezone`，更换轮询请求头后曼谷周报仍显示 7 月 1 日至 7 日；核对直链文件（PC 也核对下载中心）保留该日期范围与文件名。

[旧前端链排查](operator-frontend-chain.md)保留2026-09至10月的诊断证据，不能沿用其中旧登录失败或共享会话请求。

---

# 历史联调与运营手顺（2026-09至10月）

以下保留原章节编号供既有ADR/runbook定位；状态断言属于当时，当前接线与阶段以上文为准。

## 1. 与客户端唯一的差别：一个请求头

```http
# BFF → AI-Ops（服务身份与用户会话都由 BFF 注入，不下发前端）
Authorization: Bearer <aiops-service-token>
third-session: <当前用户的有效 thirdSession>   # 全小写连字符
X-Business-Entry: operator                      # ← 管家端就是这一行
Content-Type: application/json
```

> ✅ **2026-09-29 后端已启用**：41 公网入口实测 —— `X-Business-Entry: operator` + 用户 JWT
> ⇒ `GET /v1/shortcuts` 返回动作列表；订单检测不带单号
> ⇒ `200 clarification` + `missing_fields=["order_no"]`。**前端现在可以按这份文档联调。**
> 仍缺一项（不由前端负责但会影响你看到的终态）：验收账号**无店铺绑定** ⇒ 带单号仍 `404`。
>
> ⚠️ **2026-11-14 起管家端回到「订单检测 + 运维巡检」两条** ——
> 「客户案例」快捷指令整体退役（`consumer` + `operator` 都摘，见 ADR-0254 与 §3.2）。
> `case_exploration` 的自由文本问句与滞留 code 均按普通问句进既有问答路径
> （宣传路由已随 #1125 退役，不再产出宣传卡）。
>
> ⚠️ **2026-09-29 状态更正：上面这段是「客户端那条链路」的形状，不是管家端的目标形状。**
> 管家端最终走的是**用户 JWT**（不是服务令牌 + 会话），由 41 的 nginx 按入口分流
> （`/v1/` 上 `X-Business-Entry: operator` ⇒ 透传用户 JWT + 注入来源密钥）。
> 该分流**已在 41 部署**（上条 ✅ 的实测走的就是它）；正确形状与配置判据见
> [env-41-runbook.md](env-41-runbook.md) §1.7。

- **`third-session` 是「共享 Redis 里 `app:3rd_session:<值>` 的那个值」，不是随便一个
  token。** 服务端自己拼前缀去查，所以传 OAuth2 令牌、传裸 uuid、传整键名都会
  `401`。管家端登录**不产生**这个值 —— 见 [butler-session-contract.md](butler-session-contract.md) §3。
- **`tenant-id` 请求头不会被 AI-Ops 使用**：租户取自会话载荷的 `tenantId`。
- 值只有两个：`consumer` / `operator`。**不带就按 `consumer` 处理**（41 的 Nginx 兜底）。
- 大小写与空格会被规范化，`Operator` / `" operator "` 等价于 `operator`。
- 非法值（如 `operator-admin`）会被拒：`403 PLATFORM_FORBIDDEN`。
- ⚠️ **双平台身份（既是 C 端用户、又有管家端角色）必须显式带这个头。**
  **漏传不会报错** —— 41 的 Nginx 会补成 `consumer`（见 [另一篇](client-type-vs-business-entry.md) §4），
  请求直接落进**客户端**内容域与**本人**订单范围。也就是说**漏传是静默走错域**，
  前端拿不到任何错误信号。只有**显式传了非法值**（如 `operator-admin`）才会 `403`。
- `409 PLATFORM_AMBIGUOUS` 有**两种**来源：
  1. **没有带头、且平台无法自行二选一** —— 只有**直连网关**（绕过 41 的 Nginx）才走到
     这条；经公网入口时 Nginx 已把缺省补成 `consumer`，走不到这里；
  2. **带了 `operator`、但该账号在同租户内关联了多个不同的管家主体**
     （`faq.py`：`len(subject_ids) != 1` → 409）。**这条经 41 公网也会出现**，
     Nginx 只补缺失的头，不会消解这种冲突。
  前端应把 `409` 渲染成「该账号的管家身份不唯一，请联系管理员」，**不要**重试。

路径与其余头与客户端**完全一致**，没有第二个入口、没有第二套 URL：

```
POST https://api.mall.qushiyun.com/v1/assistant/questions
GET  https://api.mall.qushiyun.com/v1/shortcuts
```

## 2. 动作列表（直接照这个联调）

`GET /v1/shortcuts`，`X-Business-Entry: operator` 下**两个**动作（下方第二个 `abridged`）：

```json
{
  "type": "shortcut_list",
  "language": "zh",
  "count": 2,
  "shortcuts": [
    {
      "code": "smart_diagnosis",
      "intent": "order_issue",
      "requires_order": true,
      "sort_order": 20,
      "label": "订单检测",
      "description": "选择订单，检测该订单的充电异常",
      "question_template": "帮我检测这个订单的充电异常",
      "target_agent_version": null,
      "jump_path": null
    },
    {
      "code": "operations_review",
      "intent": "knowledge",
      "requires_order": false,
      "sort_order": 30,
      "label": "运维巡检",
      "description": "查看本运营商站点最近的整体运行情况",
      "question_template": "帮我看一下最近的运维巡检",
      "target_agent_version": null,
      "jump_path": null
    }
  ]
}
```

> ⚠️ 列表以服务端返回为准，前端**不要**写死 `code` 清单（`case_exploration`
> 2026-11-14 退役就是一次集合变化）。平台默认行上的 `target_agent_version: null`
> 是平台行的固有形状 —— 那一层**不允许**携带它。

**怎么渲染**（与客户端同样的规则）：

| 字段 | 前端行为 |
|---|---|
| `jump_path` 有值 | **本地跳转**，不发请求（管家端三个动作都是 `null`） |
| `requires_period: true` | 点击后**打开周期可用报告选择器**（周/月日期范围 + 可选场站 + `.docx`/`.xlsx`/`.pdf` 格式，直接提交 `POST /v1/site-ops/availability-reports`，不发聊天问答；见上文“运维周期可用报告”） |
| `requires_order: true` | 点击后**先弹订单选择器**（见下方"主流程与兜底"） |
| 其余（三者均空/假） | **提示动作**：点击后带着 `code` 调助手入口（见 §3） |
| `target_agent_version` | 管家端动作的平台行都是 `null`，**不要**据此做任何绑定假设 |

> `question_template` 可直接预填输入框；`label`/`description` 已按 `Accept-Language` 本地化
> （当前支持 zh/en/de/fr/es/pt，缺失语言回退 zh）。

## 3. 两个动作点下去会发生什么（41 实测）

### 3.1 订单检测（`smart_diagnosis`，`requires_order: true`）

**主流程与兜底（不是两套交互，别实现两遍）**：

| | 谁做 | 何时 |
|---|---|---|
| **主流程** | 前端 | 看到 `requires_order: true` → 点击时**先弹订单选择器** → 带上选中的 `order_no` 发请求。省一次往返，用户体验最好。 |
| **兜底** | 后端 | 万一请求**没带** `order_no` 且问句里也抽不出订单号 → 返回 `clarification` + `missing_fields: ["order_no"]`。前端**收到这个再弹**选择器即可。 |

两者是**同一条流程的两层**：前端主动弹是优化，后端澄清是保底。**不要**为它们写两套 UI。

**不带订单号**（用户还没选单，或跳过了选择器）：

```http
POST /v1/assistant/questions
{"question": "帮我检测这个订单的充电异常", "shortcut_code": "smart_diagnosis"}
```

→ **`200` `type=clarification`**，`missing_fields: ["order_no"]`，**不创建任何作业**。
前端此时弹订单选择器即可。

**带上订单号**（用户选完单）：

```http
POST /v1/assistant/questions
{"question": "帮我检测这个订单的充电异常", "shortcut_code": "smart_diagnosis", "order_no": "<订单号>"}
```

→ `202` `type=diagnosis` + `retry_after_ms`（轮询契约与客户端**完全相同**）。

**订单不在该用户可见范围内** → **`404` `ORDER_NOT_FOUND`**。
⚠️ **这与客户端的一个既有契约不同，前端要区别对待**：

- **显式带 `order_no`**（本条路径）：无权限 → **明确的 404**。前端应提示"订单不存在或无权查看"，
  **不要**把它当成网络错误重试。
- **问句文本里只是顺带提到订单号**：无权限时**静默回落**成普通问答（`200`/`202` `qa`），
  **不是** 404 —— 这是既有契约，保持不变
  （用例 `tests/gateway/test_assistant_api.py::test_assistant_text_embedded_unowned_order_falls_through`）。
- **会话里已确认的活跃订单**、追问时无权限：同样静默回落，并清掉该绑定。

### 3.2 客户案例（`case_exploration`）—— **2026-11-14 已整体退役**

**「客户案例」快捷指令已从 `consumer` 与 `operator` 两个入口摘除（ADR-0254）：
不再渲染这颗按钮，也不再发 `shortcut_code=case_exploration`。**
滞留客户端若仍发这个 code：`find_effective_by_code` 已查不到有效行，请求按
普通问句处理（不返回 404）。自由文本写「我想看看客户案例」同样按普通问句走
既有问答路径 —— 曾经的宣传路由已随 #1125 的 Python harness 退役一并移除，
不再产出宣传卡；普通问答自身的 `retrieval_status=unavailable`（检索依赖故障）
仍可能出现，按既有「暂不可用」渲染，**不要**写成"没有案例"。

```http
POST /v1/assistant/questions
{"question": "我想看看客户案例"}
```

→ `202` `type=qa` → 轮询至 `completed`。

**2026-10-16 到 10-19 之间它是被移除的**（#803 / ADR-0031），理由是「该入口结构上
产不出这张卡」。那个**机制**观察是对的：`target_agent_version` 只允许落在**租户行**，
平台行明确禁止携带它（`platform shortcuts cannot bind a tenant agent version`）。
但由它推出的**结论**错了 —— 正确形状一直是**两层**：**平台行给可见性 + 租户行给绑定**
（`list_effective` 里已发布的租户行覆盖同 code 的平台行）。`consumer` 侧从来就是这么跑的。
反转记录见 ADR-0050。

**前端要看的两件事**：

1. **平台默认行上的 `target_agent_version: null` 是正常的**，不代表不可用 —— 见 §2 那段注。
   出卡与否取决于**该租户**有没有覆盖行，前端不参与也不该据此判断。
2. **若该租户没有绑定**，点击得到的是 `retrieval_status: "unavailable"` +
   「客户案例服务暂时不可用」。这是**诚实的空卡**，不是故障 ——
   渲染成"暂不可用"，**不要**写成"没有找到案例"（`unavailable` 与 `not_found`
   后端刻意区分：前者是"没检索"，后者是"检索了但没命中"）。

### 3.2-bis 运营侧：让这张卡真的出内容（两步，缺一不可）

> ⚠️ **已随指令退役失效**（2026-11-14，ADR-0254）：租户覆盖行已在停用清单里。
> 本节留作历史记录 —— 若日后指令以受控形态回来，仍按这两步走。

⚠️ **光有种子不会 `found`**：运行时在解析不出动作绑定的宣传智能体时**直接返回
`unavailable`**（`gateway_runtime.py` 的 `promo is None` 分支）。完整步骤：

1. 建并**发布**一个宣传类智能体（绑定目标知识库）；
2. 把它的 `agt_…#vN` 绑到**该租户自己**的 `operator` 覆盖行上 ——
   ⚠️ **不能落在平台默认行**（`ShortcutManager` 禁平台行携带 `target_agent_version`，
   且 `select_promo_agent` **只在请求所属租户内**解析该版本）。操作步骤见
   `env-41-runbook.md` §3.1-ter。

⚠️ **内容语境仍是一个欠账**：现成可绑的那个宣传智能体绑的库是重卡流量平台的
**销售物料**，文案面向终端客户，给运维人员看未必是合适的语境。
"入口恢复"与"文案合适"是两件事 —— 后者**尚未完成产品复核**。

## 4. 与客户端共用的部分（不要重复实现）

- **返回体形状、轮询、取消、会话**：与客户端**完全一致**。见
  [public-openapi.md](public-openapi.md) 与
  [assistant-cancel-handoff.md](assistant-cancel-handoff.md)（旧联调总览已归档至 `AI-Ops-history-archive:docs/agents/frontend-api-brief.md`）。
- **会话（`conversation_id`）按入口隔离**：同一用户从 `operator` 与 `consumer`
  进来的会话是**两个**，`GET/DELETE /v1/conversations/{id}` 跨入口会得到 `404`。
  这是有意的，前端不要复用同一个 `conversation_id`。
  （`business_entry` 是会话绑定的组成部分；用例见 `tests/conversation/test_conversation_api.py`
  的"same user, different entry → 404"。）
- **可见订单范围不同**：管家端按"该账号所属运营商的站点集合"，客户端按"本人"。
  同一条订单，两个入口可能一个能查一个不能 —— 这是**预期**，不是数据不一致。

## 5. 前端需要做的（清单）

- [ ] 进管家端的页面带上 `X-Business-Entry: operator`（或由 BFF 按入口注入）。
- [ ] 动作列表按 `jump_path` / `requires_order` / `requires_period` 三个字段决定点击行为，**不要**硬编码 `code` 列表。
- [ ] 订单检测：`requires_order: true` 时**点击即弹选择器**（主流程）；同时**处理**后端
      返回的 `clarification` + `missing_fields`（兜底）—— 两者共用同一个选择器组件。
- [ ] 显式带 `order_no` 得到 `404` 时，提示"订单不存在或无权查看"，**不重试**。
- [ ] 客户案例：**指令已退役**（2026-11-14，§3.2），前端不要再渲染这颗按钮；
      自由文本写「客户案例」按**普通问答**处理 —— 宣传路由已随 #1125 删除，
      不再产出宣传卡；普通问答的 `unavailable`（检索依赖故障）仍按「暂不可用」渲染。
- [ ] 不要保存、打印或打包 AI-Ops 服务令牌（它只在 BFF 与 Nginx 之间）。
- [ ] 不要试图用 `client-type` 切换入口（见[另一篇](client-type-vs-business-entry.md)）。
- [ ] **先把「AI-Ops 收谁的身份」定下来**：见
      [company-platform-integration-baseline.md](company-platform-integration-baseline.md) ——
      现在的管家端 App 登录给不出 `third-session`，照现状接会 `401`。

## 5.5 可见范围的确切口径（2026-10-10 定案，产品已确认）

**管家端可见 = 该账号所属运营商的站点集合。它不包含「本人作为消费者下的单」。**

这是**既定语义**，不是缺陷：`operator` 入口用运营商站点集合**替换**最窄的 `self` 范围
（PRD #423 的有意设计）。因此**同一个账号的两种身份，对同一张单会给出相反答案**：

| 身份 | 范围来源 | 同一张「自己下的单」 |
|---|---|---|
| C 端消费者（`consumer` 入口） | `self`：`ch_order_info.user_id` = 会话的 C 端 `userId` | **可见** |
| B 端管家（`operator` 入口） | 令牌里 B 端 `id` → 店铺 → `ch_site` 站点集合 | 不在集合内即**拒**（`404` / `not_yours`） |

实测（41）：账号 `13928110252`（`sys_user_shop` **0 行**）作为消费者有一张单，
`consumer` 入口 `202 diagnosis`，`operator` 入口拒。

### 5.5.1 三种「看不到」要分开，别当成同一件事

| 成因 | 含义 | 该做什么 |
|---|---|---|
| 账号**没有店铺/站点绑定** | 该账号（`type='5'` 代理商）**看不到任何订单** | 找业务侧**补绑定** |
| 订单**不在**该账号的站点集合内 | 这一单不是它的 | 换本账号范围内的单 |
| 账号是**顶层**（`type ∈ {-1,1}`，平台/租户主账号） | 可见范围是**整个租户**（本来就**没有**站点） | 正常，不是缺口（#628） |

⚠️ 前两种在数据上都是「空站点集合」，**只有 `sys_user.type` 能区分**。
文案必须分开说 —— 把「账号没有可见范围」说成「这张单不是你的」会把人送去查订单，
而该查的是**账号**。

### 5.5.2 订单选择器：**不要**把 `getOrderUserPage` 当成「我的订单」

管家端「订单检测」是 `requires_order: true` ⇒ 点击先弹选择器。**这个列表的取数有坑**：

```
GET /charging-pile/chOrderInfo/getOrderUserPage?current=1&size=10&status=1
  不带 user-id 头            -> 整个租户（实测 total=107）
  user-id=""（空串）          -> 整个租户（APK 在 user_info 缺失时发的正是空串）
  user-id=<该账号的 B 端 id>   -> 0 条   ← 收窄不了
  user-id=<该账号的 C 端 id>   -> 只有它自己作为消费者下的那几张
```

⇒ **列表默认是全租户订单**，而 AI-Ops 只认运营商站点集合。
**用户从这里挑的单，很可能是服务端必然会拒的单** —— 这就是「订单不属于当前账号」
那句提示的真实来源。取数换源见 #639；**判据是一条**：
**选择器里出现的订单号，提交后必须能被服务端接受。**

---

## 6. 已知边界（后端如实告知）

- ~~**管家端**「客户案例」动作**已恢复**（2026-10-19，ADR-0050 反转 ADR-0031）~~ ——
  **2026-11-14 注**：该指令已于当日整体退役（ADR-0254，见 §3.2），本条边界不再成立，
  留作历史。
- **入口头是调用方自报的**：41 的 Nginx 只做"没带就当 `consumer`"的兜底，
  不校验自报值。真实前端按入口发它即可；这不放大到"无范围"（管家端范围仍受运营商站点集合约束）。
- **管家端登录链路：不通，已定位**。管家端 App 走 `/upms/token/login` 的 OAuth2 令牌，
  **不写** `app:3rd_session:*`，所以 AI-Ops 的会话解析必然拒绝（实测三种发法全 `401`）。
  根因是 AI-Ops 不在公司网关之后，交付形状见
  [company-platform-integration-baseline.md](company-platform-integration-baseline.md)。
- **订单范围：代理商为空是数据缺口；顶层账号曾是被误判（#628 已修）**。
  `type='5'` 代理商账号的 `/shopuser/getShops` 返回 `[]` ⇒ 站点集合 Ø ⇒ `404`，
  这是设计内的 fail closed，等业务侧补店铺绑定（butler-session-contract.md §5）。
  ⚠️ **但 `type='1'` 租户主账号 / `type='-1'` 平台账号不适用这一条** —— 它们本来就
  没有站点，可见范围是**整个租户**；此前被套用运营商分支 ⇒ 一律 `404`，是缺陷不是数据缺口。
  见 #628 / butler-session-contract.md §5。

- **前端硬编码按钮 ⇒ 多语言改动在前端改造前不可见。** 管家端前端当前把快捷动作按钮
  **写死在客户端**，不消费后端返回的已本地化 `label` / `description` / `question_template`。
  ⇒ 后端把 11 语言文案做对之后，**用户在改造完成前看不到任何变化**。
  这条偏差此前只记在**客户端侧**；管家端侧此前无记录，本刀补记于此。
  **验收口径**：管家端的 11 语言验收**只覆盖后端响应**（`Accept-Language` 进 →
  已本地化文案出）；**"用户看到多语言按钮"在本条改造完成前必须标为「未验」**，
  不得记为通过。术语见 [GLOSSARY.md 的「前端硬编码按钮」](../../GLOSSARY.md)。
