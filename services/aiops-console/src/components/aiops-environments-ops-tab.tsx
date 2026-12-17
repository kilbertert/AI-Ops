import type { Dispatch, SetStateAction } from 'react'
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
import { StatusDot } from './ui/status-dot'
import { Surface } from './ui/surface'
import { CopyableChip, PublishConfirmButton, StatusPill } from './aiops-environments-shared'
import {
  type ConsumerSource,
  type EnvironmentOverview,
  type OverviewEnvironment,
  type Plan,
  type SavedDraft,
  type SiteTask,
  type TaskFilter,
  badgeToneStyles,
  checkDisplay,
  confirmAction,
  envTone,
  environmentStatusLabels,
  formatTimestamp,
  initialInstallationLabels,
  isFullValidationReady,
  nodeStatusLabels,
  nodeTone,
  onboardingStageLabels,
  preparationSteps,
  publicationPhases,
  stageBoxClass,
  summarizeNodeCell,
  taskLabels,
  taskTone,
} from './aiops-environments-types'

export type EnvironmentOpsTabProps = {
  selected: string
  canCreate: boolean
  busy: boolean
  dirty: boolean
  draftReady: boolean
  overviewBusy: boolean
  overview: EnvironmentOverview | null
  selectedOverview: OverviewEnvironment | null
  saved?: SavedDraft
  plan: Plan | null
  expiredPlanIds: string[]
  tasks: SiteTask[]
  visibleOpsTasks: SiteTask[]
  taskFilter: TaskFilter
  taskError: string
  activeTasksCount: number
  lifecycleTasksCount: number
  singleTasksCount: number
  caseRef: string
  capabilities: string[]
  consumerSources: ConsumerSource[]
  consumerSource: string
  onGoToConfig: () => void
  onRefreshOverview: () => void
  onSelectEnvironment: (envId: string) => void
  onPreflight: () => void
  onTaskFilterChange: (filter: TaskFilter) => void
  onSiteTasks: (payload?: Record<string, unknown>) => void
  onCaseRefChange: (next: string) => void
  onCapabilitiesChange: Dispatch<SetStateAction<string[]>>
  onConsumerSourceChange: (next: string) => void
}

