import { useState } from 'react'
import type { StudioTarget } from './aiops-agent-studio'
import { Button } from './ui/button'
import { Checkbox } from './ui/checkbox'
import { Input } from './ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectItemIndicator,
  SelectItemText,
  SelectTrigger,
  SelectValue,
} from './ui/select'
import { StatusDot } from './ui/status-dot'
import {
  CopyableChip,
  PublishConfirmButton,
  StatusPill,
} from './aiops-environments-shared'
import {
  type ConsumerSource,
  type Draft,
  type OverviewEnvironment,
  type OverviewTenant,
  type Plan,
  type SavedDraft,
  type SiteTask,
  type WorkspaceTab,
  appStateLabels,
  appTone,
  badgeToneStyles,
  capabilityStateLabels,
  capabilityTone,
  checkDisplay,
  confirmAction,
  describeTaskError,
  envTone,
  formatConsumerSourceLabel,
  onboardingStageLabels,
  publicationPhases,
  stageBoxClass,
  taskActionIcon,
  taskActionLabels,
  taskLabels,
  taskTone,
  tenantAdmissionLabels,
  workspaceStateLabels,
} from './aiops-environments-types'

export type EnvironmentOnboardTabProps = {
  selected: string
  sessionEnv: string
  isScopedReadonly: boolean
  canCreate: boolean
  busy: boolean
  dirty: boolean
  draftReady: boolean
  overviewBusy: boolean
  canOpenRawContainer: boolean
  workspaceBusyKey: string
  draft: Draft
  saved?: SavedDraft
  selectedOverview: OverviewEnvironment | null
  plan: Plan | null
  expiredPlanIds: string[]
  hasValidPlan: boolean
  hasReadyOnboard: boolean
  hasActivated: boolean
  readyToPublishOnboard?: SiteTask
  readyToPublishValidate?: SiteTask
  pendingPublishOnboardIds: Set<string>
  tasks: SiteTask[]
  focusedLifecycleTasks: SiteTask[]
  taskError: string
  consumerSources: ConsumerSource[]
  consumerSource: string
  onboardCaseRef: string
  onboardCaseInvalid: boolean
  onboardInitial: boolean
  onboardLaunchingTenant: string
  expandedTenants: Record<string, boolean>
  tenantNameOf: (tenantId?: string) => string
  onOneClickOnboard: (tenantId: string) => void
  onOpenWizard: () => void
  onPreflight: (readback?: boolean) => void
  onGoToTab: (tab: WorkspaceTab) => void
  onRefreshOverview: () => void
  onSiteTasks: (payload?: Record<string, unknown>) => void
  onConsumerSourceChange: (next: string) => void
  onOnboardCaseRefChange: (next: string) => void
  onOnboardInitialChange: (next: boolean) => void
  onToggleTenantExpanded: (tenantId: string) => void
  onOpenStudio?: (target: StudioTarget) => void
  onOpenTenantWorkspace: (workspaceId: string, knowledge?: boolean) => void
  onSwitchEnvironmentLogin: (envId: string) => void
}

function fallbackTenantOverview(tenant: { id: string; name: string }): OverviewTenant {
  return {
    id: tenant.id,
    name: tenant.name || tenant.id,
    admission: 'disabled',
    effective_enabled: false,
    draft_enabled: false,
    workspace: { id: '', state: 'unprepared', source: 'none' },
    knowledge: { knowledge_base_id: '', connection_id: '', active_grants: 0, state: 'unprepared' },
    apps: {
      operator: { app_id: '', version_no: null, state: 'unprepared', source: 'none' },
      consumer: { app_id: '', version_no: null, state: 'unprepared', source: 'none' },
    },
    capabilities: {
      consumer: { state: 'unverified', error_code: '', observed_at: null, task_id: '' },
      order: { state: 'unverified', error_code: '', observed_at: null, task_id: '' },
      offline: { state: 'unverified', error_code: '', observed_at: null, task_id: '' },
    },
    accuracy_confirmed: false,
    latest_task: null,
  }
}

