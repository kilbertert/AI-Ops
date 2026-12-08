import { useEffect, useMemo, useRef, useState } from 'react'
import { manage } from '../lib/manage'
import { LiquidGlassSurface } from './liquid-glass'
import { Button } from './ui/button'

export type OperatorRunEvent = {
  phase: string
  at?: string | null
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
  budget_exhausted: '已达工具调用上限',
  'native-edge-relay': '边缘原生运行',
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

// 仅用于 cpms_order_detail 的订单状态码表，绝不混用于遥测 status。
const ORDER_DETAIL_STATUS_LABELS: Record<string, string> = {
  '0': '充电中',
  '1': '已结束',
  '2': '异常',
  '3': '异常已处理',
  '5': '设备上报异常结束',
}

const NUMERIC_RE = /^-?\d+(?:\.\d+)?$/
const REDACTED_TOKEN_RE = /(\(REDACTED\)|\[REDACTED\])/g
const LONG_PROSE_KEYS = new Set(['结论', '摘要', '限制', '检查', '入参'])

const pad2 = (n: number) => String(n).padStart(2, '0')

const formatLocalDateTime = (iso?: string | null, { compact = false } = {}) => {
  if (!iso) return '—'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  const datePart = compact
    ? `${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`
    : `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`
  const timePart = `${pad2(date.getHours())}:${pad2(date.getMinutes())}:${pad2(date.getSeconds())}`
  return `${datePart} ${timePart}`
}

const formatDuration = (value: number | null | undefined) => {
  if (value === null || value === undefined || Number.isNaN(value)) return '未采集'
  if (value < 1000) return `${Math.max(0, Math.round(value))} ms`
  return `${(value / 1000).toFixed(2)} 秒`
}

const formatOffset = (value: number | null | undefined) => {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  const sec = Math.max(0, value) / 1000
  return `+${sec < 10 ? '0' : ''}${sec.toFixed(2)}s`
}

const shortenHash = (value?: string | null) => {
  if (!value) return '—'
  return value.length > 20 ? `${value.slice(0, 8)}…${value.slice(-6)}` : value
}

const parseTimestampMs = (iso?: string | null) => {
  if (!iso) return null
  const ms = Date.parse(iso)
  return Number.isNaN(ms) ? null : ms
}

const stateLabel = (run: OperatorRunRecord) =>
  run.state === 'succeeded' && run.delivery_mode === 'evidence_only'
    ? '仅交付证据（诊断未完成）'
    : labels[run.state] || run.state

type Tone = 'success' | 'warning' | 'danger' | 'accent' | 'neutral'

const toneClasses: Record<Tone, { badge: string; dot: string; panel: string }> = {
  success: {
    badge: 'bg-components-badge-bg-green-soft text-text-success',
    dot: 'bg-text-success',
    panel: 'border-text-success/25 bg-components-badge-bg-green-soft/40 text-text-success',
  },
  warning: {
    badge: 'bg-state-warning-hover text-text-warning',
    dot: 'bg-text-warning',
    panel: 'border-state-warning-border bg-state-warning-hover/70 text-text-warning',
  },
  danger: {
    badge: 'bg-components-badge-bg-red-soft text-text-destructive',
    dot: 'bg-text-destructive',
    panel: 'border-state-destructive-border bg-state-destructive-hover/75 text-text-destructive',
  },
  accent: {
    badge: 'bg-components-badge-bg-blue-light-soft text-text-accent',
    dot: 'bg-state-accent-solid',
    panel: 'border-divider-accent/40 bg-components-badge-bg-blue-light-soft/60 text-text-accent',
  },
  neutral: {
    badge: 'bg-background-section-burn text-text-secondary',
    dot: 'bg-text-tertiary',
    panel: 'border-divider-subtle bg-background-section-burn/70 text-text-secondary',
  },
}

const runTone = (run: OperatorRunRecord): Tone => {
  if (run.state === 'succeeded') {
    return run.delivery_mode === 'evidence_only' ? 'warning' : 'success'
  }
  if (run.state === 'failed' || run.state === 'refused') return 'danger'
  if (run.state === 'issued' || run.state === 'running') return 'accent'
  return 'neutral'
}

const runKindLabel = (run: OperatorRunRecord) => {
  if (run.source === 'periodic_report') return '周期报告'
  if (run.trial) return '试用诊断'
  if (run.order_no) return '订单诊断'
  return '智能体诊断'
}

const sourceLabel = (source: string) => {
  if (source === 'periodic_report') return '周期报告任务'
  if (source === 'native') return '原生运行器'
  if (source === 'java') return '节点执行器'
  return source || '未知'
}

const briefQuestion = (text: string | null | undefined, limit = 24) => {
  if (!text) return '—'
  const clean = text.replace(REDACTED_TOKEN_RE, '[已脱敏单号]')
  return clean.length > limit ? `${clean.slice(0, limit)}…` : clean
}

function QuestionText({ text }: { text?: string | null }) {
  if (!text) return <span className="text-text-tertiary">未关联问题</span>
  const parts = text.split(REDACTED_TOKEN_RE)
  return (
    <>
      {parts.map((part, idx) =>
        part === '(REDACTED)' || part === '[REDACTED]' ? (
          <span
            key={idx}
            title="问题文本中的长数字串在入库时已自动脱敏；如已绑定订单请在下方查看订单号"
            className="mx-1 inline-flex items-center rounded-md bg-background-section-burn px-1.5 py-0.5 align-middle system-xs-medium text-text-tertiary"
          >
            已脱敏单号
          </span>
        ) : (
          <span key={idx}>{part}</span>
        ),
      )}
    </>
  )
}

type SummaryChip = {
  key: string
  label: string
  value: string
  rawValue: string
  tone: Tone
  wide?: boolean
}

// 兼容历史已落库的残缺 JSON 费率模板（如 [{"name":"广东省江高百货充电0.8+服0.5","ty）
const cleanFeeTemplateValue = (raw: string) => {
  const trimmed = raw.trim()
  if (!trimmed.startsWith('[') && !trimmed.startsWith('{')) return trimmed
  try {
    const parsed = JSON.parse(trimmed)
    const items = Array.isArray(parsed) ? parsed : [parsed]
    for (const item of items) {
      if (item && typeof item === 'object' && typeof item.name === 'string' && item.name.trim()) {
        return item.name.trim()
      }
    }
    if (Array.isArray(parsed)) return `${parsed.length} 项`
  } catch {
    const match = trimmed.match(/"name"\s*:\s*"([^"]+)"/)
    if (match?.[1]?.trim()) return match[1].trim()
  }
  return '已获取（详情见原始配置）'
}