function OpsTaskCard({
  item,
  busy,
  dirty,
  saved,
  plan,
  expiredPlanIds,
  caseRef,
  capabilities,
  consumerSources,
  consumerSource,
  onSiteTasks,
  onCaseRefChange,
  onCapabilitiesChange,
  onConsumerSourceChange,
}: {
  item: SiteTask
  busy: boolean
  dirty: boolean
  saved?: SavedDraft
  plan: Plan | null
  expiredPlanIds: string[]
  caseRef: string
  capabilities: string[]
  consumerSources: ConsumerSource[]
  consumerSource: string
  onSiteTasks: (payload?: Record<string, unknown>) => void
  onCaseRefChange: (next: string) => void
  onCapabilitiesChange: Dispatch<SetStateAction<string[]>>
  onConsumerSourceChange: (next: string) => void
}) {
  const simpleStatusText =
    item.action === 'workspace-prepare' && item.state === 'observed'
      ? '候选工作区已准备'
      : item.action === 'knowledge-prepare' && item.state === 'observed'
        ? '候选知识资源已准备'
        : item.action === 'knowledge-connect' && item.state === 'observed'
          ? '候选知识连接已准备'
          : item.action === 'operator-prepare' && item.state === 'observed'
            ? '候选管家应用已准备（入口停用）'
            : item.action === 'consumer-prepare' && item.state === 'observed'
              ? '候选消费者应用已准备（入口停用）'
              : taskLabels[item.state] || item.state

  return (
    <article className="space-y-3.5 rounded-[16px] bg-md-surface-container-low p-4 transition-colors hover:bg-md-surface-container/75 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <CopyableChip value={item.id} />
          <StatusPill tone={taskTone(item.state)}>
            {simpleStatusText}
            {item.cancel_requested && item.state === 'running' ? ' · 等待安全取消' : ''}
          </StatusPill>
          {item.error_code && (
            <StatusPill tone="error" dot={false}>
              {item.error_code}
            </StatusPill>
          )}
        </div>

        {['queued', 'running', 'reconcile'].includes(item.state) && (
          <Button
            type="button"
            variant="outlined"
            size="small"
            onClick={() => onSiteTasks({ id: item.id, cancel: true })}
          >
            {item.action === 'tenant-onboard'
              ? '取消一键开通'
              : item.action === 'environment-publish'
                ? '停止开通并恢复'
                : item.action === 'candidate-validate'
                  ? '取消业务验证（等待本轮结束）'
                  : item.action === 'candidate-register'
                    ? '取消运行登记（等待安全结果）'
                    : item.action === 'candidate-install'
                      ? '取消候选安装（等待安全结果）'
                      : item.action === 'consumer-prepare'
                        ? '取消消费者准备'
                        : item.action === 'operator-prepare'
                          ? '取消管家准备'
                          : item.action === 'knowledge-connect'
                            ? '取消知识连接准备'
                            : item.action === 'knowledge-prepare'
                              ? '取消知识准备'
                              : item.action === 'workspace-prepare'
                                ? '取消工作区准备'
                                : '取消现场预检'}
          </Button>
        )}
      </div>

      {/* 一键开通 */}
      {item.action === 'tenant-onboard' && (
        <section aria-label={`一键开通进度：${item.tenant_id}`} className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="md-title-small text-md-on-surface">
              一键开通 · {item.tenant_id}：
              {item.state === 'observed'
                ? item.result.ready_to_publish
                  ? '技术验收已就绪，待人工确认发布'
                  : '运行登记已完成，尚未启用正式入口'
                : taskLabels[item.state] || item.state}
            </p>
            <PublishConfirmButton
              item={item}
              plan={plan}
              expiredPlanIds={expiredPlanIds}
              busy={busy}
              dirty={dirty}
              registryChanged={Boolean(saved?.registry_changed)}
              onSubmitTask={onSiteTasks}
            />
          </div>
          {(item.result.stages || []).length > 0 && (
            <ul className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-4">
              {(item.result.stages || []).map((stage) => (
                <li
                  key={stage.action}
                  className={`space-y-1.5 rounded-[12px] border p-3 md-body-small ${stageBoxClass(stage.state)}`}
                >
                  <div className="flex items-center gap-1.5 md-label-medium">
                    <StatusDot status={badgeToneStyles[taskTone(stage.state)].dot} size="small" />
                    <span>
                      {onboardingStageLabels[stage.action] || stage.action}：
                      {taskLabels[stage.state] || stage.state}
                      {stage.version ? ` · v${stage.version}` : ''}
                    </span>
                  </div>
                  <span className="block font-mono md-body-small break-all opacity-80">
                    {stage.id}
                  </span>
                  {stage.error_code && (
                    <span role="alert" className="block md-label-small text-md-error">
                      {stage.error_code}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {/* 正式发布 */}
      {item.action === 'environment-publish' && (
        <section className="flex flex-wrap items-center justify-between gap-3">
          <p className="md-title-small text-md-on-surface">
            正式开通 · {item.tenant_id}：
            {publicationPhases[String(item.result?.phase || '')] ||
              String(item.result?.phase || '')}
            ，准入 {item.result?.activated ? '已启用' : '未启用'}
            ，业务准确性待人工确认
          </p>
          {['observed', 'reconcile', 'blocked'].includes(item.state) &&
            item.result?.phase !== 'restored' && (
              <Button
                type="button"
                variant="tonal"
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
        </section>
      )}

      {item.action === 'workspace-prepare' && (
        <p className="md-title-small text-md-on-surface">候选工作区 · {item.tenant_id}</p>
      )}
      {item.action === 'knowledge-prepare' && (
        <p className="md-title-small text-md-on-surface">候选知识资源 · {item.tenant_id}</p>
      )}
      {item.action === 'knowledge-connect' && (
        <p className="md-title-small text-md-on-surface">候选知识连接 · {item.tenant_id}</p>
      )}
      {item.action === 'operator-prepare' && (
        <p className="md-title-small text-md-on-surface">候选管家应用 · {item.tenant_id}</p>
      )}
      {item.action === 'consumer-prepare' && (
        <p className="md-title-small text-md-on-surface">候选消费者应用 · {item.tenant_id}</p>
      )}

      {item.action === 'host-verify' && (
        <section aria-label={`主机身份验收：${item.environment}`} className="space-y-1.5">
          <p className="md-title-small text-md-on-surface">
            主机身份验收 · {item.environment}：{taskLabels[item.state] || item.state}
          </p>
          {item.result.evidence && (
            <div className="flex flex-wrap gap-3 md-body-small text-md-on-surface-variant">
              <span>现场主机：{item.result.evidence.remote_hostname || '未采集'}</span>
              <span>服务身份：{item.result.evidence.service_user_present ? '存在' : '缺失'}</span>
            </div>
          )}
          <p className="md-body-small text-md-on-surface-variant">
            仅证明任务落在已登记主机，不代替正式网络、容量与业务验收
          </p>
        </section>
      )}

      {item.action === 'site-install' && (
        <section aria-label={`空机初装进度：${item.tenant_id}`} className="space-y-1">
          <p className="md-title-small text-md-on-surface">
            空机初装 · {item.tenant_id}：
            {item.state === 'observed'
              ? item.result.installation === 'already_installed'
                ? '已装（原安装保留）'
                : '已装'
              : item.state === 'queued'
                ? '待安装'
                : taskLabels[item.state] || item.state}
          </p>
          {item.result.version && (
            <p className="md-body-small text-md-on-surface-variant">
              实际版本：{item.result.version}
            </p>
          )}
        </section>
      )}

      {item.action === 'candidate-install' && (
        <section
          aria-label={`候选安装进度：${item.tenant_id}`}
          className="flex flex-wrap items-center justify-between gap-3"
        >
          <div className="space-y-1">
            <p className="md-title-small text-md-on-surface">
              停用候选安装 · {item.tenant_id}：{taskLabels[item.state] || item.state}
            </p>
            {item.result.version && (
              <p className="md-body-small text-md-on-surface-variant">
                实际版本：{item.result.version}
              </p>
            )}
            <p className="md-body-small text-md-on-surface-variant">
              安装回执不含运行登记 · 业务未验收 · 正式入口未启用
            </p>
          </div>
          {['installed', 'unchanged'].includes(item.result.installation || '') &&
            !item.cancel_requested && (
              <Button
                type="button"
                variant="outlined"
                size="small"
                disabled={
                  busy || dirty || saved?.registry_changed || !plan || plan.state === 'expired'
                }
                onClick={() => {
                  if (
                    plan &&
                    confirmAction(
                      '登记该已安装候选的工作区与双端应用？不重启、不启用正式入口；失联后只核对。',
                    )
                  )
                    onSiteTasks({
                      installation_task: item.id,
                      registration_plan: plan.id,
                    })
                }}
              >
                登记已安装候选：{item.tenant_id}
              </Button>
            )}
        </section>
      )}

      {item.action === 'candidate-register' && (
        <div className="space-y-3">
          <section aria-label={`候选登记进度：${item.tenant_id}`} className="space-y-1">
            <p className="md-title-small text-md-on-surface">
              候选运行登记 · {item.tenant_id}：{taskLabels[item.state] || item.state}
            </p>
            <p className="md-body-small text-md-on-surface-variant">
              {['registered', 'unchanged'].includes(item.result.result || '')
                ? '运行资源已登记'
                : '运行登记尚未确认'}{' '}
              · 业务未验收 · 正式入口未启用
            </p>
          </section>
          {['registered', 'unchanged'].includes(item.result.result || '') && (
            <section
              aria-label={`业务验证选择：${item.tenant_id}`}
              className="space-y-3 rounded-[14px] bg-md-surface-container-lowest p-4"
            >
              <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_auto] md:items-end">
                <div className="space-y-1.5">
                  <label
                    htmlFor={`case-${item.id}`}
                    className="block md-label-medium text-md-on-surface-variant"
                  >
                    受控验收案例
                  </label>
                  <Input
                    id={`case-${item.id}`}
                    value={caseRef}
                    onChange={(e) => onCaseRefChange(e.target.value)}
                    placeholder="填写已登记案例编号"
                  />
                </div>
                <Button
                  type="button"
                  variant="tonal"
                  disabled={
                    busy ||
                    dirty ||
                    saved?.registry_changed ||
                    !plan ||
                    plan.state === 'expired' ||
                    !/^[\w-]{1,64}$/.test(caseRef) ||
                    !capabilities.length
                  }
                  onClick={() => {
                    if (
                      plan &&
                      confirmAction(
                        '使用受控测试身份运行所选业务验证？不修改业务数据，不启用正式入口。',
                      )
                    )
                      onSiteTasks({
                        registration_task: item.id,
                        validation_plan: plan.id,
                        capabilities,
                        case_ref: caseRef,
                      })
                  }}
                >
                  验证已登记业务：{item.tenant_id}
                </Button>
              </div>
              <fieldset className="flex flex-wrap items-center gap-4 border-0 p-0">
                <legend className="mb-1.5 md-label-medium text-md-on-surface-variant">
                  本次验证范围
                </legend>
                {Object.entries({
                  consumer: '智能客服（知识与本人订单）',
                  order: '异常订单分析',
                  offline: '离线分析',
                }).map(([key, label]) => (
                  <label
                    key={key}
                    className="flex cursor-pointer items-center gap-2 md-body-small text-md-on-surface"
                  >
                    <Checkbox
                      aria-label={label}
                      checked={capabilities.includes(key)}
                      onCheckedChange={(checked) =>
                        onCapabilitiesChange((values) =>
                          checked === true
                            ? values.includes(key)
                              ? values
                              : [...values, key]
                            : values.filter((value) => value !== key),
                        )
                      }
                    />
                    <span>{label}</span>
                  </label>
                ))}
              </fieldset>
            </section>
          )}
        </div>
      )}

      {item.action === 'candidate-validate' && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="md-title-small text-md-on-surface">
            业务技术验证 · {item.tenant_id}：{taskLabels[item.state] || item.state}
            ；业务准确性待确认，正式入口未启用
          </p>
          {isFullValidationReady(item) && (
            <Button
              type="button"
              variant="primary"
              size="small"
              disabled={
                busy || dirty || saved?.registry_changed || !plan || plan.state === 'expired'
              }
              onClick={() => {
                if (
                  plan &&
                  confirmAction(
                    '按只读诊断范围发布并开通，并授权本应用所选知识库对客使用？系统会重新核验三项业务、权限、网络和容量；缺项不会启用，业务准确性仍待人工确认。',
                  )
                )
                  onSiteTasks({
                    validation_task: item.id,
                    publication_plan: plan.id,
                    confirm_readonly: true,
                    confirm_customer_knowledge: true,
                    acceptance_ref: 'readonly-diagnosis',
                  })
              }}
            >
              发布并开通：{item.tenant_id}
            </Button>
          )}
        </div>
      )}

      {item.action === 'candidate-prepare' && (
        <section aria-label={`候选准备进度：${item.tenant_id}`} className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="md-title-small text-md-on-surface">
              候选准备 · {item.tenant_id}：
              {item.state === 'observed'
                ? '资源已准备，尚未开通'
                : taskLabels[item.state] || item.state}
            </p>
            {item.state === 'observed' && (
              <Button
                type="button"
                variant="outlined"
                size="small"
                disabled={busy || dirty || saved?.registry_changed}
                onClick={() => {
                  if (
                    confirmAction(
                      '安装该停用候选的配置与运行接线？不会启用正式入口；在飞取消会等待安全结果。',
                    )
                  )
                    onSiteTasks({
                      candidate_task: item.id,
                      installation: true,
                    })
                }}
              >
                安装停用候选：{item.tenant_id}
              </Button>
            )}
          </div>
          {(item.result.steps || []).length > 0 && (
            <ul className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-3">
              {(item.result.steps || []).map((step) => (
                <li
                  key={step.action}
                  className={`space-y-1.5 rounded-[12px] border p-3 md-body-small ${stageBoxClass(step.state)}`}
                >
                  <div className="flex items-center gap-1.5 md-label-medium">
                    <StatusDot status={badgeToneStyles[taskTone(step.state)].dot} size="small" />
                    <span>
                      {preparationSteps[step.action] || step.action}：
                      {taskLabels[step.state] || step.state}
                    </span>
                  </div>
                  <span className="block font-mono md-body-small break-all opacity-80">
                    {step.id}
                  </span>
                  {step.error_code && (
                    <span role="alert" className="block md-label-small text-md-error">
                      {step.error_code}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
          <p className="md-body-small text-md-on-surface-variant">
            {item.result.initial_installation != null
              ? `基础初装：${
                  initialInstallationLabels[item.result.initial_installation] ||
                  item.result.initial_installation
                } · 运行安装未执行 · 业务未验收 · 正式入口未启用`
              : '安装未执行 · 业务未验收 · 正式入口未启用'}
          </p>
        </section>
      )}

      {(item.result.workspace_id ||
        item.result.knowledge_base_id ||
        item.result.connection_id ||
        item.result.app_id) && (
        <div className="flex flex-wrap gap-2">
          {item.result.workspace_id && (
            <p className="rounded-[8px] bg-md-surface-container-lowest px-2.5 py-1 font-mono md-body-small break-all text-md-on-surface-variant">
              工作区编号：{item.result.workspace_id}
            </p>
          )}
          {item.result.knowledge_base_id && (
            <p className="rounded-[8px] bg-md-surface-container-lowest px-2.5 py-1 font-mono md-body-small break-all text-md-on-surface-variant">
              知识库编号：{item.result.knowledge_base_id}
            </p>
          )}
          {item.result.connection_id && (
            <p className="rounded-[8px] bg-md-surface-container-lowest px-2.5 py-1 font-mono md-body-small break-all text-md-on-surface-variant">
              连接编号：{item.result.connection_id}
            </p>
          )}
          {item.result.app_id && (
            <p className="rounded-[8px] bg-md-surface-container-lowest px-2.5 py-1 font-mono md-body-small break-all text-md-on-surface-variant">
              应用编号：{item.result.app_id}
            </p>
          )}
        </div>
      )}

      {item.result.checks && item.result.checks.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {item.result.checks.map((check) => {
            const { tone, label, stateText } = checkDisplay(check)
            return (
              <p
                key={check.id || check.capability}
                className={`inline-flex items-center gap-1.5 rounded-[8px] px-2.5 py-0.5 md-label-medium ${badgeToneStyles[tone].wrap}`}
              >
                <StatusDot status={badgeToneStyles[tone].dot} size="small" />
                <span>
                  {label}：{stateText}
                  {check.error_code ? ` ${check.error_code}` : ''}
                </span>
              </p>
            )
          })}
        </div>
      )}

      {item.action === 'knowledge-connect' &&
        item.state === 'observed' &&
        !dirty &&
        !saved?.registry_changed && (
          <div className="space-y-3 rounded-[14px] bg-md-surface-container-lowest p-4">
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="outlined"
                size="small"
                disabled={busy}
                onClick={() =>
                  onSiteTasks({
                    connection_task: item.id,
                    tenant_id: item.tenant_id,
                  })
                }
              >
                准备候选管家应用：{item.tenant_id}
              </Button>
              <Button
                type="button"
                variant="outlined"
                size="small"
                onClick={() => onSiteTasks({ consumer_sources: true })}
              >
                读取正式消费者模板
              </Button>
            </div>
            {consumerSources.length > 0 && (
              <div className="flex flex-wrap items-end gap-2.5">
                <div className="min-w-52 flex-1 space-y-1.5">
                  <span className="block md-label-medium text-md-on-surface-variant">
                    消费者来源模板：{item.tenant_id}
                  </span>
                  <Select
                    value={consumerSource || null}
                    onValueChange={(value) => onConsumerSourceChange(value ?? '')}
                  >
                    <SelectTrigger
                      aria-label={`消费者来源模板：${item.tenant_id}`}
                      size="medium"
                    >
                      <SelectValue placeholder="请选择已发布模板">
                        {(() => {
                          const found = consumerSources.find((s) => s.app_id === consumerSource)
                          return found ? `${found.name} · v${found.version_no}` : '请选择已发布模板'
                        })()}
                      </SelectValue>
                    </SelectTrigger>
                    <SelectContent className="w-full">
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
                <Button
                  type="button"
                  variant="tonal"
                  size="small"
                  disabled={busy || !consumerSource}
                  onClick={() =>
                    onSiteTasks({
                      connection_task: item.id,
                      tenant_id: item.tenant_id,
                      source_app_id: consumerSource,
                      source_version: consumerSources.find(
                        (source) => source.app_id === consumerSource,
                      )?.version_no,
                    })
                  }
                >
                  准备候选消费者应用：{item.tenant_id}
                </Button>
              </div>
            )}
          </div>
        )}

      {item.action === 'knowledge-prepare' &&
        item.state === 'observed' &&
        !dirty &&
        !saved?.registry_changed && (
          <div>
            <Button
              type="button"
              variant="outlined"
              size="small"
              disabled={busy}
              onClick={() =>
                onSiteTasks({
                  knowledge_task: item.id,
                  tenant_id: item.tenant_id,
                })
              }
            >
              准备候选知识连接：{item.tenant_id}
            </Button>
          </div>
        )}

      {item.action === 'workspace-prepare' &&
        item.state === 'observed' &&
        !dirty &&
        !saved?.registry_changed && (
          <div>
            <Button
              type="button"
              variant="outlined"
              size="small"
              disabled={busy}
              onClick={() =>
                onSiteTasks({
                  workspace_task: item.id,
                  tenant_id: item.tenant_id,
                })
              }
            >
              准备候选知识资源：{item.tenant_id}
            </Button>
          </div>
        )}

      {item.state === 'observed' &&
        (!item.action || item.action === 'site-preflight') &&
        saved &&
        !dirty &&
        !saved.registry_changed && (
          <div className="flex flex-wrap gap-2">
            {saved.draft.tenants.map((tenant) => (
              <Button
                key={tenant.id}
                type="button"
                variant="outlined"
                size="small"
                disabled={busy}
                onClick={() =>
                  onSiteTasks({
                    site_task: item.id,
                    tenant_id: tenant.id,
                  })
                }
              >
                准备候选工作区：{tenant.name}（{tenant.id}）
              </Button>
            ))}
          </div>
        )}
    </article>
  )
}

export default function EnvironmentOpsTab({
  selected,
  canCreate,
  busy,
  dirty,
  draftReady,
  overviewBusy,
  overview,
  selectedOverview,
  saved,
  plan,
  expiredPlanIds,
  tasks,
  visibleOpsTasks,
  taskFilter,
  taskError,
  activeTasksCount,
  lifecycleTasksCount,
  singleTasksCount,
  caseRef,
  capabilities,
  consumerSources,
  consumerSource,
  onGoToConfig,
  onRefreshOverview,
  onSelectEnvironment,
  onPreflight,
  onTaskFilterChange,
  onSiteTasks,
  onCaseRefChange,
  onCapabilitiesChange,
  onConsumerSourceChange,
}: EnvironmentOpsTabProps) {
  return (
    <div
      id="aiops-panel-ops"
      role="tabpanel"
      aria-labelledby="aiops-tab-ops"
      className="space-y-5"
    >
      {!selected && (
        <Surface
          as="section"
          variant="lowest"
          radius="2xl"
          aria-label="运行排查状态"
          className="flex flex-wrap items-center justify-between gap-4 border border-dashed border-md-outline-variant px-6 py-6"
        >
          <p className="md-body-medium text-md-on-surface-variant">
            {canCreate
              ? '当前处于新建环境草稿模式，保存环境后即可查看节点与任务记录。'
              : '当前暂无已分配环境，请联系管理员授权后刷新目录。'}
          </p>
          {canCreate && (
            <Button type="button" variant="tonal" size="small" onClick={onGoToConfig}>
              前往连接配置
            </Button>
          )}
        </Surface>
      )}

      {/* 1. 运行节点与工具 */}
      {selected && (
        <Surface
          as="section"
          variant="lowest"
          radius="2xl"
          aria-label="运行节点与工具"
          className="border border-md-outline-variant/60 p-5 sm:p-6"
        >
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <span
                aria-hidden="true"
                className="flex size-9 shrink-0 items-center justify-center rounded-[12px] bg-md-primary-container text-md-on-primary-container"
              >
                <span className="i-ri-cpu-line size-4" />
              </span>
              <div>
                <h3 className="md-title-medium text-md-on-surface">运行节点与工具</h3>
                <p className="mt-0.5 md-body-small text-md-on-surface-variant">
                  {selectedOverview?.is_control
                    ? '实时执行节点心跳与工具兼容性'
                    : '远端环境受管任务点时回执（非实时心跳）'}
                </p>
              </div>
            </div>
            <Button
              type="button"
              variant="outlined"
              size="small"
              disabled={busy || overviewBusy}
              onClick={onRefreshOverview}
            >
              <span
                aria-hidden="true"
                className={`i-ri-refresh-line size-3.5 ${overviewBusy ? 'animate-spin' : ''}`}
              />
              刷新运行状态
            </Button>
          </div>

          {!selectedOverview || selectedOverview.nodes.length === 0 ? (
            <p className="rounded-[14px] bg-md-surface-container-low py-7 text-center md-body-medium text-md-on-surface-variant">
              {selectedOverview?.is_control ? '暂无在线节点心跳记录' : '暂无受管任务节点回执'}
            </p>
          ) : (
            <div className="grid gap-3.5 md:grid-cols-2">
              {selectedOverview.nodes.map((node) => (
                <div
                  key={`${node.source}-${node.node_id}`}
                  className="space-y-3 rounded-[16px] bg-md-surface-container-low p-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span
                        aria-hidden="true"
                        className="i-ri-server-line size-4 text-md-on-surface-variant"
                      />
                      <span className="font-mono md-title-small text-md-on-surface">
                        {node.node_id}
                      </span>
                    </div>
                    <StatusPill tone={nodeTone(node.status)}>
                      {nodeStatusLabels[node.status] || node.status}
                    </StatusPill>
                  </div>

                  <div className="grid grid-cols-2 gap-2 rounded-[12px] bg-md-surface-container-lowest px-3.5 py-2.5 md-body-small text-md-on-surface-variant">
                    <span>版本：{node.version || '—'}</span>
                    <span>观测：{formatTimestamp(node.observed_at)}</span>
                  </div>

                  {node.source === 'heartbeat' ? (
                    <div className="space-y-2.5">
                      <div className="flex items-center gap-2">
                        <StatusPill
                          tone={node.tools_compatible ? 'success' : 'warning'}
                          dot={false}
                        >
                          {node.tools_compatible
                            ? `${node.available_tools.length} 个工具兼容`
                            : '工具目录待升级'}
                        </StatusPill>
                      </div>
                      {node.available_tools.length > 0 && (
                        <details className="group">
                          <summary className="md-focus-ring inline-flex cursor-pointer list-none items-center gap-1 rounded-[6px] md-label-medium text-md-on-surface-variant select-none hover:text-md-on-surface [&::-webkit-details-marker]:hidden">
                            <span>展开工具清单（{node.available_tools.length}）</span>
                            <span
                              aria-hidden="true"
                              className="i-ri-arrow-down-s-line size-4 transition-transform group-open:rotate-180"
                            />
                          </summary>
                          <div className="mt-2.5 flex flex-wrap gap-1.5">
                            {node.available_tools.map((tool) => (
                              <span
                                key={tool}
                                className="rounded-[8px] bg-md-surface-container-lowest px-2.5 py-1 font-mono text-[12px] leading-4 text-md-on-surface-variant"
                              >
                                {tool}
                              </span>
                            ))}
                          </div>
                        </details>
                      )}
                    </div>
                  ) : (
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 md-body-small text-md-on-surface-variant">
                      <span>主机：{node.remote_hostname || '—'}</span>
                      {node.installation && (
                        <span>
                          安装：
                          {initialInstallationLabels[node.installation] || node.installation}
                        </span>
                      )}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </Surface>
      )}

      {/* 2. 全环境运行对比表 */}
      {overview && overview.environments.length > 0 && (
        <Surface
          as="section"
          variant="lowest"
          radius="2xl"
          aria-label="环境总览"
          className="overflow-hidden border border-md-outline-variant/60"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-md-outline-variant/50 px-5 py-4 sm:px-6">
            <div className="flex flex-wrap items-center gap-2.5">
              <span
                aria-hidden="true"
                className="flex size-9 shrink-0 items-center justify-center rounded-[12px] bg-md-secondary-container text-md-on-secondary-container"
              >
                <span className="i-ri-server-line size-4" />
              </span>
              <h3 className="md-title-medium text-md-on-surface">环境总览</h3>
              <Chip tone="neutral" variant="tonal" size="sm" className="tabular-nums">
                目录 R{overview.registry_revision}
                {overview.control_version ? ` · v${overview.control_version}` : ''}
              </Chip>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left md-body-medium">
              <thead>
                <tr className="border-b border-md-outline-variant/50 bg-md-surface-container-low text-md-on-surface-variant md-label-medium">
                  <th className="px-6 py-3 font-medium">环境</th>
                  <th className="px-3 py-3 font-medium">准入状态</th>
                  <th className="px-3 py-3 font-medium">租户</th>
                  <th className="px-3 py-3 font-medium">节点与版本</th>
                  <th className="px-4 py-3 font-medium">草稿</th>
                  <th className="w-10 pr-5" aria-hidden="true" />
                </tr>
              </thead>
              <tbody className="divide-y divide-md-outline-variant/45">
                {overview.environments.map((env) => {
                  const isCurrent = selected === env.id
                  const activateEnv = () => {
                    if (env.id === selected || busy) return
                    onSelectEnvironment(env.id)
                  }
                  return (
                    <tr
                      key={env.id}
                      onClick={activateEnv}
                      className={`group transition-colors ${
                        isCurrent
                          ? 'bg-md-primary-container/35'
                          : 'cursor-pointer hover:bg-md-surface-container-low'
                      }`}
                    >
                      <td className="px-6 py-3.5 font-medium text-md-on-surface">
                        <div className="flex flex-wrap items-center gap-2">
                          <button
                            type="button"
                            aria-current={isCurrent ? 'true' : undefined}
                            disabled={busy || isCurrent}
                            onClick={(event) => {
                              event.stopPropagation()
                              activateEnv()
                            }}
                            className="md-focus-ring inline-flex cursor-pointer items-center rounded-[6px] text-left font-medium text-md-on-surface transition-colors hover:text-md-primary disabled:cursor-default disabled:hover:text-md-on-surface"
                          >
                            {env.name}（{env.id}）{env.is_control ? ' · 控制环境' : ''}
                          </button>
                          {isCurrent && (
                            <span className="rounded-[6px] bg-md-primary-container px-2 py-0.5 md-label-small text-md-on-primary-container">
                              当前
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-3 py-3.5">
                        <StatusPill tone={envTone(env.status)}>
                          {environmentStatusLabels[env.status] || env.status}
                        </StatusPill>
                      </td>
                      <td className="px-3 py-3.5 text-md-on-surface tabular-nums">
                        {env.enabled_tenant_count}/{env.tenant_count}
                      </td>
                      <td className="px-3 py-3.5 md-body-small text-md-on-surface-variant">
                        {summarizeNodeCell(env)}
                      </td>
                      <td className="px-4 py-3.5 md-body-small text-md-on-surface-variant tabular-nums">
                        {env.draft_revision != null ? `V${env.draft_revision}` : '无'}
                        {env.registry_changed ? '（目录已变更）' : ''}
                      </td>
                      <td className="w-10 py-3.5 pr-5 text-right">
                        <span
                          aria-hidden="true"
                          className={`inline-block i-ri-arrow-right-s-line size-4 transition-transform ${
                            isCurrent
                              ? 'text-md-primary'
                              : 'text-md-on-surface-variant/60 group-hover:translate-x-0.5 group-hover:text-md-on-surface'
                          }`}
                        />
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </Surface>
      )}

      {/* 3. 全量任务历史与单步排障操作 */}
      {selected && (
        <Surface
          as="section"
          variant="lowest"
          radius="2xl"
          aria-label="现场预检任务"
          className="space-y-4 border border-md-outline-variant/60 p-5 sm:p-6"
        >
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-md-outline-variant/50 pb-4">
            <div className="flex items-center gap-3">
              <span
                aria-hidden="true"
                className="flex size-9 shrink-0 items-center justify-center rounded-[12px] bg-md-secondary-container text-md-on-secondary-container"
              >
                <span className="i-ri-terminal-box-line size-4" />
              </span>
              <h3 className="md-title-medium text-md-on-surface">环境准备任务</h3>
              <Chip tone="neutral" variant="tonal" size="sm" className="tabular-nums">
                共 {tasks.length} 条
              </Chip>
            </div>
            <Button type="button" variant="outlined" size="small" onClick={() => onSiteTasks()}>
              <span aria-hidden="true" className="i-ri-refresh-line size-3.5" />
              刷新任务
            </Button>
          </div>

          {draftReady && (!plan || plan.state === 'expired') && tasks.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-[14px] bg-md-surface-container-low px-4 py-3">
              <span className="md-body-small text-md-on-surface-variant">
                执行单步登记、业务验证或正式发布前需持有有效预检计划。
              </span>
              <Button
                type="button"
                variant="tonal"
                size="small"
                disabled={busy}
                onClick={onPreflight}
              >
                配置与制品预检
              </Button>
            </div>
          )}

          {tasks.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {(
                [
                  ['all', `全部 (${tasks.length})`],
                  ['active', `进行中/待发布 (${activeTasksCount})`],
                  ['lifecycle', `一键开通与发布 (${lifecycleTasksCount})`],
                  ['single', `单步与核验 (${singleTasksCount})`],
                ] as const
              ).map(([key, label]) => (
                <Chip
                  key={key}
                  as="button"
                  variant="filter"
                  size="md"
                  selected={taskFilter === key}
                  onClick={() => onTaskFilterChange(key)}
                  className="tabular-nums"
                >
                  {label}
                </Chip>
              ))}
            </div>
          )}

          {taskError && (
            <div className="rounded-[14px] bg-md-error-container px-4 py-3">
              <p role="alert" className="md-body-small font-medium text-md-on-error-container">
                {taskError}
              </p>
            </div>
          )}

          {visibleOpsTasks.length === 0 && (
            <div className="flex flex-col items-center justify-center gap-3 rounded-[16px] bg-md-surface-container-low py-10 text-center">
              <p className="md-body-medium text-md-on-surface-variant">
                {tasks.length === 0 ? '当前环境暂无任务记录' : '当前筛选下无任务记录'}
              </p>
              {tasks.length > 0 && taskFilter !== 'all' && (
                <Button
                  type="button"
                  variant="tonal"
                  size="small"
                  onClick={() => onTaskFilterChange('all')}
                >
                  查看全部任务（{tasks.length}）
                </Button>
              )}
            </div>
          )}

          <div className="space-y-3">
            {visibleOpsTasks.map((item) => (
              <OpsTaskCard
                key={item.id}
                item={item}
                busy={busy}
                dirty={dirty}
                saved={saved}
                plan={plan}
                expiredPlanIds={expiredPlanIds}
                caseRef={caseRef}
                capabilities={capabilities}
                consumerSources={consumerSources}
                consumerSource={consumerSource}
                onSiteTasks={onSiteTasks}
                onCaseRefChange={onCaseRefChange}
                onCapabilitiesChange={onCapabilitiesChange}
                onConsumerSourceChange={onConsumerSourceChange}
              />
            ))}
          </div>
        </Surface>
      )}
    </div>
  )
}
