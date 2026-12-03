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
  tenant_id?: string
  tenant_name?: string
  agent_id?: string
}

export function formatConsumerSourceLabel(source: ConsumerSource): string {
  const rawName = (source.name || '').trim()
  const isInternalUuidName = /^consumer-[0-9a-f-]{16,}$/i.test(rawName)
  if (isInternalUuidName) {
    return source.tenant_name
      ? `${source.tenant_name} · 智能客服模板 (v${source.version_no})`
      : `标准智能客服模板 (v${source.version_no})`
  }
  if (source.tenant_name && rawName && !rawName.includes(source.tenant_name)) {
    return `${source.tenant_name} · ${rawName} (v${source.version_no})`
  }
  return `${rawName || '智能客服模板'} · v${source.version_no}`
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
  updated_at?: number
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
  reconcile: '核对中',
  observed: '已完成',
  blocked: '执行受阻',
  cancelled: '已取消',
  expired: '已过期',
}

export const preparationSteps: Record<string, string> = {
  'site-install': '服务器初始化',
  'site-preflight': '目标环境连通核验',
  'workspace-prepare': '创建租户工作区',
  'knowledge-prepare': '初始化知识库',
  'knowledge-connect': '连接知识检索服务',
  'operator-prepare': '初始化管家智能体',
  'consumer-prepare': '初始化客服智能体',
}

export const taskActionLabels: Record<string, string> = {
  ...preparationSteps,
  'tenant-onboard': '一键开通',
  'environment-publish': '正式启用',
  'candidate-prepare': '初始化智能体与知识库',
  'candidate-install': '同步环境服务配置',
  'candidate-register': '注册租户运行路由',
  'candidate-validate': '连通性与能力自检',
  'host-verify': '主机身份核验',
}

export const onboardingStageLabels: Record<string, string> = {
  'candidate-prepare': '初始化智能体与知识库',
  'candidate-install': '同步环境服务配置',
  'candidate-register': '注册租户运行路由',
  'candidate-validate': '连通性与能力自检',
}

const taskErrorDescriptions: Record<string, string> = {
  ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH:
    '目标环境的管家工具与本次配置不兼容，安装未通过。请核对目标版本后重试。',
  ENVIRONMENT_INSTALLATION_OBSERVATION_REQUIRED:
    '尚未确认目标环境的安装结果。请在「运行与排查」核对原任务，先不要再次安装。',
  ENVIRONMENT_INSTALLATION_HEALTH_FAILED: '目标网关未通过健康检查。请先检查服务状态和端口。',
  ENVIRONMENT_INSTALLATION_ACTIVE_TENANT_PROTECTED:
    '检测到该租户已在运行中，系统已拦截覆盖操作以保护现网服务。',
  ENVIRONMENT_INSTALLATION_BASELINE_CHANGED:
    '目标主机运行基线在执行期间发生变化，需要重新核对后才能继续。',
  ENVIRONMENT_INSTALLATION_RECOVERY_REQUIRED:
    '目标主机存在未完成的恢复标记，正在自动对账确认中；如持续未恢复，请在「运行与排查」核对主机状态。',
  ENVIRONMENT_INSTALLATION_CONFIG_REQUIRED:
    '当前环境尚未配置目标主机安装引用，请先完善环境连接配置或使用「环境操作」中的「接入新服务器」。',
  ENVIRONMENT_TASK_PLAN_EXPIRED: '本次开通校验窗口已过期或环境配置已更新，需要重新核对计划。',
  ENVIRONMENT_TASK_BUSY: '当前环境已有正在执行的开通或发布任务，请等待当前任务完成后再试。',
  ENVIRONMENT_TASK_OBSERVATION_REQUIRED: '前置资源或主机核验未完成，请先核对目标主机和资源状态。',
  ENVIRONMENT_MANAGEMENT_FORBIDDEN: '当前账号缺少该环境的开通管理权限，请联系平台管理员确认授权。',
  SETUP_CONSUMER_PLUGIN_FAILED:
    '客服知识库插件授权校验未通过，请稍后重试或在「运行与排查」检查知识服务连通性。',
  SETUP_SOURCE_NOT_AVAILABLE: '未找到可用的标准客服模板，请先在控制环境发布至少一个客服应用版本。',
  SETUP_SOURCE_CHANGED: '所选客服模板版本已更新，请重新点击「一键开通」加载最新版本。',
}

export function describeTaskError(errorCode?: string): string {
  if (!errorCode) return '执行未通过校验。请展开详情核对失败阶段。'
  return taskErrorDescriptions[errorCode] || '开通未完成。请展开详情查看失败阶段和错误码。'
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
    !item.cancel_requested &&
    Boolean(item.result.ready_to_publish)
  )
}

// 与服务端发布闸门同口径（onboarding/publication.py 的 submit）：观察通过、未取消、
// 三项能力全部 passed。验证任务 checks 只按 capability 生成（onboarding/validation.py），
// 故三项 capability 均 passed 即等价于验证范围完整且全部检查通过。
export function isFullValidationReady(item: SiteTask): boolean {
  if (item.action !== 'candidate-validate' || item.state !== 'observed' || item.cancel_requested)
    return false
  if (item.result.checks?.some((check) => check.state !== 'passed')) return false
  const passed = new Set(
    (item.result.checks || [])
      .filter((check) => check.state === 'passed' && check.capability)
      .map((check) => check.capability),
  )
  return ['consumer', 'order', 'offline'].every((cap) => passed.has(cap))
}

