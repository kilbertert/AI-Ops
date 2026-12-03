import type { StudioTarget } from './aiops-agent-studio'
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
import { StatusDot } from './ui/status-dot'
import { useEffect, useRef, useState } from 'react'
import { manage } from '../lib/manage'
import EnvironmentConfigTab from './aiops-environments-config-tab'
import EnvironmentOnboardTab from './aiops-environments-onboard-tab'
import EnvironmentOpsTab from './aiops-environments-ops-tab'
import { StatusPill } from './aiops-environments-shared'
import {
  type Catalogue,
  type ConsumerSource,
  type Draft,
  type EnvironmentOverview,
  type Plan,
  type SavedDraft,
  type SiteTask,
  type TaskFilter,
  type WorkspaceTab,
  badgeToneStyles,
  confirmAction,
  empty,
  envTone,
  environmentStatusLabels,
  isFullValidationReady,
  isLifecycleTask,
  isPublishReadyOnboard,
} from './aiops-environments-types'
import EnvironmentReleasesPanel from './aiops-environment-releases'
import { LiquidGlassSurface } from './liquid-glass'
import OnboardingWizard from './aiops-onboarding-wizard'

export default function EnvironmentManagement({
  canOpenRawContainer = false,
  onOpenStudio,
}: {
  canOpenRawContainer?: boolean
  onOpenStudio?: (target: StudioTarget) => void
} = {}) {
  const [data, setData] = useState<Catalogue | null>(null)
  const [overview, setOverview] = useState<EnvironmentOverview | null>(null)
  const [overviewBusy, setOverviewBusy] = useState(false)
  const [overviewError, setOverviewError] = useState('')
  const overviewViewRef = useRef(0)
  const [selected, setSelected] = useState('')
  const [draft, setDraft] = useState<Draft | null>(null)
  const [original, setOriginal] = useState('')
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [plan, setPlan] = useState<Plan | null>(null)
  const [caseRef, setCaseRef] = useState('')
  const [capabilities, setCapabilities] = useState(['consumer', 'order', 'offline'])
  const [onboardCaseRef, setOnboardCaseRef] = useState('')
  const [onboardInitial, setOnboardInitial] = useState(false)
  const [tasks, setTasks] = useState<SiteTask[]>([])
  const [consumerSources, setConsumerSources] = useState<ConsumerSource[]>([])
  const [consumerSource, setConsumerSource] = useState('')
  const [taskError, setTaskError] = useState('')
  const taskViewRef = useRef(0)
  const [taskGeneration, setTaskGeneration] = useState(0)
  const [pending, setPending] = useState<(() => void) | null>(null)
  const [activeTab, setActiveTab] = useState<WorkspaceTab>('onboard')
  const [taskFilter, setTaskFilter] = useState<TaskFilter>('all')
  const [expandedTenants, setExpandedTenants] = useState<Record<string, boolean>>({})
  const [lastSubmittedTaskId, setLastSubmittedTaskId] = useState('')
  const [expiredPlanIds, setExpiredPlanIds] = useState<string[]>([])
  const [showWizard, setShowWizard] = useState(false)
  const [envQuery, setEnvQuery] = useState('')
  const [workspaceBusyKey, setWorkspaceBusyKey] = useState('')
  const [onboardLaunchingTenant, setOnboardLaunchingTenant] = useState('')

  const openTenantWorkspace = async (workspaceId: string, knowledge = false) => {
    if (!workspaceId) return
    const key = `${workspaceId}:${knowledge ? 'kb' : 'apps'}`
    setWorkspaceBusyKey(key)
    setError('')
    try {
      await manage('workspace', { workspace_id: workspaceId })
      window.location.assign(
        knowledge
          ? `/__aiops/knowledge-open?workspace=${encodeURIComponent(workspaceId)}`
          : '/apps?raw=1',
      )
    } catch (e) {
      setError(e instanceof Error ? e.message : '进入工作区失败')
    } finally {
      setWorkspaceBusyKey('')
    }
  }

  const switchEnvironmentLogin = async (envId: string) => {
    if (!envId) return
    setWorkspaceBusyKey(`switch:${envId}`)
    try {
      await fetch('/__aiops/login/logout', { method: 'POST', credentials: 'same-origin' })
    } catch {
      // 忽略退出抖动，直接跳转至目标环境登录页重新签发会话。
    }
    window.location.assign(`/signin?environment=${encodeURIComponent(envId)}`)
  }

  const saved = data?.drafts.find((item) => item.environment === selected)
  const live = data?.effective.find((item) => item.id === selected)
  const dirty = draft !== null && JSON.stringify(draft) !== original

  function select(catalogue: Catalogue, id: string) {
    const candidate = catalogue.drafts.find((item) => item.environment === id)
    const current = catalogue.effective.find((item) => item.id === id)
    const value = candidate?.draft ?? { ...empty(), ...current }
    setPlan(null)
    setConsumerSources([])
    setConsumerSource('')
    setOnboardInitial(false)
    setOnboardCaseRef('')
    setCaseRef('')
    setCapabilities(['consumer', 'order', 'offline'])
    setTasks([])
    setTaskError('')
    setTaskFilter('all')
    setExpandedTenants({})
    setLastSubmittedTaskId('')
    setExpiredPlanIds([])
    setOnboardLaunchingTenant('')
    taskViewRef.current += 1
    setTaskGeneration((v) => v + 1)
    setSelected(id)
    setDraft(value)
    setOriginal(JSON.stringify(value))
    setError('')
    setNotice('')
  }

  function navigate(action: () => void) {
    if (dirty) setPending(() => action)
    else action()
  }

  async function load(preferred: string) {
    setBusy(true)
    setOverviewBusy(false)
    setError('')
    const view = ++overviewViewRef.current
    try {
      const catalogue: Catalogue = await manage('environment-drafts', {})
      if (view !== overviewViewRef.current) return
      setData(catalogue)
      setOverview(catalogue.overview ?? null)
      setOverviewError('')
      const ids = new Set([
        ...catalogue.effective.map((item) => item.id),
        ...catalogue.drafts.map((item) => item.environment),
      ])
      const next = ids.has(preferred) ? preferred : (ids.values().next().value ?? '')
      select(catalogue, next)
      if (!next && catalogue.can_create) setActiveTab('config')
    } catch (e) {
      if (view !== overviewViewRef.current) return
      taskViewRef.current += 1
      setSelected('')
      setPlan(null)
      setTasks([])
      setTaskError('')
      setConsumerSources([])
      setConsumerSource('')
      setExpandedTenants({})
      setLastSubmittedTaskId('')
      setExpiredPlanIds([])
      setData(null)
      setOverview(null)
      setOverviewError('')
      setDraft(null)
      setOriginal('')
      setNotice('')
      setError(e instanceof Error ? e.message : '读取环境目录失败')
    } finally {
      if (view === overviewViewRef.current) setBusy(false)
    }
  }

  async function refreshOverview() {
    setOverviewBusy(true)
    setOverviewError('')
    const view = ++overviewViewRef.current
    try {
      const result: EnvironmentOverview = await manage('environment-overview', {})
      if (view !== overviewViewRef.current) return
      setOverview(result)
    } catch (e) {
      if (view !== overviewViewRef.current) return
      setOverview(null)
      setOverviewError(e instanceof Error ? e.message : '读取运行总览失败')
    } finally {
      if (view === overviewViewRef.current) setOverviewBusy(false)
    }
  }

  useEffect(() => {
    void load('')
  }, [])

  useEffect(() => {
    if (!dirty) return
    const beforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault()
    }
    const onLinkClick = (event: MouseEvent) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0)
        return
      const target = event.target instanceof Element ? event.target.closest('a[href]') : null
      if (!(target instanceof HTMLAnchorElement) || target.target === '_blank') return
      const next = new URL(target.href, window.location.href)
      if (next.origin !== window.location.origin) return
      if (
        next.pathname === window.location.pathname &&
        next.search === window.location.search &&
        next.hash === window.location.hash
      )
        return
      event.preventDefault()
      event.stopPropagation()
      setPending(() => () => window.location.assign(`${next.pathname}${next.search}${next.hash}`))
    }
    window.addEventListener('beforeunload', beforeUnload)
    document.addEventListener('click', onLinkClick, true)
    return () => {
      window.removeEventListener('beforeunload', beforeUnload)
      document.removeEventListener('click', onLinkClick, true)
    }
  }, [dirty])

  async function save() {
    if (!data || !draft || busy) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const result = await manage('environment-draft-save', {
        revision: saved?.revision ?? 0,
        registry_revision: data.registry_revision,
        draft,
      })
      // 使用保存回执更新版本；回读失败不能使下一次提交继续带旧版本。
      const row: SavedDraft = {
        environment: draft.id,
        revision: result.revision,
        draft,
        registry_changed: false,
      }
      setData({
        ...data,
        drafts: [...data.drafts.filter((item) => item.environment !== draft.id), row],
      })
      setPlan(null)
      setSelected(draft.id)
      setOriginal(JSON.stringify(draft))
      setNotice('草稿已保存，当前生效设置未改变。')
      setTaskGeneration((value) => value + 1)
      if (overview !== null) void refreshOverview()
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存未完成，请刷新核对')
    } finally {
      setBusy(false)
    }
  }

  async function preflight(readback = false) {
    if (!data || !saved || busy || dirty) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const result: Plan = await manage(
        'environment-plan',
        readback && plan
          ? { id: plan.id }
          : {
              environment: selected,
              revision: saved.revision,
              registry_revision: data.registry_revision,
            },
      )
      setPlan(result)
      if (result.state === 'expired') {
        setExpiredPlanIds((prev) => (prev.includes(result.id) ? prev : [...prev, result.id]))
      }
      if (!readback && activeTab === 'config') setActiveTab('onboard')
    } catch (e) {
      setPlan(null)
      setError(e instanceof Error ? e.message : '计划核对未完成')
    } finally {
      setBusy(false)
    }
  }

  async function siteTasks(payload: Record<string, unknown> = { environment: selected }) {
    setTaskError('')
    const view = taskViewRef.current
    try {
      const result = await manage('environment-task', payload)
      if (view !== taskViewRef.current) return
      if ('tasks' in result) setTasks(result.tasks)
      else if ('sources' in result) {
        const list = Array.isArray(result.sources) ? (result.sources as ConsumerSource[]) : []
        setConsumerSources(list)
        setConsumerSource((current) =>
          current || list[0]?.app_id || '',
        )
      } else {
        setLastSubmittedTaskId(result.id)
        const lifecycleResult = isLifecycleTask(result)
        const isActionableResult =
          ['queued', 'running', 'reconcile'].includes(result.state) ||
          isPublishReadyOnboard(result) ||
          isFullValidationReady(result)
        setTaskFilter((current) => {
          if (current === 'active' && !isActionableResult) return 'all'
          if (current === 'lifecycle' && !lifecycleResult) return 'all'
          if (current === 'single' && lifecycleResult) return 'all'
          return current
        })
        setTasks((current) => [result, ...current.filter((item) => item.id !== result.id)])
      }
    } catch (e) {
      if (view !== taskViewRef.current) return
      const isListLoad = 'environment' in payload && Object.keys(payload).length === 1
      if (isListLoad) setTasks([])
      setTaskError(e instanceof Error ? e.message : '任务读取未完成，请刷新核对')
    }
  }

  const sessionEnv =
    data?.session_environment || overview?.session_environment || overview?.control_environment || ''
  const selectedOverview = overview?.environments.find((item) => item.id === selected) ?? null
  const isScopedReadonly = Boolean(
    data &&
      !data.can_create &&
      data.effective.length === 1 &&
      sessionEnv &&
      sessionEnv === data.effective[0]?.id &&
      !selectedOverview?.is_control,
  )

  useEffect(() => {
    if (selected && !isScopedReadonly) void siteTasks({ environment: selected })
  }, [selected, taskGeneration, isScopedReadonly])

  async function oneClickOnboardTenant(tenantId: string) {
    if (!data || !saved || dirty || saved.registry_changed || onboardCaseInvalid || onboardLaunchingTenant) {
      return
    }
    const label = tenantNameOf(tenantId) || tenantId
    const confirmMsg = onboardInitial
      ? `确定为「${label}」执行一键开通（含首次空白服务器初始化）？系统将自动完成智能体、知识库与服务配置，不会自动对外开启正式流量。`
      : `确定为「${label}」执行一键开通？系统将自动完成智能体、知识库与环境配置下发，不会自动对外开启正式流量。`
    if (!confirmAction(confirmMsg)) return

    setOnboardLaunchingTenant(tenantId)
    setError('')
    setTaskError('')
    const view = taskViewRef.current
    try {
      // 始终向服务端按当前草稿与目录修订核验/续签计划（服务端对未过期同摘要计划幂等复用，
      // 避免客户端缓存超过 15 分钟或制品引用更新后触发死锁）。
      const activePlan: Plan = await manage('environment-plan', {
        environment: selected,
        revision: saved.revision,
        registry_revision: data.registry_revision,
      })
      if (view !== taskViewRef.current) return
      setPlan(activePlan)
      if (activePlan.state === 'expired') {
        setExpiredPlanIds((prev) =>
          prev.includes(activePlan.id) ? prev : [...prev, activePlan.id],
        )
        throw new Error('当前环境配置已变更，请刷新后重试一键开通')
      }

      const res = await manage('environment-task', { consumer_sources: true })
      if (view !== taskViewRef.current) return
      const sources: ConsumerSource[] = Array.isArray(res?.sources) ? res.sources : []
      setConsumerSources(sources)
      if (!sources.length) {
        throw new Error('未找到可用的客服模板，请先发布一个客服应用版本')
      }
      const chosenSource = consumerSource ? sources.find((s) => s.app_id === consumerSource) : sources[0]
      if (!chosenSource) {
        throw new Error('原客服模板已不可用，本次未提交。请在「开通选项」确认新的客服模板。')
      }
      setConsumerSource(chosenSource.app_id)
      const previousSource = consumerSources.find((s) => s.app_id === chosenSource.app_id)
      if (previousSource && previousSource.version_no !== chosenSource.version_no &&
          !confirmAction(`客服模板已从 v${previousSource.version_no} 更新到 v${chosenSource.version_no}，使用新版本继续开通？`)) return

      const payload: Record<string, unknown> = {
        onboard_plan: activePlan.id,
        tenant_id: tenantId,
        source_app_id: chosenSource.app_id,
        source_version: chosenSource.version_no,
      }
      if (onboardInitial) payload.initial_installation = true
      const trimmedCase = onboardCaseRef.trim()
      if (trimmedCase) {
        payload.case_ref = trimmedCase
        payload.capabilities = ['consumer', 'order', 'offline']
      }
      await siteTasks(payload)
    } catch (e) {
      if (view !== taskViewRef.current) return
      setTaskError(e instanceof Error ? e.message : '发起一键开通未完成，请稍后重试')
    } finally {
      if (view === taskViewRef.current) setOnboardLaunchingTenant('')
    }
  }

  const preparing = tasks.some(
    (item) =>
      [
        'tenant-onboard',
        'candidate-prepare',
        'site-install',
        'candidate-install',
        'candidate-register',
        'candidate-validate',
        'environment-publish',
      ].includes(item.action || '') && ['queued', 'running', 'reconcile'].includes(item.state),
  )

  useEffect(() => {
    if (!selected || !preparing || isScopedReadonly) return
    const timer = setInterval(() => void siteTasks({ environment: selected }), 5000)
    return () => clearInterval(timer)
  }, [selected, preparing, isScopedReadonly])

  const rows = data
    ? [
        ...data.effective,
        ...data.drafts
          .filter((item) => !data.effective.some((value) => value.id === item.environment))
          .map((item) => item.draft),
      ]
    : []
  const normalizedEnvQuery = envQuery.trim().toLowerCase()
  const filteredRows =
    rows.length > 4 && normalizedEnvQuery
      ? rows.filter(
          (row) =>
            row.id.toLowerCase().includes(normalizedEnvQuery) ||
            (row.name || '').toLowerCase().includes(normalizedEnvQuery),
        )
      : rows
  const totalTenantsCount = overview?.environments.reduce((sum, e) => sum + e.tenant_count, 0) ?? 0
  const enabledTenantsCount =
    overview?.environments.reduce((sum, e) => sum + e.enabled_tenant_count, 0) ?? 0

  const tenantNameOf = (tenantId?: string) => {
    if (!tenantId) return ''
    const found =
      selectedOverview?.tenants.find((t) => t.id === tenantId)?.name ||
      draft?.tenants.find((t) => t.id === tenantId)?.name
    return found ? `${found}（${tenantId}）` : tenantId
  }

  const hasValidPlan = Boolean(plan && !dirty && plan.state !== 'expired')
  const enabledTenantIds = new Set(
    selectedOverview
      ? selectedOverview.enabled
        ? selectedOverview.tenants
            .filter((tenant) => tenant.effective_enabled)
            .map((tenant) => tenant.id)
        : []
      : live?.enabled
        ? live.tenants.filter((tenant) => tenant.enabled).map((tenant) => tenant.id)
        : [],
  )

  // 按时间倒序（最新在前）逐租户判别待发布状态：
  // - 若该租户最新核心记录已是 activated 的 environment-publish，则视为已发布，不再计入待发布；
  // - 否则仅取最新一条 ready_to_publish 的 tenant-onboard 或三能力全通的 candidate-validate，
  //   作为租户级待发布代表：hero 单一引导、「进行中/待发布」筛选与开通卡便捷按钮按租户去重、
  //   发布后自动退出筛选。验证任务卡自身的发布按钮不按此去重——服务端按所选验证的
  //   证据链（case_ref/验证任务号）发布，旧验证与新验证不等价，凡就绪验证均保留发布动作。
  const pendingPublishOnboardIds = new Set<string>()
  const pendingPublishValidateIds = new Set<string>()
  const settledTenants = new Set<string>()
  for (const item of tasks) {
    const key = item.tenant_id || '__default__'
    if (settledTenants.has(key)) continue
    if (
      item.action === 'environment-publish' &&
      item.state === 'observed' &&
      Boolean(item.result.activated)
    ) {
      settledTenants.add(key)
      continue
    }
    if (isPublishReadyOnboard(item) && Boolean(item.result.validation_task_id)) {
      pendingPublishOnboardIds.add(item.id)
      settledTenants.add(key)
      continue
    }
    if (isFullValidationReady(item)) {
      pendingPublishValidateIds.add(item.id)
      settledTenants.add(key)
    }
  }

  const readyToPublishOnboard = tasks.find((item) => pendingPublishOnboardIds.has(item.id))
  const readyToPublishValidate = tasks.find((item) => pendingPublishValidateIds.has(item.id))
  const hasPendingPublish = pendingPublishOnboardIds.size > 0 || pendingPublishValidateIds.size > 0
  const hasReadyOnboard =
    hasPendingPublish ||
    tasks.some((item) => isPublishReadyOnboard(item) || isFullValidationReady(item))
  const isActionableTask = (item: SiteTask) =>
    ['queued', 'running', 'reconcile'].includes(item.state) ||
    pendingPublishOnboardIds.has(item.id) ||
    pendingPublishValidateIds.has(item.id) ||
    (isPublishReadyOnboard(item) && !item.result.validation_task_id)

  const hasActivated =
    !hasPendingPublish &&
    (tasks.some(
      (item) =>
        item.action === 'environment-publish' &&
        item.state === 'observed' &&
        Boolean(item.result.activated),
    ) ||
      enabledTenantIds.size > 0)
  const draftReady = Boolean(saved) && !dirty && !saved?.registry_changed
  const onboardCaseInvalid = Boolean(onboardCaseRef) && !/^[\w-]{1,64}$/.test(onboardCaseRef)

  const hasDisabledTenant = Boolean(
    draft && draft.tenants.some((tenant) => !enabledTenantIds.has(tenant.id)),
  )

  useEffect(() => {
    if (
      !selected ||
      isScopedReadonly ||
      !draftReady ||
      !hasDisabledTenant ||
      consumerSources.length > 0
    ) {
      return
    }
    let cancelled = false
    void manage('environment-task', { consumer_sources: true })
      .then((res) => {
        if (cancelled || !res || !Array.isArray(res.sources)) return
        const list = res.sources as ConsumerSource[]
        setConsumerSources(list)
        setConsumerSource((current) =>
          current || list[0]?.app_id || '',
        )
      })
      .catch(() => {
        // 静默忽略后台模板预加载失败，点击「一键开通」时会显式重试并给出清晰提示。
      })
    return () => {
      cancelled = true
    }
  }, [selected, isScopedReadonly, draftReady, hasDisabledTenant, consumerSources.length])

  const activeTasksCount = tasks.filter(isActionableTask).length
  const lifecycleTasksCount = tasks.filter((item) => isLifecycleTask(item)).length
  const singleTasksCount = tasks.length - lifecycleTasksCount

  // 首屏「开通与租户」保留全部进行中、全部待发布、刚刚手动提交的任务 + 最近 2 条核心开通/发布记录
  const focusedLifecycleTasks = (() => {
    const priority = tasks.filter(
      (item) =>
        ['queued', 'running', 'reconcile'].includes(item.state) ||
        pendingPublishOnboardIds.has(item.id) ||
        item.id === lastSubmittedTaskId,
    )
    const priorityIds = new Set(priority.map((item) => item.id))
    const recent = tasks
      .filter((item) => isLifecycleTask(item) && !priorityIds.has(item.id))
      .slice(0, 2)
    return [...priority, ...recent]
  })()

  const visibleOpsTasks = tasks.filter((item) => {
    if (taskFilter === 'active') return isActionableTask(item)
    if (taskFilter === 'lifecycle') return isLifecycleTask(item)
    if (taskFilter === 'single') return !isLifecycleTask(item)
    return true
  })

  return (
    <section aria-label="环境与租户管理" className="h-full overflow-y-auto bg-background-body">
      <AlertDialog
        open={pending !== null}
        onOpenChange={(open) => {
          if (!open) setPending(null)
        }}
      >
        <AlertDialogContent>
          <div className="p-6">
            <AlertDialogTitle>放弃未保存修改？</AlertDialogTitle>
            <AlertDialogDescription>
              继续后将重新读取所选环境，当前输入不会保存。
            </AlertDialogDescription>
          </div>
          <AlertDialogActions>
            <AlertDialogCancelButton>继续编辑</AlertDialogCancelButton>
            <AlertDialogConfirmButton
              onClick={() => {
                pending?.()
                setPending(null)
              }}
            >
              放弃并继续
            </AlertDialogConfirmButton>
          </AlertDialogActions>
        </AlertDialogContent>
      </AlertDialog>

      <div className="mx-auto max-w-[1360px] space-y-5 px-4 py-5 sm:px-6">
        {/* 顶部工作台横幅与全局概览指标 */}
        <LiquidGlassSurface
          as="header"
          variant="hero"
          refract
          interactive
          className="rounded-2xl px-5 py-4 sm:px-6"
        >
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="flex items-center gap-3.5">
              <div
                aria-hidden="true"
                className="aiops-glass-pill flex size-11 shrink-0 items-center justify-center rounded-2xl text-text-accent"
              >
                <span className="i-ri-server-line size-5" />
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2.5">
                  <h1 className="system-xl-semibold text-text-primary">环境与租户</h1>
                  {overview && (
                    <span className="aiops-glass-pill inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 system-xs-medium text-text-secondary">
                      <span
                        aria-hidden="true"
                        className="i-ri-git-branch-line size-3 text-text-accent"
                      />
                      <span>目录 R{overview.registry_revision}</span>
                    </span>
                  )}
                </div>
                <p className="mt-0.5 system-xs-regular text-text-tertiary">
                  管理客户业务环境与租户，支持一键开通智能体服务与版本升级
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="secondary"
                className="aiops-glass-pill-btn"
                disabled={busy}
                onClick={() => {
                  navigate(() => {
                    void load(selected)
                  })
                }}
              >
                <span
                  aria-hidden="true"
                  className={`mr-1.5 i-ri-refresh-line size-3.5 ${busy ? 'animate-spin' : ''}`}
                />
                刷新目录
              </Button>
              {data?.can_create && (
                <Button
                  variant="primary"
                  className="rounded-full!"
                  disabled={busy}
                  onClick={() => {
                    navigate(() => {
                      select(data, '')
                      setActiveTab('config')
                    })
                  }}
                >
                  <span aria-hidden="true" className="mr-1 i-ri-add-line size-4" />
                  新增环境
                </Button>
              )}
            </div>
          </div>

          {overview && (
            <div className="mt-4 grid gap-3 border-t border-divider-subtle pt-3.5 sm:grid-cols-3">
              <div className="aiops-glass-card flex items-center justify-between rounded-xl px-3.5 py-2.5">
                <div className="flex items-center gap-2.5">
                  <span
                    aria-hidden="true"
                    className="flex size-8 items-center justify-center rounded-lg bg-components-icon-bg-blue-soft text-text-accent"
                  >
                    <span className="i-ri-server-line size-4" />
                  </span>
                  <div>
                    <div className="text-[11px] text-text-tertiary">已纳管环境</div>
                    <div className="system-sm-semibold text-text-primary tabular-nums">
                      {overview.environments.length} 个环境
                    </div>
                  </div>
                </div>
                <span className="rounded-full bg-components-badge-bg-green-soft px-2 py-0.5 text-[11px] font-medium text-text-success tabular-nums">
                  {overview.environments.filter((e) => e.status === 'active').length} 启用中
                </span>
              </div>

              <div className="aiops-glass-card flex items-center justify-between gap-3 rounded-xl px-3.5 py-2.5">
                <div className="flex items-center gap-2.5">
                  <span
                    aria-hidden="true"
                    className="flex size-8 items-center justify-center rounded-lg bg-components-icon-bg-green-soft text-text-success"
                  >
                    <span className="i-ri-group-2-line size-4" />
                  </span>
                  <div>
                    <div className="text-[11px] text-text-tertiary">租户准入覆盖</div>
                    <div className="system-sm-semibold whitespace-nowrap text-text-primary tabular-nums">
                      {enabledTenantsCount} / {totalTenantsCount} 租户已启用
                    </div>
                  </div>
                </div>
                <div className="hidden w-14 shrink-0 md:block">
                  <div className="h-1.5 overflow-hidden rounded-full bg-components-progress-bar-bg">
                    <div
                      className="h-full rounded-full bg-state-success-solid transition-all"
                      style={{
                        width: `${totalTenantsCount > 0 ? Math.round((enabledTenantsCount / totalTenantsCount) * 100) : 0}%`,
                      }}
                    />
                  </div>
                </div>
              </div>

              <div className="aiops-glass-card flex items-center justify-between rounded-xl px-3.5 py-2.5">
                <div className="flex items-center gap-2.5">
                  <span
                    aria-hidden="true"
                    className="flex size-8 items-center justify-center rounded-lg bg-components-icon-bg-indigo-soft text-text-accent"
                  >
                    <span className="i-ri-shield-check-line size-4" />
                  </span>
                  <div>
                    <div className="text-[11px] text-text-tertiary">控制面与目录修订</div>
                    <div className="system-sm-semibold text-text-primary tabular-nums">
                      R{overview.registry_revision}
                      {overview.control_version ? ` · v${overview.control_version}` : ''}
                    </div>
                  </div>
                </div>
                <span className="text-[11px] text-text-tertiary">只读诊断</span>
              </div>
            </div>
          )}
        </LiquidGlassSurface>

        {/* 全局反馈条 */}
        {error && (
          <div className="flex items-center gap-2.5 rounded-xl border border-state-destructive-border bg-state-destructive-hover px-4 py-3 shadow-2xs">
            <span
              aria-hidden="true"
              className="i-ri-error-warning-fill size-4 shrink-0 text-text-destructive"
            />
            <p role="alert" className="system-sm-medium text-text-destructive">
              {error}
            </p>
          </div>
        )}
        {notice && (
          <div className="flex items-center justify-between gap-2.5 rounded-xl border border-state-success-active/60 bg-state-success-hover px-4 py-3 shadow-2xs">
            <div className="flex items-center gap-2.5">
              <span
                aria-hidden="true"
                className="i-ri-checkbox-circle-fill size-4 shrink-0 text-text-success"
              />
              <p role="status" className="system-sm-medium text-text-success">
                {notice}
              </p>
            </div>
            <button
              type="button"
              aria-label="关闭提示"
              onClick={() => setNotice('')}
              className="cursor-pointer rounded-md p-1 text-text-success/75 transition-colors hover:bg-components-panel-bg/60 hover:text-text-success"
            >
              <span aria-hidden="true" className="i-ri-close-line size-4" />
            </button>
          </div>
        )}
        {!data && !error && (
          <div className="aiops-glass-elevated space-y-4 rounded-2xl p-6">
            <div className="flex items-center gap-3">
              <span
                aria-hidden="true"
                className="i-ri-loader-2-line size-5 animate-spin text-text-accent"
              />
              <p role="status" className="system-sm-medium text-text-secondary">
                正在读取环境目录…
              </p>
            </div>
            <div className="grid gap-4 lg:grid-cols-[15rem_minmax(0,1fr)]">
              <div className="space-y-2">
                <div className="h-14 animate-pulse rounded-xl bg-background-section-burn" />
                <div className="h-14 animate-pulse rounded-xl bg-background-section-burn/70" />
              </div>
              <div className="h-32 animate-pulse rounded-xl bg-background-section-burn/60" />
            </div>
          </div>
        )}
        {data && overviewError && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-state-destructive-border bg-state-destructive-hover px-4 py-3">
            <div className="flex items-center gap-2">
              <span
                aria-hidden="true"
                className="i-ri-error-warning-line size-4 shrink-0 text-text-destructive"
              />
              <p role="alert" className="system-sm-medium text-text-destructive">
                {overviewError}
              </p>
            </div>
            {!overview && (
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={busy || overviewBusy}
                onClick={() => void refreshOverview()}
              >
                重试读取运行状态
              </Button>
            )}
          </div>
        )}

        {/* 主体双栏：精致左侧环境栏 + 层次分明的右侧工作台 */}
        {data && draft && (
          <div className="grid items-start gap-6 lg:grid-cols-[16.5rem_minmax(0,1fr)]">
            {/* 左侧业务环境列表 */}
            <LiquidGlassSurface
              as="aside"
              variant="rail"
              className="rounded-2xl p-3 lg:sticky lg:top-4"
            >
              <div className="mb-2.5 flex items-center justify-between px-1.5">
                <span className="system-xs-semibold text-text-secondary">
                  业务环境（{rows.length}）
                </span>
                {rows.length > 0 && (
                  <span className="rounded-full bg-background-section-burn px-2 py-0.5 text-[11px] text-text-tertiary tabular-nums">
                    {rows.filter((r) => r.enabled).length} 已启用
                  </span>
                )}
              </div>

              {rows.length > 4 && (
                <div className="relative mb-2.5">
                  <span
                    aria-hidden="true"
                    className="pointer-events-none absolute top-1/2 left-2.5 i-ri-search-line size-3.5 -translate-y-1/2 text-text-tertiary"
                  />
                  <input
                    type="search"
                    aria-label="筛选业务环境"
                    placeholder="搜索环境名称或编号…"
                    value={envQuery}
                    onChange={(event) => setEnvQuery(event.target.value)}
                    className="h-8 w-full rounded-lg border border-divider-subtle bg-background-section-burn/70 pr-7 pl-8 system-xs-regular text-text-primary placeholder:text-text-quaternary focus:border-state-accent-solid focus:bg-components-panel-bg focus:outline-hidden"
                  />
                  {envQuery && (
                    <button
                      type="button"
                      aria-label="清空环境筛选"
                      onClick={() => setEnvQuery('')}
                      className="absolute top-1/2 right-2 -translate-y-1/2 cursor-pointer text-text-tertiary hover:text-text-primary"
                    >
                      <span aria-hidden="true" className="i-ri-close-line size-3.5" />
                    </button>
                  )}
                </div>
              )}

              <nav aria-label="业务环境列表" className="grid gap-1.5 sm:grid-cols-2 lg:grid-cols-1">
                {filteredRows.map((row) => {
                  const envSummary = overview?.environments.find((item) => item.id === row.id)
                  const active = selected === row.id
                  const status = envSummary?.status ?? (row.enabled ? 'active' : 'disabled')
                  const totalT = envSummary?.tenant_count ?? row.tenants.length
                  const enabledT = envSummary?.enabled_tenant_count ?? 0
                  const ratio = totalT > 0 ? Math.round((enabledT / totalT) * 100) : 0
                  return (
                    <div
                      key={row.id}
                      className={`relative overflow-hidden rounded-xl border transition-all ${
                        active
                          ? 'aiops-glass-pill border-state-accent-solid/60 bg-state-accent-hover/70 shadow-sm'
                          : 'border-transparent hover:border-divider-subtle hover:bg-background-section-burn/55'
                      }`}
                    >
                      {active && (
                        <span
                          aria-hidden="true"
                          className="absolute inset-y-2 left-0 w-1 rounded-r-full bg-state-accent-solid"
                        />
                      )}
                      <button
                        type="button"
                        disabled={busy}
                        aria-label={`${row.name}（${row.id}）`}
                        aria-current={active ? 'true' : undefined}
                        onClick={() => {
                          navigate(() => select(data, row.id))
                        }}
                        className="w-full cursor-pointer px-3 py-2.5 text-left disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span
                            className={`truncate system-sm-semibold ${
                              active ? 'text-text-accent' : 'text-text-primary'
                            }`}
                          >
                            {row.name}（{row.id}）
                          </span>
                          {envSummary?.is_control && (
                            <span className="shrink-0 rounded bg-components-badge-bg-blue-light-soft px-1.5 py-0.5 text-[10px] font-medium text-text-accent">
                              控制面
                            </span>
                          )}
                        </div>
                        <div className="mt-1.5 flex items-center justify-between gap-2 text-[11px] text-text-tertiary">
                          <span className="inline-flex items-center gap-1.5">
                            <StatusDot status={badgeToneStyles[envTone(status)].dot} size="small" />
                            <span>{environmentStatusLabels[status] || status}</span>
                          </span>
                          <span className="tabular-nums">
                            {envSummary
                              ? `${enabledT}/${totalT} 租户`
                              : `${row.tenants.length} 租户`}
                          </span>
                        </div>
                        {totalT > 0 && envSummary && (
                          <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-components-progress-bar-bg">
                            <div
                              className={`h-full rounded-full transition-all ${
                                active ? 'bg-state-accent-solid' : 'bg-state-success-solid/75'
                              }`}
                              style={{ width: `${ratio}%` }}
                            />
                          </div>
                        )}
                      </button>
                    </div>
                  )
                })}
                {!rows.length && (
                  <p className="col-span-full px-3 py-6 text-center system-xs-regular text-text-tertiary">
                    尚未登记环境
                  </p>
                )}
                {rows.length > 0 && filteredRows.length === 0 && (
                  <p className="col-span-full px-3 py-5 text-center system-xs-regular text-text-tertiary">
                    无匹配环境
                  </p>
                )}
              </nav>
            </LiquidGlassSurface>

            {/* 右侧主工作台 */}
            <div className="min-w-0 space-y-5">
              {/* 工作区顶栏 + 4 个主 Tab */}
              <LiquidGlassSurface variant="elevated" className="overflow-hidden rounded-2xl">
                <div className="bg-linear-to-b from-components-panel-gradient-1/25 to-transparent px-5 pt-5 pb-4 sm:px-6">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="system-xl-semibold text-text-primary">
                          {selected
                            ? `${draft.name || selected}（${selected}）`
                            : data.can_create
                              ? '新建业务环境'
                              : '暂无已分配环境'}
                        </h2>
                        {selectedOverview && (
                          <StatusPill tone={envTone(selectedOverview.status)}>
                            {environmentStatusLabels[selectedOverview.status] ||
                              selectedOverview.status}
                          </StatusPill>
                        )}
                        {selectedOverview?.is_control && (
                          <StatusPill tone="info" dot={false}>
                            控制环境
                          </StatusPill>
                        )}
                        {dirty && <StatusPill tone="warning">未保存修改</StatusPill>}
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="inline-flex items-center gap-1.5 rounded-md bg-background-section-burn/80 px-2.5 py-1 system-xs-regular text-text-secondary">
                          <span
                            aria-hidden="true"
                            className="i-ri-team-line size-3.5 text-text-tertiary"
                          />
                          <span>
                            {selectedOverview
                              ? `${selectedOverview.enabled_tenant_count} / ${selectedOverview.tenant_count} 个租户已启用`
                              : live
                                ? `${live.tenants.filter((t) => t.enabled).length} / ${live.tenants.length} 个租户已启用`
                                : `${draft.tenants.length} 个租户待配置`}
                          </span>
                        </span>
                        {live && (
                          <span className="inline-flex items-center gap-1.5 rounded-md bg-background-section-burn/80 px-2.5 py-1 system-xs-regular text-text-secondary">
                            <span
                              aria-hidden="true"
                              className="i-ri-shield-check-line size-3.5 text-text-tertiary"
                            />
                            <span>
                              {live.enabled ? '入口准入已开放' : '入口尚未对外开放'}
                            </span>
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {preparing && (
                        <span className="inline-flex items-center gap-1.5 rounded-full border border-divider-accent/50 bg-components-badge-bg-blue-light-soft px-3 py-1 system-xs-medium text-text-accent">
                          <span className="size-2 animate-pulse rounded-full bg-state-accent-solid" />
                          后台执行中 · 自动同步
                        </span>
                      )}
                      {!isScopedReadonly && (
                        <Button
                          type="button"
                          variant={showWizard ? 'secondary' : 'primary'}
                          size="small"
                          onClick={() => setShowWizard((v) => !v)}
                        >
                          <span
                            aria-hidden="true"
                            className={`mr-1.5 size-3.5 ${showWizard ? 'i-ri-close-line' : 'i-ri-magic-line'}`}
                          />
                          {showWizard ? '关闭自助向导' : '5 步自助开通向导'}
                        </Button>
                      )}
                    </div>
                  </div>

                  {saved?.registry_changed && (
                    <div className="mt-3.5 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-state-warning-active/40 bg-components-badge-bg-orange-soft px-3.5 py-2.5">
                      <span className="flex items-center gap-2 system-xs-medium text-text-warning">
                        <StatusDot status="warning" size="small" />
                        生效目录已变化，请前往「连接配置」核对并重新保存草稿。
                      </span>
                      {activeTab !== 'config' && (
                        <Button
                          type="button"
                          variant="ghost"
                          size="small"
                          onClick={() => setActiveTab('config')}
                        >
                          去核对
                        </Button>
                      )}
                    </div>
                  )}
                </div>

                {/* 主 Tab（客户环境只读视图仅显示本环境租户总览） */}
                <div
                  role="tablist"
                  aria-label="工作区视图切换"
                  className="flex flex-wrap gap-6 border-t border-divider-subtle px-5 pt-1 sm:px-6"
                >
                  {(
                    (isScopedReadonly
                      ? [
                          [
                            'onboard',
                            '本环境租户',
                            'i-ri-team-line',
                            '',
                            false,
                          ],
                        ]
                      : [
                          [
                            'onboard',
                            '开通与租户',
                            'i-ri-rocket-line',
                            activeTasksCount > 0 ? String(activeTasksCount) : '',
                            false,
                          ],
                          ['releases', '版本与发版', 'i-ri-git-branch-line', '', false],
                          [
                            'config',
                            '连接配置',
                            'i-ri-settings-3-line',
                            '',
                            dirty || Boolean(saved?.registry_changed),
                          ],
                          [
                            'ops',
                            '运行与排查',
                            'i-ri-pulse-line',
                            tasks.length > 0 ? String(tasks.length) : '',
                            false,
                          ],
                        ]) as readonly (readonly [WorkspaceTab, string, string, string, boolean])[]
                  ).map(([tab, label, iconClass, badge, warnDot], idx, list) => {
                    const isCurrent = !showWizard && activeTab === tab
                    return (
                      <button
                        key={tab}
                        id={`aiops-tab-${tab}`}
                        type="button"
                        role="tab"
                        aria-selected={isCurrent}
                        aria-controls={`aiops-panel-${tab}`}
                        tabIndex={isCurrent || (showWizard && idx === 0) ? 0 : -1}
                        onClick={() => {
                          setShowWizard(false)
                          setActiveTab(tab)
                        }}
                        onKeyDown={(event) => {
                          if (event.key === 'ArrowRight') {
                            event.preventDefault()
                            const next = list[(idx + 1) % list.length]?.[0]
                            if (next) {
                              setShowWizard(false)
                              setActiveTab(next)
                            }
                          } else if (event.key === 'ArrowLeft') {
                            event.preventDefault()
                            const prev = list[(idx - 1 + list.length) % list.length]?.[0]
                            if (prev) {
                              setShowWizard(false)
                              setActiveTab(prev)
                            }
                          }
                        }}
                        className={`relative inline-flex cursor-pointer items-center gap-2 py-3 system-sm-medium transition-colors ${
                          isCurrent
                            ? 'text-text-accent'
                            : 'text-text-tertiary hover:text-text-primary'
                        }`}
                      >
                        <span aria-hidden="true" className={`${iconClass} size-4`} />
                        <span>{label}</span>
                        {badge && (
                          <span
                            className={`rounded-full px-1.5 py-0.5 text-[11px] font-medium tabular-nums ${
                              isCurrent
                                ? 'bg-state-accent-hover text-text-accent'
                                : 'bg-background-section-burn text-text-tertiary'
                            }`}
                          >
                            {badge}
                          </span>
                        )}
                        {warnDot && <StatusDot status="warning" size="small" />}
                        {isCurrent && (
                          <span
                            aria-hidden="true"
                            className="absolute inset-x-0 bottom-0 h-[2.5px] rounded-t-full bg-state-accent-solid shadow-[0_0_12px_var(--aiops-glass-edge-glow)]"
                          />
                        )}
                      </button>
                    )
                  })}
                </div>
              </LiquidGlassSurface>

              {showWizard && (
                <OnboardingWizard
                  initialEnvironment={draft?.id || selected || ''}
                  initialName={draft?.name || ''}
                  initialApiDomain={
                    draft?.company_gateway_url
                      ? draft.company_gateway_url.replace(/^https?:\/\//, '')
                      : ''
                  }
                  onClose={() => setShowWizard(false)}
                  onOpenAdvancedConfig={() => {
                    setShowWizard(false)
                    setActiveTab('config')
                  }}
                  onOpenLegacyOnboard={() => {
                    setShowWizard(false)
                    setActiveTab('onboard')
                  }}
                />
              )}

              {/* ================================================================= */}
              {/* TAB 1: 开通与租户（默认首屏 —— 极简、单焦点、一眼知道怎么下手）      */}
              {/* ================================================================= */}
              {!showWizard && activeTab === 'onboard' && (
                <EnvironmentOnboardTab
                  canOpenRawContainer={canOpenRawContainer}
                  selected={selected}
                  sessionEnv={sessionEnv}
                  isScopedReadonly={isScopedReadonly}
                  canCreate={data.can_create}
                  busy={busy}
                  dirty={dirty}
                  draftReady={draftReady}
                  overviewBusy={overviewBusy}
                  workspaceBusyKey={workspaceBusyKey}
                  draft={draft}
                  saved={saved}
                  selectedOverview={selectedOverview}
                  plan={plan}
                  expiredPlanIds={expiredPlanIds}
                  hasValidPlan={hasValidPlan}
                  hasReadyOnboard={hasReadyOnboard}
                  hasActivated={hasActivated}
                  readyToPublishOnboard={readyToPublishOnboard}
                  readyToPublishValidate={readyToPublishValidate}
                  pendingPublishOnboardIds={pendingPublishOnboardIds}
                  tasks={tasks}
                  focusedLifecycleTasks={focusedLifecycleTasks}
                  taskError={taskError}
                  consumerSources={consumerSources}
                  consumerSource={consumerSource}
                  onboardCaseRef={onboardCaseRef}
                  onboardCaseInvalid={onboardCaseInvalid}
                  onboardInitial={onboardInitial}
                  onboardLaunchingTenant={onboardLaunchingTenant}
                  expandedTenants={expandedTenants}
                  tenantNameOf={tenantNameOf}
                  onOneClickOnboard={(tenantId) => void oneClickOnboardTenant(tenantId)}
                  onOpenWizard={() => setShowWizard(true)}
                  onPreflight={(readback) => void preflight(readback)}
                  onGoToTab={setActiveTab}
                  onRefreshOverview={() => void refreshOverview()}
                  onSiteTasks={(payload) => void siteTasks(payload)}
                  onConsumerSourceChange={setConsumerSource}
                  onOnboardCaseRefChange={setOnboardCaseRef}
                  onOnboardInitialChange={setOnboardInitial}
                  onToggleTenantExpanded={(tenantId) =>
                    setExpandedTenants((prev) => ({
                      ...prev,
                      [tenantId]: !prev[tenantId],
                    }))
                  }
                  onOpenStudio={onOpenStudio}
                  onOpenTenantWorkspace={(workspaceId, knowledge) =>
                    void openTenantWorkspace(workspaceId, knowledge)
                  }
                  onSwitchEnvironmentLogin={(envId) => void switchEnvironmentLogin(envId)}
                />
              )}

              {/* ================================================================= */}
              {/* TAB: 版本与发版（Day-2 已上线客户机无损升级、入口同步与安全回滚）   */}
              {/* ================================================================= */}
              {!showWizard && activeTab === 'releases' && selected && (
                <EnvironmentReleasesPanel
                  environment={selected}
                  environmentName={draft?.name || selected}
                  isControl={Boolean(selectedOverview?.is_control || selected === '41')}
                  onOpenWizard={() => setShowWizard(true)}
                />
              )}

              {/* ================================================================= */}
              {/* TAB 2: 连接配置（专注表单编辑，仅此处包裹 <form onSubmit>）          */}
              {/* ================================================================= */}
              {!showWizard && activeTab === 'config' && (
                <EnvironmentConfigTab
                  selected={selected}
                  canCreate={data.can_create}
                  busy={busy}
                  dirty={dirty}
                  draft={draft}
                  original={original}
                  saved={saved}
                  live={live}
                  onDraftChange={setDraft}
                  onResetDraft={() => {
                    try {
                      setDraft(JSON.parse(original) as Draft)
                      setError('')
                    } catch {
                      // 忽略非法 JSON
                    }
                  }}
                  onSave={() => void save()}
                  onPreflight={() => void preflight()}
                />
              )}

              {/* ================================================================= */}
              {/* TAB 3: 运行与排查（节点工具、全环境对比、全量任务历史与单步排障）      */}
              {/* ================================================================= */}
              {!showWizard && activeTab === 'ops' && (
                <EnvironmentOpsTab
                  selected={selected}
                  canCreate={data.can_create}
                  busy={busy}
                  dirty={dirty}
                  draftReady={draftReady}
                  overviewBusy={overviewBusy}
                  overview={overview}
                  selectedOverview={selectedOverview}
                  saved={saved}
                  plan={plan}
                  expiredPlanIds={expiredPlanIds}
                  tasks={tasks}
                  visibleOpsTasks={visibleOpsTasks}
                  taskFilter={taskFilter}
                  taskError={taskError}
                  activeTasksCount={activeTasksCount}
                  lifecycleTasksCount={lifecycleTasksCount}
                  singleTasksCount={singleTasksCount}
                  caseRef={caseRef}
                  capabilities={capabilities}
                  consumerSources={consumerSources}
                  consumerSource={consumerSource}
                  onGoToConfig={() => setActiveTab('config')}
                  onRefreshOverview={() => void refreshOverview()}
                  onSelectEnvironment={(envId) => {
                    navigate(() => {
                      if (rows.some((r) => r.id === envId)) select(data, envId)
                      else void load(envId)
                    })
                  }}
                  onPreflight={() => void preflight()}
                  onTaskFilterChange={setTaskFilter}
                  onSiteTasks={(payload) => void siteTasks(payload)}
                  onCaseRefChange={setCaseRef}
                  onCapabilitiesChange={setCapabilities}
                  onConsumerSourceChange={setConsumerSource}
                />
              )}
            </div>
          </div>
        )}
      </div>
    </section>
  )
}
