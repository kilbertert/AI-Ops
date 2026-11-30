import type { EntryKey } from '../lib/manage'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { entryLabels, manage } from '../lib/manage'
import OperatorRunLogs, { operatorReasonLabel, operatorToolName } from './aiops-operator-run-logs'
import { ShortcutsEditor } from './aiops-shortcuts-editor'
import { LiquidGlassSurface } from './liquid-glass'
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
import { Checkbox } from './ui/checkbox'
import { Input } from './ui/input'
import { Popover, PopoverContent, PopoverTrigger } from './ui/popover'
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
import { Textarea } from './ui/textarea'

export type StudioTarget = {
  environment?: string
  tenantId?: string
  appId?: string
  entry?: EntryKey
}

export type StudioAppItem = {
  app_id: string
  environment: string
  environment_name: string
  tenant_id: string
  tenant_name: string
  entry: EntryKey
  agent_name: string
  published: boolean
  version_no: number | null
  route_revision: number
  remote_managed: boolean
  model: string
  workspace_id?: string | null
  native_managed?: boolean
  channel?: string | null
  channel_note?: string | null
}

export type OperatorToolDeclaration = {
  name: string
  title: string
  description: string
  category?: string
}

export type OperatorStudioDetail = {
  managed: boolean
  app_id: string
  environment: string
  environment_name: string
  tenant_id: string
  tenant_name: string
  remote_managed: boolean
  native_managed?: boolean
  published: boolean
  version_no?: number | null
  route_revision: number
  published_prompt: string
  published_tools: string[]
  available_tools: OperatorToolDeclaration[]
  model: string
  model_options?: { max_tokens?: number } | null
  channel?: string | null
  can_diagnose?: boolean
  readiness_reason?: string | null
}

type ConsumerStatus = {
  app_id?: string
  managed?: boolean
  entry?: EntryKey
  model?: string
  model_options?: { max_tokens?: number } | null
  version_no?: number | null
  route_revision?: number
  published?: boolean
  channel?: string | null
  channel_note?: string | null
  live_app_id?: string | null
  live_version_no?: number | null
  environment?: string
  environment_name?: string
  tenant_name?: string
  remote_managed?: boolean
}

type PreviewPayload = {
  trial_id?: string
  status?: string
  conversation_id?: string | null
  result?: {
    answer?: string
    summary?: string
    limitations?: string
    evidence_tools?: string[]
    evidence?: unknown
    report?: {
      summary?: string
      answer?: string
      limitations?: string
      evidence_tools?: string[]
      [key: string]: unknown
    } | null
    [key: string]: unknown
  } | null
  error_code?: string | null
  error_message?: string | null
}

type KnowledgeLibrary = {
  id: string
  name: string
  allowed: boolean
}

type ConfirmDialogState = {
  title: string
  description: string
  confirmLabel: string
  action: () => Promise<void>
} | null

type TenantGroup = {
  key: string
  environment: string
  environmentName: string
  tenantId: string
  tenantName: string
  remoteManaged: boolean
  operators: StudioAppItem[]
  consumers: StudioAppItem[]
}

function compareEntryApps(a: StudioAppItem, b: StudioAppItem): number {
  const pubDiff = Number(Boolean(b.published)) - Number(Boolean(a.published))
  if (pubDiff !== 0) return pubDiff
  const verDiff = (b.version_no ?? 0) - (a.version_no ?? 0)
  if (verDiff !== 0) return verDiff
  return a.app_id.localeCompare(b.app_id)
}

const TERMINAL_PREVIEW_STATUSES = new Set([
  'completed',
  'succeeded',
  'failed',
  'cancelled',
  'expired',
  'inconclusive',
  'refused',
])

const MAX_PROMPT_LENGTH = 16000

function formatEnvBadge(
  environmentName?: string | null,
  environment?: string | null,
  tenantName?: string | null,
): string {
  const envLabel = environmentName || environment || ''
  if (!envLabel) return tenantName || ''
  if (tenantName && tenantName !== envLabel) return `${envLabel} · ${tenantName}`
  return envLabel
}

function sameToolSelection(a: string[], b: string[]): boolean {
  const left = [...new Set(a)].sort()
  const right = [...new Set(b)].sort()
  return left.length === right.length && left.every((item, idx) => item === right[idx])
}

function extractPreviewSummary(payload: PreviewPayload): string {
  const report = payload.result?.report
  const candidates = [
    report?.summary,
    report?.answer,
    payload.result?.summary,
    payload.result?.answer,
  ]
  for (const text of candidates) {
    if (typeof text === 'string' && text.trim()) return text.trim()
  }
  return ''
}

function extractPreviewTools(payload: PreviewPayload): string[] {
  const raw = payload.result?.evidence_tools ?? payload.result?.report?.evidence_tools
  if (!Array.isArray(raw)) return []
  return raw.filter((item): item is string => typeof item === 'string' && item.trim().length > 0)
}

function extractPreviewLimitations(payload: PreviewPayload): string {
  const raw = payload.result?.limitations ?? payload.result?.report?.limitations
  return typeof raw === 'string' ? raw.trim() : ''
}

function formatPreviewFailure(payload: PreviewPayload): string {
  const code = typeof payload.error_code === 'string' ? payload.error_code.trim() : ''
  const msg = typeof payload.error_message === 'string' ? payload.error_message.trim() : ''
  const summary = extractPreviewSummary(payload)
  if (summary && !code && !msg) return summary
  if (code) {
    const translated = operatorReasonLabel(code)
    if (msg && msg !== translated && msg !== code) return `${translated}：${msg}（${code}）`
    return translated !== code ? `${translated}（${code}）` : code
  }
  if (msg) return msg
  if (payload.status === 'cancelled') return '预览已停止'
  if (payload.status === 'expired') return '本次预览已超时过期，请重试'
  return '本次预览未完成，请核对问题、订单权限或联系平台管理员'
}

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

