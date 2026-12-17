import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { manage } from '../lib/manage'
import { Button } from './ui/button'
import { Chip, type ChipTone } from './ui/chip'
import { SegmentedControl, SegmentedOption } from './ui/segmented-control'
import { Surface } from './ui/surface'

export type OperatorRunEvent = {
  phase: string
  at?: string | null
  elapsed_ms: number
  duration_ms?: number
  tool?: string
  status?: string
  detail?: string
}

export type OperatorRunStepDetail = {
  index: number
  tool: string
  status: string
  arguments?: Record<string, unknown>
  refusal?: { code: string; message?: string } | null
  data?: unknown
  truncated?: boolean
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
  step_details?: OperatorRunStepDetail[] | null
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

const SETTLEMENT_STATE_LABELS: Record<string, string> = {
  ready: '已就绪',
  unpaid_mall_order: '商城未支付',
  not_synced: '未同步商城',
}

const SETTLEMENT_EFFECTIVE_MODE_LABELS: Record<string, string> = {
  '0': '电费单独结算',
  '1': '整笔订单跟随',
  '2': '电费跟随服务费结算',
}

const ASSOCIATION_LABELS: Record<string, string> = {
  device_window_candidate: '设备时间窗候选',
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

const TONE_TO_CHIP: Record<Tone, ChipTone> = {
  success: 'success',
  warning: 'warning',
  danger: 'error',
  accent: 'primary',
  neutral: 'neutral',
}

const toneClasses: Record<
  Tone,
  { badge: string; dot: string; panel: string; node: string; icon: string }
> = {
  success: {
    badge: 'bg-md-success-container text-md-on-success-container',
    dot: 'bg-md-success',
    panel: 'bg-md-success-container text-md-on-success-container',
    node: 'bg-md-success-container text-md-on-success-container',
    icon: 'i-ri-check-line',
  },
  warning: {
    badge: 'bg-md-warning-container text-md-on-warning-container',
    dot: 'bg-md-warning',
    panel: 'bg-md-warning-container text-md-on-warning-container',
    node: 'bg-md-warning-container text-md-on-warning-container',
    icon: 'i-ri-error-warning-line',
  },
  danger: {
    badge: 'bg-md-error-container text-md-on-error-container',
    dot: 'bg-md-error',
    panel: 'bg-md-error-container text-md-on-error-container',
    node: 'bg-md-error-container text-md-on-error-container',
    icon: 'i-ri-close-circle-line',
  },
  accent: {
    badge: 'bg-md-primary-container text-md-on-primary-container',
    dot: 'bg-md-primary',
    panel: 'bg-md-primary-container text-md-on-primary-container',
    node: 'bg-md-primary-container text-md-on-primary-container',
    icon: 'i-ri-play-circle-line',
  },
  neutral: {
    badge: 'bg-md-surface-container-high text-md-on-surface-variant',
    dot: 'bg-md-outline',
    panel: 'bg-md-surface-container text-md-on-surface-variant',
    node: 'bg-md-surface-container-high text-md-on-surface-variant',
    icon: 'i-ri-record-circle-line',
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

const briefQuestion = (text: string | null | undefined, limit = 60) => {
  if (!text) return '—'
  const clean = text.replace(REDACTED_TOKEN_RE, '[已脱敏单号]')
  return clean.length > limit ? `${clean.slice(0, limit)}…` : clean
}

function HighlightText({ text, query }: { text: string; query: string }) {
  const needle = query.trim()
  if (!needle) return <>{text}</>
  const lowered = text.toLowerCase()
  const needleLower = needle.toLowerCase()
  const parts: { chunk: string; match: boolean }[] = []
  let cursor = 0
  while (cursor < text.length) {
    const idx = lowered.indexOf(needleLower, cursor)
    if (idx === -1) {
      parts.push({ chunk: text.slice(cursor), match: false })
      break
    }
    if (idx > cursor) parts.push({ chunk: text.slice(cursor, idx), match: false })
    parts.push({ chunk: text.slice(idx, idx + needle.length), match: true })
    cursor = idx + needle.length
  }
  return (
    <>
      {parts.map((part, idx) =>
        part.match ? (
          <mark
            key={idx}
            className="rounded-[4px] bg-md-warning-container px-0.5 text-md-on-warning-container"
          >
            {part.chunk}
          </mark>
        ) : (
          <span key={idx}>{part.chunk}</span>
        ),
      )}
    </>
  )
}

function QuestionText({ text }: { text?: string | null }) {
  if (!text) return <span className="text-md-on-surface-variant">未关联问题</span>
  const parts = text.split(REDACTED_TOKEN_RE)
  return (
    <>
      {parts.map((part, idx) =>
        part === '(REDACTED)' || part === '[REDACTED]' ? (
          <span
            key={idx}
            title="问题文本中的长数字串在入库时已自动脱敏；如已绑定订单请在下方查看订单号"
            className="mx-1 inline-flex items-center rounded-[6px] bg-md-surface-container-high px-2 py-0.5 align-middle md-label-small text-md-on-surface-variant"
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
  return '已获取（展开查看完整明细）'
}

// 兼容历史已落库的残缺 JSON 结算模式（如 {"effective_mode":0,"label":"电费单）
const cleanSettlementModeValue = (raw: string) => {
  const trimmed = raw.trim()
  if (!trimmed.startsWith('{')) return trimmed
  try {
    const parsed = JSON.parse(trimmed)
    if (parsed && typeof parsed === 'object') {
      if (typeof parsed.label === 'string' && parsed.label.trim()) return parsed.label.trim()
      const modeKey = parsed.effective_mode !== undefined ? String(parsed.effective_mode) : ''
      if (Object.hasOwn(SETTLEMENT_EFFECTIVE_MODE_LABELS, modeKey)) {
        return SETTLEMENT_EFFECTIVE_MODE_LABELS[modeKey]
      }
    }
  } catch {
    const modeMatch = trimmed.match(/"effective_mode"\s*:\s*(\d+)/)
    if (modeMatch?.[1] && Object.hasOwn(SETTLEMENT_EFFECTIVE_MODE_LABELS, modeMatch[1])) {
      return SETTLEMENT_EFFECTIVE_MODE_LABELS[modeMatch[1]]
    }
    const labelMatch = trimmed.match(/"label"\s*:\s*"([^"]*)/)
    if (labelMatch?.[1]?.trim()) return labelMatch[1].trim()
  }
  return '已获取（展开查看完整明细）'
}

// 兼容历史已落库的残缺 JSON 结算单（如 {"mallOrderStatus":"3","settleme）
const cleanSettlementViewValue = (raw: string) => {
  const trimmed = raw.trim()
  if (!trimmed.startsWith('{')) return trimmed
  try {
    const parsed = JSON.parse(trimmed)
    if (parsed && typeof parsed === 'object') {
      const parts: string[] = []
      if (parsed.settlementAmount !== undefined && parsed.settlementAmount !== null) {
        parts.push(`结算 ${parsed.settlementAmount}`)
      }
      if (parsed.actualCommission !== undefined && parsed.actualCommission !== null) {
        parts.push(`抽成 ${parsed.actualCommission}`)
      }
      if (!parts.length && parsed.mallOrderStatus !== undefined && parsed.mallOrderStatus !== null) {
        parts.push(`商城状态 ${parsed.mallOrderStatus}`)
      }
      if (parts.length) return parts.join(' / ')
    }
  } catch {
    const amtMatch = trimmed.match(/"settlementAmount"\s*:\s*"([^"]+)"/)
    if (amtMatch?.[1]) return `结算 ${amtMatch[1]}`
    const stMatch = trimmed.match(/"mallOrderStatus"\s*:\s*"([^"]+)"/)
    if (stMatch?.[1]) return `商城状态 ${stMatch[1]}`
  }
  return '已获取（展开查看完整明细）'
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
    } else if (
      tool === 'cpms_order_settlement' &&
      key === '状态' &&
      Object.hasOwn(SETTLEMENT_STATE_LABELS, val)
    ) {
      label = '结算状态'
      value = SETTLEMENT_STATE_LABELS[val]
      tone = val === 'ready' ? 'success' : 'warning'
      wide = false
    } else if (tool === 'cpms_order_settlement' && key === '模式') {
      label = '清分模式'
      value = cleanSettlementModeValue(val)
      wide = value.length > 26
    } else if (tool === 'cpms_order_settlement' && key === '结算单') {
      value = cleanSettlementViewValue(val)
      wide = value.length > 26
    } else if (key === '关联' && Object.hasOwn(ASSOCIATION_LABELS, val)) {
      value = ASSOCIATION_LABELS[val]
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
  elapsedMs: number | null
  durationMs: number | null
  title: string
  badgeText: string
  tone: Tone
  subtitle?: string
  tool?: string
  summary?: Record<string, string> | null
  stepDetail?: OperatorRunStepDetail | null
}

const buildTimelineItems = (
  run: OperatorRunRecord,
  toolTitles?: Record<string, string>,
): TimelineItem[] => {
  const rawTrace = Array.isArray(run.trace) ? run.trace : []
  const stepDetails = Array.isArray(run.step_details) ? run.step_details : []
  if (!rawTrace.length) {
    if (!stepDetails.length) return []
    return stepDetails.map((detail) => {
      const name = operatorToolName(detail.tool, toolTitles)
      const isRefused = detail.status === 'refused'
      const isFailed = detail.status === 'failed'
      const badgeText = isRefused
        ? detail.refusal?.code
          ? operatorReasonLabel(detail.refusal.code)
          : '被拒绝'
        : labels[detail.status] || detail.status || '成功'
      return {
        id: `detail:${detail.tool}:${detail.index}`,
        phase: 'tool',
        at: null,
        elapsedMs: null,
        durationMs: null,
        title: `第 ${detail.index} 步 · ${name}`,
        badgeText,
        tone: isRefused ? 'warning' : isFailed ? 'danger' : 'success',
        tool: detail.tool,
        summary: run.tool_summaries?.[detail.tool] || null,
        stepDetail: detail,
      }
    })
  }

  const usedDetailIndices = new Set<number>()

  const pickStepDetail = (
    callNo: number,
    toolName?: string,
    isRefused = false,
  ): OperatorRunStepDetail | null => {
    if (!toolName || !stepDetails.length) return null
    const statusMatches = (d: OperatorRunStepDetail) => (d.status === 'refused') === isRefused
    const exactIdx = stepDetails.findIndex(
      (d, idx) =>
        !usedDetailIndices.has(idx) &&
        d.index === callNo &&
        d.tool === toolName &&
        statusMatches(d),
    )
    if (exactIdx !== -1) {
      usedDetailIndices.add(exactIdx)
      return stepDetails[exactIdx]
    }
    const byToolIdx = stepDetails.findIndex(
      (d, idx) => !usedDetailIndices.has(idx) && d.tool === toolName && statusMatches(d),
    )
    if (byToolIdx !== -1) {
      usedDetailIndices.add(byToolIdx)
      return stepDetails[byToolIdx]
    }
    return null
  }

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
      const stepDetail = pickStepDetail(callNo, event.tool, isRefused)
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
        stepDetail,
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

  // 保留仅写入 snapshot.calls（如参数格式非法被拒）而未写 trace 的拒绝记录，防止从时间线与搜索中消失。
  const unpairedRefusals: TimelineItem[] = stepDetails
    .map((detail, idx) => ({ detail, idx }))
    .filter(({ detail, idx }) => !usedDetailIndices.has(idx) && detail.status === 'refused')
    .map(({ detail }) => {
      const name = operatorToolName(detail.tool, toolTitles)
      const badgeText = detail.refusal?.code ? operatorReasonLabel(detail.refusal.code) : '被拒绝'
      return {
        id: `unpaired-refusal:${detail.tool}:${detail.index}`,
        phase: 'tool',
        at: null,
        elapsedMs: null,
        durationMs: null,
        title: `调用被拒 · ${name}`,
        badgeText,
        tone: 'warning' as Tone,
        subtitle: detail.refusal?.message || '调用参数未通过安全校验（未进入工具执行耗时统计）',
        tool: detail.tool,
        stepDetail: detail,
      }
    })

  if (unpairedRefusals.length > 0) {
    const terminalIdx = items.findIndex((it) =>
      it.phase === 'completed' || it.phase === 'failed' || it.phase === 'cancelled' || it.phase === 'expired',
    )
    if (terminalIdx >= 0) {
      items.splice(terminalIdx, 0, ...unpairedRefusals)
    } else {
      items.push(...unpairedRefusals)
    }
  }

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
              ? [{ label: '排队等待', ms: queueMs, colorClass: 'bg-md-outline-variant' }]
              : []),
            { label: '报告生成', ms: execMs, colorClass: 'bg-md-primary' },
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
    const reviewEvents = trace.filter((e) => e.phase === 'review')
    const completedReviews = reviewEvents.filter((e) => e.status && e.status !== 'running')
    const reviewFullyMeasured =
      completedReviews.length > 0 &&
      reviewEvents.at(-1)?.status !== 'running' &&
      completedReviews.every((e) => typeof e.duration_ms === 'number')
    const reviewMs = Math.min(
      Math.max(0, totalMs - toolMs),
      completedReviews.reduce((sum, e) => sum + (e.duration_ms || 0), 0),
    )
    // 远程记录可能没有复核事件；缺失计时不代表复核未发生或耗时为零。
    const remainderMs = Math.max(0, totalMs - toolMs - reviewMs)
    return {
      kind: 'exact',
      totalMs,
      segments: [
        ...(toolMs > 0 ? [{ label: '工具取证', ms: toolMs, colorClass: 'bg-md-primary' }] : []),
        ...(reviewMs > 0 ? [{ label: '事实复核', ms: reviewMs, colorClass: 'bg-md-secondary' }] : []),
        ...(remainderMs > 0
          ? [{
              label: reviewFullyMeasured ? '模型推理与调度' : '其余耗时（未单独采集）',
              ms: remainderMs,
              colorClass: reviewFullyMeasured ? 'bg-md-tertiary' : 'bg-md-outline-variant',
            }]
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
        ? [{ label: '取证阶段跨度（含调度与工具）', ms: lastToolElapsed, colorClass: 'bg-md-primary' }]
        : []),
      ...(postToolMs > 0
        ? [{ label: '末次工具后分析与生成', ms: postToolMs, colorClass: 'bg-md-tertiary' }]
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
      className="md-state-layer md-focus-ring inline-flex cursor-pointer items-center gap-1 rounded-full px-2 py-0.5 md-label-small text-md-on-surface-variant transition-colors hover:bg-md-surface-container-high hover:text-md-on-surface"
    >
      <span
        aria-hidden="true"
        className={copied ? 'i-ri-check-line size-3.5 text-md-success' : 'i-ri-file-copy-line size-3.5'}
      />
      <span>{copied ? '已复制' : '复制'}</span>
    </button>
  )
}

type CheckRow = {
  label?: unknown
  formula?: unknown
  calculated?: unknown
  recorded?: unknown
  difference?: unknown
  status?: unknown
  reason?: unknown
}

const isCheckRowList = (value: unknown): value is CheckRow[] =>
  Array.isArray(value) &&
  value.length > 0 &&
  value.every(
    (item) =>
      Boolean(item) &&
      typeof item === 'object' &&
      !Array.isArray(item) &&
      ('label' in item || 'status' in item),
  )

const isPlainObject = (value: unknown): value is Record<string, unknown> =>
  Boolean(value) && typeof value === 'object' && !Array.isArray(value)

const formatScalarValue = (value: unknown): string => {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'string' || typeof value === 'number') return String(value)
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

const checkStatusTone = (status: string): Tone => {
  if (status === '不一致' || status === '失败' || status === 'mismatch' || status === 'failed') {
    return 'danger'
  }
  if (status === '通过' || status === '一致' || status === 'passed' || status === 'matched') {
    return 'success'
  }
  return 'warning'
}

function StructuredValueTree({
  value,
  query,
  depth = 0,
}: {
  value: unknown
  query: string
  depth?: number
}) {
  if (value === null || value === undefined) {
    return <span className="md-body-small text-md-on-surface-variant/75">—</span>
  }
  if (typeof value === 'boolean' || typeof value === 'number' || typeof value === 'string') {
    return (
      <span className="font-mono md-body-small break-words text-md-on-surface">
        <HighlightText text={formatScalarValue(value)} query={query} />
      </span>
    )
  }
  if (Array.isArray(value)) {
    if (!value.length) return <span className="md-body-small text-md-on-surface-variant/75">空列表</span>
    const allPrimitives = value.every(
      (v) => v === null || typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean',
    )
    if (allPrimitives) {
      return (
        <ul className="list-disc space-y-1 pl-4 md-body-small text-md-on-surface-variant">
          {value.map((item, idx) => (
            <li key={idx} className="leading-relaxed break-words">
              <HighlightText text={formatScalarValue(item)} query={query} />
            </li>
          ))}
        </ul>
      )
    }
    return (
      <div className="space-y-2">
        {value.map((item, idx) => (
          <div
            key={idx}
            className="rounded-[10px] bg-md-surface-container-low p-3"
          >
            <div className="mb-1.5 md-label-small text-md-on-surface-variant">#{idx + 1}</div>
            <StructuredValueTree value={item} query={query} depth={depth + 1} />
          </div>
        ))}
      </div>
    )
  }
  if (isPlainObject(value)) {
    const entries = Object.entries(value)
    if (!entries.length) return <span className="md-body-small text-md-on-surface-variant/75">空对象</span>
    const scalarEntries = entries.filter(([, v]) => !isPlainObject(v) && !Array.isArray(v))
    const nestedEntries = entries.filter(([, v]) => isPlainObject(v) || Array.isArray(v))
    return (
      <div className="space-y-2.5">
        {scalarEntries.length > 0 && (
          <div className="grid gap-x-5 gap-y-1.5 sm:grid-cols-2 lg:grid-cols-3">
            {scalarEntries.map(([k, v]) => (
              <div key={k} className="flex flex-wrap items-baseline gap-1.5 md-body-small">
                <span className="font-mono md-label-small text-md-on-surface-variant">
                  <HighlightText text={k} query={query} />:
                </span>
                <StructuredValueTree value={v} query={query} depth={depth + 1} />
              </div>
            ))}
          </div>
        )}
        {nestedEntries.map(([k, v]) => (
          <div
            key={k}
            className={depth > 0 ? 'border-l-2 border-md-outline-variant/60 pl-3' : 'space-y-1.5'}
          >
            <div className="font-mono md-label-medium text-md-on-surface">
              <HighlightText text={k} query={query} />
              {Array.isArray(v) && (
                <span className="ml-1.5 font-sans md-label-small text-md-on-surface-variant">
                  ({v.length} 项)
                </span>
              )}
            </div>
            <div className="mt-1">
              <StructuredValueTree value={v} query={query} depth={depth + 1} />
            </div>
          </div>
        ))}
      </div>
    )
  }
  return <span className="md-body-small text-md-on-surface">{String(value)}</span>
}

function StepDetailPanel({
  id,
  detail,
  query,
}: {
  id: string
  detail: OperatorRunStepDetail
  query: string
}) {
  const [viewMode, setViewMode] = useState<'structured' | 'json'>('structured')
  const rawJson = useMemo(() => JSON.stringify(detail, null, 2), [detail])
  const argEntries = isPlainObject(detail.arguments) ? Object.entries(detail.arguments) : []
  const dataObj = isPlainObject(detail.data) ? detail.data : null
  const checks = dataObj && isCheckRowList(dataObj.checks) ? dataObj.checks : null
  const conclusion = dataObj && typeof dataObj.conclusion === 'string' ? dataObj.conclusion : null
  const limitations = dataObj
    ? Array.isArray(dataObj.limitations)
      ? dataObj.limitations.map((v) => String(v)).filter(Boolean)
      : typeof dataObj.limitations === 'string' && dataObj.limitations.trim()
        ? [dataObj.limitations.trim()]
        : null
    : null
  const restData = useMemo(() => {
    if (!dataObj) return detail.data
    const rest: Record<string, unknown> = {}
    for (const [k, v] of Object.entries(dataObj)) {
      if (k === 'checks' && checks) continue
      if (k === 'conclusion' && conclusion) continue
      if (k === 'limitations' && limitations) continue
      rest[k] = v
    }
    return Object.keys(rest).length ? rest : null
  }, [dataObj, detail.data, checks, conclusion, limitations])

  return (
    <div
      id={id}
      data-aiops-step-detail-panel="true"
      className="mt-3 space-y-4 rounded-[16px] bg-md-surface-container-low p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-md-outline-variant/50 pb-3">
        <div className="flex flex-wrap items-center gap-2">
          <SegmentedControl size="sm" aria-label="步骤详情视图切换">
            <SegmentedOption
              selected={viewMode === 'structured'}
              onClick={() => setViewMode('structured')}
            >
              结构化视图
            </SegmentedOption>
            <SegmentedOption
              selected={viewMode === 'json'}
              onClick={() => setViewMode('json')}
            >
              原始 JSON
            </SegmentedOption>
          </SegmentedControl>
          {detail.truncated && (
            <Chip as="span" tone="warning" variant="tonal" size="sm" className="rounded-full">
              已按安全上限裁剪部分长数组/长文本
            </Chip>
          )}
        </div>
        <CopyButton value={rawJson} label={`复制第 ${detail.index} 步 JSON`} />
      </div>

      {viewMode === 'json' ? (
        <pre className="max-h-96 overflow-auto rounded-[12px] bg-md-surface-container-lowest p-3.5 font-mono md-body-small leading-relaxed text-md-on-surface">
          <HighlightText text={rawJson} query={query} />
        </pre>
      ) : (
        <div className="space-y-4">
          {/* 调用入参 */}
          <div>
            <div className="mb-1.5 md-label-medium text-md-on-surface-variant">调用入参</div>
            {argEntries.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {argEntries.map(([k, v]) => (
                  <span
                    key={k}
                    className="inline-flex items-center gap-1 rounded-[8px] bg-md-surface-container px-2.5 py-1 font-mono md-label-small text-md-on-surface"
                  >
                    <span className="text-md-on-surface-variant">
                      <HighlightText text={k} query={query} />=
                    </span>
                    <HighlightText text={formatScalarValue(v)} query={query} />
                  </span>
                ))}
              </div>
            ) : (
              <p className="md-body-small text-md-on-surface-variant/80">
                无额外入参（沿用绑定订单上下文）
              </p>
            )}
          </div>

          {/* 拒绝详情 */}
          {detail.refusal && (
            <div className="rounded-[12px] bg-md-error-container p-3.5 text-md-on-error-container">
              <div className="flex items-center gap-1.5 md-label-large font-medium">
                <span aria-hidden="true" className="i-ri-close-circle-line size-4 shrink-0" />
                <span>
                  拒绝码：{operatorReasonLabel(detail.refusal.code)}（{detail.refusal.code}）
                </span>
              </div>
              {detail.refusal.message && (
                <p className="mt-1.5 md-body-small leading-relaxed">
                  <HighlightText text={detail.refusal.message} query={query} />
                </p>
              )}
            </div>
          )}

          {/* 核验结论 */}
          {conclusion && (
            <div className="rounded-[12px] bg-md-surface-container-lowest p-3 md-body-small leading-relaxed text-md-on-surface">
              <span className="font-semibold text-md-on-surface-variant">核验结论：</span>
              <HighlightText text={conclusion} query={query} />
            </div>
          )}

          {/* 核验项明细表（金额核算 / 商城结算核算） */}
          {checks && (
            <div>
              <div className="mb-2 md-label-medium text-md-on-surface-variant">
                核验项明细（共 {checks.length} 项）
              </div>
              <div className="overflow-x-auto rounded-[12px] bg-md-surface-container-lowest">
                <table className="w-full border-collapse text-left">
                  <thead className="bg-md-surface-container md-label-medium text-md-on-surface-variant">
                    <tr>
                      <th className="px-3 py-2 whitespace-nowrap">核验项</th>
                      <th className="px-3 py-2 whitespace-nowrap">状态</th>
                      <th className="px-3 py-2 whitespace-nowrap">计算值</th>
                      <th className="px-3 py-2 whitespace-nowrap">实记值</th>
                      <th className="px-3 py-2 whitespace-nowrap">差额</th>
                      <th className="px-3 py-2">公式与说明</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-md-outline-variant/50">
                    {checks.map((row, idx) => {
                      const statusText = formatScalarValue(row.status)
                      const tone = checkStatusTone(statusText)
                      const isMismatch = tone === 'danger'
                      const noteParts = [
                        row.formula ? `公式：${formatScalarValue(row.formula)}` : '',
                        row.reason ? formatScalarValue(row.reason) : '',
                      ].filter(Boolean)
                      return (
                        <tr
                          key={idx}
                          className={
                            isMismatch
                              ? 'bg-md-error-container/35'
                              : 'transition-colors hover:bg-md-surface-container-low/60'
                          }
                        >
                          <td className="px-3 py-2.5 md-body-small font-medium whitespace-nowrap text-md-on-surface">
                            <HighlightText text={formatScalarValue(row.label)} query={query} />
                          </td>
                          <td className="px-3 py-2.5 whitespace-nowrap">
                            <span
                              className={`inline-flex items-center rounded-full px-2.5 py-0.5 md-label-small ${toneClasses[tone].badge}`}
                            >
                              <HighlightText text={statusText} query={query} />
                            </span>
                          </td>
                          <td className="px-3 py-2.5 font-mono md-body-small whitespace-nowrap text-md-on-surface tabular-nums">
                            <HighlightText text={formatScalarValue(row.calculated)} query={query} />
                          </td>
                          <td className="px-3 py-2.5 font-mono md-body-small whitespace-nowrap text-md-on-surface tabular-nums">
                            <HighlightText text={formatScalarValue(row.recorded)} query={query} />
                          </td>
                          <td className="px-3 py-2.5 font-mono md-body-small whitespace-nowrap text-md-on-surface tabular-nums">
                            <HighlightText text={formatScalarValue(row.difference)} query={query} />
                          </td>
                          <td className="px-3 py-2.5 md-body-small text-md-on-surface-variant">
                            <HighlightText text={noteParts.join(' · ') || '—'} query={query} />
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* 完整限制说明 */}
          {limitations && limitations.length > 0 && (
            <div className="rounded-[12px] bg-md-warning-container/75 p-3.5 text-md-on-warning-container">
              <div className="mb-1 flex items-center gap-1.5 md-label-medium font-semibold">
                <span aria-hidden="true" className="i-ri-information-line size-4 shrink-0" />
                <span>核验口径与限制</span>
              </div>
              <ul className="list-disc space-y-1 pl-5 md-body-small">
                {limitations.map((lim, idx) => (
                  <li key={idx} className="leading-relaxed">
                    <HighlightText text={lim} query={query} />
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* 其余结构化返回字段 */}
          {restData !== null && restData !== undefined && (
            <div>
              <div className="mb-1.5 md-label-medium text-md-on-surface-variant">
                结构化返回数据
              </div>
              <div className="rounded-[12px] bg-md-surface-container-lowest p-3.5">
                <StructuredValueTree value={restData} query={query} />
              </div>
            </div>
          )}

          {!detail.refusal && detail.data == null && (
            <p className="md-body-small text-md-on-surface-variant/80">
              该步骤未落盘结构化返回明细。
            </p>
          )}
        </div>
      )}
    </div>
  )
}

function RunDetailView({
  run,
  embedded = false,
  toolTitles,
  onBack,
}: {
  run: OperatorRunRecord
  embedded?: boolean
  toolTitles?: Record<string, string>
  onBack?: () => void
}) {
  const detailIdPrefix = useId()
  const isPeriodic = run.source === 'periodic_report'
  const trace = Array.isArray(run.trace) ? run.trace : []
  const resamples = trace.filter((e) => e.phase === 'resample').length
  const toolCallCount = trace.filter(
    (e) => e.phase === 'tool' && e.status && e.status !== 'running',
  ).length
  const timeline = useMemo(() => buildTimelineItems(run, toolTitles), [run, toolTitles])
  const breakdown = useMemo(() => buildDurationBreakdown(run), [run])

  const [stepQuery, setStepQuery] = useState('')
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set())
  const [suppressedAutoExpandIds, setSuppressedAutoExpandIds] = useState<Set<string>>(
    () => new Set(),
  )

  useEffect(() => {
    setStepQuery('')
    setExpandedIds(new Set())
    setSuppressedAutoExpandIds(new Set())
  }, [run.run_id])

  const expandableIds = useMemo(
    () => timeline.filter((item) => Boolean(item.stepDetail)).map((item) => item.id),
    [timeline],
  )

  const indexedTimeline = useMemo(
    () =>
      timeline.map((item, origIndex) => {
        const chips = item.summary ? formatSummaryChips(item.tool, item.summary) : []
        const headText = [
          item.title,
          item.badgeText,
          item.subtitle || '',
          item.tool || '',
          ...chips.map((c) => `${c.label} ${c.value} ${c.rawValue}`),
        ]
          .join(' ')
          .toLowerCase()
        const detailTextBlob = item.stepDetail
          ? JSON.stringify({
              arguments: item.stepDetail.arguments,
              refusal: item.stepDetail.refusal
                ? {
                    ...item.stepDetail.refusal,
                    label: operatorReasonLabel(item.stepDetail.refusal.code),
                  }
                : undefined,
              data: item.stepDetail.data,
            }).toLowerCase()
          : ''
        return { item, origIndex, chips, headText, detailTextBlob }
      }),
    [timeline],
  )

  const trimmedQuery = stepQuery.trim()
  const loweredQuery = trimmedQuery.toLowerCase()

  useEffect(() => {
    setSuppressedAutoExpandIds(new Set())
  }, [loweredQuery])

  const visibleEntries = useMemo(() => {
    if (!loweredQuery) return indexedTimeline.map((entry) => ({ ...entry, detailHit: false }))
    return indexedTimeline
      .filter(
        (entry) =>
          entry.headText.includes(loweredQuery) || entry.detailTextBlob.includes(loweredQuery),
      )
      .map((entry) => ({
        ...entry,
        detailHit: Boolean(entry.item.stepDetail && entry.detailTextBlob.includes(loweredQuery)),
      }))
  }, [indexedTimeline, loweredQuery])

  const visibleExpandableEntries = useMemo(
    () => visibleEntries.filter((entry) => Boolean(entry.item.stepDetail)),
    [visibleEntries],
  )

  const isEntryExpanded = (id: string, detailHit: boolean) =>
    expandedIds.has(id) || (detailHit && !suppressedAutoExpandIds.has(id))

  const allExpanded =
    visibleExpandableEntries.length > 0 &&
    visibleExpandableEntries.every((entry) => isEntryExpanded(entry.item.id, entry.detailHit))

  const toggleStep = (id: string, currentlyExpanded: boolean, detailHit: boolean) => {
    if (currentlyExpanded) {
      setExpandedIds((prev) => {
        const next = new Set(prev)
        next.delete(id)
        return next
      })
      if (detailHit) {
        setSuppressedAutoExpandIds((prev) => {
          const next = new Set(prev)
          next.add(id)
          return next
        })
      }
      return
    }
    setExpandedIds((prev) => {
      const next = new Set(prev)
      next.add(id)
      return next
    })
    setSuppressedAutoExpandIds((prev) => {
      if (!prev.has(id)) return prev
      const next = new Set(prev)
      next.delete(id)
      return next
    })
  }

  const toggleAllSteps = () => {
    if (allExpanded) {
      const visibleIds = new Set(visibleExpandableEntries.map((e) => e.item.id))
      setExpandedIds((prev) => {
        const next = new Set(prev)
        visibleIds.forEach((id) => next.delete(id))
        return next
      })
      setSuppressedAutoExpandIds((prev) => {
        const next = new Set(prev)
        visibleExpandableEntries.forEach((e) => {
          if (e.detailHit) next.add(e.item.id)
        })
        return next
      })
    } else {
      setExpandedIds((prev) => {
        const next = new Set(prev)
        visibleExpandableEntries.forEach((e) => next.add(e.item.id))
        return next
      })
      setSuppressedAutoExpandIds((prev) => {
        const next = new Set(prev)
        visibleExpandableEntries.forEach((e) => next.delete(e.item.id))
        return next
      })
    }
  }

  const tone = runTone(run)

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
    <div className="space-y-5">
      {/* 顶部 Trace 工具栏 */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          {onBack && (
            <Button variant="outlined" size="small" onClick={onBack}>
              <span aria-hidden="true" className="i-ri-arrow-left-line size-4" />
              返回列表
            </Button>
          )}
          {embedded ? (
            <h3 className="md-title-large text-md-on-surface">运行详情</h3>
          ) : (
            <h2 className="md-title-large text-md-on-surface">运行详情</h2>
          )}
          <Chip
            as="span"
            tone={TONE_TO_CHIP[tone]}
            variant="tonal"
            size="sm"
            dot
            className="rounded-full"
          >
            {stateLabel(run)}
          </Chip>
          <Chip as="span" tone="secondary" variant="tonal" size="sm" className="rounded-full">
            {runKindLabel(run)}
          </Chip>
          {run.result_expired && (
            <Chip as="span" tone="neutral" variant="outlined" size="sm" className="rounded-full">
              业务结果已过期 · 仅保留运行轨迹
            </Chip>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-3 md-body-small text-md-on-surface-variant tabular-nums">
          <time
            dateTime={run.created_at}
            title={`开始时间（UTC）：${run.created_at}`}
            className="inline-flex items-center gap-1.5 font-mono"
          >
            <span aria-hidden="true" className="i-ri-time-line size-3.5" />
            {formatLocalDateTime(run.created_at)}
          </time>
          <span className="inline-flex items-center rounded-full bg-md-surface-container px-3 py-1 md-label-medium text-md-on-surface">
            总耗时{' '}
            {formatDuration(
              breakdown?.kind === 'periodic' ? breakdown.totalMs : run.elapsed_ms,
            )}
          </span>
        </div>
      </div>

      {/* ① 结论摘要与耗时构成卡 */}
      <Surface
        variant="lowest"
        className="space-y-4 rounded-[20px] border border-md-outline-variant/60 p-5"
      >
        <p className="md-body-large font-medium leading-relaxed text-md-on-surface">
          <QuestionText text={run.question} />
        </p>

        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-md-outline-variant/50 pt-3 md-body-small text-md-on-surface-variant">
          {isPeriodic ? (
            <>
              <span>来源：{labels.periodic_report}</span>
              {run.language && <span>语言：{run.language}</span>}
            </>
          ) : (
            <>
              <span className="inline-flex items-center gap-1.5">
                <span>订单号：</span>
                {run.order_no ? (
                  <>
                    <code className="rounded-[8px] bg-md-surface-container px-2 py-0.5 font-mono md-label-medium text-md-on-surface">
                      {run.order_no}
                    </code>
                    <CopyButton value={run.order_no} label="复制订单号" />
                  </>
                ) : (
                  <span className="text-md-on-surface-variant/75">未绑定</span>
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
          <div className="space-y-2">
            {alerts.map((alert, idx) => (
              <div
                key={idx}
                className={`flex flex-wrap items-center justify-between gap-2 rounded-[14px] px-4 py-2.5 md-body-small font-medium ${toneClasses[alert.tone].panel}`}
              >
                <span className="inline-flex items-center gap-2">
                  <span
                    aria-hidden="true"
                    className={`${toneClasses[alert.tone].icon} size-4 shrink-0`}
                  />
                  <span>{alert.title}</span>
                </span>
                {alert.detail && (
                  <code className="rounded-[6px] bg-md-surface-container-lowest/60 px-2 py-0.5 font-mono md-label-small">
                    {alert.detail}
                  </code>
                )}
              </div>
            ))}
          </div>
        )}

        {/* 耗时构成 */}
        {breakdown && breakdown.segments.length > 0 && (
          <div className="space-y-3 border-t border-md-outline-variant/50 pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              {embedded ? (
                <h4 className="inline-flex items-center gap-1.5 md-title-small text-md-on-surface">
                  <span aria-hidden="true" className="i-ri-timer-line size-4 text-md-primary" />
                  <span>耗时构成</span>
                </h4>
              ) : (
                <h3 className="inline-flex items-center gap-1.5 md-title-small text-md-on-surface">
                  <span aria-hidden="true" className="i-ri-timer-line size-4 text-md-primary" />
                  <span>耗时构成</span>
                </h3>
              )}
              <span className="md-body-small text-md-on-surface-variant tabular-nums">
                {breakdown.kind === 'periodic' ? '端到端总计（含排队）' : '总计'}{' '}
                {formatDuration(breakdown.totalMs)}
              </span>
            </div>
            <div
              role="img"
              aria-label={`耗时构成：${breakdown.segments
                .map((s) => `${s.label} ${formatDuration(s.ms)}`)
                .join('，')}`}
              className="flex h-2.5 w-full gap-0.5 overflow-hidden rounded-full bg-md-surface-container-low"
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
            <div className="flex flex-wrap items-center gap-2">
              {breakdown.segments.map((seg) => {
                const pct = Math.round((seg.ms / breakdown.totalMs) * 100)
                return (
                  <span
                    key={seg.label}
                    className="inline-flex items-center gap-1.5 rounded-full bg-md-surface-container-low px-2.5 py-1 md-label-medium text-md-on-surface-variant tabular-nums"
                  >
                    <span aria-hidden="true" className={`size-2 shrink-0 rounded-full ${seg.colorClass}`} />
                    <span>{seg.label}</span>
                    <span className="font-mono text-md-on-surface">{formatDuration(seg.ms)}</span>
                    <span className="text-md-on-surface-variant/80">({pct}%)</span>
                  </span>
                )
              })}
            </div>
            {breakdown.note && (
              <p className="flex items-center gap-1.5 md-body-small text-md-on-surface-variant">
                <span aria-hidden="true" className="i-ri-information-line size-3.5 shrink-0" />
                <span>{breakdown.note}</span>
              </p>
            )}
          </div>
        )}
      </Surface>

      {/* ② 可搜索的执行步骤时间线 */}
      <Surface
        variant="lowest"
        className="space-y-4 rounded-[20px] border border-md-outline-variant/60 p-5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          {embedded ? (
            <h4 className="md-title-medium text-md-on-surface">
              {isPeriodic ? '执行进度记录' : '执行步骤与业务发现'}
            </h4>
          ) : (
            <h3 className="md-title-medium text-md-on-surface">
              {isPeriodic ? '执行进度记录' : '执行步骤与业务发现'}
            </h3>
          )}
          {timeline.length > 0 && (
            <span className="md-body-small text-md-on-surface-variant">
              共 {timeline.length} 个阶段 · 左侧为距启动的相对耗时
            </span>
          )}
        </div>

        {/* M3 搜索与批量展开工具栏 */}
        {timeline.length > 0 && !isPeriodic && (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="relative flex min-w-[240px] flex-1 items-center rounded-full bg-md-surface-container-high px-3.5 transition-shadow focus-within:ring-2 focus-within:ring-md-primary">
              <span
                aria-hidden="true"
                className="i-ri-search-line pointer-events-none size-4 shrink-0 text-md-on-surface-variant"
              />
              <input
                type="search"
                value={stepQuery}
                onChange={(e) => setStepQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Escape' && stepQuery) setStepQuery('')
                }}
                aria-label="搜索执行步骤与详情"
                placeholder="搜索步骤名、核验项、字段名或数值（如：不一致、电费单结、3.53）…"
                className="h-9 w-full bg-transparent px-2.5 md-body-medium text-md-on-surface placeholder:text-md-on-surface-variant/85 focus:outline-none [&::-webkit-search-cancel-button]:hidden [&::-webkit-search-decoration]:hidden"
              />
              {trimmedQuery && (
                <button
                  type="button"
                  onClick={() => setStepQuery('')}
                  aria-label="清空步骤搜索"
                  className="md-state-layer md-focus-ring flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-full text-md-on-surface-variant hover:text-md-on-surface"
                >
                  <span aria-hidden="true" className="i-ri-close-line size-4" />
                </button>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {trimmedQuery && (
                <Chip
                  as="span"
                  tone="secondary"
                  variant="filter"
                  selected
                  size="sm"
                  className="rounded-full tabular-nums"
                >
                  命中 {visibleEntries.length} / {timeline.length} 步
                </Chip>
              )}
              {visibleExpandableEntries.length > 0 && (
                <Button variant="outlined" size="small" onClick={toggleAllSteps}>
                  <span
                    aria-hidden="true"
                    className={
                      allExpanded
                        ? 'i-ri-contract-up-down-line size-4'
                        : 'i-ri-expand-up-down-line size-4'
                    }
                  />
                  <span>{allExpanded ? '全部收起' : '全部展开'}</span>
                </Button>
              )}
            </div>
          </div>
        )}

        {!timeline.length ? (
          <p className="md-body-small text-md-on-surface-variant">阶段耗时未采集</p>
        ) : !visibleEntries.length ? (
          <div className="flex flex-col items-center gap-3 rounded-[16px] bg-md-surface-container-low px-4 py-8 text-center">
            <span
              aria-hidden="true"
              className="i-ri-search-eye-line size-6 text-md-on-surface-variant/70"
            />
            <p className="md-body-medium text-md-on-surface-variant">
              未找到包含「{trimmedQuery}」的步骤或执行明细
            </p>
            <Button variant="tonal" size="small" onClick={() => setStepQuery('')}>
              清除搜索条件
            </Button>
          </div>
        ) : (
          <ol className="pt-1">
            {visibleEntries.map(({ item, origIndex, chips, detailHit }, idx) => {
              const itemTone = toneClasses[item.tone]
              const compactChips = chips.filter((c) => !c.wide)
              const wideChips = chips.filter((c) => c.wide)
              const hasDetail = Boolean(item.stepDetail)
              const isExpanded = hasDetail && isEntryExpanded(item.id, detailHit)
              const detailPanelId = `${detailIdPrefix}-step-${origIndex}`
              const isRunning = item.badgeText.endsWith('…')
              const isLast = idx === visibleEntries.length - 1
              return (
                <li
                  key={item.id}
                  className="grid grid-cols-[68px_24px_minmax(0,1fr)] items-stretch gap-x-3"
                >
                  <span
                    title={
                      item.at
                        ? `本地时间：${formatLocalDateTime(item.at)}｜UTC：${item.at}`
                        : item.elapsedMs !== null
                          ? `累计耗时：${formatDuration(item.elapsedMs)}`
                          : '未记入耗时轨迹'
                    }
                    className="pt-1 text-right font-mono md-label-small text-md-on-surface-variant tabular-nums"
                  >
                    {formatOffset(item.elapsedMs)}
                  </span>

                  {/* 垂直时间轴轨道与状态节点 */}
                  <div className="flex flex-col items-center">
                    <span
                      aria-hidden="true"
                      className={`flex size-6 shrink-0 items-center justify-center rounded-full ${itemTone.node}`}
                    >
                      <span
                        className={
                          isRunning
                            ? 'i-ri-loader-4-line size-3.5 animate-spin'
                            : `${itemTone.icon} size-3.5`
                        }
                      />
                    </span>
                    {!isLast && (
                      <span
                        aria-hidden="true"
                        className="my-1 w-[2px] flex-1 rounded-full bg-md-outline-variant/60"
                      />
                    )}
                  </div>

                  {/* 步骤正文 */}
                  <div className={isLast ? 'min-w-0 pb-1' : 'min-w-0 pb-5'}>
                    <div className="flex min-h-6 flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="md-title-small text-md-on-surface">
                          <HighlightText text={item.title} query={trimmedQuery} />
                        </span>
                        <span
                          className={`inline-flex items-center rounded-full px-2.5 py-0.5 md-label-small ${itemTone.badge}`}
                        >
                          <HighlightText text={item.badgeText} query={trimmedQuery} />
                        </span>
                        {hasDetail && (
                          <Button
                            variant={isExpanded ? 'tonal' : 'outlined'}
                            size="small"
                            aria-expanded={isExpanded}
                            aria-controls={detailPanelId}
                            onClick={() => toggleStep(item.id, isExpanded, detailHit)}
                            className="!h-7 !px-2.5 md-label-medium"
                          >
                            <span
                              aria-hidden="true"
                              className={
                                isExpanded
                                  ? 'i-ri-arrow-up-s-line size-3.5'
                                  : 'i-ri-arrow-down-s-line size-3.5'
                              }
                            />
                            <span>{isExpanded ? '收起详情' : '展开详情'}</span>
                          </Button>
                        )}
                      </div>
                      {item.phase === 'tool' || item.phase === 'review' ? (
                        <span className="inline-flex items-center rounded-[8px] bg-md-surface-container-low px-2 py-0.5 font-mono md-label-small text-md-on-surface-variant tabular-nums">
                          {item.durationMs !== null
                            ? `耗时 ${formatDuration(item.durationMs)}`
                            : isRunning
                              ? '进行中'
                              : '单步耗时未采集'}
                        </span>
                      ) : item.at ? (
                        <span
                          title={`UTC：${item.at}`}
                          className="font-mono md-label-small text-md-on-surface-variant tabular-nums"
                        >
                          {formatLocalDateTime(item.at, { compact: true })}
                        </span>
                      ) : null}
                    </div>

                    {item.subtitle && (
                      <p className="mt-1.5 md-body-small text-md-on-surface-variant">
                        <HighlightText text={item.subtitle} query={trimmedQuery} />
                      </p>
                    )}

                    {chips.length > 0 && (
                      <div className="mt-2.5 space-y-2 rounded-[14px] bg-md-surface-container-low p-3">
                        {compactChips.length > 0 && (
                          <div className="flex flex-wrap gap-1.5">
                            {compactChips.map((chip) => (
                              <span
                                key={chip.key}
                                title={`${chip.key}=${chip.rawValue}`}
                                className={`inline-flex items-center gap-1.5 rounded-[8px] px-2.5 py-1 md-label-medium ${
                                  chip.tone === 'neutral'
                                    ? 'bg-md-surface-container-lowest text-md-on-surface'
                                    : toneClasses[chip.tone].badge
                                }`}
                              >
                                <span className="md-label-small opacity-75">
                                  <HighlightText text={chip.label} query={trimmedQuery} />
                                </span>
                                <span className="font-medium tabular-nums">
                                  <HighlightText text={chip.value} query={trimmedQuery} />
                                </span>
                              </span>
                            ))}
                          </div>
                        )}
                        {wideChips.length > 0 && (
                          <div className="space-y-1 md-body-small text-md-on-surface-variant">
                            {wideChips.map((chip) => (
                              <p
                                key={chip.key}
                                title={`${chip.key}=${chip.rawValue}`}
                                className="leading-relaxed break-words"
                              >
                                <span className="font-medium text-md-on-surface">
                                  <HighlightText text={chip.label} query={trimmedQuery} />：
                                </span>
                                <span
                                  className={
                                    chip.tone === 'danger'
                                      ? 'text-md-error'
                                      : chip.tone === 'warning'
                                        ? 'text-md-warning'
                                        : undefined
                                  }
                                >
                                  <HighlightText text={chip.value} query={trimmedQuery} />
                                </span>
                              </p>
                            ))}
                          </div>
                        )}
                      </div>
                    )}

                    {isExpanded && item.stepDetail && (
                      <StepDetailPanel
                        id={detailPanelId}
                        detail={item.stepDetail}
                        query={trimmedQuery}
                      />
                    )}
                  </div>
                </li>
              )
            })}
          </ol>
        )}

        {!isPeriodic && toolCallCount > 0 && expandableIds.length === 0 && (
          <p className="md-body-small text-md-on-surface-variant">
            当前记录未附带完整步骤执行明细（可能为早期记录或目标边缘节点尚未升级至 v1.58.3+），仅展示已采集摘要。
          </p>
        )}
      </Surface>

      {/* ③ 折叠抽屉：技术元数据与核对信息（默认收起，保留全部 UTC 时间戳） */}
      <details className="group rounded-[16px] border border-md-outline-variant/60 bg-md-surface-container-low transition-colors open:bg-md-surface-container-lowest">
        <summary className="md-focus-ring flex cursor-pointer list-none items-center justify-between gap-3 rounded-[16px] px-5 py-3.5 md-title-small text-md-on-surface-variant select-none hover:text-md-on-surface [&::-webkit-details-marker]:hidden">
          <span className="inline-flex items-center gap-2">
            <span
              aria-hidden="true"
              className="i-ri-arrow-right-s-line size-4 transition-transform group-open:rotate-90"
            />
            <span>技术元数据与核对信息</span>
          </span>
          <span className="font-mono md-label-small text-md-on-surface-variant">
            {shortenHash(run.run_id)}
            {!isPeriodic && run.gateway_version ? ` · Gateway ${run.gateway_version}` : ''}
          </span>
        </summary>

        <div className="grid gap-4 border-t border-md-outline-variant/50 px-5 py-4 md-body-small text-md-on-surface-variant md:grid-cols-2">
          <dl className="space-y-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <dt className="text-md-on-surface-variant">运行 ID：</dt>
              <dd className="inline-flex items-center gap-1 font-mono md-label-small text-md-on-surface">
                <span className="break-all">{run.run_id}</span>
                <CopyButton value={run.run_id} label="复制运行 ID" />
              </dd>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <dt className="text-md-on-surface-variant">QA 引用：</dt>
              <dd className="font-mono md-label-small text-md-on-surface">
                {run.qa_id || '未关联'}
              </dd>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <dt className="text-md-on-surface-variant">执行来源：</dt>
              <dd className="text-md-on-surface">
                {sourceLabel(run.source)}
                {run.node_build ? `（${run.node_build}）` : ''}
                {run.trial ? ' · 试用' : ''}
              </dd>
            </div>
            {!isPeriodic && (
              <>
                <div className="flex flex-wrap items-center gap-1.5">
                  <dt className="text-md-on-surface-variant">执行节点：</dt>
                  <dd className="font-mono md-label-small text-md-on-surface">
                    {run.expected_node_id || '未记录'} → {run.actual_node_id || '未回报'}
                    {nodeMismatch ? '（不一致）' : ''}
                  </dd>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <dt className="text-md-on-surface-variant">环境 / 语言：</dt>
                  <dd className="text-md-on-surface">
                    {run.environment || '未记录'} / {run.language || '未记录'}
                  </dd>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <dt className="text-md-on-surface-variant">智能体版本：</dt>
                  <dd className="inline-flex flex-wrap items-center gap-1 font-mono md-label-small text-md-on-surface">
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
                  <dt className="text-md-on-surface-variant">Gateway：</dt>
                  <dd className="font-mono md-label-small text-md-on-surface">
                    {run.gateway_version || '未记录'}
                  </dd>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <dt className="text-md-on-surface-variant">结果指纹：</dt>
                  <dd className="font-mono md-label-small text-md-on-surface">
                    {run.result_sha256 ? run.result_sha256.slice(0, 16) : '无'}
                  </dd>
                </div>
                <div className="flex flex-wrap items-start gap-1.5">
                  <dt className="shrink-0 text-md-on-surface-variant">证据工具：</dt>
                  <dd className="text-md-on-surface">
                    {run.evidence_tools?.length
                      ? run.evidence_tools.map((t) => operatorToolName(t, toolTitles)).join('、')
                      : '无'}
                  </dd>
                </div>
              </>
            )}
          </dl>

          <dl className="space-y-2 font-mono md-label-small">
            {run.created_at && (
              <div>
                <dt className="inline text-md-on-surface-variant">开始时间（UTC）：</dt>
                <dd className="inline text-md-on-surface">{run.created_at}</dd>
              </div>
            )}
            {run.claimed_at && (
              <div>
                <dt className="inline text-md-on-surface-variant">领取时间（UTC）：</dt>
                <dd className="inline text-md-on-surface">{run.claimed_at}</dd>
              </div>
            )}
            {run.completed_at && (
              <div>
                <dt className="inline text-md-on-surface-variant">完成时间（UTC）：</dt>
                <dd className="inline text-md-on-surface">{run.completed_at}</dd>
              </div>
            )}
            {run.expires_at && (
              <div>
                <dt className="inline text-md-on-surface-variant">过期时间（UTC）：</dt>
                <dd className="inline text-md-on-surface">{run.expires_at}</dd>
              </div>
            )}
          </dl>
        </div>
      </details>
    </div>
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
    <Chip
      as="span"
      tone="primary"
      variant="tonal"
      size="sm"
      data-aiops-run-logs-tenant-badge="true"
      className="rounded-full"
    >
      归属租户：{attribution}
    </Chip>
  )

  return (
    <section
      aria-label="管家运行日志"
      className={
        embedded
          ? 'flex flex-col gap-5'
          : 'flex h-full flex-col gap-5 overflow-auto bg-md-surface p-6'
      }
    >
      <Surface
        as="header"
        variant="lowest"
        radius="2xl"
        className={`flex flex-wrap items-start justify-between gap-4 border border-md-outline-variant/60 ${embedded ? 'p-4 sm:p-5' : 'p-5 sm:p-6'}`}
      >
        <div className="flex min-w-0 flex-1 items-start gap-3.5">
          <span
            aria-hidden="true"
            className="flex size-10 shrink-0 items-center justify-center rounded-[14px] bg-md-primary-container text-md-on-primary-container"
          >
            <span className="i-ri-terminal-box-line size-5" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              {embedded ? (
                <h3 className="md-title-medium text-md-on-surface">管家运行日志</h3>
              ) : (
                <h2 className="md-title-large text-md-on-surface">管家运行日志</h2>
              )}
              {tenantBadge}
              {result && !query.run && (
                <Chip
                  as="span"
                  tone="secondary"
                  variant="tonal"
                  size="sm"
                  className="rounded-full tabular-nums"
                >
                  本页 {result.items.length} 条
                </Chip>
              )}
            </div>
            <p className="mt-1 md-body-small text-md-on-surface-variant">
              {isTenantAdminView
                ? `平台排障视图：${tenantDisplay ? `仅只读展示 ${tenantDisplay} ` : '只读展示当前授权租户'}在此智能体下的脱敏运行轨迹与受控步骤明细（不含模型答复原文）。耗时截至最后已采集阶段，时间默认按本地时区显示。`
                : '仅显示本人在当前应用、当前权限范围内的运行记录。耗时截至最后已采集阶段，时间默认按本地时区显示。'}
            </p>
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <Button
            variant="outlined"
            size="small"
            className="shrink-0"
            onClick={() => change(query.page, query.run)}
          >
            <span aria-hidden="true" className="i-ri-refresh-line size-4" />
            刷新日志
          </Button>
          {query.run && !result && (
            <Button variant="text" size="small" onClick={() => change(query.page)}>
              <span aria-hidden="true" className="i-ri-arrow-left-line size-4" />
              返回列表
            </Button>
          )}
        </div>
      </Surface>

      {error && (
        <p
          role="alert"
          className="flex items-center gap-2.5 rounded-[16px] bg-md-error-container px-4 py-3 md-body-medium text-md-on-error-container"
        >
          <span aria-hidden="true" className="i-ri-error-warning-line size-4 shrink-0" />
          <span>{error}</span>
        </p>
      )}
      {!result && !error && (
        <p
          role="status"
          className="flex items-center gap-2.5 rounded-[16px] border border-md-outline-variant/60 bg-md-surface-container-low px-4 py-3 md-body-medium text-md-on-surface-variant"
        >
          <span aria-hidden="true" className="i-ri-loader-4-line size-4 shrink-0 animate-spin" />
          <span>正在读取日志…</span>
        </p>
      )}
      {result && !query.run && (
        <Surface
          variant="lowest"
          radius="2xl"
          className="overflow-hidden border border-md-outline-variant/60"
        >
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left">
              <thead className="sticky top-0 z-10 border-b border-md-outline-variant/60 bg-md-surface-container-low md-label-medium text-md-on-surface-variant">
                <tr>
                  {showTenantAttribution && (
                    <th className="px-4 py-3 whitespace-nowrap">所属租户</th>
                  )}
                  <th
                    className="px-4 py-3 whitespace-nowrap"
                    title="默认按浏览器本地时间显示，悬停单元格查看完整 UTC"
                  >
                    开始时间
                  </th>
                  <th className="px-4 py-3">问题</th>
                  <th className="px-4 py-3 whitespace-nowrap">订单号</th>
                  <th className="px-4 py-3 whitespace-nowrap">状态</th>
                  <th className="px-4 py-3 whitespace-nowrap">耗时</th>
                  <th className="px-4 py-3 text-right whitespace-nowrap">详情</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-md-outline-variant/50">
                {result.items.map((run) => {
                  const chipTone = TONE_TO_CHIP[runTone(run)]
                  return (
                    <tr
                      key={run.run_id}
                      className="transition-colors hover:bg-md-surface-container-low/70"
                    >
                      {showTenantAttribution && (
                        <td className="max-w-[172px] px-4 py-3.5 align-middle" title={tenantDisplay}>
                          <div className="truncate md-body-small font-medium text-md-on-surface">
                            {normalizedTenantName || normalizedTenantId}
                          </div>
                          {distinctTenantId && (
                            <div className="mt-0.5 truncate font-mono md-label-small text-md-on-surface-variant">
                              {normalizedTenantId}
                            </div>
                          )}
                        </td>
                      )}
                      <td
                        title={run.created_at}
                        className="px-4 py-3.5 align-middle font-mono md-body-small whitespace-nowrap text-md-on-surface-variant tabular-nums"
                      >
                        {formatLocalDateTime(run.created_at)}
                      </td>
                      <td
                        className="min-w-[260px] max-w-[420px] px-4 py-3.5 align-middle text-md-on-surface"
                        title={run.question || ''}
                      >
                        <div className="flex items-center gap-2">
                          {run.source === 'periodic_report' && (
                            <Chip
                              as="span"
                              tone="neutral"
                              variant="tonal"
                              size="sm"
                              className="rounded-full"
                            >
                              周期报告
                            </Chip>
                          )}
                          {run.trial && (
                            <Chip
                              as="span"
                              tone="primary"
                              variant="tonal"
                              size="sm"
                              className="rounded-full"
                            >
                              试用
                            </Chip>
                          )}
                          <span className="block min-w-0 flex-1 truncate md-body-medium text-md-on-surface [contain:inline-size]">
                            {briefQuestion(run.question, showTenantAttribution ? 48 : 64)}
                          </span>
                        </div>
                      </td>
                      <td className="px-4 py-3.5 align-middle whitespace-nowrap">
                        {run.order_no ? (
                          <span className="inline-flex items-center rounded-[8px] bg-md-surface-container px-2.5 py-1 font-mono md-label-medium text-md-on-surface-variant">
                            {run.order_no}
                          </span>
                        ) : (
                          <span className="md-body-small text-md-on-surface-variant/75">
                            {run.source === 'periodic_report' ? '—' : '未绑定'}
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-3.5 align-middle whitespace-nowrap">
                        <Chip
                          as="span"
                          tone={chipTone}
                          variant="tonal"
                          size="sm"
                          dot
                          className="rounded-full"
                        >
                          {stateLabel(run)}
                          {run.result_expired && '（已过期）'}
                        </Chip>
                      </td>
                      <td className="px-4 py-3.5 align-middle whitespace-nowrap">
                        <span className="inline-flex items-center rounded-[8px] bg-md-surface-container-low px-2 py-0.5 font-mono md-label-medium text-md-on-surface-variant tabular-nums">
                          {formatDuration(run.elapsed_ms)}
                        </span>
                      </td>
                      <td className="px-4 py-3.5 align-middle text-right whitespace-nowrap">
                        <Button
                          variant="tonal"
                          size="small"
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
            <div className="flex flex-col items-center gap-2 px-4 py-12 text-center">
              <span
                aria-hidden="true"
                className="i-ri-file-list-3-line size-7 text-md-on-surface-variant/60"
              />
              <p className="md-body-medium text-md-on-surface-variant">
                {isTenantAdminView
                  ? `${tenantDisplay || '当前租户'}在此智能体下暂无运行记录。`
                  : '当前没有可见运行记录'}
              </p>
            </div>
          )}
          <div className="flex items-center justify-between gap-3 border-t border-md-outline-variant/60 bg-md-surface-container-low/50 px-4 py-3">
            <Button
              variant="outlined"
              size="small"
              disabled={query.page === 1}
              onClick={() => change(query.page - 1)}
            >
              <span aria-hidden="true" className="i-ri-arrow-left-s-line size-4" />
              上一页
            </Button>
            <span className="md-label-medium text-md-on-surface-variant tabular-nums">
              第 {query.page} 页
            </span>
            <Button
              variant="outlined"
              size="small"
              disabled={!result.has_more || query.page >= 1000}
              onClick={() => change(query.page + 1)}
            >
              下一页
              <span aria-hidden="true" className="i-ri-arrow-right-s-line size-4" />
            </Button>
          </div>
        </Surface>
      )}
      {result &&
        query.run &&
        result.items.map((run) => (
          <RunDetailView
            key={run.run_id}
            run={run}
            embedded={embedded}
            toolTitles={toolTitles}
            onBack={() => change(query.page)}
          />
        ))}
    </section>
  )
}

export default OperatorRunLogs
