import type { EntryKey } from '../lib/manage'
import { operatorReasonLabel } from './aiops-operator-run-logs'

export type StudioTarget = {
  environment?: string
  tenantId?: string
  appId?: string
  entry?: EntryKey
}

export type StudioAppItem = {
  app_id: string
  environment: string
  environment_name: string
  tenant_id: string
  tenant_name: string
  entry: EntryKey
  agent_name: string
  published: boolean
  version_no: number | null
  route_revision: number
  remote_managed: boolean
  model: string
  workspace_id?: string | null
  native_managed?: boolean
  channel?: string | null
  channel_note?: string | null
}

export type OperatorToolInputField = {
  name: string
  type: string
  source: 'model' | 'system' | string
  required?: boolean
  description: string
}

export type OperatorToolOutputField = {
  path: string
  type: 'scalar' | 'object' | 'array' | string
  description: string
}

export type OperatorToolDeclaration = {
  name: string
  title: string
  description: string
  category?: string
  summary?: string
  applies_to?: string[]
  requires_tools?: string[]
  inputs?: OperatorToolInputField[]
  outputs?: OperatorToolOutputField[]
  output_shape?: Record<string, unknown>
  limitations?: string[]
  sop_guidance?: string
  supported_by_environment?: boolean
  unavailable_reason?: string
}

export type OperatorStudioDetail = {
  managed: boolean
  app_id: string
  environment: string
  environment_name: string
  tenant_id: string
  tenant_name: string
  remote_managed: boolean
  native_managed?: boolean
  published: boolean
  version_no?: number | null
  route_revision: number
  published_prompt: string
  published_tools: string[]
  available_tools: OperatorToolDeclaration[]
  environment_supported_tools?: string[]
  environment_tool_sync_required?: boolean
  default_sop?: string
  model: string
  model_options?: { max_tokens?: number } | null
  channel?: string | null
  can_diagnose?: boolean
  readiness_reason?: string | null
}

export type ConsumerStatus = {
  app_id?: string
  managed?: boolean
  entry?: EntryKey
  model?: string
  model_options?: { max_tokens?: number } | null
  version_no?: number | null
  route_revision?: number
  published?: boolean
  channel?: string | null
  channel_note?: string | null
  live_app_id?: string | null
  live_version_no?: number | null
  environment?: string
  environment_name?: string
  tenant_name?: string
  remote_managed?: boolean
}

export type PreviewPayload = {
  trial_id?: string
  status?: string
  conversation_id?: string | null
  result?: {
    answer?: string
    summary?: string
    limitations?: string
    evidence_tools?: string[]
    evidence?: unknown
    report?: {
      summary?: string
      answer?: string
      limitations?: string
      evidence_tools?: string[]
      [key: string]: unknown
    } | null
    [key: string]: unknown
  } | null
  error_code?: string | null
  error_message?: string | null
}

export type KnowledgeLibrary = {
  id: string
  name: string
  allowed: boolean
}

export type ConfirmDialogState = {
  title: string
  description: string
  confirmLabel: string
  action: () => Promise<void>
} | null

export type TenantGroup = {
  key: string
  environment: string
  environmentName: string
  tenantId: string
  tenantName: string
  remoteManaged: boolean
  operators: StudioAppItem[]
  consumers: StudioAppItem[]
}

export function compareEntryApps(a: StudioAppItem, b: StudioAppItem): number {
  const pubDiff = Number(Boolean(b.published)) - Number(Boolean(a.published))
  if (pubDiff !== 0) return pubDiff
  const verDiff = (b.version_no ?? 0) - (a.version_no ?? 0)
  if (verDiff !== 0) return verDiff
  return a.app_id.localeCompare(b.app_id)
}

export const TERMINAL_PREVIEW_STATUSES = new Set([
  'completed',
  'succeeded',
  'failed',
  'cancelled',
  'expired',
  'inconclusive',
  'refused',
])

export const MAX_PROMPT_LENGTH = 16000

export function formatEnvBadge(
  environmentName?: string | null,
  environment?: string | null,
  tenantName?: string | null,
): string {
  const envLabel = environmentName || environment || ''
  if (!envLabel) return tenantName || ''
  if (tenantName && tenantName !== envLabel) return `${envLabel} · ${tenantName}`
  return envLabel
}

export function sameToolSelection(a: string[], b: string[]): boolean {
  const left = [...new Set(a)].sort()
  const right = [...new Set(b)].sort()
  return left.length === right.length && left.every((item, idx) => item === right[idx])
}

export function extractPreviewSummary(payload: PreviewPayload): string {
  const report = payload.result?.report
  const candidates = [
    report?.summary,
    report?.answer,
    payload.result?.summary,
    payload.result?.answer,
  ]
  for (const text of candidates) {
    if (typeof text === 'string' && text.trim()) return text.trim()
  }
  return ''
}

export function extractPreviewTools(payload: PreviewPayload): string[] {
  const raw = payload.result?.evidence_tools ?? payload.result?.report?.evidence_tools
  if (!Array.isArray(raw)) return []
  return raw.filter((item): item is string => typeof item === 'string' && item.trim().length > 0)
}

export function extractPreviewLimitations(payload: PreviewPayload): string {
  const raw = payload.result?.limitations ?? payload.result?.report?.limitations
  return typeof raw === 'string' ? raw.trim() : ''
}

export function formatPreviewFailure(payload: PreviewPayload): string {
  const code = typeof payload.error_code === 'string' ? payload.error_code.trim() : ''
  const msg = typeof payload.error_message === 'string' ? payload.error_message.trim() : ''
  const summary = extractPreviewSummary(payload)
  if (summary && !code && !msg) return summary
  if (code) {
    const translated = operatorReasonLabel(code)
    if (msg && msg !== translated && msg !== code) return `${translated}：${msg}（${code}）`
    return translated !== code ? `${translated}（${code}）` : code
  }
  if (msg) return msg
  if (payload.status === 'cancelled') return '预览已停止'
  if (payload.status === 'expired') return '本次预览已超时过期，请重试'
  return '本次预览未完成，请核对问题、订单权限或联系平台管理员'
}
