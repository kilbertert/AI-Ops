import type { Dispatch, SetStateAction } from 'react'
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
    <article className="space-y-3 rounded-xl border border-divider-subtle bg-background-section-burn/35 p-4 transition-colors hover:border-divider-regular">
      <div className="flex flex-wrap items-center justify-between gap-2">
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
            variant="secondary"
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
        <section aria-label={`一键开通进度：${item.tenant_id}`} className="space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="system-sm-semibold text-text-primary">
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
            <ul className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
              {(item.result.stages || []).map((stage) => (
                <li
                  key={stage.action}
                  className={`space-y-1 rounded-xl border p-2.5 system-xs-regular ${stageBoxClass(stage.state)}`}
                >
                  <div className="flex items-center gap-1.5 font-medium text-text-primary">
                    <StatusDot status={badgeToneStyles[taskTone(stage.state)].dot} size="small" />
                    <span>
                      {onboardingStageLabels[stage.action] || stage.action}：
                      {taskLabels[stage.state] || stage.state}
                      {stage.version ? ` · v${stage.version}` : ''}
                    </span>
                  </div>
                  <span className="block font-mono text-[11px] break-all text-text-tertiary">
                    {stage.id}
                  </span>
                  {stage.error_code && (
                    <span role="alert" className="block text-[11px] text-text-destructive">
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
          <p className="system-sm-semibold text-text-primary">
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
        </section>
      )}

      {item.action === 'workspace-prepare' && (
        <p className="system-sm-semibold text-text-primary">候选工作区 · {item.tenant_id}</p>
      )}
      {item.action === 'knowledge-prepare' && (
        <p className="system-sm-semibold text-text-primary">候选知识资源 · {item.tenant_id}</p>
      )}
      {item.action === 'knowledge-connect' && (
        <p className="system-sm-semibold text-text-primary">候选知识连接 · {item.tenant_id}</p>
      )}
      {item.action === 'operator-prepare' && (
        <p className="system-sm-semibold text-text-primary">候选管家应用 · {item.tenant_id}</p>
      )}
      {item.action === 'consumer-prepare' && (
        <p className="system-sm-semibold text-text-primary">候选消费者应用 · {item.tenant_id}</p>
      )}

      {item.action === 'host-verify' && (
        <section aria-label={`主机身份验收：${item.environment}`} className="space-y-1">
          <p className="system-sm-semibold text-text-primary">
            主机身份验收 · {item.environment}：{taskLabels[item.state] || item.state}
          </p>
          {item.result.evidence && (
            <div className="flex flex-wrap gap-3 system-xs-regular text-text-secondary">
              <span>现场主机：{item.result.evidence.remote_hostname || '未采集'}</span>
              <span>服务身份：{item.result.evidence.service_user_present ? '存在' : '缺失'}</span>
            </div>
          )}
          <p className="system-xs-regular text-text-tertiary">
            仅证明任务落在已登记主机，不代替正式网络、容量与业务验收
          </p>
        </section>
      )}

      {item.action === 'site-install' && (
        <section aria-label={`空机初装进度：${item.tenant_id}`} className="space-y-1">
          <p className="system-sm-semibold text-text-primary">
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
            <p className="system-xs-regular text-text-secondary">实际版本：{item.result.version}</p>
          )}
        </section>
      )}

      {item.action === 'candidate-install' && (
        <section
          aria-label={`候选安装进度：${item.tenant_id}`}
          className="flex flex-wrap items-center justify-between gap-3"
        >
          <div className="space-y-0.5">
            <p className="system-sm-semibold text-text-primary">
              停用候选安装 · {item.tenant_id}：{taskLabels[item.state] || item.state}
            </p>
            {item.result.version && (
              <p className="system-xs-regular text-text-secondary">
                实际版本：{item.result.version}
              </p>
            )}
            <p className="system-xs-regular text-text-tertiary">
              安装回执不含运行登记 · 业务未验收 · 正式入口未启用
            </p>
          </div>
          {['installed', 'unchanged'].includes(item.result.installation || '') &&
            !item.cancel_requested && (
              <Button
                type="button"
                variant="secondary"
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
          <section aria-label={`候选登记进度：${item.tenant_id}`}>
            <p className="system-sm-semibold text-text-primary">
              候选运行登记 · {item.tenant_id}：{taskLabels[item.state] || item.state}
            </p>
            <p className="system-xs-regular text-text-tertiary">
              {['registered', 'unchanged'].includes(item.result.result || '')
                ? '运行资源已登记'
                : '运行登记尚未确认'}{' '}
              · 业务未验收 · 正式入口未启用
            </p>
          </section>
          {['registered', 'unchanged'].includes(item.result.result || '') && (
            <section
              aria-label={`业务验证选择：${item.tenant_id}`}
              className="space-y-3 rounded-xl border border-divider-subtle bg-components-panel-bg p-3.5"
            >
              <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_auto] md:items-end">
                <div className="space-y-1">
                  <label
                    htmlFor={`case-${item.id}`}
                    className="block system-xs-medium text-text-secondary"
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
                  variant="secondary-accent"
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
              <fieldset className="flex flex-wrap items-center gap-4">
                <legend className="mb-1 system-xs-medium text-text-tertiary">本次验证范围</legend>
                {Object.entries({
                  consumer: '智能客服（知识与本人订单）',
                  order: '异常订单分析',
                  offline: '离线分析',
                }).map(([key, label]) => (
                  <label
                    key={key}
                    className="flex cursor-pointer items-center gap-2 system-xs-regular text-text-secondary"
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
          <p className="system-sm-semibold text-text-primary">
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
        <section aria-label={`候选准备进度：${item.tenant_id}`} className="space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="system-sm-semibold text-text-primary">
              候选准备 · {item.tenant_id}：
              {item.state === 'observed'
                ? '资源已准备，尚未开通'
                : taskLabels[item.state] || item.state}
            </p>
            {item.state === 'observed' && (
              <Button
                type="button"
                variant="secondary"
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
            <ul className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
              {(item.result.steps || []).map((step) => (
                <li
                  key={step.action}
                  className={`rounded-xl border p-2.5 system-xs-regular ${stageBoxClass(step.state)}`}
                >
                  <div className="flex items-center gap-1.5 font-medium text-text-primary">
                    <StatusDot status={badgeToneStyles[taskTone(step.state)].dot} size="small" />
                    <span>
                      {preparationSteps[step.action] || step.action}：
                      {taskLabels[step.state] || step.state}
                    </span>
                  </div>
                  <span className="block font-mono text-[11px] break-all text-text-tertiary">
                    {step.id}
                  </span>
                  {step.error_code && (
                    <span role="alert" className="text-text-destructive">
                      {step.error_code}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
          <p className="system-xs-regular text-text-tertiary">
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
            <p className="rounded-md border border-divider-subtle bg-components-panel-bg px-2.5 py-0.5 font-mono text-[11px] break-all text-text-secondary">
              工作区编号：{item.result.workspace_id}
            </p>
          )}
          {item.result.knowledge_base_id && (
            <p className="rounded-md border border-divider-subtle bg-components-panel-bg px-2.5 py-0.5 font-mono text-[11px] break-all text-text-secondary">
              知识库编号：{item.result.knowledge_base_id}
            </p>
          )}
          {item.result.connection_id && (
            <p className="rounded-md border border-divider-subtle bg-components-panel-bg px-2.5 py-0.5 font-mono text-[11px] break-all text-text-secondary">
              连接编号：{item.result.connection_id}
            </p>
          )}
          {item.result.app_id && (
            <p className="rounded-md border border-divider-subtle bg-components-panel-bg px-2.5 py-0.5 font-mono text-[11px] break-all text-text-secondary">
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
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 system-xs-regular ${badgeToneStyles[tone].wrap}`}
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
          <div className="space-y-2.5 rounded-xl border border-divider-subtle bg-components-panel-bg p-3">
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="secondary"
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
                variant="secondary"
                size="small"
                onClick={() => onSiteTasks({ consumer_sources: true })}
              >
                读取正式消费者模板
              </Button>
            </div>
            {consumerSources.length > 0 && (
              <div className="flex flex-wrap items-end gap-2">
                <div className="min-w-52 flex-1 space-y-1 system-xs-medium text-text-secondary">
                  <span>消费者来源模板：{item.tenant_id}</span>
                  <Select
                    value={consumerSource || null}
                    onValueChange={(value) => onConsumerSourceChange(value ?? '')}
                  >
                    <SelectTrigger
                      aria-label={`消费者来源模板：${item.tenant_id}`}
                      size="medium"
                      className="border border-divider-regular bg-components-panel-bg text-xs"
                    >
                      <SelectValue placeholder="请选择已发布模板">
                        {(() => {
                          const found = consumerSources.find((s) => s.app_id === consumerSource)
                          return found ? `${found.name} · v${found.version_no}` : '请选择已发布模板'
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
                <Button
                  type="button"
                  variant="secondary"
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
              variant="secondary"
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
              variant="secondary"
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
                variant="secondary"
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
        <section
          aria-label="运行排查状态"
          className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-dashed border-divider-regular bg-components-panel-bg px-6 py-6"
        >
          <p className="system-sm-regular text-text-secondary">
            {canCreate
              ? '当前处于新建环境草稿模式，保存环境后即可查看节点与任务记录。'
              : '当前暂无已分配环境，请联系管理员授权后刷新目录。'}
          </p>
          {canCreate && (
            <Button type="button" variant="secondary" size="small" onClick={onGoToConfig}>
              前往连接配置
            </Button>
          )}
        </section>
      )}
      {/* 1. 运行节点与工具 */}
      {selected && (
        <section aria-label="运行节点与工具" className="aiops-glass-elevated rounded-2xl p-6">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <span
                aria-hidden="true"
                className="flex size-8 items-center justify-center rounded-lg bg-components-icon-bg-blue-soft text-text-accent"
              >
                <span className="i-ri-cpu-line size-4" />
              </span>
              <div>
                <h3 className="system-md-semibold text-text-primary">运行节点与工具</h3>
                <p className="mt-0.5 system-xs-regular text-text-tertiary">
                  {selectedOverview?.is_control
                    ? '实时执行节点心跳与工具兼容性'
                    : '远端环境受管任务点时回执（非实时心跳）'}
                </p>
              </div>
            </div>
            <Button
              type="button"
              variant="secondary"
              size="small"
              disabled={busy || overviewBusy}
              onClick={onRefreshOverview}
            >
              <span
                aria-hidden="true"
                className={`mr-1 i-ri-refresh-line size-3.5 ${overviewBusy ? 'animate-spin' : ''}`}
              />
              刷新运行状态
            </Button>
          </div>

          {!selectedOverview || selectedOverview.nodes.length === 0 ? (
            <p className="rounded-xl bg-background-section-burn/60 py-6 text-center system-xs-regular text-text-tertiary">
              {selectedOverview?.is_control ? '暂无在线节点心跳记录' : '暂无受管任务节点回执'}
            </p>
          ) : (
            <div className="grid gap-3 md:grid-cols-2">
              {selectedOverview.nodes.map((node) => (
                <div
                  key={`${node.source}-${node.node_id}`}
                  className="space-y-2.5 rounded-xl border border-divider-subtle bg-background-section-burn/50 p-4 system-xs-regular"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span
                        aria-hidden="true"
                        className="i-ri-server-line size-4 text-text-secondary"
                      />
                      <span className="font-mono system-sm-semibold text-text-primary">
                        {node.node_id}
                      </span>
                    </div>
                    <StatusPill tone={nodeTone(node.status)}>
                      {nodeStatusLabels[node.status] || node.status}
                    </StatusPill>
                  </div>
                  <div className="grid grid-cols-2 gap-2 rounded-lg bg-components-panel-bg/80 px-3 py-2 text-text-secondary">
                    <span>版本：{node.version || '—'}</span>
                    <span>观测：{formatTimestamp(node.observed_at)}</span>
                  </div>
                  {node.source === 'heartbeat' ? (
                    <div className="space-y-2">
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
                          <summary className="inline-flex cursor-pointer list-none items-center gap-1 text-[11px] text-text-tertiary select-none hover:text-text-primary [&::-webkit-details-marker]:hidden">
                            <span>展开工具清单（{node.available_tools.length}）</span>
                            <span
                              aria-hidden="true"
                              className="i-ri-arrow-down-s-line size-3.5 transition-transform group-open:rotate-180"
                            />
                          </summary>
                          <div className="mt-2 flex flex-wrap gap-1.5">
                            {node.available_tools.map((tool) => (
                              <span
                                key={tool}
                                className="rounded-md border border-divider-subtle bg-components-panel-bg px-2 py-0.5 font-mono text-[11px] text-text-secondary"
                              >
                                {tool}
                              </span>
                            ))}
                          </div>
                        </details>
                      )}
                    </div>
                  ) : (
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-text-tertiary">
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
        </section>
      )}

      {/* 2. 全环境运行对比表（收纳于此，不再占首屏） */}
      {overview && overview.environments.length > 0 && (
        <section aria-label="环境总览" className="aiops-glass-elevated overflow-hidden rounded-2xl">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-divider-subtle px-6 py-4">
            <div className="flex items-center gap-2.5">
              <span
                aria-hidden="true"
                className="flex size-7 items-center justify-center rounded-lg bg-components-icon-bg-indigo-soft text-text-accent"
              >
                <span className="i-ri-server-line size-4" />
              </span>
              <h3 className="system-md-semibold text-text-primary">环境总览</h3>
              <span className="rounded-md bg-background-section-burn px-2 py-0.5 system-xs-regular text-text-tertiary tabular-nums">
                目录 R{overview.registry_revision}
                {overview.control_version ? ` · v${overview.control_version}` : ''}
              </span>
            </div>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left system-xs-regular">
              <thead>
                <tr className="border-b border-divider-subtle bg-background-section-burn/55 text-text-tertiary">
                  <th className="px-6 py-2.5 font-medium">环境</th>
                  <th className="px-3 py-2.5 font-medium">准入状态</th>
                  <th className="px-3 py-2.5 font-medium">租户</th>
                  <th className="px-3 py-2.5 font-medium">节点与版本</th>
                  <th className="px-6 py-2.5 font-medium">草稿</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-divider-subtle">
                {overview.environments.map((env) => {
                  const isCurrent = selected === env.id
                  const activateEnv = () => {
                    if (env.id === selected || busy) return
                    onSelectEnvironment(env.id)
                  }
                  return (
                    <tr
                      key={env.id}
                      tabIndex={0}
                      onClick={activateEnv}
                      onKeyDown={(event) => {
                        if (event.key === 'Enter' || event.key === ' ') {
                          event.preventDefault()
                          activateEnv()
                        }
                      }}
                      className={`cursor-pointer transition-colors focus-visible:outline-2 focus-visible:outline-state-accent-solid ${
                        isCurrent
                          ? 'bg-state-accent-hover/65'
                          : 'hover:bg-components-panel-on-panel-item-bg-hover'
                      }`}
                    >
                      <td className="px-6 py-3 font-medium text-text-primary">
                        <div className="flex items-center gap-2">
                          <span>
                            {env.name}（{env.id}）{env.is_control ? ' · 控制环境' : ''}
                          </span>
                          {isCurrent && (
                            <span className="rounded bg-components-badge-bg-blue-light-soft px-1.5 py-0.5 text-[10px] font-medium text-text-accent">
                              当前
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-3 py-3">
                        <StatusPill tone={envTone(env.status)}>
                          {environmentStatusLabels[env.status] || env.status}
                        </StatusPill>
                      </td>
                      <td className="px-3 py-3 text-text-primary tabular-nums">
                        {env.enabled_tenant_count}/{env.tenant_count}
                      </td>
                      <td className="px-3 py-3 text-text-secondary">{summarizeNodeCell(env)}</td>
                      <td className="px-6 py-3 text-text-secondary tabular-nums">
                        {env.draft_revision != null ? `V${env.draft_revision}` : '无'}
                        {env.registry_changed ? '（目录已变更）' : ''}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* 3. 全量任务历史与单步排障操作 */}
      {selected && (
        <section
          aria-label="现场预检任务"
          className="aiops-glass-elevated space-y-4 rounded-2xl p-6"
        >
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-divider-subtle pb-4">
            <div className="flex items-center gap-2.5">
              <span
                aria-hidden="true"
                className="flex size-8 items-center justify-center rounded-lg bg-components-icon-bg-indigo-soft text-text-accent"
              >
                <span className="i-ri-terminal-box-line size-4" />
              </span>
              <h3 className="system-md-semibold text-text-primary">环境准备任务</h3>
              <span className="rounded-full bg-background-section-burn px-2.5 py-0.5 system-xs-medium text-text-tertiary tabular-nums">
                共 {tasks.length} 条
              </span>
            </div>
            <Button type="button" variant="secondary" size="small" onClick={() => onSiteTasks()}>
              <span aria-hidden="true" className="mr-1 i-ri-refresh-line size-3.5" />
              刷新任务
            </Button>
          </div>

          {draftReady && (!plan || plan.state === 'expired') && tasks.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-divider-subtle bg-background-section-burn/70 px-4 py-2.5">
              <span className="system-xs-regular text-text-secondary">
                执行单步登记、业务验证或正式发布前需持有有效预检计划。
              </span>
              <Button
                type="button"
                variant="secondary"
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
                <button
                  key={key}
                  type="button"
                  aria-pressed={taskFilter === key}
                  onClick={() => onTaskFilterChange(key)}
                  className={`cursor-pointer rounded-full border px-3 py-1 system-xs-medium tabular-nums transition-colors ${
                    taskFilter === key
                      ? 'border-state-accent-solid bg-state-accent-hover text-text-accent shadow-2xs'
                      : 'border-divider-subtle bg-components-card-bg text-text-secondary hover:bg-components-panel-on-panel-item-bg-hover'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          )}

          {taskError && (
            <div className="rounded-xl border border-state-destructive-border bg-state-destructive-hover px-3.5 py-2.5">
              <p role="alert" className="system-xs-medium text-text-destructive">
                {taskError}
              </p>
            </div>
          )}

          {visibleOpsTasks.length === 0 && (
            <div className="flex flex-col items-center justify-center gap-2 rounded-xl bg-background-section-burn/50 py-8 text-center">
              <p className="system-sm-regular text-text-secondary">
                {tasks.length === 0 ? '当前环境暂无任务记录' : '当前筛选下无任务记录'}
              </p>
              {tasks.length > 0 && taskFilter !== 'all' && (
                <Button
                  type="button"
                  variant="secondary"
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
        </section>
      )}
    </div>
  )
}