function AppEntryCard({
  app,
  selected,
  showIdentity = false,
  onSelect,
}: {
  app: StudioAppItem
  selected: boolean
  showIdentity?: boolean
  onSelect: () => void
}) {
  const isOperator = app.entry === 'operator'
  const statusDot = app.published ? 'success' : 'warning'
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onSelect}
      className={`flex w-full cursor-pointer flex-col items-start gap-1.5 rounded-xl border p-2.5 text-left transition-all ${
        selected
          ? 'border-state-accent-solid bg-state-accent-hover/80 shadow-xs'
          : 'border-divider-regular bg-components-panel-bg/85 hover:border-state-accent-solid/50 hover:bg-components-panel-bg'
      }`}
    >
      <div className="flex w-full items-center justify-between gap-1">
        <span className="inline-flex items-center gap-1 system-xs-semibold text-text-primary">
          <span
            aria-hidden="true"
            className={
              isOperator
                ? 'i-ri-shield-star-line size-3.5 text-text-accent'
                : 'i-ri-customer-service-2-line size-3.5 text-text-success'
            }
          />
          {entryLabels[app.entry]}
        </span>
        <StatusDot status={statusDot} size="small" />
      </div>
      {showIdentity && (
        <span className="w-full truncate font-mono text-[10px] text-text-tertiary" title={app.app_id}>
          {app.agent_name || app.app_id}
        </span>
      )}
      <div className="flex flex-wrap items-center gap-1">
        <span
          className={`rounded-md px-1.5 py-0.5 text-[11px] font-medium tabular-nums ${
            app.published
              ? 'bg-components-badge-bg-green-soft text-text-success'
              : 'bg-components-badge-bg-orange-soft text-text-warning'
          }`}
        >
          {app.published && app.version_no ? `正式 V${app.version_no}` : '尚未发布'}
        </span>
        {app.native_managed && (
          <span className="rounded-md bg-components-badge-bg-blue-light-soft px-1.5 py-0.5 text-[10px] font-medium text-text-accent">
            原生
          </span>
        )}
      </div>
      {!isOperator && (
        <span
          className={`truncate text-[11px] ${
            app.channel === 'connected' ? 'text-text-success' : 'text-text-warning'
          }`}
        >
          {app.channel === 'connected' ? '渠道已接入' : app.channel_note || '渠道待接入'}
        </span>
      )}
    </button>
  )
}

