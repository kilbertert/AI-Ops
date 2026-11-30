---
status: active
---

# 393. C 端定位请求头解析、就近场站查询与站场客服聚合

日期：2026-11-30
状态：已采纳；承接 [ADR-0177](0177-site-query-has-one-implementation-three-entries.md)（C 端站点范围守卫）、[ADR-0385](0385-unified-declarative-agent-spec-and-scoped-agent-runner.md)（双端统一 `AgentSpec` 与原生 `ScopedAgentRunner`）与 [ADR-0387](0387-customer-edge-signed-remote-tool-endpoint-and-managed-role-units.md)（客户边缘单跳签名只读工具端点），在不改动 SQLite Schema v4、不改动 Dify 31 条暴露面、不破坏既有本人订单站点与冻结 5 工具 `AgentSpec` 指纹的前提下，接入 C 端客户端随请求透传的 WGS84 经纬度请求头，提供就近充电场站定位与对应站场客服查询能力。

## 上下文

C 端小程序与 App 客户端会在发起 `/v1/*` 请求时统一附带 `longitude` 与 `latitude` 两个 HTTP 请求头（坐标系为 WGS84；用户未授予系统定位权限时透传空字符串 `""`）。此前服务端尚未消费这两个请求头，导致以下三个业务与工程缺口：

1. **C 端无法按当前定位检索就近充电场站与站场客服**：用户询问“附近最近的充电站在哪”或“离我最近的站场客服电话”时，模型既没有就近场站工具，也无法从平台级 `support` 指引中获取对应场站的服务电话、站长联系方式与在线客服信息。
2. **定位缺失与脏坐标语义必须区分且不能阻断常规问答**：客户端会在所有 `/v1/*` 请求（含订单、账务与知识库问答）上统一附带缓存定位头；若入口层在 `POST /v1/assistant/questions` 对空值或脏坐标直接返回 HTTP 400，会误伤无关问答；而在就近场站接口与定位工具侧则必须严格区分「未授权定位」与「无效坐标」并 fail-closed 拒绝，绝不返回任意租户站点。
3. **跨主机单跳签名端点、脱敏守卫与只读库结构约束**：
   - `GET /v1/sites` 既有默认契约（`scope=own_orders`）要求只返回本人历史订单关联站点，不能因请求附带定位头而静默切为租户附近站点；
   - MySQL 8.0 中 `ST_Distance_Sphere` 遇到单行越界纬度会触发 SQL Error `3617` 中断整句查询，且 `iot_charging_device` 无 `del_flag` 列、`qumall_upms.sys_user` 含员工个人隐私字段，查询层必须做字段白名单、防崩溃距离计算与独立优雅降级；
   - 自由文本与远端只读响应会经 `redact_text` 脱敏手机号与长数字编号，必须只对本轮查询已核验的场站标识与场站公开电话放行保真，同时继续脱敏任何未核验个人手机号。

## 决定

1. **独立标准库位置值对象与防篡改信封（`common/caller_location.py`）**：
   - 定义不可变 `CallerLocation` 三态模型：`granted`（有效有限非 `(0, 0)` WGS84 坐标）、`permission_not_granted`（双头缺失或全为空白）、`invalid`（半残坐标、超长 `> 32` 字符、非数字/含下划线、NaN/Inf、越界经纬度、`(0, 0)` 哨兵）。
   - 提供 `parse_caller_location_headers`、`extract_caller_location`、`haversine_distance_km`（平均地球半径 `6371.0088 km`，夹逼 `[0.0, 1.0]`），以及有界 `<= 512 B` 的 `X-AI-Ops-Caller-Location` base64url 信封编解码（重复键与版本/坐标状态不一致均 fail-closed 抛 `ValueError`）。
2. **只读 MySQL 就近场站与站场客服聚合（`data/sources.py` `MySQLSource.nearby_sites`）**：
   - 强制要求调用方携带冻结 `QueryScope` 或显式 `tenant_id`（均缺失则抛 `ValueError`，不发 SQL），并在 Python 侧对返回行二次核验 `tenant_id`（漂移抛 `SourceError(..., code="mysql.tenant_mismatch")`）。
   - 查询 `ch_site` 仅筛有效上架场站（`del_flag='0'`、`enable_status=1`、`COALESCE(show_front, 1)=1`、具备计费模板或互联互通标识、有效非 `(0, 0)` 坐标），先做保守球面经纬度盒初筛，再使用夹逼 Haversine SQL 排序并在 Python 侧复算精确直线距离，避免 `ST_Distance_Sphere` 单行坏数据引发整句异常。
   - 同连接内独立查询 `iot_charging_device`（仅用 `enable_status`，绝不引用不存在的 `del_flag`，不触碰未授权子设备表）与由 `MySQLSettings.upms_database`（`AIOPS_MYSQL_UPMS_DATABASE`，默认 `qumall_upms`）指定的 `sys_user`（仅 `SELECT shop_id, nick_name` 且 `is_customer=1`，返回已配置客服名单 `staff_names`、`has_configured_staff` 并将 `online_status` 标为 `"unknown"`，不从账号有效性推导实时在线状态，绝不读取员工 `phone`/`username`/`password`）；两项辅助查询均独立优雅降级，不阻塞场站主结果交付。
