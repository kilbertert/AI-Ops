import type { StatusDotStatus } from './ui/status-dot'

export type Tenant = { id: string; name: string; enabled: boolean }

export type Draft = {
  id: string
  name: string
  enabled: boolean
  gateway_url: string
  cpms_base_url: string
  company_gateway_url: string
  deployment_target: string
  credential_ref: string
  timezone: string
  tenants: Tenant[]
}

export type Effective = Omit<Draft, 'deployment_target' | 'credential_ref' | 'timezone'>

export type SavedDraft = {
  environment: string
  revision: number
  draft: Draft
  registry_changed: boolean
}

export type ConsumerSource = {
  app_id: string
  name: string
  version_no: number
}

export type OverviewCapability = {
  state: 'passed' | 'blocked' | 'pending' | 'expired' | 'unverified'
  error_code: string
  observed_at: number | null
  task_id: string
}

export type OverviewApp = {
  app_id: string
  version_no: number | null
  state: 'active' | 'disabled' | 'candidate' | 'unprepared'
  source: 'runtime' | 'task_receipt' | 'none'
}

export type OverviewTenant = {
  id: string
  name: string
  admission: 'enabled' | 'disabled' | 'draft_only'
  effective_enabled: boolean
  draft_enabled: boolean | null
  workspace: { id: string; state: string; source: string }
  knowledge: {
    knowledge_base_id: string
    connection_id: string
    active_grants: number
    state: string
  }
  apps: { operator: OverviewApp; consumer: OverviewApp }
  capabilities: {
    consumer: OverviewCapability
    order: OverviewCapability
    offline: OverviewCapability
  }
  accuracy_confirmed: boolean
  latest_task: {
    id: string
    action: string
    state: string
    phase: string
    error_code: string
    updated_at: number
  } | null
}

export type OverviewNode =
  | {
      source: 'heartbeat'
      node_id: string
      status: 'online' | 'stale'
      observed_at: number
      age_seconds: number
      version: string
      tool_contract: string
      schemas: string[]
      tools_compatible: boolean
      available_tools: string[]
    }
  | {
      source: 'task_receipt'
      node_id: string
      status: 'observed' | 'reconcile' | 'blocked' | 'expired' | 'unobserved'
      observed_at: number | null
      version: string
      remote_hostname: string
      service_user_present: boolean | null
      installation: string
      task_id: string
      task_action: string
    }

export type OverviewEnvironment = {
  id: string
  name: string
  is_control: boolean
  status: 'active' | 'disabled' | 'draft_only'
  enabled: boolean
  draft_revision: number | null
  registry_changed: boolean
  tenant_count: number
  enabled_tenant_count: number
  active_route_count: number
  nodes: OverviewNode[]
  tenants: OverviewTenant[]
  latest_task: {
    id: string
    action: string
    tenant_id: string
    state: string
    phase: string
    error_code: string
    updated_at: number
  } | null
}

export type EnvironmentOverview = {
  schema: string
  session_environment?: string
  control_environment: string
  control_execution_environment: string
  control_version: string
  generated_at: number
  registry_revision: number
  environments: OverviewEnvironment[]
}

export type Catalogue = {
  registry_revision: number
  session_environment?: string
  can_create: boolean
  effective: Effective[]
  drafts: SavedDraft[]
  overview?: EnvironmentOverview
}

export type Plan = {
  id: string
  state: 'blocked' | 'expired'
  executable: false
  draft_revision: number
  registry_revision: number
  config_sha256?: string
  projection_sha256?: string
  source_revision?: string
  checks: { id: string; capability?: string; state: 'passed' | 'blocked' | 'pending' }[]
}