const formatSummaryChips = (
  tool: string | undefined,
  summary: Record<string, string>,
): SummaryChip[] =>
  Object.entries(summary).map(([key, rawVal]) => {
    const val = String(rawVal ?? '').trim()
    let label = key
    let value = val
    let tone: Tone = 'neutral'
    let wide = LONG_PROSE_KEYS.has(key) || val.length > 26

    if (tool === 'cpms_order_detail' && key === '状态' && Object.hasOwn(ORDER_DETAIL_STATUS_LABELS, val)) {
      label = '订单状态'
      value = ORDER_DETAIL_STATUS_LABELS[val]
      tone = val === '2' || val === '5' ? 'warning' : val === '1' ? 'success' : 'accent'
      wide = false
    } else if (key === '费率模板') {
      value = cleanFeeTemplateValue(val)
      wide = value.length > 26
    } else if (key === '拒绝') {
      label = '拒绝原因'
      value = operatorReasonLabel(val)
      tone = 'danger'
      wide = true
    } else if (key === '截断') {
      value = val === 'true' ? '已截断' : val === 'false' ? '未截断' : val
      tone = val === 'true' ? 'warning' : 'neutral'
      wide = false
    } else if (key === '时序完整') {
      value = val === 'true' ? '完整' : val === 'false' ? '不完整' : val
      tone = val === 'false' ? 'warning' : val === 'true' ? 'success' : 'neutral'
      wide = false
    } else if (key === '超限') {
      value = val === 'true' ? '已超限' : val === 'false' ? '正常' : val
      tone = val === 'true' ? 'warning' : 'neutral'
      wide = false
    } else if (key === '核算') {
      tone = val === '一致' ? 'success' : 'warning'
      wide = false
    } else if (val === 'true' || val === 'false') {
      value = val === 'true' ? '是' : '否'
      wide = false
    } else if (key === '电量' && NUMERIC_RE.test(val)) {
      value = `${val} kWh`
    } else if ((key === '平均功率' || key === '功率') && NUMERIC_RE.test(val)) {
      value = `${val} kW`
    } else if (
      (key === '记录数' || key === '样本数' || key === '返回') &&
      NUMERIC_RE.test(val)
    ) {
      value = `${val} 条`
      if (key === '样本数' && Number(val) === 0) tone = 'warning'
    } else if (key === '站点数' && NUMERIC_RE.test(val)) {
      value = `${val} 个`
    }

    return { key, label, value, rawValue: val, tone, wide }
  })

type TimelineItem = {
  id: string
  phase: string
  at?: string | null
  elapsedMs: number
  durationMs: number | null
  title: string
  badgeText: string
  tone: Tone
  subtitle?: string
  tool?: string
  summary?: Record<string, string> | null
}