3. **`GET /v1/sites` 显式双口径与 `POST /v1/assistant/questions` 无阻断透传**：
   - `GET /v1/sites` 保持默认 `scope=own_orders` 语义 100% 不变（忽略定位请求头）；仅当显式传入 `scope=nearby` 时解析 `longitude`/`latitude` 并返回就近场站与站场客服，未授权定位返回 `400 LOCATION_PERMISSION_REQUIRED`，脏坐标返回 `400 INVALID_LOCATION`，未通过校验前零 MySQL 查询。
   - `POST /v1/assistant/questions` 在 C 端（`native` 与 Dify `v6`）均解析 `CallerLocation` 并透传至执行上下文（空/脏坐标仍正常受理 `202`），Dify 路线将定位存入既有 `dify_run_store` 运行上下文 JSON，保持 SQLite Schema v4 与 Dify `inputs` 三键集合（`language`/`data_grant`/`conversation_context`）零变动。
4. **C 端工具目录扩展（`nearby_sites` + `support` 增强）与向后兼容**：
   - `CONSUMER_TOOL_NAMES`、`default_consumer_tools`、`CONSUMER_TOOL_DEFINITIONS`、`consumer_agent.RESOURCES` 及 Dify 工具声明追加只读工具 `nearby_sites`；既有冻结的 5 工具 `AgentSpec` 继续完全合法且 SHA-256 指纹保持逐字节不变。
   - `support` 工具保留官方联系指引并在调用方已授权定位时附带最多 3 个就近场站客服投影（`nearby_station_support`，只读库不可用时静默降级为空列表），确保未重新发布的既有 C 端规格也能立即获得就近站场客服能力。
   - `consumer_agent.final_answer` 与 `remote_tool_endpoint._serialize_tool_result` 仅将本轮 `status="found"` 的 `nearby_sites`/`support` 结果中已核验的 `site_id`/`shop_id`/`service_phone`/`contact_phone` 加入脱敏保真集合，未核验个人手机号继续脱敏为 `REDACTED`。
5. **跨主机单跳签名只读端点兼容与防篡改**：
   - `build_remote_tool_payload_signature` 与 `verify_remote_tool_payload_signature` 仅在 `caller_location_envelope` 非空时将其纳入规范 JSON，保持历史无位置调用 v1 签名逐字节一致；`X-AI-Ops-Caller-Location` 被篡改、剥离或伪造时一律 `401 REMOTE_TOOL_AUTH_REJECTED`。
   - `SignedRemoteToolExecutor.execute` 仅在调用位置相关工具（`nearby_sites` / `support`）时编码签名并透传 `X-AI-Ops-Caller-Location`，确保 `knowledge`/`orders`/`status`/`billing` 在滚动升级窗口对既有边缘机保持零破坏兼容；客户边缘 Nginx 模板（`deploy/node-runtime/gateway-callback-locations.conf.template`）在 `proxy_pass_request_headers off` 白名单中显式放行 `X-AI-Ops-Caller-Location`。
   - `RemoteToolExecuteRequest.arguments` 改用 Pydantic 严格标量联合（`StrictStr | StrictInt | StrictFloat | list[StrictStr]`）与模型后校验：仅对 `nearby_sites` 允许有限数值标量并保留原始 JSON 类型供 HMAC 验签，其他所有工具维持 `str | list[str]` 原约束，拒绝布尔值与嵌套结构（`400 REMOTE_TOOL_PAYLOAD_INVALID`）。

## 备选方案与否决理由

- **在 `POST /v1/assistant/questions` 入口层强校验经纬度头并直接返回 HTTP 400**：最强理由是入口统一 fail-fast、减少下游透传复杂度。否决原因：客户端在全部 `/v1/*` 请求上统一附带定位头，未授权用户或缓存异常坐标仍需正常查询本人订单、账单与充电知识；入口直接拒返会中断主链路，应在工具执行前与 `GET /v1/sites?scope=nearby` 边界按需 fail-closed。
- **直接让 `GET /v1/sites` 在收到经纬度头时自动切换为附近场站，不再需要 `scope=nearby`**：最强理由是少一个查询参数、对前端更省事。否决原因：客户端全局请求头会导致所有既有的本人历史订单站点查询静默漂移为租户级就近场站，破坏 ADR-0177 确立的最小可见范围契约与回归锁。
- **在 MySQL 查询中直接使用 `ST_Distance_Sphere` 计算球面距离**：最强理由是数据库原生空间函数表达简洁。否决原因：MySQL 8.0 对 `POINT(lon, lat)` 中任意单行 `ABS(lat) > 90` 均会以 Error `3617` 终止整条 `SELECT`，生产脏数据会导致全租户就近查询不可用；采用前置范围过滤 + 夹逼 Haversine SQL 排序 + Python 侧复算更稳健可控。
- **修改 SQLite Schema v4 为运行表新增经纬度列，或把经纬度加入 Dify `inputs`**：最强理由是字段显式独立建列。否决原因：违背 Schema v4 零 DDL 演进约定，且新增 Dify `inputs` 键会破坏既有已发布工作流与既有单测合同；复用 `dify_run_store` 上下文 JSON 即可零迁移闭环。

## 影响与约束

- **收益**：C 端用户授予位置权限后，原生与 Dify 双运行时及 `/v1/sites?scope=nearby` 均可定位最近充电场站并给出站场服务电话、站长联系方式与已配置站场客服昵称（不推导实时在线状态）；未授权定位与异常坐标全链路 fail-closed，零跨租户与员工隐私泄露风险。
- **约束**：
  - 所有直线距离基于 WGS84 坐标计算，仅作参考，不替代道路导航里程；
  - `qumall_upms.sys_user` 只允许读取 `shop_id` 与 `nick_name`，任何后续迭代不得扩展至员工手机号、账号或第三方 OpenID；
  - 客户边缘主机若尚未授予 `sys_user` 只读权限或身份库名配置异常，站场已配置客服昵称会优雅降级为空列表，但场站服务电话与站长联系方式仍正常可用；
  - 新增前端分支对接时须确保请求拦截器同步透传 `longitude`/`latitude`（未授权传空串 `""`）。
