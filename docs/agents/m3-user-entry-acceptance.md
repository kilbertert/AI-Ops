# M3 正常登录用户入口验收

> **真实用户 M3 整轮：未验收（2026-10-21 复核）。**
> 指定新账号已正常登录并通过正式会话解析，但没有本人订单；后续有订单账号的登录尝试失败。
> 按用户决定停止登录排查，保留构造身份链路证据；**构造身份成功不能替代真实用户整轮**。
> 重开须同时取得明确授权的有效会话和同主体本人订单，详见 [验收记录](../validation/) 中与本任务版本、环境和主体匹配的回执。

适用：已有授权测试账号，要证明它能以本人身份查询充电状态；也用于交接 App 接线。
先读 [当前状态](current-delivery-state.md) 与其中指向的本领域、版本及环境匹配的验收回执。
本页给步骤，实际通过范围以当次记录为准。

## 1. 业务目标与当前边界

[ADR-0410](../adr/0410-retire-legacy-dify-and-java-node-chat-runtimes.md) 后，充电状态通过
`GET /v1/orders/{order_no}/charging-status` 直读；授权通过后 Gateway 向 CPMS 取数。
旧委派 POST 必须返回 404，不再产生 Java 节点回执。以往的节点验收记录仅适用于原版本。

## 2. 先取得明确授权的登录样本

> **先核对样本，不重复试登录。** 新测试账号的登录与会话解析已有成功证据，缺本人订单；
> 后续有订单账号的三类登录尝试未取得会话。这不证明所有登录入口都不可用。
> 空会话异常、口令接口产品策略和异常处理器类型映射仍待公司侧核对；不要靠扫描或写入 Redis
> 来补出一个“真实身份”。恢复条件是正常登录来源、有效会话和同主体可访问订单同时具备。

1. 从受控记录确认账号获准用于本次验收；通过该环境的正常 H5 登录接口取会话。
   登录接口路径为 `/mallapi/userinfo/phone/login`；请求形状取部署 H5 的登录脚本或网络面板，
   手机号与验证码运行时读取，不写在命令行、报告或仓库。
2. 只保存该次会话到操作者私有的 0600 普通文件；保留时间、HTTP/业务码、
   登录主体与会话主体是否相同等摘要。不要扫描 Redis 挑选客户会话。
3. 访问主机使用 [dev-host 声明](dev-host-declaration.md)：`dev-host show 41` 后，
   `dev-host exec 41 --allow-service-exec -- '<只读核对命令>'` 会校验主机身份。
   配置位置及服务账号见 [41 runbook](env-41-runbook.md)。以服务账号运行正式解析器，
   带正确 `PYTHONPATH`，只构造解析器；**不构造生产 create_gateway_app**，它会回收在飞作业。
   凭据经标准输入交给核对进程，程序只输出布尔判据。
4. 只解析这条指定会话，确认平台 consumer、scope=self、非 delegated，且登录主体/租户一致。
   本人订单读取用只读事务和参数绑定，谓词必须覆盖现行工单规则：

   ```sql
   SELECT order_no FROM ch_order_info
   WHERE tenant_id = %s
     AND (CASE WHEN user_id = '-1' THEN consumer_id ELSE user_id END) = %s
   LIMIT 1
   ```

   参数来自已解析的会话，不能用请求头或手机号代替。零行即待样本，不改订单归属，
   不切 operator 放宽范围。确认存在后再调用 `/v1/orders/{order_no}/access` 验证授权，
   订单号保存为单独的 0600 文件。

   **零行要先分清是「口径不对」还是「这个账号本就没下单」。** 2026-10-21 的复核里两者都查过：
   授权测试账号的登录响应是 `justNowRegister: 1`（当天 11:36 创建），只读核对
   `user_id` 与 `consumer_id` 两列**都是 0 行**，而同租户有 182 张单。这时再查同一个账号
   不会有结果 —— 需要换一个确实充过电的授权账号。同租户那 182 张单属于其他 C 端用户，
   拿它们当正例只会走到 `_require_visible_order` 的 404（那是负例）；
   改订单归属或放宽 scope 是伪造业务数据，不做。