const buildTimelineItems = (
  run: OperatorRunRecord,
  toolTitles?: Record<string, string>,
): TimelineItem[] => {
  const rawTrace = Array.isArray(run.trace) ? run.trace : []
  if (!rawTrace.length) return []

  // ADR-0251：tool_summaries 按工具名覆盖保存，只挂到该工具最后一次完成事件下。
  const lastToolCompletedIndex = new Map<string, number>()
  rawTrace.forEach((event, index) => {
    if (event.phase === 'tool' && event.status && event.status !== 'running') {
      lastToolCompletedIndex.set(event.tool || '', index)
    }
  })

  // 合并同一工具/复核紧邻的 running + 完成事件，避免页面行数翻倍。
  const skipIndices = new Set<number>()
  rawTrace.forEach((event, index) => {
    if (event.status !== 'running') return
    if (event.phase === 'tool') {
      for (let j = index + 1; j < rawTrace.length; j += 1) {
        const next = rawTrace[j]
        if (next.phase === 'tool' && next.tool === event.tool) {
          if (next.status && next.status !== 'running') skipIndices.add(index)
          break
        }
      }
    } else if (event.phase === 'review') {
      for (let j = index + 1; j < rawTrace.length; j += 1) {
        const next = rawTrace[j]
        if (next.phase === 'review') {
          if (next.status && next.status !== 'running') skipIndices.add(index)
          break
        }
      }
    }
  })

  const items: TimelineItem[] = []
  let callNo = 0
  let lastToolElapsedMs: number | null = null
  let reviewAfterLastTool = false

  rawTrace.forEach((event, index) => {
    if (skipIndices.has(index)) return
    const id = `${event.phase}:${event.tool || ''}:${event.status || ''}:${event.elapsed_ms}:${index}`
    const at = event.at || null
    const durationMs = typeof event.duration_ms === 'number' ? event.duration_ms : null

    if (event.phase === 'dispatch') {
      const detail = event.detail
      let title = '任务派发'
      let badgeText = detail ? detailText(detail) : '已派发'
      let tone: Tone = 'accent'
      if (run.source === 'periodic_report') {
        if (detail === 'queued') {
          title = '周期报告任务入队'
          badgeText = '排队中'
          tone = 'neutral'
        } else if (detail === 'running') {
          title = '开始生成周期报告'
          badgeText = '执行中'
          tone = 'accent'
        }
      }
      items.push({ id, phase: event.phase, at, elapsedMs: event.elapsed_ms, durationMs, title, badgeText, tone })
      return
    }

    if (event.phase === 'issued') {
      items.push({
        id,
        phase: event.phase,
        at,
        elapsedMs: event.elapsed_ms,
        durationMs,
        title: '启动智能体诊断',
        badgeText: event.status === 'running' ? '已启动' : labels[event.status || ''] || '已签发',
        tone: 'accent',
        subtitle: event.detail ? detailText(event.detail) : undefined,
      })
      return
    }

    if (event.phase === 'tool') {
      const name = operatorToolName(event.tool, toolTitles)
      if (event.status === 'running') {
        items.push({
          id,
          phase: event.phase,
          at,
          elapsedMs: event.elapsed_ms,
          durationMs: null,
          title: `调用 ${name}`,
          badgeText: '执行中…',
          tone: 'accent',
          tool: event.tool,
        })
        return
      }
      callNo += 1
      lastToolElapsedMs = event.elapsed_ms
      reviewAfterLastTool = false
      const isRefused = event.status === 'refused'
      const isFailed = event.status === 'failed'
      const badgeText = isRefused
        ? event.detail
          ? detailText(event.detail)
          : '被拒绝'
        : labels[event.status || ''] || event.status || '成功'
      const tone: Tone = isRefused ? 'warning' : isFailed ? 'danger' : 'success'
      const summary =
        lastToolCompletedIndex.get(event.tool || '') === index
          ? run.tool_summaries?.[event.tool || ''] || null
          : null
      items.push({
        id,
        phase: event.phase,
        at,
        elapsedMs: event.elapsed_ms,
        durationMs,
        title: `第 ${callNo} 步 · ${name}`,
        badgeText,
        tone,
        tool: event.tool,
        summary,
      })
      return
    }

    if (event.phase === 'review') {
      if (lastToolElapsedMs !== null) reviewAfterLastTool = true
      if (event.status === 'running') {
        items.push({
          id,
          phase: event.phase,
          at,
          elapsedMs: event.elapsed_ms,
          durationMs: null,
          title: '事实一致性复核',
          badgeText: '复核中…',
          tone: 'accent',
        })
        return
      }
      const isObservation = event.status === 'succeeded' && Boolean(event.detail && event.detail !== 'allowed')
      const isRefused = event.status === 'refused' || event.status === 'failed'
      const badgeText = event.detail ? detailText(event.detail) : '复核通过'
      items.push({
        id,
        phase: event.phase,
        at,
        elapsedMs: event.elapsed_ms,
        durationMs,
        title: isObservation ? '事实复核观察' : '事实一致性复核',
        badgeText,
        tone: isRefused ? 'danger' : isObservation ? 'warning' : 'success',
      })
      return
    }

    if (event.phase === 'resample') {
      items.push({
        id,
        phase: event.phase,
        at,
        elapsedMs: event.elapsed_ms,
        durationMs,
        title: '重新生成回答',
        badgeText: event.detail ? detailText(event.detail) : '重试中',
        tone: 'warning',
      })
      return
    }

    if (event.phase === 'completed') {
      const postToolGapMs =
        lastToolElapsedMs !== null && event.elapsed_ms > lastToolElapsedMs + 500
          ? event.elapsed_ms - lastToolElapsedMs
          : null
      const subtitleParts: string[] = []
      if (postToolGapMs !== null) {
        subtitleParts.push(
          `${reviewAfterLastTool ? '末次工具后分析、复核与生成耗时' : '末次工具后模型分析与生成耗时'} ${formatDuration(postToolGapMs)}`,
        )
      }
      if (event.detail && event.detail !== 'native-edge-relay') {
        subtitleParts.push(detailText(event.detail))
      }
      const isEvidenceOnly = run.delivery_mode === 'evidence_only'
      items.push({
        id,
        phase: event.phase,
        at,
        elapsedMs: event.elapsed_ms,
        durationMs,
        title:
          run.source === 'periodic_report'
            ? '周期报告生成完成'
            : isEvidenceOnly
              ? '仅交付证据（诊断未完成）'
              : '诊断完成并交付',
        badgeText: isEvidenceOnly ? '仅交付证据' : '完成',
        tone: isEvidenceOnly ? 'warning' : 'success',
        subtitle: subtitleParts.join(' · ') || undefined,
      })
      return
    }

    if (event.phase === 'failed' || event.phase === 'cancelled' || event.phase === 'expired') {
      const titleMap: Record<string, string> = {
        failed: '运行失败',
        cancelled: '运行已取消',
        expired: '运行已过期',
      }
      items.push({
        id,
        phase: event.phase,
        at,
        elapsedMs: event.elapsed_ms,
        durationMs,
        title: titleMap[event.phase] || event.phase,
        badgeText: event.detail ? detailText(event.detail) : labels[event.phase] || event.phase,
        tone: event.phase === 'failed' ? 'danger' : 'neutral',
      })
      return
    }

    items.push({
      id,
      phase: event.phase,
      at,
      elapsedMs: event.elapsed_ms,
      durationMs,
      title: `${labels[event.phase] || event.phase}${event.tool ? ` ${operatorToolName(event.tool, toolTitles)}` : ''}`,
      badgeText: event.detail
        ? detailText(event.detail)
        : labels[event.status || ''] || event.status || '记录',
      tone: 'neutral',
    })
  })

  return items
}