export type SiteTask = {
  id: string
  action?: string
  tenant_id?: string
  environment?: string
  plan_id: string
  state: string
  cancel_requested: boolean
  error_code: string
  result: {
    workspace_id?: string
    knowledge_base_id?: string
    connection_id?: string
    app_id?: string
    scope?: string
    phase?: string
    activated?: boolean
    installation?: string
    initial_installation?: string
    result?: string
    version?: string
    evidence?: {
      remote_hostname?: string
      machine_id_sha256?: string
      service_user_present?: boolean
    }
    steps?: { id: string; action: string; state: string; error_code: string }[]
    stages?: {
      id: string
      action: string
      state: string
      error_code: string
      version?: string
      installation?: string
      checks?: { id?: string; capability?: string; state: string; error_code?: string }[]
    }[]
    ready_to_publish?: boolean
    validation_task_id?: string
    registration_task_id?: string
    installation_task_id?: string
    preparation_task_id?: string
    checks?: { id?: string; capability?: string; state: string; error_code?: string }[]
  }
}

export type WorkspaceTab = 'onboard' | 'releases' | 'config' | 'ops'
export type TaskFilter = 'all' | 'active' | 'lifecycle' | 'single'
export type BadgeTone = 'success' | 'warning' | 'error' | 'info' | 'neutral'

export const publicationPhases: Record<string, string> = {
  readiness: '核验前置',
  capacity: '并发容量验证',
  central: '共享应用发布',
  target: '目标配置准备',
  staged: '目标配置已准备',
  verify: '正式接线验证',
  source: '同步配置来源',
  activate: '切换准入',
  activated: '准入已启用',
  restoring: '正在恢复',
  restored: '已恢复',
}

export const taskLabels: Record<string, string> = {
  queued: '等待执行',
  running: '执行中',
  reconcile: '待核对',
  observed: '已完成',
  blocked: '检查受阻',
  cancelled: '已取消',
  expired: '已过期',
}

export const preparationSteps: Record<string, string> = {
  'site-install': '空机初装',
  'site-preflight': '现场预检',
  'workspace-prepare': '工作区',
  'knowledge-prepare': '知识资源',
  'knowledge-connect': '知识连接',
  'operator-prepare': '管家候选',
  'consumer-prepare': '客服候选',
}

export const taskActionLabels: Record<string, string> = {
  ...preparationSteps,
  'tenant-onboard': '一键开通',
  'environment-publish': '正式开通',
  'candidate-prepare': '候选准备',
  'candidate-install': '停用候选安装',
  'candidate-register': '候选运行登记',
  'candidate-validate': '业务技术验证',
  'host-verify': '主机身份验收',
}

export const onboardingStageLabels: Record<string, string> = {
  'candidate-prepare': '资源准备',
  'candidate-install': '停用安装',
  'candidate-register': '运行登记',
  'candidate-validate': '技术验证',
}

export const initialInstallationLabels: Record<string, string> = {
  installed: '已装',
  unchanged: '无变更（已装）',
  already_installed: '已装（原安装保留）',
  not_installed: '未安装',
  unconfirmed: '待核对',
  not_executed: '未执行',
}

export const checkLabels: Record<string, string> = {
  workspace: '候选工作区',
  knowledge: '知识资源',
  connection: '候选知识连接',
  references: '部署与配置引用',
  application: '应用制品摘要',
  installer: '安装器摘要',
  configuration: '配置文件摘要',
  'declared-revision': '制品声明修订一致',
  'application-contents': '应用归档成员与清单',
  'installer-contents': '安装器归档成员与清单',
  'embedded-revision': '包内修订与声明一致',
  'config-projection': '配置与目录一致性',
  'host-identity': '目标主机身份',
  'local-path-identity': '本地安装归属',
  'installed-artifact': '已安装制品',
  registry: '目录一致性',
  recovery: '待恢复状态',
  'service-readiness': '服务版本与监听',
  'schema-inflight': '数据库与在飞任务',
  'resource-headroom': '启动资源余量',
  'managed-host-identity': '独立主机身份验收',
  'formal-network': '正式网络',
  capacity: '现场容量',
  network: '正式双向网络',
  business: '业务能力验证',
}

export const capabilityLabels: Record<string, string> = {
  consumer: '智能客服',
  order: '异常订单',
  offline: '离线分析',
}

export const empty = (): Draft => ({
  id: '',
  name: '',
  enabled: false,
  gateway_url: '',
  cpms_base_url: '',
  company_gateway_url: '',
  deployment_target: '',
  credential_ref: '',
  timezone: '',
  tenants: [],
})