5. 公网请求用 `third-session`；直达 Gateway 用 `X-Third-Session` + 服务端 Bearer。
   前端不持有服务令牌。缺会话须 401，非本人订单须 404，不能自动换身份重试。
   如开发机网络不通，可在入口宿主通过 `curl --resolve <原域名>:443:127.0.0.1`
   保留原 HTTPS 源和证书校验，敏感头经 `-H @-` 输入；报告必须注明这一网络位置。

## 3. 文件预检（零网络）

工具复用 `live_replay.py` 的私有文件检查、发送占位与证据白名单，服务令牌从
隔离配置根的 `gateway/gateway.env` 读取，非空时优先于 `gateway/runtime.env`。
工具不连接 Redis 自选会话、不生成 JWT、不替换 Gateway 解析器。

```bash
python3 tools/experiments/m2_close/m3live/user_entry.py preflight \
  --session-file <0600会话文件> --order-file <0600订单文件> \
  --stack-config <隔离配置根> --out <新私有证据目录>
```

预检只证明输入文件合法，不能证明会话仍有效、栈已起或订单属于本人。
退出码：0 本命令判据通过，1 运行判据不成立，2 前置/观测不完整，3 安全拒绝。
凭据不接受命令行明文；base URL 只接受回环源，拒重定向且不使用环境代理。

## 4. 有样本后执行一次真实链路

前提：部署件来自合并修订；隔离配置和状态根已批准；按
[隔离栈 README](../../deploy/m2-live-03/README.md) 完成制品、TLS 与正式身份配置预检。
**正式 `compose.yaml` 已使用 gateway_server；清空 M2LIVE_COMPOSE_EXTRA，不能加载
compose.identity.yaml 或 synthetic 覆盖层。** 从 `compose config` 核对最终入口、挂载及
配置根，确认服务令牌与 Redis 指向已批准的环境。不要靠“日志没有 substituted”代替这一步。

在宿主的部署制品目录，用同一套根和项目名执行（占位值须先由受控记录填好）：

```bash
(
set -euo pipefail
export M2LIVE_CONFIG='<隔离配置根>' M2LIVE_STATE='<隔离状态根>' M2LIVE_PROJECT='<隔离项目名>'
unset M2LIVE_COMPOSE_EXTRA
M3_EVID='<新私有证据目录>'
M3_SESSION_FILE='<0600会话文件>'
M3_ORDER_FILE='<0600本人订单文件>'
python3 tools/experiments/m2_close/m3live/user_entry.py preflight \
  --session-file "$M3_SESSION_FILE" --order-file "$M3_ORDER_FILE" \
  --stack-config "$M2LIVE_CONFIG" --out "$M3_EVID"
python3 tools/experiments/m2_close/m3live/live_replay.py baseline --out "$M3_EVID/prod-before.json"
finish() {
  rc=$?
  trap - EXIT
  bash deploy/m2-live-03/checks.sh down || rc=1
  python3 tools/experiments/m2_close/m3live/live_replay.py cleanup --out "$M3_EVID" \
    --prod-baseline "$M3_EVID/prod-before.json" || rc=1
  exit "$rc"
}
trap finish EXIT
bash deploy/m2-live-03/checks.sh up
python3 tools/experiments/m2_close/m3live/user_entry.py run \
  --session-file "$M3_SESSION_FILE" --order-file "$M3_ORDER_FILE" \
  --stack-config "$M2LIVE_CONFIG" --out "$M3_EVID"
)
```

`run` 独占证据目录，先使用本人会话 GET。只有响应为 200、订单和 CPMS 来源匹配、含状态码且禁止缓存时，才匿名 POST 到退役路径核对 404。匿名可防止误连旧版时触发委派；失败或超时不自动重试。

`sent.json` 记录两个 HTTP 状态和判据，不保存订单或业务正文。工具还检查 Gateway 日志可读且没有身份替换声明，不再读取 Java 节点日志或 `agent_runs`。正常登录来源须独立核对，状态准确性须与同一订单的业务只读结果核对。App 页面接线与生产启用仍需各自验收。