type BreakdownModel = {
  kind: 'exact' | 'milestone' | 'periodic'
  segments: { label: string; ms: number; colorClass: string }[]
  totalMs: number
  note?: string
}

const buildDurationBreakdown = (run: OperatorRunRecord): BreakdownModel | null => {
  const totalMs = run.elapsed_ms
  if (totalMs === null || totalMs === undefined || totalMs <= 0) return null

  if (run.source === 'periodic_report') {
    const createdMs = parseTimestampMs(run.created_at)
    const claimedMs = parseTimestampMs(run.claimed_at)
    const completedMs = parseTimestampMs(run.completed_at)
    if (createdMs !== null && claimedMs !== null && completedMs !== null && completedMs >= createdMs) {
      const queueMs = Math.max(0, claimedMs - createdMs)
      const execMs = Math.max(0, completedMs - claimedMs)
      const sum = queueMs + execMs
      if (sum > 0) {
        return {
          kind: 'periodic',
          totalMs: sum,
          segments: [
            ...(queueMs > 0
              ? [{ label: '排队等待', ms: queueMs, colorClass: 'bg-text-tertiary/60' }]
              : []),
            { label: '报告生成', ms: execMs, colorClass: 'bg-state-accent-solid' },
          ],
        }
      }
    }
    return null
  }

  const trace = Array.isArray(run.trace) ? run.trace : []
  const completedTools = trace.filter(
    (e) => e.phase === 'tool' && e.status && e.status !== 'running',
  )
  if (!completedTools.length) return null

  const allMeasured = completedTools.every((e) => typeof e.duration_ms === 'number')
  if (allMeasured) {
    const toolMs = Math.min(
      totalMs,
      completedTools.reduce((sum, e) => sum + (e.duration_ms || 0), 0),
    )
    const reviewMs = Math.min(
      Math.max(0, totalMs - toolMs),
      trace
        .filter((e) => e.phase === 'review' && typeof e.duration_ms === 'number')
        .reduce((sum, e) => sum + (e.duration_ms || 0), 0),
    )
    const modelAndScheduleMs = Math.max(0, totalMs - toolMs - reviewMs)
    return {
      kind: 'exact',
      totalMs,
      segments: [
        ...(toolMs > 0 ? [{ label: '工具取证', ms: toolMs, colorClass: 'bg-state-accent-solid' }] : []),
        ...(reviewMs > 0 ? [{ label: '事实复核', ms: reviewMs, colorClass: 'bg-text-warning' }] : []),
        ...(modelAndScheduleMs > 0
          ? [{ label: '模型推理与调度', ms: modelAndScheduleMs, colorClass: 'bg-text-success/80' }]
          : []),
      ],
    }
  }

  // 历史记录未采集单步 duration_ms 时严守 ADR-0242：不估算单步耗时，仅按累计里程碑展示前后两段跨度。
  const lastToolElapsed = Math.min(totalMs, completedTools[completedTools.length - 1].elapsed_ms || 0)
  const postToolMs = Math.max(0, totalMs - lastToolElapsed)
  if (lastToolElapsed <= 0 && postToolMs <= 0) return null
  return {
    kind: 'milestone',
    totalMs,
    segments: [
      ...(lastToolElapsed > 0
        ? [{ label: '取证阶段跨度（含调度与工具）', ms: lastToolElapsed, colorClass: 'bg-state-accent-solid' }]
        : []),
      ...(postToolMs > 0
        ? [{ label: '末次工具后分析与生成', ms: postToolMs, colorClass: 'bg-text-success/80' }]
        : []),
    ],
    note: '历史记录未采集单步工具耗时，以上按累计里程碑展示阶段跨度。',
  }
}

function CopyButton({ value, label }: { value: string; label: string }) {
  const [copied, setCopied] = useState(false)
  const timerRef = useRef<number | null>(null)
  useEffect(
    () => () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current)
    },
    [],
  )
  const handleCopy = () => {
    const writer = typeof navigator !== 'undefined' ? navigator.clipboard?.writeText : undefined
    if (!writer) return
    writer
      .call(navigator.clipboard, value)
      .then(() => {
        setCopied(true)
        if (timerRef.current !== null) window.clearTimeout(timerRef.current)
        timerRef.current = window.setTimeout(() => setCopied(false), 1600)
      })
      .catch(() => {})
  }
  return (
    <button
      type="button"
      onClick={handleCopy}
      aria-label={label}
      className="inline-flex cursor-pointer items-center gap-1 rounded-md px-1.5 py-0.5 system-xs-medium text-text-tertiary transition-colors hover:bg-state-base-hover hover:text-text-primary"
    >
      <span aria-hidden="true" className={copied ? 'i-ri-check-line size-3 text-text-success' : 'i-ri-file-copy-line size-3'} />
      <span>{copied ? '已复制' : '复制'}</span>
    </button>
  )
}