export const fieldGroups = [
  {
    title: '基础标识',
    description: '环境唯一编号、名称与默认时区（例：Asia/Shanghai）',
    items: [
      ['id', '环境编号', 32, '如 95、41'],
      ['name', '环境名称', 128, '如 平高测试环境'],
      ['timezone', '时区', 64, 'Asia/Shanghai'],
    ],
  },
  {
    title: 'HTTPS 服务端点',
    description: '全部外部地址须使用 HTTPS',
    items: [
      ['company_gateway_url', '公司网关地址', 2048, 'https://api.example.com'],
      ['gateway_url', 'AI-Ops 入口地址', 2048, 'https://gateway.example.com'],
      ['cpms_base_url', 'CPMS API 地址', 2048, 'https://cpms.example.com'],
    ],
  },
  {
    title: '受管部署引用',
    description: '填写已登记的引用名称，禁止填写明文口令或令牌',
    items: [
      ['deployment_target', '部署目标引用', 64, '如 host-95'],
      ['credential_ref', '凭据引用', 64, '如 config-95'],
    ],
  },
] as const

export const environmentStatusLabels: Record<string, string> = {
  active: '已启用',
  disabled: '已停用',
  draft_only: '仅草稿',
}

export const tenantAdmissionLabels: Record<string, string> = {
  enabled: '已启用',
  disabled: '未启用',
  draft_only: '仅草稿',
}

export const workspaceStateLabels: Record<string, string> = {
  ready: '就绪',
  created: '已创建',
  creating: '创建中',
  pending: '准备中',
  unknown: '待核对',
  failed: '异常',
  unprepared: '未准备',
}

export const appStateLabels: Record<string, string> = {
  active: '运行中',
  disabled: '已停用',
  candidate: '候选停用',
  unprepared: '未准备',
}

export const capabilityStateLabels: Record<string, string> = {
  passed: '通过',
  blocked: '阻塞',
  pending: '待验证',
  expired: '过期',
  unverified: '未验证',
}

export const nodeStatusLabels: Record<string, string> = {
  online: '在线',
  stale: '心跳超时',
  observed: '已观察',
  reconcile: '待核对',
  blocked: '受阻',
  expired: '回执过期',
  unobserved: '未观察',
}

export const badgeToneStyles: Record<BadgeTone, { wrap: string; dot: StatusDotStatus }> = {
  success: {
    wrap: 'bg-components-badge-bg-green-soft text-text-success border-state-success-active/50',
    dot: 'success',
  },
  warning: {
    wrap: 'bg-components-badge-bg-orange-soft text-text-warning border-state-warning-active/40',
    dot: 'warning',
  },
  error: {
    wrap: 'bg-components-badge-bg-red-soft text-text-destructive border-state-destructive-border',
    dot: 'error',
  },
  info: {
    wrap: 'bg-components-badge-bg-blue-light-soft text-text-accent border-divider-accent',
    dot: 'normal',
  },
  neutral: {
    wrap: 'bg-components-badge-bg-gray-soft text-text-tertiary border-divider-subtle',
    dot: 'disabled',
  },
}

export function envTone(status: string): BadgeTone {
  if (status === 'active' || status === 'enabled') return 'success'
  if (status === 'draft_only') return 'warning'
  return 'neutral'
}

export function taskTone(state: string): BadgeTone {
  if (state === 'observed') return 'success'
  if (state === 'queued' || state === 'running') return 'info'
  if (state === 'reconcile') return 'warning'
  if (state === 'blocked' || state === 'expired') return 'error'
  return 'neutral'
}

export function capabilityTone(state: string): BadgeTone {
  if (state === 'passed') return 'success'
  if (state === 'blocked') return 'error'
  if (state === 'pending' || state === 'expired') return 'warning'
  return 'neutral'
}

export function nodeTone(status: string): BadgeTone {
  if (status === 'online' || status === 'observed') return 'success'
  if (status === 'stale' || status === 'reconcile' || status === 'expired') return 'warning'
  if (status === 'blocked') return 'error'
  return 'neutral'
}

