import { useEffect, useState } from 'react'
import { manage } from '../lib/manage'
import { LiquidGlassSurface } from './liquid-glass'
import { Button } from './ui/button'

export type OperatorRunEvent = {
  phase: string
  at: string
  elapsed_ms: number
  duration_ms?: number
  tool?: string
  status?: string
  detail?: string
}

export type OperatorRunRecord = {
  run_id: string
  qa_id: string | null
  created_at: string
  state: string
  elapsed_ms: number | null
  elapsed_source: string
  result_expired: boolean
  delivery_mode?: 'diagnosis' | 'evidence_only' | null
  review_reason?: string | null
  trace: OperatorRunEvent[]
  source: string
  agent_version: string | null
  gateway_version: string | null
  node_build: string | null
  reason?: string | null
  question?: string | null
  order_no?: string | null
  language?: string | null
  environment?: string | null
  expected_node_id?: string | null
  actual_node_id?: string | null
  tool_summaries?: Record<string, Record<string, string>> | null
  agent_version_observed?: string | null
  agent_version_gap?: string | null
  claimed_at?: string | null
  completed_at?: string | null
  expires_at?: string | null
  result_sha256?: string | null
  trial?: boolean
  history_run_count?: number
  evidence_tools?: string[]
}

const labels: Record<string, string> = {
  periodic_report: '周期报告',
  DIAGNOSIS_INTERRUPTED_BY_RESTART: '服务重启中断运行',
  PERIODIC_REPORT_FAILED: '周期报告生成失败',
  INVALID_TIME_WINDOW: '报告时间窗无效',
  issued: '已签发',
  running: '执行中',
  succeeded: '成功',
  failed: '失败',
  expired: '已过期',
  revoked: '已撤销',
  refused: '已拒绝',
  dispatch: '派发',
  tool: '工具',
  review: '事实复核',
  resample: '重新生成',
  completed: '完成',
  cancelled: '已取消',
  queued: '排队中',
  generating: '生成中',
  allowed: '复核通过',
  unsupported_currency: '答复添加了来源未提供的币种',
  unsupported_station: '答复使用了来源未提供的站名',
  unsupported_claim: '答复未通过事实一致性复核',
  review_uncertain: '答复事实一致性未能确认',
  review_unavailable: '事实复核服务未能完成',
  review_quota_exhausted: '事实复核模型额度不足',
  review_auth_rejected: '事实复核模型认证失败',
  review_not_accepted: '历史答复未通过复核，未留存具体原因',
  model_failed: '模型生成未完成',
  model_quota_exhausted: '生成模型额度不足',
  model_stream_incomplete: '模型回答传输不完整',
  // 终态与拒绝原因码（账本存的是码不是原文）
  platform_unavailable: '运行平台不可用',
  authorization_unavailable: '业务授权服务不可用',
  order_not_visible: '订单不在当前权限范围',
  node_deactivated: '执行节点被停用',
  binding_changed: '节点绑定已变化',
  scope_unreadable: '权限范围读取失败',
  exec_config_drift: '节点执行配置漂移',
  unexpected_error: '未预期错误',
  startup_failed: '运行启动失败',
  binding_unavailable: '会话绑定不可用',
  consumer_release_mismatch: '发布版本不一致',
  snapshot_invalid: '运行快照无效',
  revoked_by_caller: '调用方撤销',
  trial_failed: '试用执行失败',
  dispatch_refused: '派发被节点拒绝',
  no_answer_accepted: '答复未通过放行复核',
  OPERATOR_ORDER_REQUIRED: '缺少订单号',
  OPERATOR_ORDER_NOT_REFERENCED: '订单未被用户提及或选定',
  OPERATOR_ORDER_CONFLICT: '单轮只能查询一笔订单',
  OPERATOR_TOOL_ARGUMENTS_INVALID: '工具参数未通过校验',
  OPERATOR_TOOL_ARGUMENTS_CHANGED: '同一工具参数被改变',
  OPERATOR_ANALYSIS_INVALID: '该工具不接受参数',
  OPERATOR_DETAIL_REQUIRED: '需先读取订单详情',
  OPERATOR_TARIFF_REQUIRED: '需先读取计费模板',
  OPERATOR_EVIDENCE_MISSING: '缺少依赖的订单证据',
  OPERATOR_SITE_SCOPE_REQUIRED: '当前账号没有可见站点',
  OPERATOR_OFFLINE_UNAVAILABLE: '离线资料暂不可用或范围过大',
  OPERATOR_SCOPE_CHANGED: '权限范围已变化',
  OPERATOR_PATH_REJECTED: '工具请求路径被拒绝',
  OPERATOR_GRANT_REJECTED: '运行授权校验失败',
  OPERATOR_RUN_INACTIVE: '运行已不处于活动状态',
  OPERATOR_TOOL_DISABLED: '工具被禁用',
  OPERATOR_DEPENDENCY_UNAVAILABLE: '依赖的节点能力不可用',
  OPERATOR_ANSWER_NOT_GROUNDED: '答复未能落到证据上',
  OPERATOR_MODEL_OUTPUT_UNSTABLE: '模型输出不稳定',
  OPERATOR_NODE_REJECTED: '节点拒绝了执行',
  OPERATOR_NODE_CHANGED: '执行节点已变化',
  OPERATOR_TARGET_MISSING: '执行目标缺失',
  OPERATOR_DIAGNOSIS_FAILED: '诊断未完成',
  OPERATOR_HISTORY_LIMIT: '历史上下文超限',
  OPERATOR_TRIAL_LOGIN_REQUIRED: '缺少试用登录凭据',
  CPMS_INVALID_RESPONSE: '上游返回数据无法识别',
  CPMS_SCOPE_MISMATCH: '订单不在可见范围或不存在',
  ttl_elapsed: '运行到期未推进',
  cancelled_before_dispatch: '派发前被取消',
  cancelled_by_caller: '调用方取消',
  node_trial_failed: '节点试用执行失败',
  operator_schedule_failed: '运行调度失败',
  qa_answer_mismatch: '答复与问题不匹配',
  qa_binding_failed: '问题绑定失败',
  retracted_by_operator: '被运维撤回',
  upstream_failed: '上游服务失败',
  operator_node_reported_failure: '节点上报执行失败',
  operator_node_failed: '节点执行失败',
  not_wired: '未启用执行清单',
  not_confirmed: '节点回报版本未核对一致',
}

