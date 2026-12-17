import type { ConfirmDialogState, StudioAppItem, StudioTarget, TenantGroup } from './studio-types'
import { useCallback, useEffect, useLayoutEffect, useMemo, useState } from 'react'
import { manage } from '../lib/manage'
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
import { Chip } from './ui/chip'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
} from './ui/select'
import { Surface } from './ui/surface'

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

  const environmentCount = useMemo(
    () => new Set(groups.map((group) => group.environment)).size,
    [groups],
  )

  return (
    <div className="mx-auto flex w-full max-w-[1440px] flex-col gap-6 px-6 py-6">
      <Surface
        as="section"
        variant="lowest"
        radius="2xl"
        aria-label="智能体工作台概览"
        className="flex flex-wrap items-center justify-between gap-4 border border-md-outline-variant/60 px-6 py-5 shadow-md-0"
      >
        <div className="flex min-w-0 items-start gap-4">
          <span
            aria-hidden="true"
            className="flex size-11 shrink-0 items-center justify-center rounded-[14px] bg-md-primary-container text-md-on-primary-container"
          >
            <span className="i-ri-robot-2-line size-5" />
          </span>
          <div className="min-w-0">
            <h1 className="md-headline-small text-md-on-surface">智能体工作台</h1>
            <p className="mt-1 md-body-medium text-md-on-surface-variant">
              双端统一管理：原生态编排、发版、预览与追踪管家端，并同屏查看客户端客服版本、知识授权与草稿预览。
            </p>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <Chip
                as="span"
                tone="neutral"
                variant="tonal"
                size="sm"
                icon="i-ri-building-2-line"
                className="tabular-nums"
              >
                {groups.length} 个租户
              </Chip>
              <Chip
                as="span"
                tone="secondary"
                variant="tonal"
                size="sm"
                icon="i-ri-robot-2-line"
                className="tabular-nums"
              >
                {apps.length} 个受管实例
              </Chip>
              <Chip
                as="span"
                tone={isPlatformAccount ? 'primary' : 'tertiary'}
                variant="tonal"
                size="sm"
                icon="i-ri-global-line"
                className="tabular-nums"
              >
                {isPlatformAccount
                  ? `平台视角 · ${environmentCount} 个环境`
                  : `${environmentCount} 个受管环境`}
              </Chip>
            </div>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {initialTarget?.tenantId && onClearTarget && (
            <Button
              variant="text"
              size="medium"
              onClick={() => {
                onClearTarget()
                setFilterText('')
              }}
            >
              查看全部租户
            </Button>
          )}
          <Button
            variant="outlined"
            size="medium"
            disabled={loadingApps}
            onClick={() => void loadApps(null, true)}
          >
            <span
              aria-hidden="true"
              className={`i-ri-refresh-line size-4 ${loadingApps ? 'animate-spin' : ''}`}
            />
            {loadingApps ? '刷新中…' : '刷新目录'}
          </Button>
        </div>
      </Surface>

      {appsError && (
        <div
          role="alert"
          className="flex items-center gap-2.5 rounded-[16px] bg-md-error-container px-4 py-3 md-body-medium text-md-on-error-container"
        >
          <span aria-hidden="true" className="i-ri-error-warning-line size-5 shrink-0 text-md-error" />
          <span className="min-w-0 flex-1">{appsError}</span>
        </div>
      )}

      {unmatchedAppId && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-[16px] bg-md-warning-container px-4 py-3 md-body-medium text-md-on-warning-container"
        >
          <div className="flex min-w-0 flex-1 items-center gap-2.5">
            <span aria-hidden="true" className="i-ri-alert-line size-5 shrink-0 text-md-warning" />
            <span>
              请求的智能体实例（{unmatchedAppId}）不在当前受管目录中（可能为未登记或已清理的历史副本），以下为你展示默认受管目录。
            </span>
          </div>
          <Button
            variant="text"
            size="small"
            className="shrink-0 !text-md-on-warning-container"
            onClick={() => {
              setUnmatchedAppId('')
              onClearTarget?.()
            }}
          >
            清除提示
          </Button>
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-[356px_minmax(0,1fr)] lg:items-start">
        <Surface
          as="aside"
          variant="low"
          radius="2xl"
          aria-label="受管智能体目录"
          className="flex flex-col gap-3.5 p-4 lg:sticky lg:top-20 lg:max-h-[calc(100vh-6.5rem)] lg:overflow-y-auto"
        >
          <div className="flex items-center justify-between gap-2 px-1">
            <span className="md-title-small text-md-on-surface">双端智能体目录</span>
            <Chip as="span" tone="neutral" variant="tonal" size="sm" className="tabular-nums">
              {apps.length} 个应用
            </Chip>
          </div>
          <div className="relative flex items-center">
            <span
              aria-hidden="true"
              className="i-ri-search-line pointer-events-none absolute left-3.5 size-4 text-md-on-surface-variant"
            />
            <input
              type="search"
              aria-label="筛选租户或环境"
              value={filterText}
              onChange={(e) => setFilterText(e.target.value)}
              placeholder="搜索租户、环境或应用名…"
              className="h-10 w-full rounded-full border border-md-outline-variant bg-md-surface-container-lowest pl-10 pr-4 md-body-medium text-md-on-surface outline-none transition-[border-color,box-shadow,background-color] duration-150 placeholder:text-md-on-surface-variant/85 hover:border-md-outline focus:border-md-primary focus:ring-2 focus:ring-md-primary/20"
            />
          </div>

          {loadingApps && !apps.length ? (
            <p role="status" className="py-8 text-center md-body-medium text-md-on-surface-variant">
              正在读取受管智能体…
            </p>
          ) : !visibleGroups.length ? (
            <p className="py-8 text-center md-body-medium text-md-on-surface-variant">
              {apps.length ? '没有匹配的租户或智能体' : '当前登录环境暂无获授权的受管智能体'}
            </p>
          ) : (
            <div className="flex flex-col gap-3">
              {visibleGroups.map((group) => {
                const opApp = group.operators.find((item) => item.app_id === selectedAppId) ?? group.operators[0]
                const conApp = group.consumers.find((item) => item.app_id === selectedAppId) ?? group.consumers[0]
                const nativeInitSelected =
                  selectedNativeInit?.environment === group.environment &&
                  selectedNativeInit?.tenantId === group.tenantId
                return (
                  <div
                    key={group.key}
                    className="flex flex-col gap-3 rounded-[16px] border border-md-outline-variant/60 bg-md-surface-container-lowest p-3.5"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="truncate md-title-small text-md-on-surface">
                          {group.tenantName}
                        </div>
                        <div className="mt-0.5 font-mono md-body-small text-md-on-surface-variant">
                          租户 {group.tenantId}
                        </div>
                      </div>
                      <Chip
                        as="span"
                        data-aiops-env-badge="true"
                        tone={group.remoteManaged ? 'warning' : 'neutral'}
                        variant="tonal"
                        size="sm"
                      >
                        {group.remoteManaged ? `远端 · ${group.environmentName}` : group.environmentName}
                      </Chip>
                    </div>

                    <div className="grid grid-cols-2 gap-2.5">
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
                            aria-pressed={nativeInitSelected}
                            onClick={() => {
                              setSelectedAppId('')
                              setSelectedNativeInit({
                                environment: group.environment,
                                tenantId: group.tenantId,
                              })
                            }}
                            className={`md-state-layer md-focus-ring flex h-full w-full cursor-pointer flex-col items-start justify-center gap-1 rounded-[14px] border p-3 text-left transition-colors ${
                              nativeInitSelected
                                ? 'border-md-primary bg-md-primary-container/70 text-md-on-primary-container ring-1 ring-md-primary/25'
                                : 'border-dashed border-md-outline bg-md-surface-container-low text-md-on-surface hover:border-md-primary/60 hover:bg-md-surface-container'
                            }`}
                          >
                            <span className="md-label-medium">管家端</span>
                            <span
                              className={`md-body-small ${
                                nativeInitSelected
                                  ? 'text-md-on-primary-container/85'
                                  : 'text-md-on-surface-variant'
                              }`}
                            >
                              点击原生初始化
                            </span>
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
                          <div className="flex h-full flex-col items-start justify-center gap-1 rounded-[14px] border border-dashed border-md-outline-variant/80 bg-md-surface-container-low/60 p-3 text-left">
                            <span className="md-label-medium text-md-on-surface-variant">客户端客服</span>
                            <span className="md-body-small text-md-on-surface-variant/75">尚未开通</span>
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </Surface>

        <div className="min-w-0">
          {instances.length > 1 && (
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-[16px] border border-md-outline-variant/50 bg-md-surface-container-low px-4 py-2.5">
              <div className="flex min-w-0 items-center gap-2.5">
                <span
                  aria-hidden="true"
                  className="flex size-8 shrink-0 items-center justify-center rounded-[10px] bg-md-secondary-container text-md-on-secondary-container"
                >
                  <span className="i-ri-stack-line size-4" />
                </span>
                <div className="min-w-0">
                  <div className="md-label-large text-md-on-surface">多实例受管视图</div>
                  <div className="truncate md-body-small text-md-on-surface-variant">
                    当前端共发现 {instances.length} 个受管实例，可随时切换查看历史副本
                  </div>
                </div>
              </div>
              <div className="w-full shrink-0 sm:w-auto sm:min-w-[240px]">
                <Select value={selectedAppId} onValueChange={setSelectedAppId}>
                  <SelectTrigger size="small" aria-label={instanceSwitchLabel}>
                    {instanceSwitchLabel}
                  </SelectTrigger>
                  <SelectContent className="left-auto right-0 max-w-[min(24rem,85vw)]">
                    {instances.map((item) => (
                      <SelectItem key={item.app_id} value={item.app_id}>
                        {item.agent_name} · {item.app_id}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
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
            <Surface
              variant="lowest"
              radius="2xl"
              className="flex flex-col items-center justify-center gap-3 border border-md-outline-variant/60 px-8 py-14 text-center"
            >
              <span
                aria-hidden="true"
                className="flex size-12 items-center justify-center rounded-[16px] bg-md-surface-container text-md-on-surface-variant"
              >
                <span className="i-ri-robot-2-line size-6" />
              </span>
              <p className="md-title-medium text-md-on-surface">
                {loadingApps ? '正在载入工作台…' : '请在左侧选择要管理的管家端或客户端客服智能体'}
              </p>
              {!loadingApps && (
                <p className="max-w-md md-body-medium text-md-on-surface-variant">
                  选择任意租户的管家端或客户端客服卡片后，即可在此统一编排提示词、核对工具权限与执行预览。
                </p>
              )}
            </Surface>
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

