import type { ConfirmDialogState, StudioAppItem, StudioTarget, TenantGroup } from './studio-types'
import { useCallback, useEffect, useLayoutEffect, useMemo, useState } from 'react'
import { manage } from '../lib/manage'
import { LiquidGlassSurface } from './liquid-glass'
import { ConsumerStudioWorkspace } from './studio-consumer-workspace'
import { AppEntryCard } from './studio-entry-cards'
import { OperatorStudioWorkspace } from './studio-operator-workspace'
import { compareEntryApps } from './studio-types'
import {
  AlertDialog,
  AlertDialogActions,
  AlertDialogCancelButton,
  AlertDialogConfirmButton,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from './ui/alert-dialog'
import { Button } from './ui/button'
import { Input } from './ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
} from './ui/select'

export type {
  OperatorStudioDetail,
  OperatorToolDeclaration,
  StudioAppItem,
  StudioTarget,
} from './studio-types'

export default function AgentStudio({
  initialTarget,
  onClearTarget,
  onActiveWorkspaceChange,
  onPlatformDetected,
  onDirectoryRecovery,
}: {
  initialTarget?: StudioTarget | null
  onActiveWorkspaceChange?: (workspaceId: string | null) => void
  onPlatformDetected?: (platform: boolean) => void
  onDirectoryRecovery?: () => void
  onClearTarget?: () => void
}) {
  const [apps, setApps] = useState<StudioAppItem[]>([])
  const [loadingApps, setLoadingApps] = useState(true)
  const [appsError, setAppsError] = useState('')
  const [filterText, setFilterText] = useState('')
  const [selectedAppId, setSelectedAppId] = useState('')
  const [selectedNativeInit, setSelectedNativeInit] = useState<{
    environment: string
    tenantId: string
  } | null>(null)
  const [confirmState, setConfirmState] = useState<ConfirmDialogState>(null)
  const [unmatchedAppId, setUnmatchedAppId] = useState('')
  const [isPlatformAccount, setIsPlatformAccount] = useState(false)

  const pickInitialSelection = useCallback(
    (list: StudioAppItem[], target?: StudioTarget | null, currentId?: string) => {
      if (target?.appId) {
        const byId = list.find((item) => item.app_id === target.appId)
        if (byId) {
          setUnmatchedAppId('')
          setSelectedNativeInit(null)
          setSelectedAppId(byId.app_id)
          return
        }
        setUnmatchedAppId(target.appId)
      } else {
        setUnmatchedAppId('')
      }
      if (target?.tenantId) {
        const tenantEntryMatches = list
          .filter(
            (item) =>
              item.tenant_id === target.tenantId &&
              (!target.environment || item.environment === target.environment) &&
              (!target.entry || item.entry === target.entry),
          )
          .sort(compareEntryApps)
        if (tenantEntryMatches[0]) {
          setSelectedNativeInit(null)
          setSelectedAppId(tenantEntryMatches[0].app_id)
          return
        }
        const tenantMatches = list
          .filter(
            (item) =>
              item.tenant_id === target.tenantId &&
              (!target.environment || item.environment === target.environment),
          )
          .sort(compareEntryApps)
        if (tenantMatches[0]) {
          setSelectedNativeInit(null)
          setSelectedAppId(tenantMatches[0].app_id)
          return
        }
        if (target.environment && (!target.entry || target.entry === 'operator')) {
          setSelectedAppId('')
          setSelectedNativeInit({
            environment: target.environment,
            tenantId: target.tenantId,
          })
          return
        }
      }
      if (currentId && list.some((item) => item.app_id === currentId)) {
        setSelectedNativeInit(null)
        setSelectedAppId(currentId)
        return
      }
      const preferred =
        list.filter((item) => item.entry === 'operator').sort(compareEntryApps)[0] ??
        [...list].sort(compareEntryApps)[0]
      setSelectedNativeInit(null)
      setSelectedAppId(preferred ? preferred.app_id : '')
    },
    [],
  )

  const loadApps = useCallback(
    async (target?: StudioTarget | null, keepCurrent = false) => {
      setLoadingApps(true)
      setAppsError('')
      try {
        const res = (await manage('studio-apps', {})) as { apps?: StudioAppItem[]; platform_account?: boolean }
        const platform = res.platform_account === true
        setIsPlatformAccount(platform)
        onPlatformDetected?.(platform)
        const list = Array.isArray(res.apps) ? res.apps : []
        setApps(list)
        pickInitialSelection(list, target, keepCurrent ? selectedAppId : undefined)
      } catch (e) {
        setAppsError(e instanceof Error ? e.message : '读取智能体列表失败')
      } finally {
        setLoadingApps(false)
      }
    },
    [pickInitialSelection, selectedAppId, onPlatformDetected],
  )

  useEffect(() => {
    void loadApps(initialTarget, false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    initialTarget?.appId,
    initialTarget?.environment,
    initialTarget?.tenantId,
    initialTarget?.entry,
  ])

  const groups = useMemo<TenantGroup[]>(() => {
    const map = new Map<string, TenantGroup>()
    for (const app of apps) {
      const key = `${app.environment}::${app.tenant_id}`
      let group = map.get(key)
      if (!group) {
        group = {
          key,
          environment: app.environment,
          environmentName: app.environment_name || app.environment,
          tenantId: app.tenant_id,
          tenantName: app.tenant_name || app.tenant_id,
          remoteManaged: Boolean(app.remote_managed),
          operators: [],
          consumers: [],
        }
        map.set(key, group)
      }
      if (app.remote_managed) group.remoteManaged = true
      if (app.entry === 'operator') group.operators.push(app)
      else if (app.entry === 'consumer') group.consumers.push(app)
    }
    for (const group of map.values()) {
      group.operators.sort(compareEntryApps)
      group.consumers.sort(compareEntryApps)
    }
    return Array.from(map.values())
  }, [apps])

  const selectedApp = useMemo(
    () => apps.find((item) => item.app_id === selectedAppId) ?? null,
    [apps, selectedAppId],
  )

  const selectedGroup = groups.find((group) =>
    group.environment === selectedApp?.environment && group.tenantId === selectedApp.tenant_id)

  const activeWorkspaceId = useMemo(() => {
    if (selectedApp?.workspace_id) return selectedApp.workspace_id
    const group = selectedApp ? selectedGroup : selectedNativeInit && groups.find(
      (item) => item.environment === selectedNativeInit.environment && item.tenantId === selectedNativeInit.tenantId,
    )
    return (
      group?.consumers.find((item) => item.workspace_id)?.workspace_id ||
      group?.operators.find((item) => item.workspace_id)?.workspace_id ||
      null
    )
  }, [selectedApp, selectedGroup, selectedNativeInit, groups])

  useLayoutEffect(() => {
    onActiveWorkspaceChange?.(activeWorkspaceId)
    return () => onActiveWorkspaceChange?.(null)
  }, [activeWorkspaceId, onActiveWorkspaceChange])

  useEffect(() => {
    if (appsError.includes('仅允许环境目录管理')) onDirectoryRecovery?.()
  }, [appsError, onDirectoryRecovery])

  const instances = (selectedApp?.entry === 'operator' ? selectedGroup?.operators : selectedGroup?.consumers) ?? []
  const instanceSwitchLabel = `切换历史受管实例（共 ${instances.length} 个）`
  const query = filterText.trim().toLowerCase()
  const visibleGroups = query ? groups.filter((group) =>
    [group.environmentName, group.environment, group.tenantName, group.tenantId,
      ...group.operators.flatMap((app) => [app.agent_name, app.app_id]),
      ...group.consumers.flatMap((app) => [app.agent_name, app.app_id]),
    ].some((field) => field?.toLowerCase().includes(query))) : groups

  const handleAppUpdated = useCallback((patch: Partial<StudioAppItem> & { app_id: string }) => {
    setApps((prev) => {
      const target = prev.find((item) => item.app_id === patch.app_id)
      if (!target) return prev
      return prev.map((item) => {
        if (item.app_id === patch.app_id) return { ...item, ...patch }
        if (
          patch.published === true &&
          item.environment === target.environment &&
          item.tenant_id === target.tenant_id &&
          item.entry === target.entry
        ) {
          return { ...item, published: false }
        }
        return item
      })
    })
  }, [])

  return (
    <div className="mx-auto flex w-full max-w-[1380px] flex-col gap-5 px-6 py-6">
      <LiquidGlassSurface
        as="section"
        variant="hero"
        interactive
        aria-label="智能体工作台概览"
        className="flex flex-wrap items-center justify-between gap-4 rounded-2xl p-5"
      >
        <div className="flex items-start gap-3.5">
          <span
            aria-hidden="true"
            className="aiops-glass-pill flex size-10 shrink-0 items-center justify-center rounded-xl text-text-accent"
          >
            <span className="i-ri-robot-2-line size-5" />
          </span>
          <div>
            <h1 className="system-xl-semibold text-text-primary">智能体工作台</h1>
            <p className="mt-0.5 system-xs-regular text-text-secondary">
              双端统一管理：原生态编排、发版、预览与追踪管家端，并同屏查看客户端客服版本、知识授权与草稿预览。
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {initialTarget?.tenantId && onClearTarget && (
            <Button
              variant="ghost"
              size="small"
              onClick={() => {
                onClearTarget()
                setFilterText('')
              }}
            >
              查看全部租户
            </Button>
          )}
          <Button
            variant="secondary"
            size="small"
            className="aiops-glass-pill-btn"
            disabled={loadingApps}
            onClick={() => void loadApps(null, true)}
          >
            <span aria-hidden="true" className="i-ri-refresh-line size-3.5" />
            {loadingApps ? '刷新中…' : '刷新列表'}
          </Button>
        </div>
      </LiquidGlassSurface>

      {appsError && (
        <p
          role="alert"
          className="aiops-glass-card rounded-xl border-state-destructive-border bg-state-destructive-hover/85 px-4 py-3 system-sm-medium text-text-destructive"
        >
          {appsError}
        </p>
      )}

      {unmatchedAppId && (
        <div
          role="alert"
          className="aiops-glass-card flex flex-wrap items-center justify-between gap-2 rounded-xl border-state-warning-active/40 bg-components-badge-bg-orange-soft/85 px-4 py-3 system-sm-medium text-text-warning"
        >
          <span>
            请求的智能体实例（{unmatchedAppId}）不在当前受管目录中（可能为未登记或已清理的历史副本），以下为你展示默认受管目录。
          </span>
          <Button
            variant="ghost"
            size="small"
            onClick={() => {
              setUnmatchedAppId('')
              onClearTarget?.()
            }}
          >
            清除提示
          </Button>
        </div>
      )}

      <div className="grid gap-5 lg:grid-cols-[340px_minmax(0,1fr)] lg:items-start">
        <LiquidGlassSurface
          as="aside"
          variant="rail"
          aria-label="受管智能体目录"
          className="flex flex-col gap-3 rounded-2xl p-4"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="system-sm-semibold text-text-primary">双端智能体目录</span>
            <span className="rounded-full bg-components-badge-bg-gray-soft px-2 py-0.5 system-xs-medium text-text-tertiary tabular-nums">
              {apps.length} 个应用
            </span>
          </div>
          <Input
            aria-label="筛选租户或环境"
            value={filterText}
            onChange={(e) => setFilterText(e.target.value)}
            placeholder="搜索租户、环境或应用名…"
          />

          {loadingApps && !apps.length ? (
            <p role="status" className="py-6 text-center system-sm-regular text-text-tertiary">
              正在读取受管智能体…
            </p>
          ) : !visibleGroups.length ? (
            <p className="py-6 text-center system-sm-regular text-text-tertiary">
              {apps.length ? '没有匹配的租户或智能体' : '当前登录环境暂无获授权的受管智能体'}
            </p>
          ) : (
            <div className="flex flex-col gap-3">
              {visibleGroups.map((group) => {
                const opApp = group.operators.find((item) => item.app_id === selectedAppId) ?? group.operators[0]
                const conApp = group.consumers.find((item) => item.app_id === selectedAppId) ?? group.consumers[0]
                return (
                  <div
                    key={group.key}
                    className="aiops-glass-card flex flex-col gap-2.5 rounded-xl p-3"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <div className="min-w-0">
                        <div className="truncate system-sm-semibold text-text-primary">
                          {group.tenantName}
                        </div>
                        <div className="font-mono text-[11px] text-text-tertiary">
                          租户 {group.tenantId}
                        </div>
                      </div>
                      <span
                        data-aiops-env-badge="true"
                        className={
                          group.remoteManaged
                            ? 'inline-flex items-center rounded-full border border-state-warning-active/40 bg-components-badge-bg-orange-soft px-2 py-0.5 text-[11px] font-medium text-text-warning'
                            : 'inline-flex items-center rounded-full border border-divider-subtle bg-background-section-burn px-2 py-0.5 text-[11px] font-medium text-text-secondary'
                        }
                      >
                        {group.remoteManaged ? `远端 · ${group.environmentName}` : group.environmentName}
                      </span>
                    </div>

                    <div className="grid grid-cols-2 gap-2">
                      <div className="flex flex-col gap-2">
                        {opApp ? (
                          <AppEntryCard
                            key={opApp.app_id}
                            app={opApp}
                            selected={selectedAppId === opApp.app_id}
                            showIdentity={group.operators.length > 1}
                            onSelect={() => {
                              setSelectedNativeInit(null)
                              setSelectedAppId(opApp.app_id)
                            }}
                          />
                        ) : (
                          <button
                            type="button"
                            onClick={() => {
                              setSelectedAppId('')
                              setSelectedNativeInit({
                                environment: group.environment,
                                tenantId: group.tenantId,
                              })
                            }}
                            className={`flex h-full cursor-pointer flex-col items-start gap-1 rounded-xl border p-2.5 text-left transition-colors ${
                              selectedNativeInit?.environment === group.environment &&
                              selectedNativeInit?.tenantId === group.tenantId
                                ? 'border-state-accent-solid bg-state-accent-hover/70'
                                : 'border-dashed border-divider-deep bg-components-panel-bg/60 hover:border-state-accent-solid/60'
                            }`}
                          >
                            <span className="system-xs-semibold text-text-primary">管家端</span>
                            <span className="text-[11px] text-text-tertiary">点击原生初始化</span>
                          </button>
                        )}
                      </div>

                      <div className="flex flex-col gap-2">
                        {conApp ? (
                          <AppEntryCard
                            key={conApp.app_id}
                            app={conApp}
                            selected={selectedAppId === conApp.app_id}
                            showIdentity={group.consumers.length > 1}
                            onSelect={() => {
                              setSelectedNativeInit(null)
                              setSelectedAppId(conApp.app_id)
                            }}
                          />
                        ) : (
                          <div className="flex h-full flex-col items-start justify-center gap-1 rounded-xl border border-dashed border-divider-regular bg-background-section-burn/50 p-2.5 text-left">
                            <span className="system-xs-semibold text-text-tertiary">客户端客服</span>
                            <span className="text-[11px] text-text-quaternary">尚未开通</span>
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </LiquidGlassSurface>

        <div className="min-w-0">
          {instances.length > 1 && (
            <div className="mb-2 flex justify-end">
              <Select value={selectedAppId} onValueChange={setSelectedAppId}>
                <SelectTrigger size="small" aria-label={instanceSwitchLabel}>{instanceSwitchLabel}</SelectTrigger>
                <SelectContent className="left-auto right-0 max-w-[min(24rem,85vw)]">
                  {instances.map((item) => (
                    <SelectItem key={item.app_id} value={item.app_id}>
                      {item.agent_name} · {item.app_id}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )}
          {selectedNativeInit ? (
            <OperatorStudioWorkspace
              key={`native:${selectedNativeInit.environment}:${selectedNativeInit.tenantId}`}
              initEnvironment={selectedNativeInit.environment}
              initTenantId={selectedNativeInit.tenantId}
              platformView={isPlatformAccount}
              onRequestConfirm={setConfirmState}
              onAppUpdated={(patch) => {
                handleAppUpdated(patch)
                void loadApps({ appId: patch.app_id }, false)
              }}
            />
          ) : selectedApp?.entry === 'operator' ? (
            <OperatorStudioWorkspace
              key={selectedApp.app_id}
              app={selectedApp}
              platformView={isPlatformAccount}
              onRequestConfirm={setConfirmState}
              onAppUpdated={handleAppUpdated}
            />
          ) : selectedApp?.entry === 'consumer' ? (
            <ConsumerStudioWorkspace
              key={selectedApp.app_id}
              app={selectedApp}
              onRequestConfirm={setConfirmState}
              onAppUpdated={handleAppUpdated}
            />
          ) : (
            <LiquidGlassSurface variant="elevated" className="rounded-2xl p-8 text-center">
              <p className="system-md-medium text-text-secondary">
                {loadingApps ? '正在载入工作台…' : '请在左侧选择要管理的管家端或客户端客服智能体'}
              </p>
            </LiquidGlassSurface>
          )}
        </div>
      </div>

      <AlertDialog
        open={confirmState !== null}
        onOpenChange={(open) => {
          if (!open) setConfirmState(null)
        }}
      >
        <AlertDialogContent>
          <AlertDialogTitle>{confirmState?.title}</AlertDialogTitle>
          <AlertDialogDescription>{confirmState?.description}</AlertDialogDescription>
          <AlertDialogActions>
            <AlertDialogCancelButton>取消</AlertDialogCancelButton>
            <AlertDialogConfirmButton
              onClick={() => {
                const fn = confirmState?.action
                setConfirmState(null)
                if (fn) void fn()
              }}
            >
              {confirmState?.confirmLabel || '确认执行'}
            </AlertDialogConfirmButton>
          </AlertDialogActions>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}