export const operatorReasonLabel = (code?: string | null) => {
  if (!code) return '未记录'
  // 组合码（operator_node_failed: tool_refused:x）先整串再退前缀查表。
  return labels[code] || labels[code.split(': ')[0]] || code
}

// detail 机器码→整句说明：结构化码（tools=N）单独成句，其余查表。
const detailText = (code: string) => {
  const toolsMatch = code.match(/^tools=(\d+)$/)
  if (toolsMatch) return `携带 ${toolsMatch[1]} 个工具`
  return operatorReasonLabel(code)
}

// 工具名→业务语义（operator_tools.json 的全集；未知工具名优先读动态声明再原样显示）。
export const operatorToolLabels: Record<string, string> = {
  cpms_order_detail: '订单详情',
  cpms_order_tariff: '计费模板',
  cpms_order_billing: '计费明细',
  cpms_charging_samples: '充电样本',
  cpms_site_search: '站点搜索',
  cpms_station_plan: '站点计划',
  cpms_order_amount_check: '金额核对',
  cpms_order_process_stats: '过程统计',
  cpms_charging_timeline: '充电时序',
  cpms_device_offline: '离线设备',
  cpms_order_communications: '订单通信',
  cpms_order_settlement: '商城结算明细',
  cpms_order_settlement_check: '结算金额核对',
}

export const operatorToolName = (tool?: string, extraTitles?: Record<string, string>) => {
  if (!tool) return '工具'
  return extraTitles?.[tool] || operatorToolLabels[tool] || tool
}