export default function EnvironmentOnboardTab({
  selected,
  sessionEnv,
  isScopedReadonly,
  canCreate,
  busy,
  dirty,
  draftReady,
  overviewBusy,
  canOpenRawContainer,
  workspaceBusyKey,
  draft,
  saved,
  selectedOverview,
  plan,
  expiredPlanIds,
  readyToPublishOnboard,
  readyToPublishValidate,
  pendingPublishOnboardIds,
  tasks,
  focusedLifecycleTasks,
  taskError,
  consumerSources,
  consumerSource,
  onboardCaseRef,
  onboardCaseInvalid,
  onboardInitial,
  onboardLaunchingTenant,
  expandedTenants,
  tenantNameOf,
  onOneClickOnboard,
  onOpenWizard,
  onPreflight,
  onGoToTab,
  onRefreshOverview,
  onSiteTasks,
  onConsumerSourceChange,
  onOnboardCaseRefChange,
  onOnboardInitialChange,
  onToggleTenantExpanded,
  onOpenStudio,
  onOpenTenantWorkspace,
  onSwitchEnvironmentLogin,
}: EnvironmentOnboardTabProps) {
  const [showOptions, setShowOptions] = useState(false)

  // 合并总览与草稿租户，保证每个租户仅呈现一次，彻底消除页面中重复租户列表。
  const unifiedTenants: OverviewTenant[] = (() => {
    const byId = new Map<string, OverviewTenant>()
    for (const tenant of selectedOverview?.tenants ?? []) {
      byId.set(tenant.id, tenant)
    }
    for (const draftTenant of draft.tenants) {
      if (!byId.has(draftTenant.id)) {
        byId.set(draftTenant.id, fallbackTenantOverview(draftTenant))
      }
    }
    return Array.from(byId.values())
  })()

  const enabledCount = unifiedTenants.filter((t) => t.effective_enabled).length
  const hasDisabledTenants = unifiedTenants.some((t) => !t.effective_enabled)
  const isV2ActiveWithoutDraft = Boolean(
    !saved && !dirty && selectedOverview?.enabled && selectedOverview.enabled_tenant_count > 0,
  )
  const hostAlreadyInstalled = Boolean(
    selectedOverview?.nodes.some(
      (node) =>
        (node.source === 'task_receipt' &&
          (node.installation === 'installed' || Boolean(node.version))) ||
        (node.source === 'heartbeat' && node.status === 'online'),
    ),
  )
  const activeSourceObj =
    consumerSource ? consumerSources.find((s) => s.app_id === consumerSource) : consumerSources[0]

  const findTenantTasks = (tenantId: string) => {
    const tenantLifecycle = tasks.filter(
      (item) =>
        item.tenant_id === tenantId &&
        (item.action === 'tenant-onboard' || item.action === 'environment-publish'),
    )
    const active = tenantLifecycle.find((item) =>
      ['queued', 'running', 'reconcile'].includes(item.state),
    )
    const readyPublish = tenantLifecycle.find((item) => pendingPublishOnboardIds.has(item.id))
    const latest = tenantLifecycle[0] ?? null
    const blocked = !active && !readyPublish && latest?.state === 'blocked' ? latest : null
    return { active, readyPublish, latest, blocked }
  }

  return (
    <div
      id="aiops-panel-onboard"
      role="tabpanel"
      aria-labelledby="aiops-tab-onboard"
      className="space-y-5"
    >
      {/* 1. 条件化顶部提示：仅当确实需要人工介入或确认发布时展示，无噪音废话 */}
      {!selected && !canCreate && (
        <section
          aria-label="环境授权提示"
          className="aiops-glass-elevated rounded-2xl p-6"
        >
          <div className="flex items-start gap-3">
            <span
              aria-hidden="true"
              className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-components-badge-bg-gray-soft text-text-tertiary"
            >
              <span className="i-ri-information-line size-5" />
            </span>
            <div className="space-y-1">
              <h3 className="system-md-semibold text-text-primary">
                当前账号暂无已分配的业务环境
              </h3>
              <p className="system-xs-regular text-text-secondary">
                请联系平台管理员为当前账号分配环境授权后刷新页面。
              </p>
            </div>
          </div>
        </section>
      )}

      {!isScopedReadonly && selected && readyToPublishOnboard && draftReady && (
        <section
          aria-label="待确认正式启用"
          className="aiops-glass-elevated rounded-2xl border-state-success-active/60 bg-linear-to-br from-components-badge-bg-green-soft/55 via-transparent to-transparent p-5"
        >
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="flex items-start gap-3">
              <span
                aria-hidden="true"
                className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-components-icon-bg-green-soft text-text-success"
              >
                <span className="i-ri-checkbox-circle-fill size-5" />
              </span>
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <StatusPill tone="success">开通准备就绪</StatusPill>
                  <h3 className="system-md-semibold text-text-primary">
                    确认正式启用：{tenantNameOf(readyToPublishOnboard.tenant_id)}
                  </h3>
                </div>
                <p className="system-xs-regular text-text-secondary">
                  候选已通过技术自检。确认后才会开放正式服务入口。
                </p>
              </div>
            </div>
            <PublishConfirmButton
              item={readyToPublishOnboard}
              plan={plan}
              expiredPlanIds={expiredPlanIds}
              busy={busy}
              dirty={dirty}
              registryChanged={Boolean(saved?.registry_changed)}
              onSubmitTask={onSiteTasks}
            />
          </div>
        </section>
      )}

      {!isScopedReadonly &&
        selected &&
        !readyToPublishOnboard &&
        readyToPublishValidate &&
        draftReady && (
          <section
            aria-label="能力验证就绪"
            className="aiops-glass-elevated rounded-2xl border-state-success-active/60 bg-linear-to-br from-components-badge-bg-green-soft/55 via-transparent to-transparent p-5"
          >
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="flex items-start gap-3">
                <span
                  aria-hidden="true"
                  className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-components-icon-bg-green-soft text-text-success"
                >
                  <span className="i-ri-shield-check-line size-5" />
                </span>
                <div className="space-y-1">
                  <h3 className="system-md-semibold text-text-primary">
                    能力自检已通过：{tenantNameOf(readyToPublishValidate.tenant_id)}
                  </h3>
                  <p className="system-xs-regular text-text-secondary">
                    三项业务连通性自检已完成，请前往「运行与排查」发起正式启用。
                  </p>
                </div>
              </div>
              <Button
                type="button"
                variant="primary"
                onClick={() => onGoToTab('ops')}
              >
                前往正式启用
              </Button>
            </div>
          </section>
        )}

      {!isScopedReadonly &&
        selected &&
        !draftReady &&
        !isV2ActiveWithoutDraft && (
          <section
            aria-label="配置前置提示"
            className="aiops-glass-elevated rounded-2xl border-state-warning-active/40 bg-components-badge-bg-orange-soft/35 p-5"
          >
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="flex items-start gap-3">
                <span
                  aria-hidden="true"
                  className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-components-icon-bg-orange-soft text-text-warning"
                >
                  <span className="i-ri-settings-3-line size-5" />
                </span>
                <div className="space-y-1">
                  <h3 className="system-md-semibold text-text-primary">
                    {dirty
                      ? '有未保存的连接配置修改'
                      : !saved
                        ? '完善环境连接配置后即可一键开通'
                        : '环境目录已更新，请先确认配置'}
                  </h3>
                  <p className="system-xs-regular text-text-secondary">
                    {!saved
                      ? '如为全新客户服务器，也可直接使用右上角「5 步自助开通向导」自动完成基建与开通。'
                      : '保存连接配置后，直接点击下方租户的「一键开通」即可自动完成全部准备。'}
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {!saved && (
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={onOpenWizard}
                  >
                    使用自助向导
                  </Button>
                )}
                <Button
                  type="button"
                  variant="primary"
                  onClick={() => onGoToTab('config')}
                >
                  前往连接配置
                </Button>
              </div>
            </div>
          </section>
        )}

      {/* 2. 单一统一「租户管理与一键开通」卡片 */}
      {selected && (
        <section
          aria-label="租户与能力总览"
          className="aiops-glass-elevated overflow-hidden rounded-2xl"
        >
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-divider-subtle px-6 py-4">
            <div className="flex flex-wrap items-center gap-2.5">
              <span
                aria-hidden="true"
                className="flex size-7 items-center justify-center rounded-lg bg-components-icon-bg-green-soft text-text-success"
              >
                <span className="i-ri-group-2-line size-4" />
              </span>
              <h3 className="system-md-semibold text-text-primary">租户管理</h3>
              <span className="rounded-full bg-background-section-burn px-2.5 py-0.5 text-[11px] font-medium text-text-tertiary tabular-nums">
                {enabledCount}/{unifiedTenants.length} 已启用
              </span>
              {!isScopedReadonly && hasDisabledTenants && activeSourceObj && (
                <span className="hidden rounded-full bg-components-badge-bg-blue-light-soft/60 px-2.5 py-0.5 text-[11px] text-text-accent sm:inline-flex">
                  默认模板：{formatConsumerSourceLabel(activeSourceObj)}
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              {!isScopedReadonly && draftReady && hasDisabledTenants && (
                <Button
                  type="button"
                  variant="ghost"
                  size="small"
                  aria-expanded={showOptions}
                  onClick={() => {
                    const next = !showOptions
                    setShowOptions(next)
                    if (next && consumerSources.length === 0) {
                      onSiteTasks({ consumer_sources: true })
                    }
                  }}
                >
                  <span
                    aria-hidden="true"
                    className="mr-1 i-ri-equalizer-line size-3.5"
                  />
                  {showOptions ? '收起开通选项' : '开通选项'}
                </Button>
              )}
              <Button
                type="button"
                variant="ghost"
                size="small"
                disabled={busy || overviewBusy}
                onClick={() => onRefreshOverview()}
              >
                <span
                  aria-hidden="true"
                  className={`mr-1 i-ri-refresh-line size-3.5 ${overviewBusy ? 'animate-spin' : ''}`}
                />
                刷新
              </Button>
            </div>
          </div>

          {/* 折叠按需展开的「开通选项」：95% 常规场景完全隐藏，不打扰主操作 */}
          {!isScopedReadonly && draftReady && hasDisabledTenants && showOptions && (
            <div className="space-y-4 border-b border-divider-subtle bg-background-section-burn/45 px-6 py-4">
              <div className="grid gap-4 md:grid-cols-2">
                <div className="space-y-1.5 system-xs-medium text-text-secondary">
                  <div className="flex items-center justify-between gap-2">
                    <span>客服模板版本</span>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onSiteTasks({ consumer_sources: true })}
                      className="cursor-pointer text-[11px] font-medium text-text-accent hover:underline disabled:opacity-50"
                    >
                      刷新模板
                    </button>
                  </div>
                  <Select
                    value={consumerSource || null}
                    onValueChange={(value) => onConsumerSourceChange(value ?? '')}
                  >
                    <SelectTrigger
                      aria-label="客服模板版本"
                      size="large"
                      className="border border-divider-regular bg-components-panel-bg text-xs"
                    >
                      <SelectValue placeholder="自动选择默认已发布模板">
                        {activeSourceObj
                          ? formatConsumerSourceLabel(activeSourceObj)
                          : consumerSource ? '原模板不可用，请重新选择' : '自动选择默认已发布模板'}
                      </SelectValue>
                    </SelectTrigger>
                    <SelectContent className="w-(--anchor-width)">
                      {consumerSources.map((source) => (
                        <SelectItem key={source.app_id} value={source.app_id}>
                          <SelectItemText>
                            {formatConsumerSourceLabel(source)}
                          </SelectItemText>
                          <SelectItemIndicator />
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <label className="block space-y-1.5 system-xs-medium text-text-secondary">
                  <span>自动验收案例编号（选填）</span>
                  <Input
                    aria-label="自动验收案例编号"
                    value={onboardCaseRef}
                    onChange={(event) => onOnboardCaseRefChange(event.target.value)}
                    placeholder="留空则跳过自动案例验证"
                  />
                  {onboardCaseInvalid && (
                    <span className="block text-[11px] text-text-destructive">
                      仅支持字母、数字、下划线或短横线（1–64 字符）
                    </span>
                  )}
                </label>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3">
                <label className="inline-flex cursor-pointer items-center gap-2 system-xs-regular text-text-secondary">
                  <Checkbox
                    aria-label="首次空白服务器初始化"
                    checked={onboardInitial}
                    onCheckedChange={(value) => onOnboardInitialChange(value === true)}
                  />
                  <span>
                    首次空白服务器初始化
                    <span className="ml-1.5 text-[11px] text-text-tertiary">
                      {hostAlreadyInstalled
                        ? '（已检测到主机已有服务，通常无需勾选）'
                        : '（仅全新未安装主机勾选）'}
                    </span>
                  </span>
                </label>
              </div>

              <details className="group rounded-xl border border-divider-subtle bg-components-panel-bg/80 px-4 py-2.5">
                <summary className="flex cursor-pointer list-none items-center justify-between gap-2 system-xs-medium text-text-tertiary select-none hover:text-text-primary [&::-webkit-details-marker]:hidden">
                  <span>高级排障与计划校验详情</span>
                  <span
                    aria-hidden="true"
                    className="i-ri-arrow-down-s-line size-4 shrink-0 transition-transform group-open:rotate-180"
                  />
                </summary>
                <div className="mt-3 space-y-3 border-t border-divider-subtle pt-3">
                  {plan && (
                    <div className="space-y-2.5">
                      <div className="flex flex-wrap gap-2">
                        <CopyableChip label="计划" value={plan.id} />
                        {plan.config_sha256 && (
                          <CopyableChip label="配置摘要" value={plan.config_sha256} />
                        )}
                      </div>
                      {plan.checks.length > 0 && (
                        <ul className="flex flex-wrap gap-1.5">
                          {plan.checks.map((check) => {
                            const { tone, label, stateText } = checkDisplay(check)
                            return (
                              <li
                                key={check.id}
                                className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] ${badgeToneStyles[tone].wrap}`}
                              >
                                <StatusDot
                                  status={badgeToneStyles[tone].dot}
                                  size="small"
                                />
                                <span>
                                  {label}：{stateText}
                                </span>
                              </li>
                            )
                          })}
                        </ul>
                      )}
                    </div>
                  )}

                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      variant="secondary"
                      size="small"
                      disabled={busy}
                      onClick={() => onPreflight(false)}
                    >
                      仅执行只读预检
                    </Button>
                    {plan && plan.state !== 'expired' && (
                      <>
                        <Button
                          type="button"
                          variant="secondary"
                          size="small"
                          disabled={busy}
                          onClick={() => onSiteTasks({ plan_id: plan.id })}
                        >
                          请求现场核验
                        </Button>
                        <Button
                          type="button"
                          variant="secondary"
                          size="small"
                          disabled={busy}
                          onClick={() =>
                            onSiteTasks({
                              verify_task: 'managed-host-identity',
                              plan_id: plan.id,
                            })
                          }
                        >
                          主机身份核验
                        </Button>
                      </>
                    )}
                  </div>
                </div>
              </details>
            </div>
          )}

          {unifiedTenants.length > 0 ? (
            <ul className="divide-y divide-divider-subtle">
              {unifiedTenants.map((tenant) => {
                const expanded = Boolean(expandedTenants[tenant.id])
                const initialChar = (tenant.name || tenant.id || '?').slice(0, 1)
                const { active, readyPublish, blocked } = findTenantTasks(tenant.id)
                const isLaunching = onboardLaunchingTenant === tenant.id
                const activeStage = active?.result?.stages?.find((s) =>
                  ['queued', 'running', 'reconcile'].includes(s.state),
                )
                const visibleCapabilities = tenant.effective_enabled
                  ? (
                      [
                        ['智能客服', tenant.capabilities.consumer],
                        ['异常订单', tenant.capabilities.order],
                        ['离线分析', tenant.capabilities.offline],
                      ] as const
                    ).filter(([, cap]) =>
                      ['passed', 'blocked', 'pending'].includes(cap.state),
                    )
                  : []

                const rowPill: { tone: 'success' | 'info' | 'warning' | 'error' | 'neutral'; text: string } =
                  tenant.effective_enabled
                    ? { tone: 'success', text: '已启用' }
                    : active
                      ? { tone: 'info', text: '开通中' }
                      : readyPublish
                        ? { tone: 'success', text: '待确认启用' }
                        : blocked
                          ? { tone: 'error', text: '开通受阻' }
                          : {
                              tone: envTone(tenant.admission),
                              text: tenantAdmissionLabels[tenant.admission] || '未启用',
                            }

                return (
                  <li
                    key={tenant.id}
                    className="px-6 py-4 transition-colors hover:bg-background-section-burn/35"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex items-center gap-3">
                        <span
                          aria-hidden="true"
                          className={`flex size-9 shrink-0 items-center justify-center rounded-xl text-xs font-semibold ${
                            tenant.effective_enabled
                              ? 'bg-components-icon-bg-green-soft text-text-success'
                              : 'bg-components-icon-bg-indigo-soft text-text-accent'
                          }`}
                        >
                          {initialChar}
                        </span>
                        <div className="space-y-0.5">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="system-sm-semibold text-text-primary">
                              {tenant.name}
                            </span>
                            <StatusPill tone={rowPill.tone}>{rowPill.text}</StatusPill>
                          </div>
                          <div className="flex flex-wrap items-center gap-2 text-[11px] text-text-tertiary">
                            <span className="font-mono">租户 {tenant.id}</span>
                            {!tenant.effective_enabled && active && (
                              <span className="text-text-accent">
                                ·{' '}
                                {activeStage
                                  ? `正在执行：${onboardingStageLabels[activeStage.action] || activeStage.action}`
                                  : '正在自动执行开通流程…'}
                              </span>
                            )}
                          </div>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        {visibleCapabilities.length > 0 && (
                          <div className="flex flex-wrap items-center gap-1.5">
                            {visibleCapabilities.map(([label, cap]) => {
                              const tone = capabilityTone(cap.state)
                              const boxBg =
                                tone === 'success'
                                  ? 'border-state-success-active/35 bg-components-badge-bg-green-soft/60 text-text-success'
                                  : tone === 'error'
                                    ? 'border-state-destructive-border bg-components-badge-bg-red-soft/70 text-text-destructive'
                                    : 'border-state-warning-active/35 bg-components-badge-bg-orange-soft/60 text-text-warning'
                              return (
                                <span
                                  key={label}
                                  className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] font-medium ${boxBg}`}
                                >
                                  <StatusDot
                                    status={badgeToneStyles[tone].dot}
                                    size="small"
                                  />
                                  <span>
                                    {label}：
                                    {capabilityStateLabels[cap.state] || cap.state}
                                  </span>
                                </span>
                              )
                            })}
                          </div>
                        )}

                        <div className="flex flex-wrap items-center gap-1.5">
                          {tenant.effective_enabled ? (
                            !sessionEnv || selected === sessionEnv ? (
                              <>
                                {onOpenStudio && (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      onOpenStudio({
                                        environment: selected,
                                        tenantId: tenant.id,
                                        appId:
                                          tenant.apps.operator.app_id ||
                                          tenant.apps.consumer.app_id ||
                                          undefined,
                                        entry: tenant.apps.operator.app_id
                                          ? 'operator'
                                          : tenant.apps.consumer.app_id
                                            ? 'consumer'
                                            : 'operator',
                                      })
                                    }
                                    className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-divider-accent/50 bg-state-accent-hover px-2.5 py-1 system-xs-semibold text-text-accent transition-opacity hover:opacity-90"
                                  >
                                    <span
                                      aria-hidden="true"
                                      className="i-ri-robot-2-line size-3.5"
                                    />
                                    <span>智能体工作台</span>
                                  </button>
                                )}
                                {tenant.workspace.id && (
                                  <>
                                    {canOpenRawContainer && (
                                      <button
                                        type="button"
                                        disabled={workspaceBusyKey !== ''}
                                        onClick={() =>
                                          onOpenTenantWorkspace(tenant.workspace.id, false)
                                        }
                                        className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-divider-accent/40 bg-components-badge-bg-blue-light-soft px-2.5 py-1 system-xs-medium text-text-accent transition-colors hover:bg-state-accent-hover disabled:cursor-not-allowed disabled:opacity-60"
                                      >
                                        <span
                                          aria-hidden="true"
                                          className="i-ri-apps-2-line size-3.5"
                                        />
                                        <span>
                                          {workspaceBusyKey === `${tenant.workspace.id}:apps`
                                            ? '切换中…'
                                            : '底层容器排障'}
                                        </span>
                                      </button>
                                    )}
                                    <button
                                      type="button"
                                      disabled={workspaceBusyKey !== ''}
                                      onClick={() =>
                                        onOpenTenantWorkspace(tenant.workspace.id, true)
                                      }
                                      className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-divider-subtle bg-components-panel-bg px-2.5 py-1 system-xs-medium text-text-secondary transition-colors hover:border-divider-regular hover:bg-background-section-burn hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-60"
                                    >
                                      <span
                                        aria-hidden="true"
                                        className="i-ri-book-open-line size-3.5"
                                      />
                                      <span>
                                        {workspaceBusyKey === `${tenant.workspace.id}:kb`
                                          ? '打开中…'
                                          : '进入知识库'}
                                      </span>
                                    </button>
                                  </>
                                )}
                                {tenant.apps.consumer.app_id && (
                                  <a
                                    href={`/app/${encodeURIComponent(tenant.apps.consumer.app_id)}/workflow`}
                                    className="inline-flex items-center gap-1 rounded-lg border border-divider-subtle bg-components-panel-bg px-2.5 py-1 system-xs-medium text-text-secondary transition-colors hover:border-divider-regular hover:bg-background-section-burn hover:text-text-primary"
                                  >
                                    <span
                                      aria-hidden="true"
                                      className="i-ri-flow-chart size-3.5"
                                    />
                                    <span>打开画布</span>
                                  </a>
                                )}
                              </>
                            ) : (
                              selectedOverview?.enabled &&
                              tenant.workspace.id && (
                                <button
                                  type="button"
                                  disabled={workspaceBusyKey !== ''}
                                  title={`切换至 ${selected} 环境登录以管理该租户工作区与知识库`}
                                  onClick={() => onSwitchEnvironmentLogin(selected)}
                                  className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-divider-accent/40 bg-components-badge-bg-blue-light-soft px-2.5 py-1 system-xs-medium text-text-accent transition-colors hover:bg-state-accent-hover disabled:cursor-not-allowed disabled:opacity-60"
                                >
                                  <span
                                    aria-hidden="true"
                                    className="i-ri-login-box-line size-3.5"
                                  />
                                  <span>
                                    {workspaceBusyKey === `switch:${selected}`
                                      ? '跳转中…'
                                      : '切换至此环境登录'}
                                  </span>
                                </button>
                              )
                            )
                          ) : (
                            !isScopedReadonly && (
                              <>
                                {readyPublish ? (
                                  <PublishConfirmButton
                                    item={readyPublish}
                                    plan={plan}
                                    expiredPlanIds={expiredPlanIds}
                                    busy={busy}
                                    dirty={dirty}
                                    registryChanged={Boolean(saved?.registry_changed)}
                                    onSubmitTask={onSiteTasks}
                                  />
                                ) : active ? (
                                  <>
                                    <Button type="button" variant="secondary" size="small" disabled>
                                      <span
                                        aria-hidden="true"
                                        className="mr-1.5 i-ri-loader-2-line size-3.5 animate-spin"
                                      />
                                      开通中…
                                    </Button>
                                    <Button
                                      type="button"
                                      variant="ghost"
                                      size="small"
                                      onClick={() => onSiteTasks({ id: active.id, cancel: true })}
                                    >
                                      取消
                                    </Button>
                                  </>
                                ) : draftReady ? (
                                  <Button
                                    type="button"
                                    variant="primary"
                                    size="small"
                                    aria-label={`${blocked ? '重新一键开通' : '一键开通'}：${tenant.name}（${tenant.id}）`}
                                    disabled={
                                      busy ||
                                      onboardCaseInvalid ||
                                      onboardLaunchingTenant !== ''
                                    }
                                    onClick={() => onOneClickOnboard(tenant.id)}
                                  >
                                    <span
                                      aria-hidden="true"
                                      className={`mr-1.5 size-3.5 ${
                                        isLaunching
                                          ? 'i-ri-loader-2-line animate-spin'
                                          : 'i-ri-rocket-line'
                                      }`}
                                    />
                                    {isLaunching
                                      ? '启动中…'
                                      : blocked
                                        ? '重新一键开通'
                                        : '一键开通'}
                                  </Button>
                                ) : (
                                  <Button
                                    type="button"
                                    variant="secondary"
                                    size="small"
                                    onClick={() => onGoToTab('config')}
                                  >
                                    完善配置
                                  </Button>
                                )}
                              </>
                            )
                          )}
                        </div>

                        <button
                          type="button"
                          aria-expanded={expanded}
                          onClick={() => onToggleTenantExpanded(tenant.id)}
                          className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-divider-subtle bg-components-panel-bg px-2.5 py-1 system-xs-medium text-text-secondary transition-colors hover:border-divider-regular hover:bg-background-section-burn hover:text-text-primary"
                        >
                          <span>{expanded ? '收起' : '详情'}</span>
                          <span
                            aria-hidden="true"
                            className={`i-ri-arrow-down-s-line size-3.5 transition-transform ${
                              expanded ? 'rotate-180' : ''
                            }`}
                          />
                        </button>
                      </div>
                    </div>

                    {expanded && (
                      <div className="mt-3.5 grid gap-3 rounded-xl border border-divider-subtle bg-background-section-burn/60 p-4 system-xs-regular sm:grid-cols-2 lg:grid-cols-4">
                        <div className="space-y-1.5 rounded-lg bg-components-panel-bg/80 p-3">
                          <div className="flex items-center gap-1.5 text-[11px] font-medium text-text-tertiary">
                            <span aria-hidden="true" className="i-ri-key-2-line size-3.5" />
                            <span>租户编号</span>
                          </div>
                          <CopyableChip value={tenant.id} />
                        </div>
                        <div className="space-y-1.5 rounded-lg bg-components-panel-bg/80 p-3">
                          <div className="flex items-center gap-1.5 text-[11px] font-medium text-text-tertiary">
                            <span aria-hidden="true" className="i-ri-global-line size-3.5" />
                            <span>
                              工作区（
                              {workspaceStateLabels[tenant.workspace.state] ||
                                tenant.workspace.state}
                              ）
                            </span>
                          </div>
                          {tenant.workspace.id ? (
                            <CopyableChip value={tenant.workspace.id} />
                          ) : (
                            <span className="text-text-tertiary">未创建</span>
                          )}
                        </div>
                        <div className="space-y-1.5 rounded-lg bg-components-panel-bg/80 p-3">
                          <div className="flex items-center gap-1.5 text-[11px] font-medium text-text-tertiary">
                            <span aria-hidden="true" className="i-ri-apps-2-line size-3.5" />
                            <span>双端智能体</span>
                          </div>
                          <div className="flex flex-wrap gap-1.5">
                            <StatusPill tone={appTone(tenant.apps.operator.state)}>
                              管家：
                              {appStateLabels[tenant.apps.operator.state] ||
                                tenant.apps.operator.state}
                            </StatusPill>
                            <StatusPill tone={appTone(tenant.apps.consumer.state)}>
                              客服：
                              {appStateLabels[tenant.apps.consumer.state] ||
                                tenant.apps.consumer.state}
                            </StatusPill>
                          </div>
                        </div>
                        <div className="space-y-1.5 rounded-lg bg-components-panel-bg/80 p-3">
                          <div className="flex items-center gap-1.5 text-[11px] font-medium text-text-tertiary">
                            <span aria-hidden="true" className="i-ri-book-open-line size-3.5" />
                            <span>知识空间</span>
                          </div>
                          <div className="space-y-0.5 text-text-secondary">
                            <div>
                              {tenant.knowledge.knowledge_base_id ||
                              tenant.knowledge.active_grants > 0
                                ? `已连接（${tenant.knowledge.active_grants} 项授权）`
                                : '未初始化'}
                            </div>
                          </div>
                        </div>
                      </div>
                    )}
                  </li>
                )
              })}
            </ul>
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-2 px-6 py-5 system-sm-regular text-text-secondary">
              <span>当前环境尚未添加租户</span>
              {!isScopedReadonly && (
                <Button
                  type="button"
                  variant="ghost"
                  size="small"
                  onClick={() => onGoToTab('config')}
                >
                  添加租户
                </Button>
              )}
            </div>
          )}
        </section>
      )}

      {/* 3. 开通进度与记录（仅在有开通/发布记录或报错时显示，保持页面干净） */}
      {selected && (focusedLifecycleTasks.length > 0 || taskError) && (
        <section
          aria-label="近期开通与发布"
          className="aiops-glass-elevated overflow-hidden rounded-2xl"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-divider-subtle px-6 py-4">
            <div className="flex items-center gap-2.5">
              <span
                aria-hidden="true"
                className="flex size-7 items-center justify-center rounded-lg bg-components-icon-bg-indigo-soft text-text-accent"
              >
                <span className="i-ri-history-line size-4" />
              </span>
              <h3 className="system-md-semibold text-text-primary">开通进度与记录</h3>
            </div>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="ghost"
                size="small"
                onClick={() => onSiteTasks()}
              >
                <span aria-hidden="true" className="mr-1 i-ri-refresh-line size-3.5" />
                刷新
              </Button>
              {tasks.length > 0 && (
                <Button
                  type="button"
                  variant="ghost"
                  size="small"
                  onClick={() => onGoToTab('ops')}
                >
                  全部记录（{tasks.length}）→
                </Button>
              )}
            </div>
          </div>

          {taskError && (
            <div className="mx-6 my-4 rounded-xl border border-state-destructive-border bg-state-destructive-hover px-3.5 py-2.5">
              <p role="alert" className="system-xs-medium text-text-destructive">
                {taskError}
              </p>
            </div>
          )}

          {focusedLifecycleTasks.length > 0 && (
            <div className="divide-y divide-divider-subtle">
              {focusedLifecycleTasks.map((item) => {
                const highlightedInHero =
                  draftReady && readyToPublishOnboard?.id === item.id
                const phase = String(item.result?.phase || '')
                const phaseLabel = publicationPhases[phase] || phase
                const tenantRow = item.tenant_id
                  ? unifiedTenants.find((t) => t.id === item.tenant_id)
                  : undefined
                const canRetryBlocked = Boolean(
                  !isScopedReadonly &&
                    draftReady &&
                    item.action === 'tenant-onboard' &&
                    item.state === 'blocked' &&
                    item.tenant_id &&
                    !tenantRow?.effective_enabled &&
                    findTenantTasks(item.tenant_id).blocked?.id === item.id,
                )
                return (
                  <article key={item.id} className="space-y-3 px-6 py-4">
                    <section
                      aria-label={
                        item.action === 'tenant-onboard'
                          ? `一键开通进度：${item.tenant_id}`
                          : undefined
                      }
                      className="space-y-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex flex-wrap items-center gap-2.5">
                          <span
                            aria-hidden="true"
                            className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-background-section-burn text-text-secondary"
                          >
                            <span className={`${taskActionIcon(item.action)} size-4`} />
                          </span>
                          <span className="system-sm-semibold text-text-primary">
                            {item.action === 'tenant-onboard'
                              ? `一键开通 · ${tenantNameOf(item.tenant_id)}`
                              : item.action === 'environment-publish'
                                ? `正式启用 · ${tenantNameOf(item.tenant_id)}`
                                : `${taskActionLabels[item.action || ''] || '环境任务'}${item.tenant_id ? ` · ${tenantNameOf(item.tenant_id)}` : ''}`}
                          </span>
                          <StatusPill tone={taskTone(item.state)}>
                            {item.action === 'environment-publish' && phase
                              ? phaseLabel
                              : taskLabels[item.state] || item.state}
                            {item.cancel_requested && item.state === 'running'
                              ? ' · 取消中'
                              : ''}
                          </StatusPill>
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                          {!highlightedInHero &&
                            pendingPublishOnboardIds.has(item.id) && (
                              <PublishConfirmButton
                                item={item}
                                plan={plan}
                                expiredPlanIds={expiredPlanIds}
                                busy={busy}
                                dirty={dirty}
                                registryChanged={Boolean(saved?.registry_changed)}
                                onSubmitTask={onSiteTasks}
                              />
                            )}

                          {item.action === 'environment-publish' &&
                            ['observed', 'reconcile', 'blocked'].includes(item.state) &&
                            item.result?.phase !== 'restored' && (
                              <Button
                                type="button"
                                variant="secondary"
                                tone="destructive"
                                size="small"
                                disabled={busy}
                                onClick={() => {
                                  if (
                                    confirmAction(
                                      '关闭本次租户准入并恢复原配置？其他租户不受影响。',
                                    )
                                  )
                                    onSiteTasks({ restore_publication: item.id })
                                }}
                              >
                                撤回本次启用
                              </Button>
                            )}

                          {['queued', 'running', 'reconcile'].includes(item.state) && (
                            <Button
                              type="button"
                              variant="secondary"
                              size="small"
                              onClick={() => onSiteTasks({ id: item.id, cancel: true })}
                            >
                              {item.action === 'tenant-onboard'
                                ? '取消开通'
                                : item.action === 'environment-publish'
                                  ? '停止并恢复'
                                  : '取消任务'}
                            </Button>
                          )}
                        </div>
                      </div>

                      {/* 面向用户的中文阻断说明与一键重试入口 */}
                      {item.state === 'blocked' && (
                        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-state-destructive-border/70 bg-components-badge-bg-red-soft/45 px-4 py-3">
                          <div className="flex items-start gap-2.5">
                            <span
                              aria-hidden="true"
                              className="mt-0.5 i-ri-error-warning-line size-4 shrink-0 text-text-destructive"
                            />
                            <p className="system-xs-medium text-text-destructive">
                              {describeTaskError(item.error_code)}
                            </p>
                          </div>
                          {canRetryBlocked && item.tenant_id && (
                            <Button
                              type="button"
                              variant="primary"
                              size="small"
                              disabled={busy || onboardCaseInvalid || onboardLaunchingTenant !== ''}
                              onClick={() => onOneClickOnboard(item.tenant_id!)}
                            >
                              重新一键开通
                            </Button>
                          )}
                        </div>
                      )}

                      {/* 清晰的四阶段中文进度条 */}
                      {item.action === 'tenant-onboard' &&
                        (item.result.stages || []).length > 0 && (
                          <ul className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-4">
                            {(item.result.stages || []).map((stage, stageIndex) => (
                              <li
                                key={stage.action}
                                className={`flex items-center justify-between gap-2 rounded-xl border px-3 py-2.5 system-xs-regular ${stageBoxClass(stage.state)}`}
                              >
                                <span className="flex items-center gap-2 font-medium text-text-primary">
                                  <span className="font-mono text-[10px] text-text-tertiary">
                                    0{stageIndex + 1}
                                  </span>
                                  <StatusDot
                                    status={badgeToneStyles[taskTone(stage.state)].dot}
                                    size="small"
                                  />
                                  <span>
                                    {onboardingStageLabels[stage.action] ||
                                      stage.action}
                                  </span>
                                </span>
                                <span className="text-[11px] font-medium text-text-secondary">
                                  {taskLabels[stage.state] || stage.state}
                                </span>
                              </li>
                            ))}
                          </ul>
                        )}
                    </section>

                    <details className="group text-text-tertiary">
                      <summary className="inline-flex cursor-pointer list-none items-center gap-1 text-[11px] select-none hover:text-text-primary [&::-webkit-details-marker]:hidden">
                        <span>查看技术详情</span>
                        <span
                          aria-hidden="true"
                          className="i-ri-arrow-down-s-line size-3.5 transition-transform group-open:rotate-180"
                        />
                      </summary>
                      <div className="mt-2 flex flex-wrap gap-2">
                        {item.error_code && (
                          <CopyableChip label="错误码" value={item.error_code} />
                        )}
                        <CopyableChip label="任务" value={item.id} />
                        {item.plan_id && (
                          <CopyableChip label="计划" value={item.plan_id} />
                        )}
                        {(item.result.stages || []).map((stage) => (
                          <CopyableChip
                            key={stage.id}
                            label={onboardingStageLabels[stage.action] || stage.action}
                            value={stage.id}
                          />
                        ))}
                      </div>
                    </details>
                  </article>
                )
              })}
            </div>
          )}
        </section>
      )}
    </div>
  )
}
