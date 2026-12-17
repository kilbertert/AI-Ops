import { useState } from 'react'
import type { StudioTarget } from './aiops-agent-studio'
import { Button } from './ui/button'
import { Checkbox } from './ui/checkbox'
import { Chip } from './ui/chip'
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
import { Surface } from './ui/surface'
import { CopyableChip, PublishConfirmButton, StatusPill } from './aiops-environments-shared'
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
  capabilityStateLabels,
  capabilityTone,
  checkDisplay,
  formatConsumerSourceLabel,
  onboardingStageLabels,
  taskActionLabels,
  taskLabels,
  tenantProgress,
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
  tasks: SiteTask[]
  tasksLoaded: boolean
  errorTenant: string
  onValidate: (tenant: string, registration: string, reference: string) => void
  taskError: string
  consumerSources: ConsumerSource[]
  consumerSource: string
  onboardCaseRef: string
  onboardCaseInvalid: boolean
  onboardInitial: boolean
  onboardLaunchingTenant: string
  expandedTenants: Record<string, boolean>
  onOneClickOnboard: (tenantId: string, reprepare?: boolean) => void
  onPreflight: (readback?: boolean) => void
  onGoToTab: (tab: WorkspaceTab) => void
  onRefreshOverview: () => void
  onSiteTasks: (payload?: Record<string, unknown>, tenantId?: string) => void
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
  tasks,
  tasksLoaded,
  errorTenant,
  onValidate,
  taskError,
  consumerSources,
  consumerSource,
  onboardCaseRef,
  onboardCaseInvalid,
  onboardInitial,
  onboardLaunchingTenant,
  expandedTenants,
  onOneClickOnboard,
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
  const [validation, setValidation] = useState({ tenant: '', registration: '', reference: '' })
  const mayOperate = canOpenRawContainer && !isScopedReadonly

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

  const enabledCount = selectedOverview?.enabled_tenant_count
  const hasDisabledTenants = unifiedTenants.some((t) => !t.effective_enabled)
  const hostAlreadyInstalled = Boolean(
    selectedOverview?.nodes.some(
      (node) =>
        (node.source === 'task_receipt' &&
          (node.installation === 'installed' || Boolean(node.version))) ||
        (node.source === 'heartbeat' && node.status === 'online'),
    ),
  )
  const activeSourceObj = consumerSource
    ? consumerSources.find((s) => s.app_id === consumerSource)
    : consumerSources[0]

  return (
    <div
      id="aiops-panel-onboard"
      role="tabpanel"
      aria-labelledby="aiops-tab-onboard"
      className="space-y-5"
    >
      {/* 1. 无授权空状态 */}
      {!selected && !canCreate && (
        <Surface
          as="section"
          variant="lowest"
          radius="2xl"
          aria-label="环境授权提示"
          className="border border-md-outline-variant/60 p-6"
        >
          <div className="flex items-start gap-3.5">
            <span
              aria-hidden="true"
              className="flex size-10 shrink-0 items-center justify-center rounded-[12px] bg-md-surface-container-high text-md-on-surface-variant"
            >
              <span className="i-ri-information-line size-5" />
            </span>
            <div className="space-y-1">
              <h3 className="md-title-medium text-md-on-surface">当前账号暂无已分配的业务环境</h3>
              <p className="md-body-medium text-md-on-surface-variant">
                请联系平台管理员为当前账号分配环境授权后刷新页面。
              </p>
            </div>
          </div>
        </Surface>
      )}

      {selected && (
        <Surface
          as="section"
          variant="lowest"
          radius="2xl"
          aria-label="租户与能力总览"
          className="overflow-hidden border border-md-outline-variant/60"
        >
          {/* 顶栏 */}
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-md-outline-variant/50 px-5 py-4 sm:px-6">
            <div className="flex flex-wrap items-center gap-2.5">
              <span
                aria-hidden="true"
                className="flex size-9 items-center justify-center rounded-[12px] bg-md-success-container text-md-on-success-container"
              >
                <span className="i-ri-group-2-line size-4" />
              </span>
              <h3 className="md-title-medium text-md-on-surface">
                {isScopedReadonly ? '本环境租户' : '租户开通'}
              </h3>
              <Chip tone="neutral" variant="tonal" size="sm" className="tabular-nums">
                {enabledCount === undefined || overviewBusy
                  ? `${unifiedTenants.length} 个租户`
                  : `${enabledCount}/${unifiedTenants.length} 已启用`}
              </Chip>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {mayOperate && draftReady && hasDisabledTenants && (
                <Button
                  type="button"
                  variant={showOptions ? 'tonal' : 'outlined'}
                  size="small"
                  aria-expanded={showOptions}
                  aria-controls="aiops-onboard-options-panel"
                  onClick={() => {
                    const next = !showOptions
                    setShowOptions(next)
                    if (next && consumerSources.length === 0) {
                      onSiteTasks({ consumer_sources: true })
                    }
                  }}
                >
                  <span aria-hidden="true" className="i-ri-equalizer-line size-3.5" />
                  {showOptions ? '收起开通选项' : '开通选项'}
                </Button>
              )}
              <Button
                type="button"
                variant="text"
                size="small"
                disabled={busy || overviewBusy}
                onClick={() => onRefreshOverview()}
              >
                <span
                  aria-hidden="true"
                  className={`i-ri-refresh-line size-3.5 ${overviewBusy ? 'animate-spin' : ''}`}
                />
                刷新
              </Button>
            </div>
          </div>

          {/* 可折叠开通选项（平坦 tonal 区域，无多余嵌套边框） */}
          {mayOperate && draftReady && hasDisabledTenants && showOptions && (
            <div
              id="aiops-onboard-options-panel"
              className="border-b border-md-outline-variant/50 px-5 py-4 sm:px-6"
            >
              <div className="space-y-4 rounded-[16px] bg-md-surface-container-low p-4 sm:p-5">
                <div className="grid gap-4 md:grid-cols-2">
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="md-label-medium text-md-on-surface-variant">
                        客服模板版本
                      </span>
                      <Button
                        type="button"
                        variant="text"
                        size="small"
                        disabled={busy}
                        className="h-7 px-2 md-label-medium"
                        onClick={() => onSiteTasks({ consumer_sources: true })}
                      >
                        刷新模板
                      </Button>
                    </div>
                    <Select
                      value={consumerSource || null}
                      onValueChange={(value) => onConsumerSourceChange(value ?? '')}
                    >
                      <SelectTrigger aria-label="客服模板版本" size="medium">
                        <SelectValue placeholder="自动选择默认已发布模板">
                          {activeSourceObj
                            ? formatConsumerSourceLabel(activeSourceObj)
                            : consumerSource
                              ? '原模板不可用，请重新选择'
                              : '自动选择默认已发布模板'}
                        </SelectValue>
                      </SelectTrigger>
                      <SelectContent className="w-full">
                        {consumerSources.map((source) => (
                          <SelectItem key={source.app_id} value={source.app_id}>
                            <SelectItemText>{formatConsumerSourceLabel(source)}</SelectItemText>
                            <SelectItemIndicator />
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>

                  <label className="block space-y-1.5">
                    <span className="block md-label-medium text-md-on-surface-variant">
                      自动验收案例编号（选填）
                    </span>
                    <Input
                      aria-label="自动验收案例编号"
                      aria-invalid={onboardCaseInvalid || undefined}
                      value={onboardCaseRef}
                      onChange={(event) => onOnboardCaseRefChange(event.target.value)}
                      placeholder="留空则跳过自动案例验证"
                    />
                    {onboardCaseInvalid && (
                      <span className="block md-body-small text-md-error">
                        仅支持字母、数字、下划线或短横线（1–64 字符）
                      </span>
                    )}
                  </label>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-3">
                  <label className="inline-flex cursor-pointer items-center gap-2.5 md-body-medium text-md-on-surface">
                    <Checkbox
                      aria-label="首次空白服务器初始化"
                      checked={onboardInitial}
                      onCheckedChange={(value) => onOnboardInitialChange(value === true)}
                    />
                    <span>
                      首次空白服务器初始化
                      <span className="ml-1.5 md-body-small text-md-on-surface-variant">
                        {hostAlreadyInstalled
                          ? '（已检测到主机已有服务，通常无需勾选）'
                          : '（仅全新未安装主机勾选）'}
                      </span>
                    </span>
                  </label>
                </div>

                <details className="group rounded-[14px] bg-md-surface-container-lowest px-4 py-3">
                  <summary className="md-focus-ring flex cursor-pointer list-none items-center justify-between gap-2 rounded-[8px] md-label-large text-md-on-surface-variant select-none hover:text-md-on-surface [&::-webkit-details-marker]:hidden">
                    <span>高级排障与计划校验详情</span>
                    <span
                      aria-hidden="true"
                      className="i-ri-arrow-down-s-line size-4 shrink-0 transition-transform group-open:rotate-180"
                    />
                  </summary>
                  <div className="mt-3 space-y-3 border-t border-md-outline-variant/45 pt-3">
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
                                <li key={check.id}>
                                  <StatusPill tone={tone}>
                                    {label}：{stateText}
                                  </StatusPill>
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
                        variant="outlined"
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
                            variant="outlined"
                            size="small"
                            disabled={busy}
                            onClick={() => onSiteTasks({ plan_id: plan.id })}
                          >
                            请求现场核验
                          </Button>
                          <Button
                            type="button"
                            variant="outlined"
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
            </div>
          )}

          {taskError && !errorTenant && (
            <div className="mx-5 mt-4 rounded-[14px] bg-md-error-container px-4 py-3 sm:mx-6">
              <p role="alert" className="md-body-medium font-medium text-md-on-error-container">
                {taskError}
              </p>
            </div>
          )}

          {unifiedTenants.length > 0 ? (
            <ul className="divide-y divide-md-outline-variant/45">
              {unifiedTenants.map((tenant) => {
                const progress = tenantProgress(tenant, tasks)
                const { task, registration } = progress
                const sameSession = !sessionEnv || selected === sessionEnv
                const expanded = Boolean(expandedTenants[tenant.id])
                const actionBusy = busy || onboardLaunchingTenant !== ''
                const verifying =
                  validation.tenant === tenant.id &&
                  validation.registration === registration &&
                  progress.step === 'validate'
                const admissionKnown =
                  !overviewBusy && Boolean(selectedOverview?.tenants.includes(tenant))
                const label = !admissionKnown
                  ? '待核对'
                  : tenant.effective_enabled
                    ? '已启用'
                    : isScopedReadonly
                      ? '未启用'
                      : !tasksLoaded
                        ? '待核对'
                        : progress.label
                const tone = !admissionKnown
                  ? 'neutral'
                  : tenant.effective_enabled
                    ? 'success'
                    : isScopedReadonly || !tasksLoaded
                      ? 'neutral'
                      : progress.tone
                const note = !admissionKnown
                  ? overviewBusy
                    ? '正在核对准入状态…'
                    : '准入状态未确认，请刷新后继续。'
                  : tenant.effective_enabled
                    ? '正式入口已开放。'
                    : isScopedReadonly
                      ? '正式入口未开放。'
                      : !tasksLoaded
                        ? taskError
                          ? '读取任务失败，请刷新核对。'
                          : '正在读取开通记录…'
                        : progress.note
                const blockedStage = task?.result.stages?.find((stage) => stage.state === 'blocked')
                return (
                  <li
                    key={tenant.id}
                    aria-label={`租户：${tenant.name}（${tenant.id}）`}
                    className="px-5 py-4 transition-colors hover:bg-md-surface-container-low/45 sm:px-6"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-x-5 gap-y-3">
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-2.5">
                          <span className="md-title-medium text-md-on-surface">{tenant.name}</span>
                          <StatusPill tone={tone}>{label}</StatusPill>
                        </div>
                        {unifiedTenants.some(
                          (t) => t.id !== tenant.id && t.name === tenant.name,
                        ) && (
                          <p className="break-all font-mono md-body-small text-md-on-surface-variant">
                            ID {tenant.id}
                          </p>
                        )}
                        {note && (
                          <p className="md-body-medium text-md-on-surface-variant">
                            {admissionKnown && blockedStage && !tenant.effective_enabled && (
                              <strong className="font-medium text-md-on-surface">
                                {onboardingStageLabels[blockedStage.action]}：
                              </strong>
                            )}
                            {note}
                          </p>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        {admissionKnown &&
                        tenant.effective_enabled &&
                        (progress.step !== 'running' || isScopedReadonly) ? (
                          sameSession ? (
                            <>
                              {onOpenStudio && (
                                <Button
                                  type="button"
                                  variant="tonal"
                                  size="small"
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
                                >
                                  <span aria-hidden="true" className="i-ri-robot-2-line size-3.5" />
                                  <span>智能体工作台</span>
                                </Button>
                              )}
                            </>
                          ) : (
                            selectedOverview?.enabled &&
                            tenant.workspace.id && (
                              <Button
                                type="button"
                                variant="tonal"
                                size="small"
                                disabled={workspaceBusyKey !== ''}
                                title={`切换至 ${selected} 环境登录以管理该租户工作区与知识库`}
                                onClick={() => onSwitchEnvironmentLogin(selected)}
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
                              </Button>
                            )
                          )
                        ) : (
                          !isScopedReadonly &&
                          tasksLoaded &&
                          (progress.step === 'running' && task ? (
                            <Button
                              type="button"
                              variant="outlined"
                              size="small"
                              disabled={actionBusy || task.cancel_requested}
                              onClick={() => onSiteTasks({ id: task.id, cancel: true }, tenant.id)}
                            >
                              {task.cancel_requested
                                ? '取消中…'
                                : task.action === 'environment-publish'
                                  ? '停止并恢复'
                                  : '取消任务'}
                            </Button>
                          ) : progress.step === 'lookup' && tenant.latest_task ? (
                            <Button
                              type="button"
                              variant="outlined"
                              size="small"
                              disabled={actionBusy}
                              onClick={() => onSiteTasks({ id: tenant.latest_task!.id }, tenant.id)}
                            >
                              读取任务记录
                            </Button>
                          ) : progress.step === 'inspect' ||
                            progress.step === 'missing-registration' ? (
                            <Button
                              type="button"
                              variant="outlined"
                              size="small"
                              onClick={() => onGoToTab('ops')}
                            >
                              查看运行记录
                            </Button>
                          ) : !mayOperate || !admissionKnown ? null : !draftReady ? (
                            <Button
                              type="button"
                              variant="tonal"
                              size="small"
                              onClick={() => onGoToTab('config')}
                            >
                              完善配置
                            </Button>
                          ) : progress.step === 'publish' && task ? (
                            <PublishConfirmButton
                              item={task}
                              tenantLabel={`${tenant.name}（${tenant.id}）`}
                              plan={plan}
                              expiredPlanIds={expiredPlanIds}
                              busy={actionBusy}
                              dirty={dirty}
                              registryChanged={Boolean(saved?.registry_changed)}
                              onSubmitTask={(payload) => onSiteTasks(payload, tenant.id)}
                            />
                          ) : progress.step === 'validate' && registration ? (
                            !verifying && (
                              <Button
                                type="button"
                                variant="primary"
                                size="small"
                                disabled={actionBusy}
                                onClick={() =>
                                  setValidation({ tenant: tenant.id, registration, reference: '' })
                                }
                              >
                                验证业务
                              </Button>
                            )
                          ) : (
                            <Button
                              type="button"
                              variant="primary"
                              size="small"
                              disabled={actionBusy || onboardCaseInvalid}
                              aria-label={`${progress.step === 'retry' ? '重新一键开通' : '一键开通'}：${tenant.name}（${tenant.id}）`}
                              onClick={() => onOneClickOnboard(tenant.id)}
                            >
                              {onboardLaunchingTenant === tenant.id
                                ? '提交中…'
                                : progress.step === 'retry'
                                  ? '重新一键开通'
                                  : '一键开通'}
                            </Button>
                          ))
                        )}
                        <Button
                          type="button"
                          variant="text"
                          size="small"
                          aria-expanded={expanded}
                          aria-controls={`tenant-details-${tenant.id}`}
                          onClick={() => onToggleTenantExpanded(tenant.id)}
                        >
                          {expanded ? '收起详情' : '详情'}
                        </Button>
                      </div>
                    </div>

                    {mayOperate &&
                      admissionKnown &&
                      tasksLoaded &&
                      draftReady &&
                      !tenant.effective_enabled &&
                      verifying &&
                      registration && (
                        <form
                          aria-label={`验证业务：${tenant.name}`}
                          className="mt-3.5 space-y-2.5 rounded-[14px] bg-md-surface-container-low p-4"
                          onSubmit={(e) => {
                            e.preventDefault()
                            onValidate(tenant.id, registration, validation.reference)
                          }}
                        >
                          <label
                            className="block md-title-small text-md-on-surface"
                            htmlFor={`validation-${tenant.id}`}
                          >
                            验收案例编号
                          </label>
                          <p className="md-body-small text-md-on-surface-variant">
                            使用已登记的案例验证智能客服、异常订单和离线分析，无需重新安装。
                          </p>
                          <div className="flex flex-wrap items-center gap-2.5">
                            <Input
                              id={`validation-${tenant.id}`}
                              autoFocus
                              value={validation.reference}
                              placeholder="填写已登记的案例编号"
                              className="w-full sm:w-64"
                              onChange={(e) =>
                                setValidation({ ...validation, reference: e.target.value })
                              }
                            />
                            <Button
                              type="submit"
                              variant="primary"
                              size="small"
                              disabled={actionBusy || !/^[\w-]{1,64}$/.test(validation.reference)}
                            >
                              {onboardLaunchingTenant === tenant.id ? '提交中…' : '开始验证'}
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="small"
                              disabled={actionBusy}
                              onClick={() =>
                                setValidation({ tenant: '', registration: '', reference: '' })
                              }
                            >
                              取消
                            </Button>
                          </div>
                          {validation.reference && !/^[\w-]{1,64}$/.test(validation.reference) && (
                            <p role="alert" className="md-body-small text-md-error">
                              请输入 1–64 位字母、数字、下划线或短横线。
                            </p>
                          )}
                        </form>
                      )}

                    {errorTenant === tenant.id && taskError && (
                      <div
                        role="alert"
                        className="mt-3 rounded-[12px] bg-md-error-container px-4 py-2.5 md-body-small font-medium text-md-on-error-container"
                      >
                        {taskError}
                        {registration && (
                          <p className="mt-1 font-normal">
                            请核对案例与当前配置；如登记已不适用，可在详情中重新准备。
                          </p>
                        )}
                      </div>
                    )}

                    {/* 展开详情：1 层 tonal 基底 + 4 张无边框信息瓷砖 */}
                    {expanded && (
                      <div
                        id={`tenant-details-${tenant.id}`}
                        className="mt-4 space-y-4 rounded-[16px] bg-md-surface-container-low p-4"
                      >
                        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                          <div className="space-y-2 rounded-[12px] bg-md-surface-container-lowest p-3.5">
                            <div className="flex items-center gap-1.5 md-label-medium text-md-on-surface-variant">
                              <span aria-hidden="true" className="i-ri-key-2-line size-3.5" />
                              <span>租户编号</span>
                            </div>
                            <CopyableChip value={tenant.id} />
                          </div>

                          <div className="space-y-2 rounded-[12px] bg-md-surface-container-lowest p-3.5">
                            <div className="flex items-center gap-1.5 md-label-medium text-md-on-surface-variant">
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
                              <span className="md-body-small text-md-on-surface-variant">
                                未创建
                              </span>
                            )}
                          </div>

                          <div className="space-y-2 rounded-[12px] bg-md-surface-container-lowest p-3.5">
                            <div className="flex items-center gap-1.5 md-label-medium text-md-on-surface-variant">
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

                          <div className="space-y-2 rounded-[12px] bg-md-surface-container-lowest p-3.5">
                            <div className="flex items-center gap-1.5 md-label-medium text-md-on-surface-variant">
                              <span aria-hidden="true" className="i-ri-book-open-line size-3.5" />
                              <span>知识空间</span>
                            </div>
                            <div className="md-body-medium text-md-on-surface">
                              {tenant.knowledge.knowledge_base_id ||
                              tenant.knowledge.active_grants > 0
                                ? `已连接（${tenant.knowledge.active_grants} 项授权）`
                                : '未初始化'}
                            </div>
                          </div>
                        </div>

                        {tenant.effective_enabled && (
                          <div className="flex flex-wrap gap-2">
                            {(
                              [
                                ['智能客服', tenant.capabilities.consumer],
                                ['异常订单', tenant.capabilities.order],
                                ['离线分析', tenant.capabilities.offline],
                              ] as const
                            ).map(([capLabel, cap]) => (
                              <StatusPill key={capLabel} tone={capabilityTone(cap.state)}>
                                {capLabel}：{capabilityStateLabels[cap.state] || cap.state}
                              </StatusPill>
                            ))}
                          </div>
                        )}

                        {admissionKnown && tenant.effective_enabled && sameSession && (
                          <div className="flex flex-wrap items-center gap-2">
                            {tenant.workspace.id && (
                              <>
                                {canOpenRawContainer && (
                                  <Button
                                    type="button"
                                    variant="tonal"
                                    size="small"
                                    disabled={workspaceBusyKey !== ''}
                                    onClick={() =>
                                      onOpenTenantWorkspace(tenant.workspace.id, false)
                                    }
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
                                  </Button>
                                )}
                                <Button
                                  type="button"
                                  variant="outlined"
                                  size="small"
                                  disabled={workspaceBusyKey !== ''}
                                  onClick={() => onOpenTenantWorkspace(tenant.workspace.id, true)}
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
                                </Button>
                              </>
                            )}
                            {tenant.apps.consumer.app_id && (
                              <a
                                href={`/app/${encodeURIComponent(tenant.apps.consumer.app_id)}/workflow`}
                                className="md-state-layer md-focus-ring inline-flex h-8 shrink-0 items-center justify-center gap-1.5 rounded-full border border-md-outline bg-md-surface-container-lowest px-3.5 text-[13px] leading-4 font-medium text-md-on-surface transition-colors hover:border-md-on-surface"
                              >
                                <span aria-hidden="true" className="i-ri-flow-chart size-3.5" />
                                <span>打开画布</span>
                              </a>
                            )}
                          </div>
                        )}

                        {task && (
                          <div className="space-y-2.5 rounded-[12px] bg-md-surface-container-lowest p-3.5">
                            <span className="block md-title-small text-md-on-surface">
                              {taskActionLabels[task.action || ''] || '最近任务'} ·{' '}
                              {taskLabels[task.state] || task.state}
                            </span>
                            <div className="flex flex-wrap gap-2">
                              <CopyableChip label="任务" value={task.id} />
                              {task.error_code && (
                                <CopyableChip label="错误码" value={task.error_code} />
                              )}
                            </div>
                            {task.result.stages && task.result.stages.length > 0 && (
                              <div className="space-y-1 md-body-small text-md-on-surface-variant">
                                {task.result.stages.map((stage) => (
                                  <p key={stage.id}>
                                    {onboardingStageLabels[stage.action] || stage.action}：
                                    {taskLabels[stage.state] || stage.state}
                                  </p>
                                ))}
                              </div>
                            )}
                          </div>
                        )}

                        {!isScopedReadonly && (
                          <div className="flex flex-wrap items-center gap-2">
                            <Button
                              type="button"
                              variant="outlined"
                              size="small"
                              onClick={() => onGoToTab('ops')}
                            >
                              运行与排查
                            </Button>
                            {mayOperate &&
                              admissionKnown &&
                              draftReady &&
                              tasksLoaded &&
                              !tenant.effective_enabled &&
                              (progress.step === 'validate' ||
                                progress.step === 'missing-registration') && (
                                <Button
                                  type="button"
                                  variant="text"
                                  size="small"
                                  disabled={actionBusy || onboardCaseInvalid}
                                  onClick={() => onOneClickOnboard(tenant.id, true)}
                                >
                                  按当前配置重新准备
                                </Button>
                              )}
                          </div>
                        )}
                      </div>
                    )}
                  </li>
                )
              })}
            </ul>
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-3 px-6 py-8 md-body-medium text-md-on-surface-variant">
              <span>当前环境尚未添加租户</span>
              {!isScopedReadonly && (
                <Button
                  type="button"
                  variant="tonal"
                  size="small"
                  onClick={() => onGoToTab('config')}
                >
                  添加租户
                </Button>
              )}
            </div>
          )}
        </Surface>
      )}
    </div>
  )
}