const elapsed = (value: number | null) =>
  value === null ? '未采集' : `${(value / 1000).toFixed(2)} 秒`

// 每个 trace 事件翻成整句（ADR-0251 人话行）；callNo 是已完成的工具调用序号。
const describe = (
  event: OperatorRunEvent,
  callNo: number,
  extraTitles?: Record<string, string>,
) => {
  const when = `${event.at} · `
  switch (event.phase) {
    case 'dispatch':
      return `${when}派发执行${event.detail ? `（${detailText(event.detail)}）` : ''}`
    case 'tool': {
      const name = operatorToolName(event.tool, extraTitles)
      if (event.status === 'running')
        return `${when}调用 ${name}… · 已进行 ${elapsed(event.elapsed_ms)}`
      const head = `${when}第 ${callNo} 次调用 ${name}：`
      // 合同（run-logs.md）：工具条目同时显示本次耗时与 elapsed_ms 累计耗时；缺失标「未采集」。
      const tail = ` · 耗时 ${elapsed(event.duration_ms ?? null)} · 累计 ${elapsed(event.elapsed_ms)}`
      if (event.status === 'refused')
        return `${head}${event.detail ? detailText(event.detail) : '被拒绝'}${tail}`
      return `${head}${labels[event.status || ''] || event.status || '成功'}${tail}`
    }
    case 'review': {
      // running 是复核开始事件，此前缺省回落「通过」会在评估完成前先宣布结论。
      if (event.status === 'running')
        return `${when}事实复核… · 已进行 ${elapsed(event.elapsed_ms)}`
      const text = event.detail ? detailText(event.detail) : '复核通过'
      // ADR-0252：已评估的 verdict（含 reject/uncertain）是观察记录不是拦截；
      // status=refused 才是复核这一步自身没跑成，仍读作失败。
      const prefix =
        event.status === 'succeeded' && event.detail && event.detail !== 'allowed'
          ? '事实复核观察：'
          : '事实复核：'
      return `${when}${prefix}${text} · 耗时 ${elapsed(event.duration_ms ?? null)}`
    }
    case 'resample':
      return `${when}重新生成${event.detail ? `：${detailText(event.detail)}` : ''}`
    case 'completed':
      return `${when}运行完成 · 累计 ${elapsed(event.elapsed_ms)}`
    case 'failed':
      return `${when}运行失败${event.detail ? `：${detailText(event.detail)}` : ''} · 累计 ${elapsed(event.elapsed_ms)}`
    case 'cancelled':
      return `${when}运行取消${event.detail ? `：${detailText(event.detail)}` : ''} · 累计 ${elapsed(event.elapsed_ms)}`
    case 'expired':
      return `${when}运行过期${event.detail ? `：${detailText(event.detail)}` : ''}`
    default:
      return `${when}${labels[event.phase] || event.phase} ${event.tool || ''} · ${labels[event.status || ''] || event.status || ''} · 累计 ${elapsed(event.elapsed_ms)}${event.detail ? ` · ${detailText(event.detail)}` : ''}`
  }
}

const stateLabel = (run: OperatorRunRecord) =>
  run.state === 'succeeded' && run.delivery_mode === 'evidence_only'
    ? '仅交付证据（诊断未完成）'
    : labels[run.state] || run.state

const brief = (text: string | null | undefined, limit = 24) =>
  text ? (text.length > limit ? `${text.slice(0, limit)}…` : text) : '—'

const formatCompactUtc = (iso?: string | null) =>
  iso?.replace(/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:Z|\+00:00)$/, '$1 $2') || '—'

const stamp = (name: string, value: string | null | undefined) =>
  value ? (
    <p>
      {name}：{value}
    </p>
  ) : null