function RunDetailView({
  run,
  toolTitles,
}: {
  run: OperatorRunRecord
  toolTitles?: Record<string, string>
}) {
  const isPeriodic = run.source === 'periodic_report'
  const trace = Array.isArray(run.trace) ? run.trace : []
  const resamples = trace.filter((e) => e.phase === 'resample').length
  const toolCallCount = trace.filter(
    (e) => e.phase === 'tool' && e.status && e.status !== 'running',
  ).length
  const timeline = useMemo(() => buildTimelineItems(run, toolTitles), [run, toolTitles])
  const breakdown = useMemo(() => buildDurationBreakdown(run), [run])

  const tone = runTone(run)
  const toneStyle = toneClasses[tone]

  const nodeMismatch = Boolean(
    !isPeriodic &&
      run.expected_node_id &&
      run.actual_node_id &&
      run.expected_node_id !== run.actual_node_id,
  )
  const versionGapWarning = Boolean(
    !isPeriodic && !run.agent_version && (run.agent_version_gap || run.agent_version_observed),
  )

  const alerts: { tone: Tone; title: string; detail?: string }[] = []
  if (run.reason) {
    alerts.push({
      tone: run.state === 'failed' || run.state === 'refused' ? 'danger' : 'warning',
      title: `终态原因：${operatorReasonLabel(run.reason)}`,
      detail: run.reason,
    })
  }
  if (run.review_reason && run.review_reason !== 'allowed') {
    alerts.push({
      tone: run.delivery_mode === 'diagnosis' ? 'warning' : 'danger',
      // ADR-0252：verdict 只观察不拦截——答复已交付时是复核记录，不是未完成原因
      title: `${
        run.delivery_mode === 'diagnosis' ? '复核观察（答复已交付）' : '诊断未完成原因'
      }：${operatorReasonLabel(run.review_reason)}`,
    })
  }
  if (nodeMismatch) {
    alerts.push({
      tone: 'warning',
      title: `执行节点不一致：预期 ${run.expected_node_id}，实际 ${run.actual_node_id}`,
    })
  }
  if (versionGapWarning) {
    alerts.push({
      tone: 'warning',
      title: `智能体版本未核对一致：${operatorReasonLabel(run.agent_version_gap)}`,
    })
  }

  return (
    <LiquidGlassSurface
      variant="elevated"
      className="flex flex-col gap-4 rounded-2xl p-5 sm:p-6"
    >
      {/* ① 结论与业务摘要卡 */}
      <div className="aiops-glass-card flex flex-col gap-3 rounded-xl p-4 sm:p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="sr-only">运行详情</h3>
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold ${toneStyle.badge}`}
            >
              <span aria-hidden="true" className={`size-1.5 rounded-full ${toneStyle.dot}`} />
              {stateLabel(run)}
            </span>
            <span className="inline-flex items-center rounded-full bg-background-section-burn px-2.5 py-0.5 text-xs font-medium text-text-secondary">
              {runKindLabel(run)}
            </span>
            {run.result_expired && (
              <span className="inline-flex items-center rounded-full bg-background-section-burn/80 px-2 py-0.5 text-[11px] text-text-tertiary">
                业务结果已过期 · 仅保留运行轨迹
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-3 text-xs text-text-secondary tabular-nums">
            <time
              dateTime={run.created_at}
              title={`开始时间（UTC）：${run.created_at}`}
              className="font-mono"
            >
              {formatLocalDateTime(run.created_at)}
            </time>
            <span className="font-semibold text-text-primary">
              总耗时{' '}
              {formatDuration(
                breakdown?.kind === 'periodic' ? breakdown.totalMs : run.elapsed_ms,
              )}
            </span>
          </div>
        </div>

        <p className="text-base leading-relaxed font-semibold text-text-primary">
          <QuestionText text={run.question} />
        </p>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-t border-divider-subtle/70 pt-2.5 system-xs-regular text-text-secondary">
          {isPeriodic ? (
            <>
              <span>来源：{labels.periodic_report}</span>
              {run.language && <span>语言：{run.language}</span>}
            </>
          ) : (
            <>
              <span className="inline-flex items-center gap-1">
                <span>订单号：</span>
                {run.order_no ? (
                  <>
                    <code className="rounded bg-background-section-burn px-1.5 py-0.5 font-mono text-xs text-text-primary">
                      {run.order_no}
                    </code>
                    <CopyButton value={run.order_no} label="复制订单号" />
                  </>
                ) : (
                  <span className="text-text-tertiary">未绑定</span>
                )}
              </span>
              <span>工具调用：{toolCallCount} 次</span>
              {(run.history_run_count ?? 0) > 0 && (
                <span>历史上下文：{run.history_run_count} 轮</span>
              )}
              {resamples > 0 && <span>重新生成：{resamples} 次</span>}
              {run.environment && <span>环境：{run.environment}</span>}
            </>
          )}
        </div>

        {alerts.length > 0 && (
          <div className="space-y-2 pt-1">
            {alerts.map((alert, idx) => (
              <div
                key={idx}
                className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 system-xs-medium ${toneClasses[alert.tone].panel}`}
              >
                <span>{alert.title}</span>
                {alert.detail && (
                  <code className="rounded bg-black/5 px-1.5 py-0.5 font-mono text-[11px] opacity-80">
                    {alert.detail}
                  </code>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* ② 耗时构成条 */}
      {breakdown && breakdown.segments.length > 0 && (
        <div className="aiops-glass-card flex flex-col gap-2.5 rounded-xl p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h4 className="system-xs-semibold text-text-primary">耗时构成</h4>
            <span className="system-xs-regular text-text-tertiary tabular-nums">
              {breakdown.kind === 'periodic' ? '端到端总计（含排队）' : '总计'}{' '}
              {formatDuration(breakdown.totalMs)}
            </span>
          </div>
          <div
            role="img"
            aria-label={`耗时构成：${breakdown.segments
              .map((s) => `${s.label} ${formatDuration(s.ms)}`)
              .join('，')}`}
            className="flex h-2.5 w-full overflow-hidden rounded-full bg-background-section-burn"
          >
            {breakdown.segments.map((seg) => {
              const rawPct = Math.round((seg.ms / breakdown.totalMs) * 100)
              const widthPct = Math.max(2, rawPct)
              return (
                <div
                  key={seg.label}
                  style={{ width: `${widthPct}%` }}
                  title={`${seg.label}：${formatDuration(seg.ms)}（${rawPct}%）`}
                  className={`${seg.colorClass} h-full transition-all first:rounded-l-full last:rounded-r-full`}
                />
              )
            })}
          </div>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 system-xs-regular text-text-secondary">
            {breakdown.segments.map((seg) => {
              const pct = Math.round((seg.ms / breakdown.totalMs) * 100)
              return (
                <span key={seg.label} className="inline-flex items-center gap-1.5 tabular-nums">
                  <span aria-hidden="true" className={`size-2 rounded-full ${seg.colorClass}`} />
                  <span>{seg.label}</span>
                  <span className="font-mono text-text-primary">{formatDuration(seg.ms)}</span>
                  <span className="text-text-tertiary">({pct}%)</span>
                </span>
              )
            })}
          </div>
          {breakdown.note && (
            <p className="text-[11px] text-text-tertiary">{breakdown.note}</p>
          )}
        </div>
      )}

      {/* ③ 核心区：可读步骤时间线 */}
      <div className="aiops-glass-card flex flex-col gap-3 rounded-xl p-4 sm:p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h4 className="system-sm-semibold text-text-primary">
            {isPeriodic ? '执行进度记录' : '执行步骤与业务发现'}
          </h4>
          {timeline.length > 0 && (
            <span className="system-xs-regular text-text-tertiary">
              共 {timeline.length} 个阶段 · 左侧为距启动的相对耗时
            </span>
          )}
        </div>

        {!timeline.length ? (
          <p className="system-xs-regular text-text-tertiary">阶段耗时未采集</p>
        ) : (
          <ol className="space-y-3">
            {timeline.map((item) => {
              const itemTone = toneClasses[item.tone]
              const chips = item.summary ? formatSummaryChips(item.tool, item.summary) : []
              const compactChips = chips.filter((c) => !c.wide)
              const wideChips = chips.filter((c) => c.wide)
              return (
                <li
                  key={item.id}
                  className="grid grid-cols-[64px_minmax(0,1fr)] items-start gap-3"
                >
                  <span
                    title={
                      item.at
                        ? `本地时间：${formatLocalDateTime(item.at)}｜UTC：${item.at}`
                        : `累计耗时：${formatDuration(item.elapsedMs)}`
                    }
                    className="pt-1 text-right font-mono text-[11px] text-text-tertiary tabular-nums"
                  >
                    {formatOffset(item.elapsedMs)}
                  </span>

                  <div className="relative border-l-2 border-divider-subtle pl-4 pb-1">
                    <span
                      aria-hidden="true"
                      className={`absolute top-1.5 -left-[5px] size-2 rounded-full ring-2 ring-components-panel-bg ${itemTone.dot}`}
                    />
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="system-xs-semibold text-text-primary">{item.title}</span>
                        <span
                          className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${itemTone.badge}`}
                        >
                          {item.badgeText}
                        </span>
                      </div>
                      {item.phase === 'tool' || item.phase === 'review' ? (
                        <span className="font-mono text-[11px] text-text-tertiary tabular-nums">
                          {item.durationMs !== null
                            ? `耗时 ${formatDuration(item.durationMs)}`
                            : item.badgeText.endsWith('…')
                              ? '进行中'
                              : '单步耗时未采集'}
                        </span>
                      ) : item.at ? (
                        <span
                          title={`UTC：${item.at}`}
                          className="font-mono text-[11px] text-text-tertiary tabular-nums"
                        >
                          {formatLocalDateTime(item.at, { compact: true })}
                        </span>
                      ) : null}
                    </div>

                    {item.subtitle && (
                      <p className="mt-1 system-xs-regular text-text-secondary">{item.subtitle}</p>
                    )}

                    {chips.length > 0 && (
                      <div className="mt-2 space-y-1.5 rounded-lg bg-background-section-burn/65 p-2.5">
                        {compactChips.length > 0 && (
                          <div className="flex flex-wrap gap-1.5">
                            {compactChips.map((chip) => (
                              <span
                                key={chip.key}
                                title={`${chip.key}=${chip.rawValue}`}
                                className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs ${
                                  chip.tone === 'neutral'
                                    ? 'bg-components-panel-bg/85 text-text-primary'
                                    : toneClasses[chip.tone].badge
                                }`}
                              >
                                <span className="text-[11px] opacity-75">{chip.label}</span>
                                <span className="font-medium tabular-nums">{chip.value}</span>
                              </span>
                            ))}
                          </div>
                        )}
                        {wideChips.length > 0 && (
                          <div className="space-y-1 text-xs text-text-secondary">
                            {wideChips.map((chip) => (
                              <p
                                key={chip.key}
                                title={`${chip.key}=${chip.rawValue}`}
                                className="leading-relaxed break-words"
                              >
                                <span className="font-medium text-text-primary">{chip.label}：</span>
                                <span
                                  className={
                                    chip.tone === 'danger'
                                      ? 'text-text-destructive'
                                      : chip.tone === 'warning'
                                        ? 'text-text-warning'
                                        : undefined
                                  }
                                >
                                  {chip.value}
                                </span>
                              </p>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </li>
              )
            })}
          </ol>
        )}
      </div>

      {/* ④ 折叠抽屉：技术元数据与核对信息（默认收起，不干扰日常排障） */}
      <details className="aiops-glass-card group rounded-xl p-4">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2 system-xs-semibold text-text-secondary select-none hover:text-text-primary">
          <span className="inline-flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className="i-ri-arrow-right-s-line size-4 transition-transform group-open:rotate-90"
            />
            <span>技术元数据与核对信息</span>
          </span>
          <span className="font-mono text-[11px] font-normal text-text-tertiary">
            {shortenHash(run.run_id)}
            {!isPeriodic && run.gateway_version ? ` · Gateway ${run.gateway_version}` : ''}
          </span>
        </summary>

        <div className="mt-3 grid gap-3 border-t border-divider-subtle/70 pt-3 system-xs-regular text-text-secondary md:grid-cols-2">
          <dl className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <dt className="text-text-tertiary">运行 ID：</dt>
              <dd className="inline-flex items-center gap-1 font-mono text-[11px] text-text-primary">
                <span className="break-all">{run.run_id}</span>
                <CopyButton value={run.run_id} label="复制运行 ID" />
              </dd>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <dt className="text-text-tertiary">QA 引用：</dt>
              <dd className="font-mono text-[11px] text-text-primary">{run.qa_id || '未关联'}</dd>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <dt className="text-text-tertiary">执行来源：</dt>
              <dd className="text-text-primary">
                {sourceLabel(run.source)}
                {run.node_build ? `（${run.node_build}）` : ''}
                {run.trial ? ' · 试用' : ''}
              </dd>
            </div>
            {!isPeriodic && (
              <>
                <div className="flex flex-wrap items-center gap-1.5">
                  <dt className="text-text-tertiary">执行节点：</dt>
                  <dd className="font-mono text-[11px] text-text-primary">
                    {run.expected_node_id || '未记录'} → {run.actual_node_id || '未回报'}
                    {nodeMismatch ? '（不一致）' : ''}
                  </dd>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <dt className="text-text-tertiary">环境 / 语言：</dt>
                  <dd className="text-text-primary">
                    {run.environment || '未记录'} / {run.language || '未记录'}
                  </dd>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <dt className="text-text-tertiary">智能体版本：</dt>
                  <dd className="inline-flex flex-wrap items-center gap-1 font-mono text-[11px] text-text-primary">
                    <span title={run.agent_version || run.agent_version_observed || ''}>
                      {run.agent_version
                        ? `${shortenHash(run.agent_version)}（核对一致）`
                        : `${shortenHash(run.agent_version_observed)}（${operatorReasonLabel(run.agent_version_gap)}）`}
                    </span>
                    {(run.agent_version || run.agent_version_observed) && (
                      <CopyButton
                        value={run.agent_version || run.agent_version_observed || ''}
                        label="复制版本摘要"
                      />
                    )}
                  </dd>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <dt className="text-text-tertiary">Gateway：</dt>
                  <dd className="font-mono text-[11px] text-text-primary">
                    {run.gateway_version || '未记录'}
                  </dd>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <dt className="text-text-tertiary">结果指纹：</dt>
                  <dd className="font-mono text-[11px] text-text-primary">
                    {run.result_sha256 ? run.result_sha256.slice(0, 16) : '无'}
                  </dd>
                </div>
                <div className="flex flex-wrap items-start gap-1.5">
                  <dt className="shrink-0 text-text-tertiary">证据工具：</dt>
                  <dd className="text-text-primary">
                    {run.evidence_tools?.length
                      ? run.evidence_tools.map((t) => operatorToolName(t, toolTitles)).join('、')
                      : '无'}
                  </dd>
                </div>
              </>
            )}
          </dl>

          <dl className="space-y-1.5 font-mono text-[11px]">
            {run.created_at && (
              <div>
                <dt className="inline text-text-tertiary">开始时间（UTC）：</dt>
                <dd className="inline text-text-primary">{run.created_at}</dd>
              </div>
            )}
            {run.claimed_at && (
              <div>
                <dt className="inline text-text-tertiary">领取时间（UTC）：</dt>
                <dd className="inline text-text-primary">{run.claimed_at}</dd>
              </div>
            )}
            {run.completed_at && (
              <div>
                <dt className="inline text-text-tertiary">完成时间（UTC）：</dt>
                <dd className="inline text-text-primary">{run.completed_at}</dd>
              </div>
            )}
            {run.expires_at && (
              <div>
                <dt className="inline text-text-tertiary">过期时间（UTC）：</dt>
                <dd className="inline text-text-primary">{run.expires_at}</dd>
              </div>
            )}
          </dl>
        </div>
      </details>
    </LiquidGlassSurface>
  )
}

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
  const distinctTenantId = Boolean(
    normalizedTenantName && normalizedTenantId && normalizedTenantName !== normalizedTenantId,
  )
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
                ? `平台排障视图：${tenantDisplay ? `仅只读展示 ${tenantDisplay} ` : '只读展示当前授权租户'}在此智能体下的脱敏运行轨迹（不含模型答复原文与业务证据明文）。耗时截至最后已采集阶段，时间默认按本地时区显示。`
                : '仅显示本人在当前应用、当前权限范围内的运行记录。耗时截至最后已采集阶段，时间默认按本地时区显示。'}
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
                    <th
                      className="px-2.5 py-2.5 whitespace-nowrap"
                      title="默认按浏览器本地时间显示，悬停单元格查看完整 UTC"
                    >
                      开始时间
                    </th>
                    <th className="px-2.5 py-2.5">问题</th>
                    <th className="px-2.5 py-2.5 whitespace-nowrap">订单号</th>
                    <th className="px-2.5 py-2.5 whitespace-nowrap">状态</th>
                    <th className="px-2.5 py-2.5 whitespace-nowrap">耗时</th>
                    <th className="px-2.5 py-2.5 text-right whitespace-nowrap">详情</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-divider-subtle/70">
                  {result.items.map((run) => {
                    const style = toneClasses[runTone(run)]
                    return (
                      <tr key={run.run_id} className="transition-colors hover:bg-state-base-hover/60">
                        {showTenantAttribution && (
                          <td className="max-w-[144px] px-2.5 py-2.5" title={tenantDisplay}>
                            <div className="truncate text-xs font-medium text-text-primary">
                              {normalizedTenantName || normalizedTenantId}
                            </div>
                            {distinctTenantId && (
                              <div className="truncate font-mono text-[11px] text-text-tertiary">
                                {normalizedTenantId}
                              </div>
                            )}
                          </td>
                        )}
                        <td
                          title={run.created_at}
                          className="px-2.5 py-2.5 font-mono text-xs whitespace-nowrap text-text-secondary tabular-nums"
                        >
                          {formatLocalDateTime(run.created_at)}
                        </td>
                        <td
                          className={`${showTenantAttribution ? 'w-[200px] max-w-[200px]' : 'w-[240px] max-w-[240px]'} truncate px-2.5 py-2.5 text-text-primary`}
                          title={run.question || ''}
                        >
                          <div className="flex items-center gap-1.5">
                            {run.source === 'periodic_report' && (
                              <span className="shrink-0 rounded bg-background-section-burn px-1.5 py-0.5 text-[10px] font-medium text-text-secondary">
                                周期报告
                              </span>
                            )}
                            {run.trial && (
                              <span className="shrink-0 rounded bg-components-badge-bg-blue-light-soft px-1.5 py-0.5 text-[10px] font-medium text-text-accent">
                                试用
                              </span>
                            )}
                            <span className="block min-w-0 flex-1 truncate [contain:inline-size]">
                              {briefQuestion(run.question, showTenantAttribution ? 18 : 22)}
                            </span>
                          </div>
                        </td>
                        <td className="px-2.5 py-2.5 whitespace-nowrap">
                          {run.order_no ? (
                            <span className="inline-flex rounded-md bg-background-section-burn/75 px-2 py-0.5 font-mono text-xs text-text-secondary">
                              {run.order_no}
                            </span>
                          ) : (
                            <span className="text-xs text-text-tertiary">
                              {run.source === 'periodic_report' ? '—' : '未绑定'}
                            </span>
                          )}
                        </td>
                        <td className="px-2.5 py-2.5 whitespace-nowrap">
                          <span
                            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ${style.badge}`}
                          >
                            <span aria-hidden="true" className={`size-1.5 rounded-full ${style.dot}`} />
                            {stateLabel(run)}
                            {run.result_expired && '（已过期）'}
                          </span>
                        </td>
                        <td className="px-2.5 py-2.5 font-mono text-xs whitespace-nowrap text-text-tertiary tabular-nums">
                          {formatDuration(run.elapsed_ms)}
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
                    )
                  })}
                </tbody>
              </table>
            </div>
            {!result.items.length && (
              <p className="px-4 py-8 text-center system-sm-regular text-text-tertiary">
                {isTenantAdminView
                  ? `${tenantDisplay || '当前租户'}在此智能体下暂无运行记录。`
                  : '当前没有可见运行记录'}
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
        result.items.map((run) => (
          <RunDetailView key={run.run_id} run={run} toolTitles={toolTitles} />
        ))}
    </section>
  )
}

export default OperatorRunLogs
