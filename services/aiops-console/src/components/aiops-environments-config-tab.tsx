import { Button } from './ui/button'
import { Checkbox } from './ui/checkbox'
import { Input } from './ui/input'
import { Surface } from './ui/surface'
import { StatusPill } from './aiops-environments-shared'
import {
  type Draft,
  type Effective,
  type SavedDraft,
  fieldGroups,
} from './aiops-environments-types'

export type EnvironmentConfigTabProps = {
  selected: string
  canCreate: boolean
  busy: boolean
  dirty: boolean
  draft: Draft
  original: string
  saved?: SavedDraft
  live?: Effective
  onDraftChange: (next: Draft) => void
  onResetDraft: () => void
  onSave: () => void
  onPreflight: () => void
}

export default function EnvironmentConfigTab({
  selected,
  canCreate,
  busy,
  dirty,
  draft,
  original,
  saved,
  live,
  onDraftChange,
  onResetDraft,
  onSave,
  onPreflight,
}: EnvironmentConfigTabProps) {
  return (
    <form
      id="aiops-panel-config"
      role="tabpanel"
      aria-labelledby="aiops-tab-config"
      onSubmit={(event) => {
        event.preventDefault()
        onSave()
      }}
    >
      <fieldset disabled={busy || (!selected && !canCreate)} className="min-w-0 border-0 p-0">
        <legend className="sr-only">连接配置</legend>

        <Surface
          variant="lowest"
          radius="2xl"
          className="overflow-hidden border border-md-outline-variant/60"
        >
          {/* 表单顶栏 */}
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-md-outline-variant/50 px-5 py-4 sm:px-6">
            <div className="flex items-center gap-3">
              <span
                aria-hidden="true"
                className="flex size-9 shrink-0 items-center justify-center rounded-[12px] bg-md-primary-container text-md-on-primary-container"
              >
                <span className="i-ri-settings-3-line size-4" />
              </span>
              <div>
                <h3 className="md-title-medium text-md-on-surface">连接配置</h3>
                <p className="mt-0.5 md-body-small text-md-on-surface-variant">
                  维护环境端点、受管引用与租户清单；保存仅更新草稿，不影响现役运行状态。
                </p>
              </div>
            </div>
            {dirty && <StatusPill tone="warning">存在未保存修改</StatusPill>}
          </div>

          {/* 3 组 M3 Tonal 分区 + 准入开关 + 租户草稿清单 */}
          <div className="space-y-5 p-5 sm:p-6">
            {fieldGroups.map((group) => {
              const groupIcon =
                group.title === '基础标识'
                  ? 'i-ri-information-line'
                  : group.title === 'HTTPS 服务端点'
                    ? 'i-ri-global-line'
                    : 'i-ri-key-2-line'
              return (
                <div
                  key={group.title}
                  className="space-y-4 rounded-[16px] bg-md-surface-container-low p-5"
                >
                  <div className="flex items-start gap-2.5">
                    <span
                      aria-hidden="true"
                      className={`${groupIcon} mt-0.5 size-4 shrink-0 text-md-primary`}
                    />
                    <div>
                      <div className="md-title-small text-md-on-surface">{group.title}</div>
                      <div className="mt-0.5 md-body-small text-md-on-surface-variant">
                        {group.description}
                      </div>
                    </div>
                  </div>
                  <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
                    {group.items.map(([key, label, maxLength, placeholder]) => {
                      const locked = key === 'id' && Boolean(selected)
                      return (
                        <label key={key} className="block space-y-1.5">
                          <span className="flex items-center justify-between gap-2 md-label-medium text-md-on-surface-variant">
                            <span>{label}</span>
                            {locked && (
                              <span className="inline-flex items-center gap-1 rounded-[6px] bg-md-surface-container-high px-2 py-0.5 md-label-small text-md-on-surface-variant">
                                <span aria-hidden="true" className="i-ri-lock-line size-3" />
                                已锁定
                              </span>
                            )}
                          </span>
                          <Input
                            aria-label={label}
                            required={key !== 'company_gateway_url'}
                            maxLength={maxLength}
                            placeholder={placeholder}
                            disabled={locked}
                            value={draft[key]}
                            onChange={(event) =>
                              onDraftChange({ ...draft, [key]: event.target.value })
                            }
                          />
                        </label>
                      )
                    })}
                  </div>
                </div>
              )
            })}

            {/* 环境预期准入开关 */}
            <div className="rounded-[16px] bg-md-surface-container-low px-5 py-4">
              <label className="inline-flex cursor-pointer items-center gap-3 md-body-medium font-medium text-md-on-surface">
                <Checkbox
                  aria-label="环境预期准入"
                  checked={draft.enabled}
                  onCheckedChange={(value) => onDraftChange({ ...draft, enabled: value === true })}
                />
                <span>预期允许该环境准入（仅记录期望状态，需完成发布流程后生效）</span>
              </label>
            </div>

            {/* 租户草稿清单 */}
            <section
              aria-label="租户草稿"
              className="space-y-4 rounded-[16px] bg-md-surface-container-low p-5"
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-start gap-2.5">
                  <span
                    aria-hidden="true"
                    className="mt-0.5 i-ri-group-2-line size-4 shrink-0 text-md-primary"
                  />
                  <div>
                    <h3 className="md-title-small text-md-on-surface">
                      租户清单（{draft.tenants.length}）
                    </h3>
                    <p className="mt-0.5 md-body-small text-md-on-surface-variant">
                      新增租户默认不勾选准入
                    </p>
                  </div>
                </div>
                <Button
                  type="button"
                  variant="tonal"
                  size="small"
                  onClick={() =>
                    onDraftChange({
                      ...draft,
                      tenants: [...draft.tenants, { id: '', name: '', enabled: false }],
                    })
                  }
                >
                  <span aria-hidden="true" className="i-ri-add-line size-3.5" />
                  新增租户
                </Button>
              </div>

              {draft.tenants.length === 0 ? (
                <p className="rounded-[12px] border border-dashed border-md-outline-variant bg-md-surface-container-lowest/70 py-7 text-center md-body-small text-md-on-surface-variant">
                  暂无租户，点击「新增租户」添加
                </p>
              ) : (
                <div className="space-y-3">
                  {draft.tenants.map((tenant, index) => {
                    const persisted = Boolean((saved?.draft.tenants ?? live?.tenants)?.[index])
                    return (
                      <div
                        // oxlint-disable-next-line react/no-array-index-key -- Tenant IDs are user-editable before saving.
                        key={index}
                        className="grid items-end gap-4 rounded-[14px] bg-md-surface-container-lowest p-4 md:grid-cols-[auto_minmax(0,1fr)_minmax(0,1fr)_auto_auto]"
                      >
                        <span
                          aria-hidden="true"
                          className="hidden h-10 w-8 items-center justify-center rounded-[10px] bg-md-surface-container font-mono md-label-medium text-md-on-surface-variant md:flex"
                        >
                          {index + 1}
                        </span>
                        <label className="block space-y-1.5">
                          <span className="flex items-center justify-between gap-2 md-label-medium text-md-on-surface-variant">
                            <span>租户 {index + 1} 编号</span>
                            {persisted && (
                              <span className="inline-flex items-center gap-1 rounded-[6px] bg-md-surface-container-high px-2 py-0.5 md-label-small text-md-on-surface-variant">
                                <span aria-hidden="true" className="i-ri-lock-line size-3" />
                                已登记
                              </span>
                            )}
                          </span>
                          <Input
                            aria-label={`租户 ${index + 1} 编号`}
                            required
                            maxLength={64}
                            placeholder="稳定租户 ID"
                            disabled={persisted}
                            value={tenant.id}
                            onChange={(event) =>
                              onDraftChange({
                                ...draft,
                                tenants: draft.tenants.map((item, i) =>
                                  i === index ? { ...item, id: event.target.value } : item,
                                ),
                              })
                            }
                          />
                        </label>
                        <label className="block space-y-1.5">
                          <span className="block md-label-medium text-md-on-surface-variant">
                            租户 {index + 1} 名称
                          </span>
                          <Input
                            aria-label={`租户 ${index + 1} 名称`}
                            required
                            maxLength={128}
                            placeholder="公司或运营商名称"
                            value={tenant.name}
                            onChange={(event) =>
                              onDraftChange({
                                ...draft,
                                tenants: draft.tenants.map((item, i) =>
                                  i === index ? { ...item, name: event.target.value } : item,
                                ),
                              })
                            }
                          />
                        </label>
                        <label className="flex h-10 cursor-pointer items-center gap-2.5 rounded-[12px] bg-md-surface-container-low px-3.5 md-label-large text-md-on-surface">
                          <Checkbox
                            aria-label={`租户 ${index + 1} 准入`}
                            checked={tenant.enabled}
                            onCheckedChange={(value) =>
                              onDraftChange({
                                ...draft,
                                tenants: draft.tenants.map((item, i) =>
                                  i === index ? { ...item, enabled: value === true } : item,
                                ),
                              })
                            }
                          />
                          预期准入
                        </label>
                        {!persisted && (
                          <Button
                            type="button"
                            variant="text"
                            size="small"
                            tone="destructive"
                            onClick={() =>
                              onDraftChange({
                                ...draft,
                                tenants: draft.tenants.filter((_, i) => i !== index),
                              })
                            }
                          >
                            <span aria-hidden="true" className="i-ri-delete-bin-line size-3.5" />
                            移除
                          </Button>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}
            </section>
          </div>

          {/* 底部提交栏 */}
          <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-md-outline-variant/50 bg-md-surface-container-low/65 px-5 py-4 sm:px-6">
            <span className="md-body-small text-md-on-surface-variant">
              {dirty
                ? '当前有未保存修改，保存后可点击「配置与制品预检」'
                : '保存后点「配置与制品预检」即可进入一键开通'}
            </span>
            <div className="flex flex-wrap items-center gap-2">
              {dirty && original && (
                <Button type="button" variant="text" onClick={onResetDraft}>
                  还原修改
                </Button>
              )}
              <Button
                type="button"
                variant="tonal"
                disabled={!saved || dirty || saved.registry_changed}
                onClick={onPreflight}
              >
                配置与制品预检
              </Button>
              <Button type="submit" variant="primary">
                保存草稿
              </Button>
            </div>
          </footer>
        </Surface>
      </fieldset>
    </form>
  )
}