function VersionActionsMenu({
  appId,
  revision,
  published,
  remoteManaged,
  targetLabel,
  busy,
  onBusyChange,
  onMessage,
  onChanged,
  onRequestConfirm,
}: {
  appId: string
  revision: number
  published: boolean
  remoteManaged: boolean
  targetLabel: string
  busy: boolean
  onBusyChange: (busy: boolean) => void
  onMessage: (msg: string) => void
  onChanged: () => Promise<void>
  onRequestConfirm: (state: ConfirmDialogState) => void
}) {
  const [versions, setVersions] = useState<number[]>([])
  const [versionsLoaded, setVersionsLoaded] = useState(false)
  const [selectedVersion, setSelectedVersion] = useState('')
  const [open, setOpen] = useState(false)

  const executeVersionChange = async (versionNo?: number) => {
    onBusyChange(true)
    onMessage('')
    try {
      await manage('version', {
        app_id: appId,
        revision,
        ...(versionNo ? { version_no: versionNo } : {}),
      })
      await onChanged()
      setOpen(false)
      onMessage(
        versionNo
          ? `历史版本 V${versionNo} 已恢复至 ${targetLabel}`
          : `正式版本已从 ${targetLabel} 撤回`,
      )
    } catch (e) {
      onMessage(e instanceof Error ? e.message : '版本操作未完成')
    } finally {
      onBusyChange(false)
    }
  }

  const requestChange = (versionNo?: number) => {
    if (remoteManaged) {
      setOpen(false)
      onRequestConfirm({
        title: versionNo ? '确认恢复远端生产版本' : '确认撤回远端生产版本',
        description: versionNo
          ? `确认将【${targetLabel}】生产版本恢复为 V${versionNo}？恢复后将立即生效。`
          : `确认撤回【${targetLabel}】当前正式版本？撤回后该端将停止线上服务，需通过恢复历史版本重新上线。`,
        confirmLabel: versionNo ? `确认恢复 V${versionNo}` : '确认撤回',
        action: () => executeVersionChange(versionNo),
      })
      return
    }
    void executeVersionChange(versionNo)
  }

  const loadHistory = async () => {
    try {
      const res = (await manage('versions', { app_id: appId })) as { versions?: number[] }
      const list = Array.isArray(res.versions) ? res.versions : []
      setVersions(list)
      setVersionsLoaded(true)
      if (list.length && !selectedVersion) setSelectedVersion(String(list[0]))
    } catch (e) {
      onMessage(e instanceof Error ? e.message : '读取历史版本失败')
    }
  }

  return (
    <div className="inline-flex shrink-0">
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger
          aria-label="版本操作"
          className="inline-flex h-7 shrink-0 cursor-pointer items-center justify-center gap-1.5 rounded-full border border-divider-deep bg-components-button-secondary-bg px-3 text-[12px] font-medium text-components-button-secondary-text transition-colors hover:bg-components-button-secondary-bg-hover"
        >
          <span aria-hidden="true" className="i-ri-history-line size-3.5" />
          版本操作
        </PopoverTrigger>
        <PopoverContent className="right-0 left-auto w-60 p-3">
          <div className="flex flex-col gap-2">
            <Button
              variant="secondary"
              tone="destructive"
              size="small"
              disabled={busy || !published}
              onClick={() => requestChange()}
            >
              撤回当前正式版本
            </Button>
            <Button variant="secondary" size="small" disabled={busy} onClick={() => void loadHistory()}>
              查看历史
            </Button>
            {versionsLoaded && !versions.length ? (
              <p className="text-center system-xs-regular text-text-tertiary">暂无可恢复的历史版本</p>
            ) : (
              <>
                <Select value={selectedVersion} onValueChange={(v) => setSelectedVersion(v || '')}>
                  <SelectTrigger aria-label="历史版本" size="small">
                    <SelectValue placeholder="选择历史版本" />
                  </SelectTrigger>
                  <SelectContent>
                    {versions.map((v) => (
                      <SelectItem key={v} value={String(v)}>
                        <SelectItemText>V{v}</SelectItemText>
                        <SelectItemIndicator />
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Button
                  variant="secondary-accent"
                  size="small"
                  disabled={busy || !selectedVersion}
                  onClick={() => requestChange(Number(selectedVersion))}
                >
                  恢复所选版本
                </Button>
              </>
            )}
          </div>
        </PopoverContent>
      </Popover>
    </div>
  )
}

function OperatorStudioWorkspace({
  app,
  initEnvironment,
  initTenantId,
  platformView = false,
  onRequestConfirm,
  onAppUpdated,
}: {
  app?: StudioAppItem
  initEnvironment?: string
  initTenantId?: string
  platformView?: boolean
  onRequestConfirm: (state: ConfirmDialogState) => void
  onAppUpdated: (patch: Partial<StudioAppItem> & { app_id: string }) => void
}) {
  const [studio, setStudio] = useState<OperatorStudioDetail | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [draftPrompt, setDraftPrompt] = useState('')
  const [draftTools, setDraftTools] = useState<string[]>([])
  const [subTab, setSubTab] = useState<'studio' | 'logs' | 'shortcuts'>('studio')
  const [busy, setBusy] = useState(false)
  const [statusMessage, setStatusMessage] = useState('')

  // Preview state
  const [question, setQuestion] = useState('')
  const [orderNo, setOrderNo] = useState('')
  const [conversationId, setConversationId] = useState('')
  const [trialId, setTrialId] = useState('')
  const [previewBusy, setPreviewBusy] = useState(false)
  const [previewStatus, setPreviewStatus] = useState('')
  const [previewSummary, setPreviewSummary] = useState('')
  const [previewTools, setPreviewTools] = useState<string[]>([])
  const [previewLimitations, setPreviewLimitations] = useState('')
  const [previewError, setPreviewError] = useState('')
  const activeTrialRef = useRef<{ appId: string; trialId: string }>({ appId: '', trialId: '' })

  useEffect(() => {
    activeTrialRef.current = { appId: studio?.app_id || app?.app_id || '', trialId }
  }, [studio?.app_id, app?.app_id, trialId])

  useEffect(
    () => () => {
      const current = activeTrialRef.current
      if (current.appId && current.trialId) {
        void manage('operator-preview-cancel', {
          app_id: current.appId,
          trial_id: current.trialId,
        }).catch(() => {})
      }
    },
    [],
  )

  const loadStudio = useCallback(async () => {
    setLoading(true)
    setLoadError('')
    try {
      const reqPayload: Record<string, unknown> = app?.app_id
        ? { app_id: app.app_id }
        : initEnvironment && initTenantId
          ? { environment: initEnvironment, tenant_id: initTenantId }
          : {}
      const data = (await manage('operator-studio', reqPayload)) as OperatorStudioDetail
      const normalized: OperatorStudioDetail = {
        ...data,
        published_prompt: typeof data.published_prompt === 'string' ? data.published_prompt : '',
        published_tools: Array.isArray(data.published_tools) ? data.published_tools : [],
        available_tools: Array.isArray(data.available_tools) ? data.available_tools : [],
      }
      setStudio(normalized)
      setDraftPrompt(normalized.published_prompt)
      setDraftTools(normalized.published_tools)
      onAppUpdated({
        app_id: normalized.app_id,
        published: normalized.published,
        version_no: normalized.version_no ?? null,
        route_revision: normalized.route_revision,
        model: normalized.model,
        remote_managed: normalized.remote_managed,
        native_managed: normalized.native_managed,
      })
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : '读取管家工作台失败')
    } finally {
      setLoading(false)
    }
  }, [app?.app_id, initEnvironment, initTenantId, onAppUpdated])

  useEffect(() => {
    void loadStudio()
  }, [loadStudio])

  // Poll operator preview result
  useEffect(() => {
    const activeAppId = studio?.app_id
    if (!trialId || !activeAppId) return
    let active = true
    let timer: ReturnType<typeof setTimeout>
    const poll = async () => {
      try {
        const res = (await manage('operator-preview-result', {
          app_id: activeAppId,
          trial_id: trialId,
        })) as PreviewPayload
        if (!active) return
        const st = String(res.status || '')
        setPreviewStatus(st)
        if (TERMINAL_PREVIEW_STATUSES.has(st)) {
          setTrialId('')
          if (st === 'completed' || st === 'succeeded') {
            setPreviewSummary(
              extractPreviewSummary(res) || '预览已完成，未返回文本摘要，可前往运行日志查看明细。',
            )
            setPreviewTools(extractPreviewTools(res))
            setPreviewLimitations(extractPreviewLimitations(res))
            setPreviewError('')
          } else if (st === 'cancelled') {
            setPreviewSummary('')
            setPreviewTools([])
            setPreviewLimitations('')
            setPreviewError('预览已停止')
          } else {
            const summary = extractPreviewSummary(res)
            setPreviewSummary(summary)
            setPreviewTools(extractPreviewTools(res))
            setPreviewLimitations(extractPreviewLimitations(res))
            setPreviewError(formatPreviewFailure(res))
          }
        } else {
          timer = setTimeout(poll, 1000)
        }
      } catch (e) {
        if (!active) return
        setPreviewError(e instanceof Error ? e.message : '预览结果暂时不可读，正在重试…')
        timer = setTimeout(poll, 3000)
      }
    }
    void poll()
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [trialId, studio?.app_id])

  const toolTitleMap = useMemo(() => {
    const map: Record<string, string> = {}
    for (const tool of studio?.available_tools ?? []) {
      if (tool.title) map[tool.name] = tool.title
    }
    return map
  }, [studio?.available_tools])

  if (loading && !studio) {
    return (
      <LiquidGlassSurface variant="elevated" className="rounded-2xl p-6">
        <p role="status" className="system-sm-regular text-text-secondary">
          正在读取管家工作台配置…
        </p>
      </LiquidGlassSurface>
    )
  }

  if (loadError && !studio) {
    return (
      <LiquidGlassSurface variant="elevated" className="flex flex-col gap-3 rounded-2xl p-6">
        <p role="alert" className="system-sm-medium text-text-destructive">
          {loadError}
        </p>
        <div>
          <Button variant="secondary" size="small" onClick={() => void loadStudio()}>
            重试加载
          </Button>
        </div>
      </LiquidGlassSurface>
    )
  }

  if (!studio) return null

  const envBadge = formatEnvBadge(studio.environment_name, studio.environment, studio.tenant_name)
  const targetLabel = envBadge ? `${envBadge} · ${entryLabels.operator}` : entryLabels.operator
  const dirty =
    draftPrompt !== studio.published_prompt || !sameToolSelection(draftTools, studio.published_tools)
  const promptTooLong = draftPrompt.length > MAX_PROMPT_LENGTH
  const promptEmpty = draftPrompt.trim().length === 0

  const executePublish = async () => {
    setBusy(true)
    setStatusMessage('')
    try {
      const res = (await manage('operator-studio-publish', {
        app_id: studio.app_id,
        revision: studio.route_revision,
        prompt: draftPrompt,
        tools: draftTools,
      })) as {
        app_id: string
        version_no: number
        route_revision: number
        published: boolean
        published_prompt?: string
        published_tools?: string[]
      }
      const nextPrompt = typeof res.published_prompt === 'string' ? res.published_prompt : draftPrompt
      const nextTools = Array.isArray(res.published_tools) ? res.published_tools : draftTools
      setStudio((prev) =>
        prev
          ? {
              ...prev,
              published: true,
              version_no: res.version_no,
              route_revision: res.route_revision,
              published_prompt: nextPrompt,
              published_tools: nextTools,
            }
          : prev,
      )
      setDraftPrompt(nextPrompt)
      setDraftTools(nextTools)
      onAppUpdated({
        app_id: res.app_id || studio.app_id,
        published: true,
        version_no: res.version_no,
        route_revision: res.route_revision,
      })
      setStatusMessage(`已发布到${targetLabel}（正式 V${res.version_no}），本次 SOP 与工具配置已生效`)
    } catch (e) {
      setStatusMessage(
        `${e instanceof Error ? e.message : '发布未完成'}；发布未确认成功，请刷新核对正式版本`,
      )
    } finally {
      setBusy(false)
    }
  }

  const requestPublish = () => {
    if (promptEmpty || promptTooLong || busy) return
    if (studio.remote_managed) {
      onRequestConfirm({
        title: '确认发布至远端生产环境',
        description: `确认将当前管家 SOP 系统提示词与已选工具（${draftTools.length} 个）发布到【${targetLabel}】生产环境？`,
        confirmLabel: '确认发布',
        action: executePublish,
      })
      return
    }
    void executePublish()
  }

  const toggleTool = (toolName: string, checked: boolean) => {
    setDraftTools((prev) => {
      if (checked) return prev.includes(toolName) ? prev : [...prev, toolName]
      return prev.filter((item) => item !== toolName)
    })
  }

  const startPreview = async () => {
    if (!question.trim() || promptEmpty || promptTooLong) return
    setPreviewBusy(true)
    setPreviewError('')
    setPreviewSummary('')
    setPreviewTools([])
    setPreviewLimitations('')
    setPreviewStatus('queued')
    try {
      const payload: Record<string, unknown> = {
        app_id: studio.app_id,
        prompt: draftPrompt,
        tools: draftTools,
        question: question.trim(),
      }
      if (orderNo.trim()) payload.order_no = orderNo.trim()
      if (conversationId) payload.conversation_id = conversationId
      const res = (await manage('operator-preview', payload)) as PreviewPayload
      if (!res.trial_id) throw new Error('预览服务未返回有效的试运行编号')
      if (res.conversation_id) setConversationId(res.conversation_id)
      setPreviewStatus(res.status || 'running')
      setTrialId(res.trial_id)
    } catch (e) {
      setPreviewStatus('')
      setPreviewError(e instanceof Error ? e.message : '预览未能开始')
    } finally {
      setPreviewBusy(false)
    }
  }

  const cancelPreview = async () => {
    if (!trialId) return
    setPreviewBusy(true)
    try {
      await manage('operator-preview-cancel', { app_id: studio.app_id, trial_id: trialId })
      setTrialId('')
      setPreviewStatus('cancelled')
      setPreviewError('预览已停止')
    } catch (e) {
      setPreviewError(e instanceof Error ? e.message : '停止预览失败，请重试')
    } finally {
      setPreviewBusy(false)
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <LiquidGlassSurface
        as="section"
        variant="elevated"
        aria-label="管家端状态与发布栏"
        data-aiops-studio-entry="operator"
        data-aiops-app={studio.app_id}
        data-aiops-environment={studio.environment}
        className="flex flex-col gap-3 rounded-2xl p-5"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              {envBadge && (
                <span
                  data-aiops-env-badge="true"
                  className={
                    studio.remote_managed
                      ? 'inline-flex items-center rounded-full border border-state-warning-active/40 bg-components-badge-bg-orange-soft px-2.5 py-0.5 system-xs-medium text-text-warning'
                      : 'inline-flex items-center rounded-full border border-divider-subtle bg-background-section-burn px-2.5 py-0.5 system-xs-medium text-text-secondary'
                  }
                >
                  {studio.remote_managed ? `远端生产 · ${envBadge}` : envBadge}
                </span>
              )}
              <h2 className="system-lg-semibold text-text-primary">
                {app?.agent_name || `${studio.tenant_name || studio.tenant_id} · 管家`}
              </h2>
              {studio.native_managed && (
                <span className="rounded-full bg-components-badge-bg-blue-light-soft px-2 py-0.5 text-[11px] font-medium text-text-accent">
                  原生工作台托管
                </span>
              )}
              {dirty && (
                <span
                  role="status"
                  data-aiops-dirty="true"
                  className="inline-flex items-center gap-1 rounded-full border border-state-warning-active/50 bg-components-badge-bg-orange-soft px-2.5 py-0.5 system-xs-medium text-text-warning"
                >
                  <StatusDot status="warning" size="small" />
                  有未发布修改
                </span>
              )}
            </div>
            <p className="system-xs-regular text-text-tertiary">
              {studio.model || '平台默认模型'} ·{' '}
              {studio.model_options?.max_tokens
                ? `${studio.model_options.max_tokens} token`
                : '输出上限：模型默认'}{' '}
              · {studio.published && studio.version_no ? `正式 V${studio.version_no}` : '尚未发布'} ·
              修订 #{studio.route_revision}
              {studio.readiness_reason ? ` · ${studio.readiness_reason}` : ''}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {dirty && (
              <Button
                variant="ghost"
                size="small"
                disabled={busy}
                onClick={() => {
                  setDraftPrompt(studio.published_prompt)
                  setDraftTools(studio.published_tools)
                  setStatusMessage('已还原为当前已发布配置')
                }}
              >
                放弃未发布改动
              </Button>
            )}
            <Button
              variant="primary"
              size="small"
              className="rounded-full!"
              disabled={busy || promptEmpty || promptTooLong}
              onClick={requestPublish}
            >
              <span aria-hidden="true" className="i-ri-rocket-2-line size-3.5" />
              {busy ? '发布中…' : '发布到管家'}
            </Button>
            <VersionActionsMenu
              appId={studio.app_id}
              revision={studio.route_revision}
              published={studio.published}
              remoteManaged={studio.remote_managed}
              targetLabel={targetLabel}
              busy={busy}
              onBusyChange={setBusy}
              onMessage={setStatusMessage}
              onChanged={loadStudio}
              onRequestConfirm={onRequestConfirm}
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-divider-subtle pt-3">
          <div role="tablist" aria-label="管家工作台视图" className="flex items-center gap-1.5">
            {([['studio', '编排与预览'], ['logs', '运行日志与步骤追踪'], ['shortcuts', '快捷指令']] as const).map(([key, label]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={subTab === key}
                onClick={() => setSubTab(key)}
                className={`cursor-pointer rounded-full px-3.5 py-1.5 system-xs-semibold transition-colors ${
                  subTab === key
                    ? 'bg-state-accent-hover text-text-accent'
                    : 'text-text-secondary hover:bg-components-panel-on-panel-item-bg-hover hover:text-text-primary'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          {statusMessage && (
            <span role="status" className="system-xs-medium text-text-secondary">
              {statusMessage}
            </span>
          )}
        </div>
      </LiquidGlassSurface>

      {subTab === 'shortcuts' ? (
        <LiquidGlassSurface className="rounded-2xl p-5">
          <ShortcutsEditor key={studio.app_id} appId={studio.app_id} disabled={busy} />
        </LiquidGlassSurface>
      ) : subTab === 'logs' ? (
        <OperatorRunLogs
          appId={studio.app_id}
          embedded
          toolTitles={toolTitleMap}
          platformView={platformView}
          tenantId={studio.tenant_id || app?.tenant_id}
          tenantName={studio.tenant_name || app?.tenant_name}
          environmentName={studio.environment_name || app?.environment_name || studio.environment || app?.environment}
        />
      ) : (
        <div className="grid gap-4 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)] xl:items-start">
          <div className="flex flex-col gap-4">
            <LiquidGlassSurface variant="card" className="flex flex-col gap-3 rounded-2xl p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="system-md-semibold text-text-primary">管家 SOP 系统提示词</h3>
                  <p className="system-xs-regular text-text-tertiary">
                    编辑后可先在右侧使用当前草稿试运行预览，确认无误再一键发布冻结至生产节点清单。
                  </p>
                </div>
                <span
                  className={`font-mono text-xs tabular-nums ${
                    promptTooLong ? 'text-text-destructive' : 'text-text-tertiary'
                  }`}
                >
                  {draftPrompt.length} / {MAX_PROMPT_LENGTH}
                </span>
              </div>
              <Textarea
                aria-label="管家 SOP 系统提示词"
                value={draftPrompt}
                onChange={(e) => setDraftPrompt(e.target.value)}
                rows={12}
                placeholder="输入管家诊断 SOP 与回答边界规则…"
                className="font-mono text-[13px] leading-relaxed"
              />
              {promptEmpty && (
                <p role="alert" className="system-xs-medium text-text-warning">
                  系统提示词不能为空，请填写后再预览或发布。
                </p>
              )}
              {promptTooLong && (
                <p role="alert" className="system-xs-medium text-text-destructive">
                  系统提示词已超过 {MAX_PROMPT_LENGTH} 字符上限，请精简后再保存发布。
                </p>
              )}
            </LiquidGlassSurface>

            <LiquidGlassSurface variant="card" className="flex flex-col gap-3 rounded-2xl p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="system-md-semibold text-text-primary">受控只读诊断工具</h3>
                  <p className="system-xs-regular text-text-tertiary">
                    来源为服务端权威工具声明，所有工具均在受控只读权限边界内运行。
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <span className="system-xs-medium text-text-secondary tabular-nums">
                    已启用 {draftTools.length} / {studio.available_tools.length}
                  </span>
                  <Button
                    variant="ghost"
                    size="small"
                    disabled={busy || !studio.available_tools.length}
                    onClick={() => setDraftTools(studio.available_tools.map((t) => t.name))}
                  >
                    全选
                  </Button>
                </div>
              </div>

              {!studio.available_tools.length ? (
                <p className="system-sm-regular text-text-tertiary">暂无可用工具声明</p>
              ) : (
                <div className="grid gap-2.5 sm:grid-cols-2">
                  {studio.available_tools.map((tool) => {
                    const checked = draftTools.includes(tool.name)
                    const title = tool.title || operatorToolName(tool.name)
                    return (
                      <label
                        key={tool.name}
                        className={`flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 transition-colors ${
                          checked
                            ? 'border-divider-accent bg-state-accent-hover/40'
                            : 'border-divider-regular bg-components-panel-bg/80 hover:border-divider-deep'
                        }`}
                      >
                        <Checkbox
                          aria-label={`启用工具：${title}`}
                          checked={checked}
                          disabled={busy}
                          onCheckedChange={(val) => toggleTool(tool.name, val)}
                          className="mt-0.5"
                        />
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="system-sm-semibold text-text-primary">{title}</span>
                            {tool.category && (
                              <span className="rounded bg-background-section-burn px-1.5 py-0.5 text-[10px] font-medium text-text-tertiary">
                                {tool.category}
                              </span>
                            )}
                          </div>
                          <div className="truncate font-mono text-[11px] text-text-tertiary">
                            {tool.name}
                          </div>
                          {tool.description && (
                            <p className="line-clamp-2 text-[11px] leading-4 text-text-secondary">
                              {tool.description}
                            </p>
                          )}
                        </div>
                      </label>
                    )
                  })}
                </div>
              )}
            </LiquidGlassSurface>
          </div>

          <LiquidGlassSurface
            as="section"
            variant="elevated"
            aria-label="管家原生预览"
            className="flex flex-col gap-3 rounded-2xl p-5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span
                  aria-hidden="true"
                  className="aiops-glass-pill flex size-8 items-center justify-center rounded-xl text-text-accent"
                >
                  <span className="i-ri-play-circle-line size-4" />
                </span>
                <div>
                  <h3 className="system-md-semibold text-text-primary">原生管家预览</h3>
                  <p className="system-xs-regular text-text-tertiary">
                    直接使用当前草稿 SOP 与已选工具发起只读试运行
                  </p>
                </div>
              </div>
              {conversationId && (
                <Button
                  variant="ghost"
                  size="small"
                  disabled={previewBusy || !!trialId}
                  onClick={() => {
                    setConversationId('')
                    setPreviewSummary('')
                    setPreviewTools([])
                    setPreviewLimitations('')
                    setPreviewError('')
                    setPreviewStatus('')
                  }}
                >
                  新对话
                </Button>
              )}
            </div>

            <div className="flex flex-col gap-1">
              <label htmlFor="operator-preview-question" className="system-xs-medium text-text-secondary">
                测试问题
              </label>
              <Textarea
                id="operator-preview-question"
                aria-label="管家预览问题"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                disabled={previewBusy || !!trialId}
                maxLength={4000}
                rows={4}
                placeholder="例如：帮我核对这笔充电订单的电费与服务费明细，看看有没有异常跳停"
              />
            </div>

            <div className="flex flex-col gap-1">
              <label htmlFor="operator-preview-order" className="system-xs-medium text-text-secondary">
                订单号（可选，查单时填写）
              </label>
              <Input
                id="operator-preview-order"
                aria-label="管家预览订单号"
                value={orderNo}
                onChange={(e) => setOrderNo(e.target.value)}
                disabled={previewBusy || !!trialId}
                maxLength={64}
                placeholder="输入当前账号可见的订单号"
              />
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant={trialId ? 'secondary' : 'primary'}
                tone={trialId ? 'destructive' : 'default'}
                size="medium"
                className="rounded-full!"
                disabled={
                  previewBusy || (!trialId && (!question.trim() || promptEmpty || promptTooLong))
                }
                onClick={() => void (trialId ? cancelPreview() : startPreview())}
              >
                <span
                  aria-hidden="true"
                  className={trialId ? 'i-ri-stop-circle-line size-4' : 'i-ri-send-plane-line size-4'}
                />
                {trialId ? '停止预览' : previewBusy ? '提交中…' : '开始预览'}
              </Button>
              {trialId && (
                <span role="status" className="inline-flex items-center gap-1.5 system-xs-medium text-text-accent">
                  <StatusDot status="normal" size="small" />
                  预览进行中（{operatorReasonLabel(previewStatus || 'running')}）…
                </span>
              )}
            </div>

            {previewError && (
              <div
                role="alert"
                className="rounded-xl border border-state-destructive-border bg-state-destructive-hover/85 p-3 system-sm-medium text-text-destructive"
              >
                {previewError}
              </div>
            )}

            <div
              role="status"
              aria-label="管家预览结果"
              className="flex min-h-36 flex-col gap-3 rounded-xl border border-divider-subtle bg-background-section-burn/55 p-3.5 system-sm-regular text-text-primary"
            >
              {previewSummary ? (
                <>
                  <div className="whitespace-pre-wrap leading-relaxed">{previewSummary}</div>
                  {previewTools.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 border-t border-divider-subtle pt-2.5">
                      <span className="system-xs-medium text-text-tertiary">证据工具：</span>
                      {previewTools.map((tool) => (
                        <span
                          key={tool}
                          className="rounded-md bg-components-badge-bg-blue-light-soft px-2 py-0.5 text-[11px] font-medium text-text-accent"
                        >
                          {operatorToolName(tool, toolTitleMap)}
                        </span>
                      ))}
                    </div>
                  )}
                  {previewLimitations && (
                    <p className="rounded-lg bg-components-panel-bg/80 p-2.5 system-xs-regular text-text-secondary">
                      限制说明：{previewLimitations}
                    </p>
                  )}
                </>
              ) : (
                <p className="system-xs-regular text-text-tertiary">
                  {trialId
                    ? '正在等待只读诊断节点返回预览结果…'
                    : '输入测试问题后点击「开始预览」，将展示本次草稿生成的诊断摘要与证据来源。'}
                </p>
              )}
            </div>

            <div className="flex items-center justify-between text-xs text-text-tertiary">
              <span>完整工具调用耗时与步骤明细可在运行日志中核对</span>
              <button
                type="button"
                onClick={() => setSubTab('logs')}
                className="cursor-pointer font-medium text-text-accent hover:underline"
              >
                查看运行日志 →
              </button>
            </div>
          </LiquidGlassSurface>
        </div>
      )}
    </div>
  )
}

function ConsumerStudioWorkspace({
  app,
  onRequestConfirm,
  onAppUpdated,
}: {
  app: StudioAppItem
  onRequestConfirm: (state: ConfirmDialogState) => void
  onAppUpdated: (patch: Partial<StudioAppItem> & { app_id: string }) => void
}) {
  const [status, setStatus] = useState<ConsumerStatus | null>(null)
  const [libraries, setLibraries] = useState<KnowledgeLibrary[]>([])
  const [loadingKb, setLoadingKb] = useState(true)
  const [kbBusy, setKbBusy] = useState(false)
  const [kbMessage, setKbMessage] = useState('')
  const [versionBusy, setVersionBusy] = useState(false)
  const [versionMessage, setVersionMessage] = useState('')

  const [canvasError, setCanvasError] = useState('')
  async function openWorkflowCanvas() {
    setCanvasError('')
    try {
      if (app.workspace_id) await manage('workspace', { workspace_id: app.workspace_id })
      window.location.assign('/app/' + encodeURIComponent(app.app_id) + '/workflow')
    } catch (error) {
      setCanvasError(error instanceof Error ? error.message : '切换画布工作区失败')
    }
  }

  // Consumer draft preview state (trial / trial-result / trial-cancel)
  const [question, setQuestion] = useState('')
  const [orderNo, setOrderNo] = useState('')
  const [trialId, setTrialId] = useState('')
  const [trialBusy, setTrialBusy] = useState(false)
  const [trialResultText, setTrialResultText] = useState('')
  const activeTrialRef = useRef('')

  useEffect(() => {
    activeTrialRef.current = trialId
  }, [trialId])

  useEffect(
    () => () => {
      if (activeTrialRef.current) {
        void manage('trial-cancel', {
          app_id: app.app_id,
          trial_id: activeTrialRef.current,
        }).catch(() => {})
      }
    },
    [app.app_id],
  )

  const loadConsumerState = useCallback(async () => {
    setLoadingKb(true)
    try {
      const [stRes, kbRes] = await Promise.all([
        manage('status', { app_id: app.app_id }).catch(() => null),
        manage('knowledge', { app_id: app.app_id }),
      ])
      if (stRes && typeof stRes === 'object') {
        const st = stRes as ConsumerStatus
        setStatus(st)
        const patch: Partial<StudioAppItem> & { app_id: string } = {
          app_id: app.app_id,
          published: Boolean(st.published),
          version_no: st.version_no ?? null,
        }
        if (typeof st.route_revision === 'number') patch.route_revision = st.route_revision
        if (st.channel !== undefined) patch.channel = st.channel
        if (st.channel_note !== undefined) patch.channel_note = st.channel_note
        if (st.model) patch.model = st.model
        onAppUpdated(patch)
      }
      const list = (kbRes as { libraries?: KnowledgeLibrary[] })?.libraries
      setLibraries(Array.isArray(list) ? list : [])
    } catch (e) {
      setKbMessage(e instanceof Error ? e.message : '读取客户端知识库列表失败')
    } finally {
      setLoadingKb(false)
    }
  }, [app.app_id, onAppUpdated])

  useEffect(() => {
    void loadConsumerState()
  }, [loadConsumerState])

  useEffect(() => {
    if (!trialId) return
    let active = true
    let timer: ReturnType<typeof setTimeout>
    const poll = async () => {
      try {
        const res = (await manage('trial-result', {
          app_id: app.app_id,
          trial_id: trialId,
        })) as PreviewPayload
        if (!active) return
        const st = String(res.status || '')
        if (TERMINAL_PREVIEW_STATUSES.has(st)) {
          setTrialResultText(
            extractPreviewSummary(res) ||
              (st === 'cancelled'
                ? '预览已停止'
                : formatPreviewFailure(res)),
          )
          setTrialId('')
        } else {
          timer = setTimeout(poll, 1000)
        }
      } catch (e) {
        if (!active) return
        setTrialResultText(e instanceof Error ? e.message : '预览结果暂时不可读')
        timer = setTimeout(poll, 3000)
      }
    }
    void poll()
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [trialId, app.app_id])

  const remoteManaged = status?.remote_managed ?? app.remote_managed
  const published = status?.published ?? app.published
  const versionNo = status?.version_no ?? app.version_no
  const routeRevision = status?.route_revision ?? app.route_revision
  const channel = status?.channel ?? app.channel
  const channelNote = status?.channel_note ?? app.channel_note
  const model = status?.model || app.model
  const envBadge = formatEnvBadge(
    status?.environment_name || app.environment_name,
    status?.environment || app.environment,
    status?.tenant_name || app.tenant_name,
  )
  const targetLabel = envBadge ? `${envBadge} · ${entryLabels.consumer}` : entryLabels.consumer

  const toggleKnowledgeAccess = async (kbId: string, allowed: boolean) => {
    setKbBusy(true)
    setKbMessage('')
    try {
      await manage('knowledge-access', {
        app_id: app.app_id,
        knowledge_base_id: kbId,
        allowed,
      })
      setLibraries((prev) => prev.map((row) => (row.id === kbId ? { ...row, allowed } : row)))
      setKbMessage(
        allowed ? '已允许客户端使用该知识库；如需选用请前往工作流画布保存并发布' : '已停止客户端使用该知识库',
      )
    } catch (e) {
      setKbMessage(e instanceof Error ? e.message : '知识授权未保存')
    } finally {
      setKbBusy(false)
    }
  }

  const startConsumerTrial = async () => {
    if (!question.trim()) return
    setTrialBusy(true)
    setTrialResultText('正在准备客户端客服预览…')
    try {
      const res = (await manage('trial', {
        app_id: app.app_id,
        question: question.trim(),
        order_no: orderNo.trim(),
      })) as PreviewPayload
      if (!res.trial_id) throw new Error('预览未能开始')
      setTrialId(res.trial_id)
      setTrialResultText('预览进行中…')
    } catch (e) {
      setTrialResultText(e instanceof Error ? e.message : '预览未能开始')
    } finally {
      setTrialBusy(false)
    }
  }

  const cancelConsumerTrial = async () => {
    if (!trialId) return
    setTrialBusy(true)
    try {
      await manage('trial-cancel', { app_id: app.app_id, trial_id: trialId })
      setTrialId('')
      setTrialResultText('预览已停止')
    } catch (e) {
      setTrialResultText(e instanceof Error ? e.message : '停止预览失败，请重试')
    } finally {
      setTrialBusy(false)
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <LiquidGlassSurface
        as="section"
        variant="elevated"
        aria-label="客户端客服状态与发布栏"
        data-aiops-studio-entry="consumer"
        data-aiops-app={app.app_id}
        data-aiops-environment={app.environment}
        className="flex flex-col gap-3 rounded-2xl p-5"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              {envBadge && (
                <span
                  data-aiops-env-badge="true"
                  className={
                    remoteManaged
                      ? 'inline-flex items-center rounded-full border border-state-warning-active/40 bg-components-badge-bg-orange-soft px-2.5 py-0.5 system-xs-medium text-text-warning'
                      : 'inline-flex items-center rounded-full border border-divider-subtle bg-background-section-burn px-2.5 py-0.5 system-xs-medium text-text-secondary'
                  }
                >
                  {remoteManaged ? `远端生产 · ${envBadge}` : envBadge}
                </span>
              )}
              <h2 className="system-lg-semibold text-text-primary">
                {app.agent_name || `${app.tenant_name || app.tenant_id} · 客户端客服`}
              </h2>
              <span
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                  channel === 'connected'
                    ? 'bg-components-badge-bg-green-soft text-text-success'
                    : 'bg-components-badge-bg-orange-soft text-text-warning'
                }`}
              >
                {channel === 'connected' ? '渠道已接入' : channelNote || 'AI 已准备，渠道待接入'}
              </span>
            </div>
            <p className="system-xs-regular text-text-tertiary">
              {model || '平台默认模型'} · {published && versionNo ? `正式 V${versionNo}` : '尚未发布'} ·
              修订 #{routeRevision}
            </p>
            {!published && status?.live_app_id && (
              <p className="system-xs-medium text-text-warning">
                当前客户端仍使用另一应用的正式 V{status.live_version_no}；发布成功后才切换到本应用。
              </p>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={openWorkflowCanvas}
              className="inline-flex h-7 shrink-0 items-center justify-center gap-1.5 rounded-full border border-divider-accent bg-state-accent-hover px-3 text-[12px] font-medium text-text-accent transition-opacity hover:opacity-90"
            >
              <span aria-hidden="true" className="i-ri-flow-chart size-3.5" />
              打开工作流画布
            </button>
            {canvasError && <span role="alert" className="system-xs-medium text-text-destructive">{canvasError}</span>}
            <VersionActionsMenu
              appId={app.app_id}
              revision={routeRevision}
              published={published}
              remoteManaged={remoteManaged}
              targetLabel={targetLabel}
              busy={versionBusy}
              onBusyChange={setVersionBusy}
              onMessage={setVersionMessage}
              onChanged={loadConsumerState}
              onRequestConfirm={onRequestConfirm}
            />
          </div>
        </div>

        {versionMessage && (
          <p role="status" className="border-t border-divider-subtle pt-2.5 system-xs-medium text-text-secondary">
            {versionMessage}
          </p>
        )}
      </LiquidGlassSurface>

      <div className="grid gap-4 xl:grid-cols-2 xl:items-start">
        <div className="grid min-w-0 gap-4">
          <LiquidGlassSurface variant="card" className="flex flex-col gap-3 rounded-2xl p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="system-md-semibold text-text-primary">租户知识库对客授权</h3>
                <p className="system-xs-regular text-text-tertiary">
                  关闭会立即停止客户端检索该库；如需调整客服提示词或应用选库，请点击上方「打开工作流画布」。
                </p>
              </div>
              <Button
                variant="secondary"
                size="small"
                disabled={loadingKb || kbBusy}
                onClick={() => void loadConsumerState()}
              >
                刷新列表
              </Button>
            </div>

            {loadingKb ? (
              <p role="status" className="system-sm-regular text-text-tertiary">
                正在读取知识库授权…
              </p>
            ) : !libraries.length ? (
              <p className="system-sm-regular text-text-tertiary">当前客户暂无知识库</p>
            ) : (
              <div className="flex flex-col gap-2">
                {libraries.map((row) => (
                  <label
                    key={row.id}
                    className="flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-divider-regular bg-components-panel-bg/80 px-3.5 py-2.5 transition-colors hover:border-divider-deep"
                  >
                    <span className="flex items-center gap-2.5">
                      <Checkbox
                        aria-label={`允许对客：${row.name}`}
                        checked={row.allowed}
                        disabled={kbBusy}
                        onCheckedChange={(checked) => void toggleKnowledgeAccess(row.id, checked)}
                      />
                      <span className="system-sm-medium text-text-primary">{row.name}</span>
                    </span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                        row.allowed
                          ? 'bg-components-badge-bg-green-soft text-text-success'
                          : 'bg-components-badge-bg-gray-soft text-text-tertiary'
                      }`}
                    >
                      {row.allowed ? '已允许对客' : '未授权'}
                    </span>
                  </label>
                ))}
              </div>
            )}

            {kbMessage && (
              <p role="status" aria-label="知识授权结果" className="system-xs-medium text-text-secondary">
                {kbMessage}
              </p>
            )}
          </LiquidGlassSurface>
          <LiquidGlassSurface className="rounded-2xl p-5">
            <ShortcutsEditor key={app.app_id} appId={app.app_id} />
          </LiquidGlassSurface>
        </div>

        <LiquidGlassSurface variant="elevated" className="flex flex-col gap-3 rounded-2xl p-5">
          <div>
            <h3 className="system-md-semibold text-text-primary">客户端客服预览</h3>
            <p className="system-xs-regular text-text-tertiary">
              使用当前草稿或正式版本验证客服问答与知识检索效果
            </p>
          </div>

          {remoteManaged ? (
            <div
              role="status"
              aria-label="客服预览结果"
              className="rounded-xl border border-divider-subtle bg-background-section-burn/55 p-3.5 system-sm-regular text-text-secondary"
            >
              跨环境管理模式：支持管理知识库授权及撤回/恢复至 {envBadge || app.environment}{' '}
              生产；带真实业务订单的预览验证请在该业务环境内或「环境与租户 → 验证」中执行。
            </div>
          ) : (
            <>
              <div className="flex flex-col gap-1">
                <label htmlFor="consumer-preview-question" className="system-xs-medium text-text-secondary">
                  问题
                </label>
                <Textarea
                  id="consumer-preview-question"
                  aria-label="客服预览问题"
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  disabled={trialBusy || !!trialId}
                  maxLength={4000}
                  rows={3}
                  placeholder="输入客户常见咨询问题…"
                />
              </div>
              <div className="flex flex-col gap-1">
                <label htmlFor="consumer-preview-order" className="system-xs-medium text-text-secondary">
                  订单号（查单时填写）
                </label>
                <Input
                  id="consumer-preview-order"
                  aria-label="客服预览订单号"
                  value={orderNo}
                  onChange={(e) => setOrderNo(e.target.value)}
                  disabled={trialBusy || !!trialId}
                  maxLength={64}
                />
              </div>
              <div>
                <Button
                  variant={trialId ? 'secondary' : 'primary'}
                  tone={trialId ? 'destructive' : 'default'}
                  size="small"
                  className="rounded-full!"
                  disabled={trialBusy || (!trialId && !question.trim())}
                  onClick={() => void (trialId ? cancelConsumerTrial() : startConsumerTrial())}
                >
                  {trialId ? '停止预览' : '开始预览'}
                </Button>
              </div>
              <div
                role="status"
                aria-label="客服预览结果"
                className="min-h-28 max-h-72 overflow-y-auto rounded-xl border border-divider-subtle bg-background-section-burn/55 p-3 system-sm-regular whitespace-pre-wrap text-text-secondary"
              >
                {trialResultText || '输入问题后点击「开始预览」查看客户端客服回复。'}
              </div>
            </>
          )}
        </LiquidGlassSurface>
      </div>
    </div>
  )
}