export function appTone(state: string): BadgeTone {
  if (state === 'active') return 'success'
  if (state === 'candidate') return 'info'
  if (state === 'disabled') return 'warning'
  return 'neutral'
}

export function stageBoxClass(state: string): string {
  if (state === 'observed')
    return 'border-state-success-active/40 bg-components-badge-bg-green-soft/60'
  if (state === 'running' || state === 'queued')
    return 'border-divider-accent/70 bg-components-badge-bg-blue-light-soft/70'
  if (state === 'reconcile')
    return 'border-state-warning-active/40 bg-components-badge-bg-orange-soft/60'
  if (state === 'blocked' || state === 'expired')
    return 'border-state-destructive-border bg-components-badge-bg-red-soft/60'
  return 'border-divider-subtle bg-background-section-burn/70'
}

export function taskActionIcon(action?: string): string {
  if (action === 'tenant-onboard') return 'i-ri-rocket-line'
  if (action === 'environment-publish') return 'i-ri-checkbox-circle-line'
  if (action === 'host-verify') return 'i-ri-shield-check-line'
  if (action === 'site-install' || action === 'candidate-install') return 'i-ri-server-line'
  if (action === 'candidate-validate') return 'i-ri-pulse-line'
  return 'i-ri-terminal-box-line'
}

export function formatTimestamp(ts: number | null | undefined): string {
  if (!ts || !Number.isFinite(ts)) return '—'
  const date = new Date(ts * 1000)
  return Number.isNaN(date.getTime())
    ? '—'
    : `${date.toISOString().replace('T', ' ').slice(0, 19)}Z`
}

export function confirmAction(message: string): boolean {
  // oxlint-disable-next-line eslint/no-alert -- Explicit confirmation gate preserved for onboarding safety & browser specs.
  return window.confirm(message)
}

export function isLifecycleTask(item: SiteTask): boolean {
  return ['tenant-onboard', 'environment-publish'].includes(item.action || '')
}

export function isPublishReadyOnboard(item: SiteTask): boolean {
  return (
    item.action === 'tenant-onboard' &&
    item.state === 'observed' &&
    Boolean(item.result.ready_to_publish)
  )
}

// 与服务端发布闸门同口径（onboarding/publication.py 的 submit）：观察通过、未取消、
// 三项能力全部 passed。验证任务 checks 只按 capability 生成（onboarding/validation.py），
// 故三项 capability 均 passed 即等价于验证范围完整且全部检查通过。
export function isFullValidationReady(item: SiteTask): boolean {
  if (item.action !== 'candidate-validate' || item.state !== 'observed' || item.cancel_requested)
    return false
  const passed = new Set(
    (item.result.checks || [])
      .filter((check) => check.state === 'passed' && check.capability)
      .map((check) => check.capability),
  )
  return ['consumer', 'order', 'offline'].every((cap) => passed.has(cap))
}

export function checkDisplay(check: { id?: string; capability?: string; state: string }) {
  const tone: BadgeTone =
    check.state === 'passed' ? 'success' : check.state === 'blocked' ? 'error' : 'neutral'
  const label = checkLabels[check.id || ''] || capabilityLabels[check.capability || ''] || check.id
  const stateText =
    check.state === 'passed' ? '通过' : check.state === 'blocked' ? '阻塞' : '未验证'
  return { tone, label, stateText }
}

export function summarizeNodeCell(env: OverviewEnvironment): string {
  const primary =
    env.nodes.find((node) => node.source === 'heartbeat' && node.status === 'online') ??
    env.nodes[0]
  if (!primary) return env.is_control ? '无在线心跳' : '待观察'
  if (primary.source === 'heartbeat') {
    const state = nodeStatusLabels[primary.status] || primary.status
    const compat = primary.tools_compatible
      ? ` · ${primary.available_tools.length} 工具`
      : ' · 工具待升级'
    return `${primary.node_id}（${state}${compat}）`
  }
  const state = nodeStatusLabels[primary.status] || primary.status
  return primary.version ? `v${primary.version} · ${state}` : state
}
