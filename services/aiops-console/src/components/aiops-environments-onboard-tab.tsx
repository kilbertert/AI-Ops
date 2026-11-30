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
  CompactProgressSteps,
  CopyableChip,
  PublishConfirmButton,
  StatusPill,
} from './aiops-environments-shared'
import {
  type ConsumerSource,
  type Draft,
  type OverviewEnvironment,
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
  envTone,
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
  expandedTenants: Record<string, boolean>
  tenantNameOf: (tenantId?: string) => string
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
  hasValidPlan,
  hasReadyOnboard,
  hasActivated,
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
  expandedTenants,
  tenantNameOf,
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
  return (
    <div
      id="aiops-panel-onboard"
      role="tabpanel"
      aria-labelledby="aiops-tab-onboard"
      className="space-y-5"
    >
      {/* 1. 单一明确「下一步行动卡」（客户环境只读视图隐藏控制面草稿/预检卡） */}
      {!isScopedReadonly && (!plan || dirty ? (
        <section
          aria-label="下一步操作"
          className={`aiops-glass-elevated rounded-2xl p-6 ${
            (readyToPublishOnboard || readyToPublishValidate) && draftReady
              ? 'border-state-success-active/60 bg-linear-to-br from-components-badge-bg-green-soft/55 via-transparent to-transparent'
              : ''
          }`}
        >
          <div className="mb-5 border-b border-divider-subtle pb-4">
            <CompactProgressSteps
              draftReady={draftReady}
              hasValidPlan={hasValidPlan}
              hasReadyOnboard={hasReadyOnboard}
              hasActivated={hasActivated}
            />
          </div>

          {!selected && !canCreate ? (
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
                  请联系平台目录管理员为当前账号分配环境授权后刷新页面。
                </p>
              </div>
            </div>
          ) : readyToPublishOnboard && draftReady ? (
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
                    <StatusPill tone="success">技术验收就绪</StatusPill>
                    <h3 className="system-md-semibold text-text-primary">
                      待人工确认发布：{tenantNameOf(readyToPublishOnboard.tenant_id)}
                    </h3>
                  </div>
                  <p className="system-xs-regular text-text-secondary">
                    四阶段技术验证已通过，复核无误后点击正式开通（业务准确性仍待人工确认）。
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <PublishConfirmButton
                  item={readyToPublishOnboard}
                  plan={plan}
                  expiredPlanIds={expiredPlanIds}
                  busy={busy}
                  dirty={dirty}
                  registryChanged={Boolean(saved?.registry_changed)}
                  onSubmitTask={onSiteTasks}
                />
                <Button
                  type="button"
                  variant="secondary"
                  disabled={busy}
                  onClick={() => onPreflight()}
                >
                  配置与制品预检
                </Button>
              </div>
            </div>
          ) : readyToPublishValidate && draftReady ? (
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="flex items-start gap-3">
                <span
                  aria-hidden="true"
                  className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-components-icon-bg-green-soft text-text-success"
                >
                  <span className="i-ri-shield-check-line size-5" />
                </span>
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusPill tone="success">三项能力验证就绪</StatusPill>
                    <h3 className="system-md-semibold text-text-primary">
                      待人工确认发布：{tenantNameOf(readyToPublishValidate.tenant_id)}
                    </h3>
                  </div>
                  <p className="system-xs-regular text-text-secondary">
                    单步业务技术验证已全部通过，预检计划后可在「运行与排查」发起发布。
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  variant="primary"
                  disabled={busy}
                  onClick={() => onPreflight()}
                >
                  配置与制品预检
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => onGoToTab('ops')}
                >
                  前往运行与排查
                </Button>
              </div>
            </div>
          ) : !draftReady ? (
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
                      ? '先保存未提交的配置修改'
                      : !saved
                        ? '先保存环境配置草稿'
                        : '生效目录已变更，请先核对配置'}
                  </h3>
                  <p className="system-xs-regular text-text-secondary">
                    保存配置草稿后，即可预检并一键开通业务租户。
                  </p>
                </div>
              </div>
              <Button
                type="button"
                variant="primary"
                onClick={() => onGoToTab('config')}
              >
                前往连接配置
              </Button>
            </div>
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="flex items-start gap-3">
                <span
                  aria-hidden="true"
                  className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-components-icon-bg-blue-soft text-text-accent"
                >
                  <span className="i-ri-rocket-2-line size-5" />
                </span>
                <div className="space-y-1">
                  <h3 className="system-md-semibold text-text-primary">
                    {hasActivated
                      ? '环境已开通，可继续扩展租户'
                      : '第一步：预检并准备开通'}
                  </h3>
                  <p className="system-xs-regular text-text-secondary">
                    只读核对部署目标与制品摘要，不修改目标环境运行状态。
                  </p>
                </div>
              </div>
              <Button
                type="button"
                variant="primary"
                disabled={busy}
                onClick={() => onPreflight()}
              >
                <span
                  aria-hidden="true"
                  className="mr-1.5 i-ri-shield-check-line size-4"
                />
                配置与制品预检
              </Button>
            </div>
          )}
        </section>
      ) : (
        /* 预检完成：直接呈现干净的「开通计划与一键开通」操作卡 */
        <section
          aria-label="开通计划"
          className="aiops-glass-elevated overflow-hidden rounded-2xl border-divider-accent/70"
        >
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-divider-subtle bg-components-badge-bg-blue-light-soft/45 px-6 py-4">
            <div className="flex flex-wrap items-center gap-2.5">
              <span
                aria-hidden="true"
                className="flex size-8 items-center justify-center rounded-lg bg-components-icon-bg-blue-soft text-text-accent"
              >
                <span className="i-ri-shield-check-line size-4" />
              </span>
              <h3 className="system-md-semibold text-text-primary">开通计划</h3>
              <StatusPill tone={plan.state === 'expired' ? 'error' : 'info'}>
                {plan.state === 'expired' ? '计划已过期' : '计划已冻结'}
              </StatusPill>
              <span className="rounded-md bg-components-panel-bg/80 px-2 py-0.5 system-xs-regular text-text-tertiary tabular-nums">
                草稿 V{plan.draft_revision} / 目录 R{plan.registry_revision}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {plan.state === 'expired' && (
                <Button
                  type="button"
                  variant="primary"
                  size="small"
                  disabled={busy || !saved || dirty || saved.registry_changed}
                  onClick={() => onPreflight(false)}
                >
                  重新预检
                </Button>
              )}
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={busy}
                onClick={() => onPreflight(true)}
              >
                <span aria-hidden="true" className="mr-1 i-ri-refresh-line size-3.5" />
                重新核对计划
              </Button>
            </div>
          </div>

          <div className="space-y-5 p-6">
            <p
              role="status"
              className={`rounded-xl border px-3.5 py-2.5 system-xs-medium ${
                plan.state === 'expired'
                  ? 'border-state-destructive-border bg-state-destructive-hover text-text-destructive'
                  : 'border-divider-subtle bg-background-section-burn/70 text-text-secondary'
              }`}
            >
              {plan.state === 'expired'
                ? '输入或有效期已变化，请重新预检。'
                : '计划已冻结；可选择模板直接一键开通，正式启用仍需人工确认。'}
            </p>

            {plan.checks.length > 0 &&
              (() => {
                const passedCount = plan.checks.filter(
                  (c) => c.state === 'passed',
                ).length
                const blockedCount = plan.checks.filter(
                  (c) => c.state === 'blocked',
                ).length
                const pendingCount = plan.checks.length - passedCount - blockedCount
                return (
                  <div className="space-y-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-text-tertiary">
                      <span className="font-medium text-text-secondary">
                        本地与预检核对项（共 {plan.checks.length} 项）
                      </span>
                      <span className="tabular-nums">
                        通过 {passedCount} · 阻塞 {blockedCount} · 待验证 {pendingCount}
                      </span>
                    </div>
                    <ul className="flex flex-wrap gap-2">
                      {plan.checks.map((check) => {
                        const { tone, label, stateText } = checkDisplay(check)
                        return (
                          <li
                            key={check.id}
                            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 system-xs-regular ${badgeToneStyles[tone].wrap}`}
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
                  </div>
                )
              })()}

            {/* 主操作：一键开通 */}
            <section aria-label="一次准备候选" className="space-y-4 pt-1">
              {consumerSources.length === 0 ? (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-divider-accent/40 bg-state-accent-hover/50 px-4 py-3.5">
                  <div className="flex items-start gap-3">
                    <span
                      aria-hidden="true"
                      className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-components-icon-bg-blue-soft text-text-accent"
                    >
                      <span className="i-ri-apps-2-line size-4" />
                    </span>
                    <div className="space-y-0.5">
                      <div className="system-sm-semibold text-text-primary">
                        下一步：选择客服来源模板，发起一键开通
                      </div>
                      <div className="system-xs-regular text-text-secondary">
                        自动串联准备、停用安装、运行登记与可选技术验证，不自动启用入口。
                      </div>
                    </div>
                  </div>
                  <Button
                    type="button"
                    variant="primary"
                    disabled={busy || plan.state === 'expired'}
                    onClick={() => onSiteTasks({ consumer_sources: true })}
                  >
                    选择准备模板
                  </Button>
                </div>
              ) : (
                <div className="space-y-4 rounded-xl border border-divider-subtle bg-background-section-burn/55 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span
                        aria-hidden="true"
                        className="i-ri-rocket-line size-4 text-text-accent"
                      />
                      <h4 className="system-sm-semibold text-text-primary">
                        一键开通配置
                      </h4>
                    </div>
                    <Button
                      type="button"
                      variant="ghost"
                      size="small"
                      disabled={busy || plan.state === 'expired'}
                      onClick={() => onSiteTasks({ consumer_sources: true })}
                    >
                      <span
                        aria-hidden="true"
                        className="mr-1 i-ri-refresh-line size-3.5"
                      />
                      刷新模板
                    </Button>
                  </div>

                  <div className="grid gap-3.5 md:grid-cols-2">
                    <div className="space-y-1.5 system-xs-medium text-text-secondary">
                      <span>候选客服来源版本</span>
                      <Select
                        value={consumerSource || null}
                        onValueChange={(value) => onConsumerSourceChange(value ?? '')}
                      >
                        <SelectTrigger
                          aria-label="候选客服来源版本"
                          size="large"
                          className="border border-divider-regular bg-components-panel-bg text-xs"
                        >
                          <SelectValue placeholder="请选择已发布模板">
                            {(() => {
                              const found = consumerSources.find(
                                (s) => s.app_id === consumerSource,
                              )
                              return found
                                ? `${found.name} · v${found.version_no}`
                                : '请选择已发布模板'
                            })()}
                          </SelectValue>
                        </SelectTrigger>
                        <SelectContent className="w-(--anchor-width)">
                          {consumerSources.map((source) => (
                            <SelectItem key={source.app_id} value={source.app_id}>
                              <SelectItemText>
                                {source.name} · v{source.version_no}
                              </SelectItemText>
                              <SelectItemIndicator />
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>

                    <label className="block space-y-1.5 system-xs-medium text-text-secondary">
                      <span>一键开通验收案例（选填，填写后自动三业务验证）</span>
                      <Input
                        aria-label="一键开通验收案例"
                        value={onboardCaseRef}
                        onChange={(event) => onOnboardCaseRefChange(event.target.value)}
                        placeholder="选填案例编号（如 case-20261125-xq）"
                      />
                      {onboardCaseInvalid && (
                        <span className="block text-[11px] text-text-destructive">
                          仅支持字母、数字、下划线或短横线（1–64 字符）
                        </span>
                      )}
                    </label>
                  </div>

                  <label className="inline-flex cursor-pointer items-center gap-2.5 rounded-lg bg-components-panel-bg/80 px-3 py-2 system-xs-regular text-text-secondary">
                    <Checkbox
                      aria-label="一键开通包含空机初装"
                      checked={onboardInitial}
                      onCheckedChange={(value) => onOnboardInitialChange(value === true)}
                    />
                    <span>包含空机初装（仅首次空白目标主机勾选）</span>
                  </label>

                  {!consumerSource && (
                    <p className="flex items-center gap-2 rounded-lg border border-state-warning-active/40 bg-components-badge-bg-orange-soft px-3 py-2 system-xs-medium text-text-warning">
                      <StatusDot status="warning" size="small" />
                      请先选择上方「候选客服来源版本」，再点击租户「一键开通」
                    </p>
                  )}

                  <div className="divide-y divide-divider-subtle overflow-hidden rounded-xl border border-divider-subtle bg-components-panel-bg">
                    {draft.tenants.map((tenant) => {
                      const tenantOverview = selectedOverview?.tenants.find(
                        (t) => t.id === tenant.id,
                      )
                      const initialChar = (tenant.name || tenant.id || '?').slice(0, 1)
                      return (
                        <div
                          key={`onboard-${tenant.id}`}
                          className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 transition-colors hover:bg-background-section-burn/40"
                        >
                          <div className="flex flex-wrap items-center gap-2.5">
                            <span
                              aria-hidden="true"
                              className="flex size-7 shrink-0 items-center justify-center rounded-full bg-components-icon-bg-blue-soft text-xs font-semibold text-text-accent"
                            >
                              {initialChar}
                            </span>
                            <div>
                              <div className="flex flex-wrap items-center gap-2">
                                <span className="system-sm-semibold text-text-primary">
                                  {tenant.name || tenant.id}
                                </span>
                                {tenantOverview && (
                                  <StatusPill tone={envTone(tenantOverview.admission)}>
                                    {tenantAdmissionLabels[tenantOverview.admission] ||
                                      tenantOverview.admission}
                                  </StatusPill>
                                )}
                              </div>
                              <div className="font-mono text-[11px] text-text-tertiary">
                                ID: {tenant.id}
                              </div>
                            </div>
                          </div>
                          <Button
                            type="button"
                            variant={consumerSource ? 'primary' : 'secondary'}
                            size="medium"
                            title={
                              !consumerSource
                                ? '请先选择上方「候选客服来源版本」'
                                : undefined
                            }
                            disabled={
                              busy ||
                              plan.state === 'expired' ||
                              !consumerSource ||
                              onboardCaseInvalid
                            }
                            onClick={() => {
                              const msg = onboardInitial
                                ? '将自动执行空机初装、资源准备、停用安装与运行登记（填写案例时同步执行只读业务技术验证）。不会自动启用正式入口，确认启动一键开通？'
                                : '将自动执行资源准备、停用安装与运行登记（填写案例时同步执行只读业务技术验证）。不会自动启用正式入口，确认启动一键开通？'
                              if (!confirmAction(msg)) return
                              const payload: Record<string, unknown> = {
                                onboard_plan: plan.id,
                                tenant_id: tenant.id,
                                source_app_id: consumerSource,
                                source_version: consumerSources.find(
                                  (source) => source.app_id === consumerSource,
                                )?.version_no,
                              }
                              if (onboardInitial) payload.initial_installation = true
                              if (onboardCaseRef) {
                                payload.case_ref = onboardCaseRef
                                payload.capabilities = ['consumer', 'order', 'offline']
                              }
                              onSiteTasks(payload)
                            }}
                          >
                            一键开通：{tenant.name}（{tenant.id}）
                          </Button>
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}

              {/* 折叠收纳：计划摘要与高级分步运维工具 */}
              <details className="group rounded-xl border border-divider-subtle bg-background-section-burn/50 px-4 py-2.5">
                <summary className="flex cursor-pointer list-none items-center justify-between gap-2 system-xs-medium text-text-tertiary select-none hover:text-text-primary [&::-webkit-details-marker]:hidden">
                  <span>高级操作与计划校验摘要（分步准备 / 主机核验 / SHA）</span>
                  <span
                    aria-hidden="true"
                    className="i-ri-arrow-down-s-line size-4 shrink-0 transition-transform group-open:rotate-180"
                  />
                </summary>
                <div className="mt-3 space-y-3 border-t border-divider-subtle pt-3">
                  <div className="flex flex-wrap gap-2">
                    <CopyableChip key={plan.id} label="计划" value={plan.id} />
                    {plan.config_sha256 && (
                      <CopyableChip
                        key={plan.config_sha256}
                        label="配置摘要"
                        value={plan.config_sha256}
                      />
                    )}
                    {plan.projection_sha256 && (
                      <CopyableChip
                        key={plan.projection_sha256}
                        label="停用候选投影摘要"
                        value={plan.projection_sha256}
                      />
                    )}
                  </div>

                  {consumerSources.length > 0 && (
                    <div className="space-y-1.5">
                      <div className="system-xs-medium text-text-tertiary">
                        分步准备（排障用）
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {draft.tenants.map((tenant) => (
                          <div key={tenant.id} className="flex flex-wrap gap-2">
                            <Button
                              type="button"
                              variant="secondary"
                              size="small"
                              disabled={
                                busy || plan.state === 'expired' || !consumerSource
                              }
                              onClick={() =>
                                onSiteTasks({
                                  candidate_plan: plan.id,
                                  tenant_id: tenant.id,
                                  source_app_id: consumerSource,
                                  source_version: consumerSources.find(
                                    (source) => source.app_id === consumerSource,
                                  )?.version_no,
                                })
                              }
                            >
                              准备候选：{tenant.name}（{tenant.id}）
                            </Button>
                            <Button
                              type="button"
                              variant="secondary"
                              size="small"
                              disabled={
                                busy || plan.state === 'expired' || !consumerSource
                              }
                              onClick={() => {
                                if (
                                  confirmAction(
                                    '仅当目标主机为空时使用：将在固定路径完成首次安装（停用目录），占用、半安装或旧单位会被拒绝对账，不会启用正式入口。确认包含初装？',
                                  )
                                )
                                  onSiteTasks({
                                    candidate_plan: plan.id,
                                    tenant_id: tenant.id,
                                    source_app_id: consumerSource,
                                    source_version: consumerSources.find(
                                      (source) => source.app_id === consumerSource,
                                    )?.version_no,
                                    initial_installation: true,
                                  })
                              }}
                            >
                              空机初装并准备：{tenant.name}（{tenant.id}）
                            </Button>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      variant="secondary"
                      size="small"
                      disabled={busy || plan.state === 'expired'}
                      onClick={() => onSiteTasks({ plan_id: plan.id })}
                    >
                      请求现场预检
                    </Button>
                    <Button
                      type="button"
                      variant="secondary"
                      size="small"
                      disabled={busy || plan.state === 'expired'}
                      onClick={() =>
                        onSiteTasks({
                          verify_task: 'managed-host-identity',
                          plan_id: plan.id,
                        })
                      }
                    >
                      主机身份验收
                    </Button>
                  </div>
                </div>
              </details>
            </section>
          </div>
        </section>
      ))}

      {/* 2. 「租户状态」列表（默认隐藏 UUID，一键展开详情） */}
      {selected && (
        <section
          aria-label="租户与能力总览"
          className="aiops-glass-elevated overflow-hidden rounded-2xl"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-divider-subtle px-6 py-4">
            <div className="flex items-center gap-2.5">
              <span
                aria-hidden="true"
                className="flex size-7 items-center justify-center rounded-lg bg-components-icon-bg-green-soft text-text-success"
              >
                <span className="i-ri-group-2-line size-4" />
              </span>
              <h3 className="system-md-semibold text-text-primary">租户状态</h3>
              <span className="rounded-full bg-background-section-burn px-2 py-0.5 text-[11px] font-medium text-text-tertiary tabular-nums">
                {selectedOverview
                  ? `${selectedOverview.enabled_tenant_count}/${selectedOverview.tenant_count} 已启用`
                  : `${draft.tenants.length} 个草稿租户`}
              </span>
            </div>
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
              刷新状态
            </Button>
          </div>

          {selectedOverview && selectedOverview.tenants.length > 0 ? (
            <ul className="divide-y divide-divider-subtle">
              {selectedOverview.tenants.map((tenant) => {
                const expanded = Boolean(expandedTenants[tenant.id])
                const initialChar = (tenant.name || tenant.id || '?').slice(0, 1)
                return (
                  <li
                    key={tenant.id}
                    className="px-6 py-4 transition-colors hover:bg-background-section-burn/35"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex items-center gap-3">
                        <span
                          aria-hidden="true"
                          className="flex size-8 shrink-0 items-center justify-center rounded-full bg-components-icon-bg-indigo-soft text-xs font-semibold text-text-accent"
                        >
                          {initialChar}
                        </span>
                        <div>
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="system-sm-semibold text-text-primary">
                              {tenant.name}
                            </span>
                            <StatusPill tone={envTone(tenant.admission)}>
                              {tenantAdmissionLabels[tenant.admission] ||
                                tenant.admission}
                            </StatusPill>
                          </div>
                          <div className="mt-0.5 font-mono text-[11px] text-text-tertiary">
                            租户 {tenant.id}
                          </div>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-2.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          {(
                            [
                              ['智能客服', tenant.capabilities.consumer],
                              ['异常订单', tenant.capabilities.order],
                              ['离线分析', tenant.capabilities.offline],
                            ] as const
                          ).map(([label, cap]) => {
                            const tone = capabilityTone(cap.state)
                            const boxBg =
                              tone === 'success'
                                ? 'border-state-success-active/35 bg-components-badge-bg-green-soft/60 text-text-success'
                                : tone === 'error'
                                  ? 'border-state-destructive-border bg-components-badge-bg-red-soft/70 text-text-destructive'
                                  : tone === 'warning'
                                    ? 'border-state-warning-active/35 bg-components-badge-bg-orange-soft/60 text-text-warning'
                                    : 'border-divider-subtle bg-background-section-burn/80 text-text-secondary'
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
                                  {cap.error_code ? `（${cap.error_code}）` : ''}
                                </span>
                              </span>
                            )
                          })}
                        </div>

                        <div className="flex flex-wrap items-center gap-1.5">
                          {!sessionEnv || selected === sessionEnv ? (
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
                            tenant.workspace.id && (
                              <button
                                type="button"
                                disabled={workspaceBusyKey !== ''}
                                title={`当前已登录 ${sessionEnv}，切换至 ${selected} 登录以独立管理该环境工作区与知识库`}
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
                          )}
                        </div>

                        <button
                          type="button"
                          aria-expanded={expanded}
                          onClick={() =>
                            onToggleTenantExpanded(tenant.id)
                          }
                          className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-divider-subtle bg-components-panel-bg px-2.5 py-1 system-xs-medium text-text-secondary transition-colors hover:border-divider-regular hover:bg-background-section-burn hover:text-text-primary"
                        >
                          <span>{expanded ? '收起详情' : '查看详情'}</span>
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
                            <span
                              aria-hidden="true"
                              className="i-ri-key-2-line size-3.5"
                            />
                            <span>租户编号</span>
                          </div>
                          <CopyableChip value={tenant.id} />
                        </div>
                        <div className="space-y-1.5 rounded-lg bg-components-panel-bg/80 p-3">
                          <div className="flex items-center gap-1.5 text-[11px] font-medium text-text-tertiary">
                            <span
                              aria-hidden="true"
                              className="i-ri-global-line size-3.5"
                            />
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
                            <span
                              aria-hidden="true"
                              className="i-ri-apps-2-line size-3.5"
                            />
                            <span>双端应用</span>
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
                            <span
                              aria-hidden="true"
                              className="i-ri-book-open-line size-3.5"
                            />
                            <span>知识空间与业务验收</span>
                          </div>
                          <div className="space-y-0.5 text-text-secondary">
                            <div>
                              {tenant.knowledge.knowledge_base_id
                                ? `已连接（${tenant.knowledge.active_grants} 项授权）`
                                : '未准备'}
                            </div>
                            <div className="text-[11px] text-text-tertiary">
                              业务准确性：待人工确认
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
              <span>
                {draft.tenants.length === 0
                  ? '当前环境尚未配置租户'
                  : `已配置 ${draft.tenants.length} 个草稿租户，尚未读取到运行态总览`}
              </span>
              <Button
                type="button"
                variant="ghost"
                size="small"
                onClick={() => onGoToTab('config')}
              >
                管理租户配置
              </Button>
            </div>
          )}
        </section>
      )}

      {/* 3. 精简「近期开通与发布」动态（默认仅展示进行中 + 最近 2 条核心记录） */}
      {selected && (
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
              <h3 className="system-md-semibold text-text-primary">近期开通与发布</h3>
              {tasks.length > 0 && (
                <span className="system-xs-regular text-text-tertiary">
                  仅展示近期核心动态
                </span>
              )}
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
                  全部历史与排障（{tasks.length}）→
                </Button>
              )}
            </div>
          </div>

          {taskError && (
            <div className="mx-6 mt-4 rounded-xl border border-state-destructive-border bg-state-destructive-hover px-3.5 py-2.5">
              <p role="alert" className="system-xs-medium text-text-destructive">
                {taskError}
              </p>
            </div>
          )}

          {focusedLifecycleTasks.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-1.5 px-6 py-8 text-center">
              <span
                aria-hidden="true"
                className="i-ri-history-line size-6 text-text-quaternary"
              />
              <p className="system-xs-regular text-text-tertiary">
                {tasks.length === 0
                  ? '暂无开通记录，完成上方预检后即可一键开通。'
                  : '当前无进行中或近期一键开通记录，历史单步记录请前往「运行与排查」查看。'}
              </p>
            </div>
          ) : (
            <div className="divide-y divide-divider-subtle">
              {focusedLifecycleTasks.map((item) => {
                const highlightedInHero =
                  (!plan || dirty) &&
                  draftReady &&
                  readyToPublishOnboard?.id === item.id
                const phase = String(item.result?.phase || '')
                const phaseLabel = publicationPhases[phase] || phase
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
                              ? `一键开通 · ${tenantNameOf(item.tenant_id)}${
                                  item.state === 'observed' &&
                                  item.result.ready_to_publish
                                    ? '（技术验收已就绪，待人工确认发布）'
                                    : ''
                                }`
                              : item.action === 'environment-publish'
                                ? phase === 'activated'
                                  ? `正式开通 · ${tenantNameOf(item.tenant_id)}（准入 ${item.result?.activated ? '已启用' : '未启用'}）`
                                  : `正式开通 · ${tenantNameOf(item.tenant_id)}（${phaseLabel} · 准入 ${item.result?.activated ? '已启用' : '未启用'}）`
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
                          {item.error_code && (
                            <StatusPill tone="error" dot={false}>
                              {item.error_code}
                            </StatusPill>
                          )}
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
                                      '关闭本次租户准入，按原记录恢复路由和配置？其他租户保持，恢复推进新修订，不删除运行历史。',
                                    )
                                  )
                                    onSiteTasks({ restore_publication: item.id })
                                }}
                              >
                                恢复本次开通
                              </Button>
                            )}

                          {['queued', 'running', 'reconcile'].includes(item.state) && (
                            <Button
                              type="button"
                              variant="secondary"
                              size="small"
                              onClick={() =>
                                onSiteTasks({ id: item.id, cancel: true })
                              }
                            >
                              {item.action === 'tenant-onboard'
                                ? '取消一键开通'
                                : item.action === 'environment-publish'
                                  ? '停止开通并恢复'
                                  : '取消任务'}
                            </Button>
                          )}
                        </div>
                      </div>

                      {/* 干净的四阶段中文进度条（隐藏子任务 UUID） */}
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
                        <span>查看任务编号与技术详情</span>
                        <span
                          aria-hidden="true"
                          className="i-ri-arrow-down-s-line size-3.5 transition-transform group-open:rotate-180"
                        />
                      </summary>
                      <div className="mt-2 flex flex-wrap gap-2">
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