type TenantStep =
  | 'new'
  | 'running'
  | 'validate'
  | 'publish'
  | 'retry'
  | 'inspect'
  | 'lookup'
  | 'missing-registration'

type TenantProgress = {
  step: TenantStep
  task?: SiteTask
  registration?: string
  label: string
  note: string
  tone: BadgeTone
}

// 按最近记录决定下一步；新一轮准备或发布是边界，不向前借旧回执。
export function tenantProgress(tenant: OverviewTenant, tasks: SiteTask[]): TenantProgress {
  const history = tasks.filter(
    (item) =>
      item.tenant_id === tenant.id &&
      (isLifecycleTask(item) ||
        item.action?.startsWith('candidate-') ||
        item.action === 'site-install'),
  )
  const task = history[0]
  const summary = tenant.latest_task
  if (
    summary &&
    !tasks.some((item) => item.id === summary.id) &&
    (!task || summary.updated_at > (task.updated_at ?? 0))
  ) {
    return {
      step: 'lookup',
      tone: 'neutral',
      label: '待核对记录',
      note: '读取最近一次任务后再继续。',
    }
  }
  const inFlight = (item: SiteTask) => ['queued', 'running', 'reconcile'].includes(item.state)
  const running = history.filter(inFlight)
  const active = running.find(isLifecycleTask) || running[0]
  if (active) {
    const stage = active.result.stages?.find((s) =>
      ['running', 'queued', 'reconcile'].includes(s.state),
    )
    return {
      step: 'running',
      task: active,
      tone: 'info',
      label:
        active.action === 'environment-publish'
          ? '发布中'
          : active.action === 'candidate-validate'
            ? '验证中'
            : '开通中',
      note: active.cancel_requested
        ? '正在等待安全取消。'
        : stage
          ? onboardingStageLabels[stage.action]
          : publicationPhases[active.result.phase || ''] || taskLabels[active.state],
    }
  }
  if (
    task &&
    (isFullValidationReady(task) || (isPublishReadyOnboard(task) && task.result.validation_task_id))
  ) {
    return {
      step: 'publish',
      task,
      tone: 'success',
      label: '待确认启用',
      note: '三项业务验证已通过，人工确认后才开放入口。',
    }
  }
  // 旧计划窗到期不抹掉登记事实；服务端用新计划复核原登记的摘要和权限。
  const receipt = history.find((item) => item.action !== 'candidate-validate')
  let registration: string | undefined
  if (
    receipt &&
    !receipt.cancel_requested &&
    ['observed', 'expired', 'blocked'].includes(receipt.state)
  ) {
    if (
      receipt.action === 'candidate-register' &&
      ['registered', 'unchanged'].includes(receipt.result.result || '')
    ) {
      registration = receipt.id
    } else if (receipt.action === 'tenant-onboard') {
      const stage = receipt.result.stages?.find(
        (s) => s.action === 'candidate-register' && s.state === 'observed',
      )
      registration =
        stage?.id ||
        (receipt.state === 'observed' ? receipt.result.registration_task_id : undefined)
    }
  }
  if (registration) {
    const failed = task?.state === 'blocked'
    return {
      step: 'validate',
      task,
      registration,
      tone: failed ? 'error' : 'warning',
      label: failed ? '验证受阻' : '待业务验证',
      note: failed ? describeTaskError(task.error_code) : '已安装，尚未对外开放。',
    }
  }
  if (
    task?.action === 'candidate-validate' &&
    ['blocked', 'expired'].includes(task.state) &&
    !tasks.some(inFlight)
  ) {
    return {
      step: 'missing-registration',
      task,
      label: task.state === 'blocked' ? '验证受阻' : '验证已过期',
      tone: task.state === 'blocked' ? 'error' : 'warning',
      note: '当前记录中找不到原登记，无法直接验证。核对后可在详情中重新准备。',
    }
  }
  if (!task) return { step: 'new', tone: 'neutral', label: '待开通', note: '' }
  if (
    task.action === 'tenant-onboard' &&
    (task.state === 'blocked' || task.state === 'cancelled' || task.state === 'expired')
  ) {
    return {
      step: 'retry',
      task,
      tone: task.error_code && task.state !== 'cancelled' ? 'error' : 'neutral',
      label: task.state === 'cancelled' ? '已取消' : task.error_code ? '开通受阻' : '准备已过期',
      note:
        task.error_code && task.state !== 'cancelled'
          ? describeTaskError(task.error_code)
          : '可按当前配置重新准备。',
    }
  }
  if (task.action === 'environment-publish' && task.result.phase === 'restored') {
    return {
      step: 'retry',
      task,
      tone: 'neutral',
      label: '已撤回',
      note: '本次启用已撤回，可按当前配置重新准备。',
    }
  }
  return {
    step: 'inspect',
    task,
    tone: task.state === 'blocked' ? 'error' : 'neutral',
    label: task.state === 'blocked' ? '需要排查' : '待核对',
    note: task.error_code ? describeTaskError(task.error_code) : '请在运行记录中核对最近一次任务。',
  }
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