export function OperatorRunLogs({
  appId,
  embedded = false,
  toolTitles,
  platformView = false,
  tenantId,
  tenantName,
  environmentName,
}: {
  appId: string
  embedded?: boolean
  toolTitles?: Record<string, string>
  platformView?: boolean
  tenantId?: string | null
  tenantName?: string | null
  environmentName?: string | null
}) {
  const [query, setQuery] = useState({ page: 1, run: '', refresh: 0 })
  const [result, setResult] = useState<{
    items: OperatorRunRecord[]
    has_more: boolean
    scope_mode?: 'self' | 'tenant_admin'
  } | null>(null)
  const [resolvedScopeMode, setResolvedScopeMode] = useState<'self' | 'tenant_admin' | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    setQuery({ page: 1, run: '', refresh: 0 })
    setResult(null)
    setResolvedScopeMode(null)
    setError('')
  }, [appId])

  useEffect(() => {
    let active = true
    if (!appId) return
    manage(
      query.run ? 'run-log' : 'run-logs',
      query.run
        ? { app_id: appId, run_id: query.run }
        : { app_id: appId, page: query.page, limit: 20 },
    )
      .then((data) => {
        if (!active) return
        setError('')
        if (query.run) {
          setResult({ items: [data as OperatorRunRecord], has_more: false })
        } else {
          const list = data as {
            items?: OperatorRunRecord[]
            has_more?: boolean
            scope_mode?: 'self' | 'tenant_admin'
          }
          const mode =
            list.scope_mode === 'tenant_admin' || list.scope_mode === 'self'
              ? list.scope_mode
              : undefined
          if (mode) setResolvedScopeMode(mode)
          setResult({
            items: Array.isArray(list.items) ? list.items : [],
            has_more: Boolean(list.has_more),
            scope_mode: mode,
          })
        }
      })
      .catch((e) => {
        if (active) setError(e instanceof Error ? e.message : '日志暂时不可读')
      })
    return () => {
      active = false
    }
  }, [appId, query])

  const change = (page: number, run = '') => {
    setResult(null)
    setError('')
    setQuery((prev) => ({ page, run, refresh: prev.refresh + 1 }))
  }

  const isTenantAdminView =
    result?.scope_mode === 'tenant_admin' ||
    resolvedScopeMode === 'tenant_admin' ||
    (resolvedScopeMode === null && platformView)
  const normalizedTenantName = tenantName?.trim() || ''
  const normalizedTenantId = tenantId?.trim() || ''
  const normalizedEnv = environmentName?.trim() || ''
  const distinctTenantId = Boolean(normalizedTenantName && normalizedTenantId && normalizedTenantName !== normalizedTenantId)
  const tenantDisplay = distinctTenantId
    ? `${normalizedTenantName}（${normalizedTenantId}）`
    : normalizedTenantName || normalizedTenantId
  const showTenantAttribution = Boolean(isTenantAdminView && tenantDisplay)
  const attribution = normalizedEnv ? `${normalizedEnv} · ${tenantDisplay}` : tenantDisplay
  const tenantBadge = showTenantAttribution && (
    <span
      data-aiops-run-logs-tenant-badge="true"
      className="aiops-glass-pill inline-flex items-center rounded-full px-2.5 py-0.5 system-xs-medium text-text-accent"
    >
      归属租户：{attribution}
    </span>
  )

  return (
    <section
      aria-label="管家运行日志"
      className={embedded ? 'flex flex-col gap-4' : 'flex h-full flex-col gap-5 overflow-auto p-6'}
    >
      <LiquidGlassSurface
        as="header"
        variant={embedded ? 'card' : 'hero'}
        interactive
        className={`flex flex-wrap items-center justify-between gap-4 rounded-2xl ${embedded ? 'p-4' : 'p-5'}`}
      >
        <div className="flex items-start gap-3">
          <span
            aria-hidden="true"
            className="aiops-glass-pill flex size-9 shrink-0 items-center justify-center rounded-xl text-text-accent"
          >
            <span className="i-ri-terminal-box-line size-4" />
          </span>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="system-lg-semibold text-text-primary">管家运行日志</h2>
              {tenantBadge}
            </div>
            <p className="mt-0.5 system-xs-regular text-text-secondary">
              {isTenantAdminView
                ? `平台排障视图：${tenantDisplay ? `仅只读展示 ${tenantDisplay} ` : '只读展示当前授权租户'}在此智能体下的脱敏运行轨迹（不含模型答复原文与业务证据明文）。耗时截至最后已采集阶段。`
                : '仅显示本人在当前应用、当前权限范围内的运行记录。耗时截至最后已采集阶段。'}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            variant="secondary"
            size="small"
            className="aiops-glass-pill-btn"
            onClick={() => change(query.page, query.run)}
          >
            <span aria-hidden="true" className="i-ri-refresh-line size-3.5" />
            刷新日志
          </Button>
          {query.run && (
            <Button
              variant="primary"
              size="small"
              className="rounded-full!"
              onClick={() => change(query.page)}
            >
              <span aria-hidden="true" className="i-ri-arrow-left-line size-3.5" />
              返回列表
            </Button>
          )}
        </div>
      </LiquidGlassSurface>

      {error && (
        <p
          role="alert"
          className="aiops-glass-card rounded-xl border-state-destructive-border bg-state-destructive-hover/85 px-4 py-3 system-sm-medium text-text-destructive"
        >
          {error}
        </p>
      )}
      {!result && !error && (
        <p
          role="status"
          className="aiops-glass-card rounded-xl px-4 py-3 system-sm-regular text-text-secondary"
        >
          正在读取日志…
        </p>
      )}
      {result && !query.run && (
        <>
          <LiquidGlassSurface variant="elevated" className="overflow-hidden rounded-2xl">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-divider-subtle bg-background-section-burn/55 text-xs font-medium text-text-tertiary">
                  <tr>
                    {showTenantAttribution && <th className="px-2.5 py-2.5 whitespace-nowrap">所属租户</th>}
                    <th className="px-2.5 py-2.5 whitespace-nowrap">开始时间（UTC）</th>
                    <th className="px-2.5 py-2.5">问题</th>
                    <th className="px-2.5 py-2.5 whitespace-nowrap">订单号</th>
                    <th className="px-2.5 py-2.5 whitespace-nowrap">状态</th>
                    <th className="px-2.5 py-2.5 whitespace-nowrap">耗时</th>
                    <th className="px-2.5 py-2.5 text-right whitespace-nowrap">详情</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-divider-subtle/70">
                  {result.items.map((run) => (
                    <tr key={run.run_id} className="transition-colors hover:bg-state-base-hover/60">
                      {showTenantAttribution && (
                        <td className="max-w-[144px] px-2.5 py-2.5" title={tenantDisplay}>
                          <div className="truncate text-xs font-medium text-text-primary">{normalizedTenantName || normalizedTenantId}</div>
                          {distinctTenantId && <div className="truncate font-mono text-[11px] text-text-tertiary">{normalizedTenantId}</div>}
                        </td>
                      )}
                      <td title={run.created_at} className="px-2.5 py-2.5 font-mono text-xs whitespace-nowrap text-text-secondary tabular-nums">
                        {formatCompactUtc(run.created_at)}
                      </td>
                      <td
                        className={`${showTenantAttribution ? 'w-[180px] max-w-[180px]' : 'w-[220px] max-w-[220px]'} truncate px-2.5 py-2.5 text-text-primary`}
                        title={run.question || ''}
                      >
                        <span className="block truncate [contain:inline-size]">{brief(run.question, showTenantAttribution ? 18 : 22)}</span>
                      </td>
                      <td className="px-2.5 py-2.5 whitespace-nowrap">
                        <span className="inline-flex rounded-md bg-background-section-burn/75 px-2 py-0.5 font-mono text-xs text-text-secondary">
                          {run.order_no || '未绑定'}
                        </span>
                      </td>
                      <td className="px-2.5 py-2.5 whitespace-nowrap">
                        <span
                          className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${
                            run.state === 'succeeded'
                              ? 'bg-components-badge-bg-green-soft text-text-success'
                              : run.state === 'failed' || run.state === 'refused'
                                ? 'bg-components-badge-bg-red-soft text-text-destructive'
                                : 'bg-components-badge-bg-blue-light-soft text-text-accent'
                          }`}
                        >
                          {stateLabel(run)}
                          {run.result_expired && '（结果已过期）'}
                        </span>
                      </td>
                      <td className="px-2.5 py-2.5 font-mono text-xs whitespace-nowrap text-text-tertiary tabular-nums">
                        {elapsed(run.elapsed_ms)}
                      </td>
                      <td className="px-2.5 py-2.5 text-right whitespace-nowrap">
                        <Button
                          variant="secondary"
                          size="small"
                          className="aiops-glass-pill-btn"
                          onClick={() => change(query.page, run.run_id)}
                        >
                          查看运行
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {!result.items.length && (
              <p className="px-4 py-8 text-center system-sm-regular text-text-tertiary">
                {isTenantAdminView ? `${tenantDisplay || '当前租户'}在此智能体下暂无运行记录。` : '当前没有可见运行记录'}
              </p>
            )}
          </LiquidGlassSurface>
          <div className="aiops-glass-card flex items-center justify-between gap-3 rounded-2xl px-4 py-2.5">
            <Button
              variant="secondary"
              size="small"
              className="aiops-glass-pill-btn"
              disabled={query.page === 1}
              onClick={() => change(query.page - 1)}
            >
              上一页
            </Button>
            <span className="system-xs-medium text-text-secondary tabular-nums">
              第 {query.page} 页
            </span>
            <Button
              variant="secondary"
              size="small"
              className="aiops-glass-pill-btn"
              disabled={!result.has_more || query.page >= 1000}
              onClick={() => change(query.page + 1)}
            >
              下一页
            </Button>
          </div>
        </>
      )}
      {result &&
        query.run &&
        result.items.map((run) => {
          const trace = Array.isArray(run.trace) ? run.trace : []
          const resamples = trace.filter((e) => e.phase === 'resample').length
          return (
            <LiquidGlassSurface
              key={run.run_id}
              variant="elevated"
              className="flex flex-col gap-4 rounded-2xl p-5 sm:p-6"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-divider-subtle pb-3">
                <h3 className="me-auto text-base font-semibold text-text-primary">运行详情</h3>
                <span className="aiops-glass-pill rounded-full px-2.5 py-0.5 font-mono text-[11px] text-text-secondary">
                  {run.run_id}
                </span>
                {tenantBadge}
              </div>

              <div className="aiops-glass-card space-y-1.5 rounded-xl p-4 text-sm">
                {showTenantAttribution && <p className="system-xs-medium text-text-accent">所属租户：{attribution}</p>}
                {run.source === 'periodic_report' && <p>来源：{labels.periodic_report}</p>}
                <p className="font-medium text-text-primary">问题：{run.question || '未关联'}</p>
                <p className="system-xs-regular text-text-secondary">
                  QA 引用：{run.qa_id || '未关联'} · 订单号：{run.order_no || '未绑定'} ·{' '}
                  {stateLabel(run)} · {elapsed(run.elapsed_ms)}
                </p>
                {run.reason && (
                  <p className="system-xs-medium text-text-warning">
                    终态原因：{operatorReasonLabel(run.reason)}（{run.reason}）
                  </p>
                )}
                {run.review_reason && run.review_reason !== 'allowed' && (
                  <p className="system-xs-medium text-text-secondary">
                    {/* ADR-0252：verdict 只观察不拦截——答复已交付时是复核记录，不是未完成原因 */}
                    {run.delivery_mode === 'diagnosis'
                      ? '复核观察（答复已交付）'
                      : '诊断未完成原因'}
                    ：{operatorReasonLabel(run.review_reason)}
                  </p>
                )}
                {run.result_expired && (
                  <p className="system-xs-regular text-text-tertiary">
                    业务结果已过期，此处仅保留运行记录。
                  </p>
                )}
              </div>

              <div className="grid gap-3 md:grid-cols-2">
                <div className="aiops-glass-card space-y-1.5 rounded-xl p-4 system-xs-regular text-text-secondary">
                  <p>
                    执行节点：{run.expected_node_id || '未记录'} → 实际{' '}
                    {run.actual_node_id || '未回报'}
                    {run.expected_node_id &&
                      run.actual_node_id &&
                      run.expected_node_id !== run.actual_node_id &&
                      '（不一致）'}
                    {` · 环境：${run.environment || '未记录'} · 语言：${run.language || '未记录'}`}
                    {run.trial && ' · 试用'}
                  </p>
                  <p>
                    版本：{run.agent_version || '未核对'} · 节点回报：
                    {run.agent_version_observed || '未回报'} · 核对：
                    {run.agent_version ? '一致' : operatorReasonLabel(run.agent_version_gap)} ·
                    Gateway：{run.gateway_version || '未记录'} · 节点构建：{run.node_build || '未回报'}
                  </p>
                  <p>
                    结果指纹：{run.result_sha256 ? run.result_sha256.slice(0, 16) : '无'} ·
                    历史上下文：{run.history_run_count ?? 0} 轮 · 重新生成：{resamples} 次
                  </p>
                  <p>
                    证据工具：
                    {run.evidence_tools?.length
                      ? run.evidence_tools.map((t) => operatorToolName(t, toolTitles)).join('、')
                      : '无'}
                  </p>
                </div>

                <div className="aiops-glass-card space-y-1 rounded-xl p-4 system-xs-regular text-text-secondary">
                  {stamp('开始时间（UTC）', run.created_at)}
                  {stamp('领取时间（UTC）', run.claimed_at)}
                  {stamp('完成时间（UTC）', run.completed_at)}
                  {stamp('过期时间（UTC）', run.expires_at)}
                </div>
              </div>

              <div className="aiops-glass-card rounded-xl p-4">
                {!trace.length ? (
                  <p className="system-xs-regular text-text-tertiary">阶段耗时未采集</p>
                ) : (
                  <ol className="space-y-2.5 border-l-2 border-divider-accent/40 pl-4">
                    {(() => {
                      let callNo = 0
                      // 摘要按工具名覆盖保存（ADR-0251）：内容属于该工具最近一次调用，
                      // 只挂到最后一个完成事件下，否则历史事件会背上后来才取得的结果。
                      const lastToolEvent = new Map<string, number>()
                      trace.forEach((event, index) => {
                        if (event.phase === 'tool' && event.status && event.status !== 'running')
                          lastToolEvent.set(event.tool || '', index)
                      })
                      return trace.map((event, index) => {
                        if (event.phase === 'tool' && event.status && event.status !== 'running')
                          callNo += 1
                        const summary =
                          event.phase === 'tool' && lastToolEvent.get(event.tool || '') === index
                            ? run.tool_summaries?.[event.tool || '']
                            : null
                        return (
                          <li
                            key={`${event.at}:${event.phase}:${event.tool}:${event.status}:${event.elapsed_ms}:${index}`}
                            className="relative system-xs-medium text-text-primary"
                          >
                            <span
                              aria-hidden="true"
                              className="absolute top-1.5 -left-[21px] size-2 rounded-full bg-state-accent-solid ring-2 ring-components-panel-bg"
                            />
                            {describe(event, callNo, toolTitles)}
                            {summary && (
                              <p className="mt-1 ml-2 rounded-md bg-background-section-burn/65 px-2.5 py-1 font-mono text-[11px] text-text-tertiary">
                                {Object.entries(summary)
                                  .map(([key, value]) => `${key}=${value}`)
                                  .join(' · ')}
                              </p>
                            )}
                          </li>
                        )
                      })
                    })()}
                  </ol>
                )}
              </div>
            </LiquidGlassSurface>
          )
        })}
    </section>
  )
}

export default OperatorRunLogs
