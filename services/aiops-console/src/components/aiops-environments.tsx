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
import { Chip } from './ui/chip'
import { StatusDot } from './ui/status-dot'
import { Surface } from './ui/surface'
import { TabButton, TabsList } from './ui/tabs'
import { useEffect, useRef, useState } from 'react'
import { manage, ManagementHttpError, messages } from '../lib/manage'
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
  const [taskListError, setTaskListError] = useState('')
  const [taskError, setTaskError] = useState('')
  const taskViewRef = useRef(0)
  const [taskGeneration, setTaskGeneration] = useState(0)
  const [pending, setPending] = useState<(() => void) | null>(null)
  const [activeTab, setActiveTab] = useState<WorkspaceTab>('onboard')
  const [taskFilter, setTaskFilter] = useState<TaskFilter>('all')
  const [expandedTenants, setExpandedTenants] = useState<Record<string, boolean>>({})
  const [tasksLoaded, setTasksLoaded] = useState(false)
  const [errorTenant, setErrorTenant] = useState('')
  const taskListVersion = useRef(0)
  const accessRecheck = useRef('')
  const publicationStates = useRef(new Map<string, string>())
  const [expiredPlanIds, setExpiredPlanIds] = useState<string[]>([])
  const [showWizard, setShowWizard] = useState(false)
  const [wizardStrictTarget, setWizardStrictTarget] = useState(false)
  const [showEnvironmentActions, setShowEnvironmentActions] = useState(false)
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
    setShowWizard(false)
    setWizardStrictTarget(false)
    setConsumerSources([])
    setConsumerSource('')
    setOnboardInitial(false)
    setOnboardCaseRef('')
    setCaseRef('')
    setCapabilities(['consumer', 'order', 'offline'])
    setTasks([])
    setTaskError('')
    setTaskListError('')
    publicationStates.current.clear()
    setTaskFilter('all')
    setExpandedTenants({})
    setTasksLoaded(false)
    setErrorTenant('')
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

  function clearDirectory() {
    taskViewRef.current += 1
    setSelected('')
    setPlan(null)
    setTasks([])
    setTaskError('')
    setConsumerSources([])
    setConsumerSource('')
    setExpandedTenants({})
    setTasksLoaded(false)
    setErrorTenant('')
    setExpiredPlanIds([])
    setData(null)
    setOverview(null)
    setOverviewError('')
    setDraft(null)
    setOriginal('')
    setNotice('')
    setCaseRef('')
    setOnboardCaseRef('')
    setPending(null)
    setShowWizard(false)
    setTaskListError('')
    setOverviewBusy(false)
    setActiveTab('onboard')
  }

  function recheckDeniedDirectory(message: string) {
    clearDirectory()
    overviewViewRef.current += 1
    // 目录重读后同一环境仍拒绝任务列表时，等人工刷新，不循环重试。
    if (accessRecheck.current === selected) {
      setBusy(false)
      setError(message)
    } else {
      accessRecheck.current = selected
      void load(selected)
    }
  }

  async function load(preferred: string) {
    taskViewRef.current += 1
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
      clearDirectory()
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
      if (e instanceof ManagementHttpError && e.status === 403) {
        recheckDeniedDirectory(e.message)
        return
      }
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
    const view = taskViewRef.current
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const result = await manage('environment-draft-save', {
        revision: saved?.revision ?? 0,
        registry_revision: data.registry_revision,
        draft,
      })
      if (view !== taskViewRef.current) return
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
      if (view !== taskViewRef.current) return
      setError(e instanceof Error ? e.message : '保存未完成，请刷新核对')
    } finally {
      if (view === taskViewRef.current) setBusy(false)
    }
  }

  async function preflight(readback = false) {
    if (!data || !saved || busy || dirty) return
    const view = taskViewRef.current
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
      if (view !== taskViewRef.current) return
      setPlan(result)
      if (result.state === 'expired') {
        setExpiredPlanIds((prev) => (prev.includes(result.id) ? prev : [...prev, result.id]))
      }
      if (!readback && activeTab === 'config') setActiveTab('onboard')
    } catch (e) {
      if (view !== taskViewRef.current) return
      setPlan(null)
      setError(e instanceof Error ? e.message : '计划核对未完成')
    } finally {
      if (view === taskViewRef.current) setBusy(false)
    }
  }

  function observePublications(receipts: SiteTask[], submitted = false) {
    let transitioned = false
    for (const item of receipts) {
      if (item.action !== 'environment-publish') continue
      const before = publicationStates.current.get(item.id)
      const current = `${item.state}:${item.result.phase || ''}`
      publicationStates.current.set(item.id, current)
      if (
        (before !== undefined || submitted) &&
        before !== current &&
        ['observed', 'cancelled', 'blocked', 'expired'].includes(item.state)
      )
        transitioned = true
    }
    // 发布与恢复的回执只触发重读；实际准入以目录为准。
    if (transitioned) void refreshOverview()
  }

  async function siteTasks(
    payload: Record<string, unknown> = { environment: selected },
    tenantId = '',
  ) {
    const list = 'environment' in payload && Object.keys(payload).length === 1
    const sequence = list ? ++taskListVersion.current : 0
    const view = taskViewRef.current
    try {
      const result = await manage('environment-task', payload)
      if (view !== taskViewRef.current) return
      if (list && sequence !== taskListVersion.current) return
      if ('tasks' in result) {
        accessRecheck.current = ''
        observePublications(result.tasks)
        setTasks(result.tasks)
        setTasksLoaded(true)
        setTaskListError('')
      } else if ('sources' in result) {
        const list = Array.isArray(result.sources) ? (result.sources as ConsumerSource[]) : []
        setConsumerSources(list)
        setConsumerSource((current) => current || list[0]?.app_id || '')
      } else {
        observePublications(
          [result],
          Boolean(payload.validation_task || payload.restore_publication),
        )
        taskListVersion.current += 1
        setErrorTenant('')
        setTaskError('')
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
      if (list && sequence !== taskListVersion.current) return
      const message = e instanceof Error ? e.message : '任务读取未完成，请刷新核对'
      if (list && e instanceof ManagementHttpError && e.status === 403) {
        recheckDeniedDirectory(message)
      } else if (list) {
        setTasks([])
        setTasksLoaded(false)
        setTaskListError(message)
      } else {
        setErrorTenant(tenantId)
        setTaskError(
          'registration_task' in payload &&
            message === messages.ENVIRONMENT_TASK_OBSERVATION_REQUIRED
            ? '当前配置与登记记录不匹配，或原登记已失效。'
            : message,
        )
      }
    }
  }

  const sessionEnv =
    data?.session_environment ||
    overview?.session_environment ||
    overview?.control_environment ||
    ''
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

  async function currentPlan(view: number, overviewView: number) {
    if (!data || !saved || dirty || saved.registry_changed) return
    const next: Plan = await manage('environment-plan', {
      environment: selected,
      revision: saved.revision,
      registry_revision: data.registry_revision,
    })
    if (view !== taskViewRef.current) return
    if (overviewView !== overviewViewRef.current) throw new Error('租户状态已刷新，请核对后重试。')
    setPlan(next)
    if (next.state === 'expired') {
      setExpiredPlanIds((ids) => (ids.includes(next.id) ? ids : [...ids, next.id]))
      throw new Error('当前环境配置已变更，请刷新目录后重试')
    }
    return next
  }

  async function validateTenant(tenantId: string, registration: string, reference: string) {
    if (
      isScopedReadonly ||
      !canOpenRawContainer ||
      overviewBusy ||
      !selectedOverview?.tenants.some(
        (tenant) => tenant.id === tenantId && !tenant.effective_enabled,
      ) ||
      !draftReady ||
      !tasksLoaded ||
      onboardLaunchingTenant ||
      !/^[\w-]{1,64}$/.test(reference) ||
      !registration
    )
      return
    if (
      !confirmAction(
        `用案例「${reference}」验证「${tenantNameOf(tenantId)}」的三项业务？不会重新安装或开放正式入口。`,
      )
    )
      return
    const view = taskViewRef.current
    const overviewView = overviewViewRef.current
    setOnboardLaunchingTenant(tenantId)
    setErrorTenant(tenantId)
    setTaskError('')
    try {
      const next = await currentPlan(view, overviewView)
      if (!next) return
      await siteTasks(
        {
          registration_task: registration,
          validation_plan: next.id,
          capabilities: ['consumer', 'order', 'offline'],
          case_ref: reference,
        },
        tenantId,
      )
    } catch (e) {
      if (view === taskViewRef.current)
        setTaskError(e instanceof Error ? e.message : '验证提交失败')
    } finally {
      if (view === taskViewRef.current) setOnboardLaunchingTenant('')
    }
  }

  async function oneClickOnboardTenant(tenantId: string, reprepare = false) {
    if (
      isScopedReadonly ||
      !canOpenRawContainer ||
      overviewBusy ||
      !selectedOverview?.tenants.some(
        (tenant) => tenant.id === tenantId && !tenant.effective_enabled,
      ) ||
      !tasksLoaded ||
      !data ||
      !saved ||
      dirty ||
      saved.registry_changed ||
      onboardCaseInvalid ||
      onboardLaunchingTenant
    ) {
      return
    }
    const label = tenantNameOf(tenantId) || tenantId
    const confirmMsg = reprepare
      ? `确定为「${label}」按当前配置重新准备、安装并登记服务${onboardInitial ? '（含首次空白服务器初始化）' : ''}？不会自动开放正式入口。`
      : onboardInitial
        ? `确定为「${label}」执行一键开通（含首次空白服务器初始化）？系统将自动完成智能体、知识库与服务配置，不会自动对外开启正式流量。`
        : `确定为「${label}」执行一键开通？系统将自动完成智能体、知识库与环境配置下发，不会自动对外开启正式流量。`
    if (!confirmAction(confirmMsg)) return

    setOnboardLaunchingTenant(tenantId)
    setErrorTenant(tenantId)
    setError('')
    setTaskError('')
    const view = taskViewRef.current
    const overviewView = overviewViewRef.current
    try {
      const activePlan = await currentPlan(view, overviewView)
      if (!activePlan) return

      const res = await manage('environment-task', { consumer_sources: true })
      if (view !== taskViewRef.current) return
      if (overviewView !== overviewViewRef.current)
        throw new Error('租户状态已刷新，请核对后重试。')
      const sources: ConsumerSource[] = Array.isArray(res?.sources) ? res.sources : []
      setConsumerSources(sources)
      if (!sources.length) {
        throw new Error('未找到可用的客服模板，请先发布一个客服应用版本')
      }
      const chosenSource = consumerSource
        ? sources.find((s) => s.app_id === consumerSource)
        : sources[0]
      if (!chosenSource) {
        throw new Error('原客服模板已不可用，本次未提交。请在「开通选项」确认新的客服模板。')
      }
      setConsumerSource(chosenSource.app_id)
      const previousSource = consumerSources.find((s) => s.app_id === chosenSource.app_id)
      if (
        previousSource &&
        previousSource.version_no !== chosenSource.version_no &&
        !confirmAction(
          `客服模板已从 v${previousSource.version_no} 更新到 v${chosenSource.version_no}，使用新版本继续开通？`,
        )
      )
        return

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
      await siteTasks(payload, tenantId)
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
    if (!selected || !preparing || busy || isScopedReadonly) return
    const timer = setInterval(() => void siteTasks({ environment: selected }), 5000)
    return () => clearInterval(timer)
  }, [selected, preparing, busy, isScopedReadonly])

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
  const tenantNameOf = (tenantId?: string) => {
    if (!tenantId) return ''
    const found =
      selectedOverview?.tenants.find((t) => t.id === tenantId)?.name ||
      draft?.tenants.find((t) => t.id === tenantId)?.name
    return found ? `${found}（${tenantId}）` : tenantId
  }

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

  const isActionableTask = (item: SiteTask) =>
    ['queued', 'running', 'reconcile'].includes(item.state) ||
    pendingPublishOnboardIds.has(item.id) ||
    pendingPublishValidateIds.has(item.id) ||
    (isPublishReadyOnboard(item) && !item.result.validation_task_id)

  const draftReady = Boolean(saved) && !dirty && !saved?.registry_changed
  const onboardCaseInvalid = Boolean(onboardCaseRef) && !/^[\w-]{1,64}$/.test(onboardCaseRef)

  const hasDisabledTenant = Boolean(
    draft && draft.tenants.some((tenant) => !enabledTenantIds.has(tenant.id)),
  )

  useEffect(() => {
    if (
      !selected ||
      isScopedReadonly ||
      !canOpenRawContainer ||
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
        setConsumerSource((current) => current || list[0]?.app_id || '')
      })
      .catch(() => {
        // 静默忽略后台模板预加载失败，点击「一键开通」时会显式重试并给出清晰提示。
      })
    return () => {
      cancelled = true
    }
  }, [
    selected,
    isScopedReadonly,
    canOpenRawContainer,
    draftReady,
    hasDisabledTenant,
    consumerSources.length,
  ])

  const activeTasksCount = tasks.filter(isActionableTask).length
  const lifecycleTasksCount = tasks.filter((item) => isLifecycleTask(item)).length
  const singleTasksCount = tasks.length - lifecycleTasksCount

  const visibleOpsTasks = tasks.filter((item) => {
    if (taskFilter === 'active') return isActionableTask(item)
    if (taskFilter === 'lifecycle') return isLifecycleTask(item)
    if (taskFilter === 'single') return !isLifecycleTask(item)
    return true
  })

  return (
    <section
      aria-label="环境与租户管理"
      className="h-full overflow-y-auto bg-md-surface text-md-on-surface"
    >
      <AlertDialog
        open={pending !== null}
        onOpenChange={(open) => {
          if (!open) setPending(null)
        }}
      >
        <AlertDialogContent>
          <AlertDialogTitle>放弃未保存修改？</AlertDialogTitle>
          <AlertDialogDescription>
            继续后将重新读取所选环境，当前输入不会保存。
          </AlertDialogDescription>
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

      <div className="mx-auto max-w-[1380px] space-y-5 px-4 py-5 sm:px-6 sm:py-6">
        <header className="px-0.5">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="space-y-1">
              <h1 className="md-headline-small text-md-on-surface">环境与租户</h1>
              <p className="md-body-medium text-md-on-surface-variant">
                统一管理业务环境接入目录、租户开通、版本发版与运行状态排查
              </p>
            </div>
            <Button
              variant={showEnvironmentActions ? 'tonal' : 'outlined'}
              size="medium"
              aria-expanded={showEnvironmentActions}
              aria-controls="environment-actions"
              onClick={() => setShowEnvironmentActions(!showEnvironmentActions)}
            >
              环境操作
              <span
                aria-hidden="true"
                className={`i-ri-arrow-down-s-line size-4 transition-transform duration-150 ${
                  showEnvironmentActions ? 'rotate-180' : ''
                }`}
              />
            </Button>
          </div>
          {showEnvironmentActions && (
            <Surface
              id="environment-actions"
              variant="low"
              radius="lg"
              className="mt-3 flex flex-wrap items-center justify-end gap-2 border border-md-outline-variant/50 px-3.5 py-2.5"
            >
              <Button
                variant="outlined"
                size="small"
                disabled={busy}
                onClick={() =>
                  navigate(() => {
                    setShowEnvironmentActions(false)
                    void load(selected)
                  })
                }
              >
                <span aria-hidden="true" className="i-ri-refresh-line size-3.5" />
                刷新目录
              </Button>
              {data?.can_create && (
                <Button
                  variant="tonal"
                  size="small"
                  disabled={busy}
                  onClick={() =>
                    navigate(() => {
                      setShowEnvironmentActions(false)
                      setShowWizard(false)
                      select(data, '')
                      setActiveTab('config')
                    })
                  }
                >
                  <span aria-hidden="true" className="i-ri-add-line size-3.5" />
                  新增环境
                </Button>
              )}
              {data && !isScopedReadonly && (
                <Button
                  variant={showWizard ? 'outlined' : 'primary'}
                  size="small"
                  disabled={busy}
                  onClick={() => {
                    setShowEnvironmentActions(false)
                    setWizardStrictTarget(false)
                    setShowWizard(!showWizard)
                  }}
                >
                  <span
                    aria-hidden="true"
                    className={`size-3.5 ${showWizard ? 'i-ri-close-line' : 'i-ri-server-line'}`}
                  />
                  {showWizard ? '关闭自助向导' : '接入新服务器'}
                </Button>
              )}
            </Surface>
          )}
        </header>

        {/* 全局反馈条 */}
        {error && (
          <div className="flex items-center gap-3 rounded-[16px] bg-md-error-container px-4 py-3 text-md-on-error-container">
            <span
              aria-hidden="true"
              className="i-ri-error-warning-fill size-4 shrink-0 text-md-error"
            />
            <p role="alert" className="md-body-medium font-medium text-md-on-error-container">
              {error}
            </p>
          </div>
        )}
        {notice && (
          <div className="flex items-center justify-between gap-3 rounded-[16px] bg-md-success-container px-4 py-3 text-md-on-success-container">
            <div className="flex items-center gap-3">
              <span
                aria-hidden="true"
                className="i-ri-checkbox-circle-fill size-4 shrink-0 text-md-success"
              />
              <p role="status" className="md-body-medium font-medium text-md-on-success-container">
                {notice}
              </p>
            </div>
            <button
              type="button"
              aria-label="关闭提示"
              onClick={() => setNotice('')}
              className="md-state-layer md-focus-ring inline-flex size-8 cursor-pointer items-center justify-center rounded-full text-md-on-success-container transition-colors"
            >
              <span aria-hidden="true" className="i-ri-close-line size-4" />
            </button>
          </div>
        )}
        {!data && !error && (
          <Surface
            variant="lowest"
            radius="2xl"
            className="space-y-5 border border-md-outline-variant/60 p-6"
          >
            <div className="flex items-center gap-3">
              <span
                aria-hidden="true"
                className="i-ri-loader-2-line size-5 animate-spin text-md-primary"
              />
              <p role="status" className="md-body-medium font-medium text-md-on-surface-variant">
                正在读取环境目录…
              </p>
            </div>
            <div className="grid gap-5 lg:grid-cols-[276px_minmax(0,1fr)]">
              <div className="space-y-2.5">
                <div className="h-16 animate-pulse rounded-[14px] bg-md-surface-container-low" />
                <div className="h-16 animate-pulse rounded-[14px] bg-md-surface-container-low/70" />
              </div>
              <div className="h-40 animate-pulse rounded-[20px] bg-md-surface-container-low/80" />
            </div>
          </Surface>
        )}
        {data && overviewError && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-[16px] bg-md-error-container px-4 py-3 text-md-on-error-container">
            <div className="flex items-center gap-2.5">
              <span
                aria-hidden="true"
                className="i-ri-error-warning-line size-4 shrink-0 text-md-error"
              />
              <p role="alert" className="md-body-medium font-medium text-md-on-error-container">
                {overviewError}
              </p>
            </div>
            {!overview && (
              <Button
                type="button"
                variant="outlined"
                tone="destructive"
                size="small"
                disabled={busy || overviewBusy}
                onClick={() => void refreshOverview()}
              >
                重试读取运行状态
              </Button>
            )}
          </div>
        )}

        {/* 主体双栏：M3 Navigation Drawer 左侧环境轨 + 右侧主工作区 */}
        {data && draft && (
          <div className="grid items-start gap-4 lg:grid-cols-[276px_minmax(0,1fr)] lg:gap-6">
            {/* 左侧业务环境列表 */}
            <Surface
              as="aside"
              variant="low"
              radius="2xl"
              className="hidden border border-md-outline-variant/45 p-3.5 lg:sticky lg:top-20 lg:block lg:max-h-[calc(100vh-6.5rem)] lg:overflow-y-auto"
            >
              <div className="mb-3 flex items-center justify-between gap-2 px-2">
                <span className="md-title-small text-md-on-surface">
                  业务环境（{rows.length}）
                </span>
                {rows.length > 0 && (
                  <Chip tone="success" variant="tonal" size="sm" className="tabular-nums">
                    {rows.filter((r) => r.enabled).length} 已启用
                  </Chip>
                )}
              </div>

              {rows.length > 4 && (
                <div className="relative mb-3">
                  <span
                    aria-hidden="true"
                    className="pointer-events-none absolute top-1/2 left-3 i-ri-search-line size-4 -translate-y-1/2 text-md-on-surface-variant"
                  />
                  <input
                    type="search"
                    aria-label="筛选业务环境"
                    placeholder="搜索环境名称或编号…"
                    value={envQuery}
                    onChange={(event) => setEnvQuery(event.target.value)}
                    className="h-9 w-full rounded-full border border-md-outline-variant bg-md-surface-container-lowest pr-8 pl-9 md-body-small text-md-on-surface outline-none transition-[border-color,box-shadow] placeholder:text-md-on-surface-variant/85 hover:border-md-outline focus:border-md-primary focus:ring-2 focus:ring-md-primary/20"
                  />
                  {envQuery && (
                    <button
                      type="button"
                      aria-label="清空环境筛选"
                      onClick={() => setEnvQuery('')}
                      className="md-focus-ring absolute top-1/2 right-2 inline-flex size-6 -translate-y-1/2 cursor-pointer items-center justify-center rounded-full text-md-on-surface-variant hover:bg-md-surface-container-high hover:text-md-on-surface"
                    >
                      <span aria-hidden="true" className="i-ri-close-line size-3.5" />
                    </button>
                  )}
                </div>
              )}

              <nav aria-label="业务环境列表" className="space-y-1">
                {filteredRows.map((row) => {
                  const envSummary = overview?.environments.find((item) => item.id === row.id)
                  const active = selected === row.id
                  const status = envSummary?.status ?? (row.enabled ? 'active' : 'disabled')
                  const totalT = envSummary?.tenant_count ?? row.tenants.length
                  const enabledT = envSummary?.enabled_tenant_count ?? 0
                  const ratio = totalT > 0 ? Math.round((enabledT / totalT) * 100) : 0
                  return (
                    <button
                      key={row.id}
                      type="button"
                      disabled={busy}
                      aria-label={`${row.name}（${row.id}）`}
                      aria-current={active ? 'true' : undefined}
                      onClick={() => {
                        navigate(() => select(data, row.id))
                      }}
                      className={`md-state-layer md-focus-ring block w-full cursor-pointer rounded-[14px] px-3.5 py-3 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${
                        active
                          ? 'bg-md-secondary-container text-md-on-secondary-container'
                          : 'bg-transparent text-md-on-surface hover:bg-md-surface-container-high/75'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className={`truncate md-label-large ${
                            active ? 'text-md-on-secondary-container' : 'text-md-on-surface'
                          }`}
                        >
                          {row.name}（{row.id}）
                        </span>
                        {envSummary?.is_control && (
                          <span className="shrink-0 rounded-[6px] bg-md-primary-container px-1.5 py-0.5 md-label-small text-md-on-primary-container">
                            控制面
                          </span>
                        )}
                      </div>
                      <div
                        className={`mt-1.5 flex items-center justify-between gap-2 md-body-small ${
                          active
                            ? 'text-md-on-secondary-container/80'
                            : 'text-md-on-surface-variant'
                        }`}
                      >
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
                        <div
                          className={`mt-2 h-1.5 w-full overflow-hidden rounded-full ${
                            active
                              ? 'bg-md-on-secondary-container/20'
                              : 'bg-md-surface-container-highest'
                          }`}
                        >
                          <div
                            className="h-full rounded-full bg-md-primary transition-[width] duration-300"
                            style={{ width: `${ratio}%` }}
                          />
                        </div>
                      )}
                    </button>
                  )
                })}
                {!rows.length && (
                  <p className="px-3 py-8 text-center md-body-small text-md-on-surface-variant">
                    尚未登记环境
                  </p>
                )}
                {rows.length > 0 && filteredRows.length === 0 && (
                  <p className="px-3 py-6 text-center md-body-small text-md-on-surface-variant">
                    无匹配环境
                  </p>
                )}
              </nav>
            </Surface>

            {/* 右侧主工作台 */}
            <div className="min-w-0 space-y-5">
              {/* 工作区顶栏 + M3 Primary Tabs */}
              <Surface
                variant="lowest"
                radius="2xl"
                className="overflow-hidden border border-md-outline-variant/60"
              >
                <div className="px-4 pt-5 pb-4 sm:px-6">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex flex-wrap items-center gap-2.5">
                      <h2 className="sr-only md-title-large text-md-on-surface lg:not-sr-only">
                        {selected
                          ? `${draft.name || selected}（${selected}）`
                          : data.can_create
                            ? '新建业务环境'
                            : '暂无已分配环境'}
                      </h2>
                      <div className="relative max-w-full lg:hidden">
                        <select
                          aria-label="切换业务环境"
                          value={selected}
                          disabled={busy}
                          onChange={(event) => {
                            const id = event.target.value
                            navigate(() => select(data, id))
                          }}
                          className="w-full max-w-full cursor-pointer appearance-none rounded-[12px] border border-md-outline bg-md-surface-container-lowest py-2 pr-9 pl-3 md-title-small text-md-on-surface outline-none transition-[border-color,box-shadow] hover:border-md-on-surface focus:border-md-primary focus:ring-2 focus:ring-md-primary/25 disabled:cursor-not-allowed disabled:opacity-45"
                        >
                          {!selected && (
                            <option value="">
                              {data.can_create ? '新建业务环境' : '暂无已分配环境'}
                            </option>
                          )}
                          {rows.map((row) => (
                            <option key={row.id} value={row.id}>
                              {row.name || row.id}（{row.id}）
                            </option>
                          ))}
                        </select>
                        <span
                          aria-hidden="true"
                          className="pointer-events-none absolute top-1/2 right-2.5 i-ri-arrow-down-s-line size-4 -translate-y-1/2 text-md-on-surface-variant"
                        />
                      </div>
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
                  </div>

                  {saved?.registry_changed && (
                    <div className="mt-4 flex flex-wrap items-center justify-between gap-2 rounded-[14px] bg-md-warning-container px-4 py-2.5 text-md-on-warning-container">
                      <span className="flex items-center gap-2 md-body-small font-medium text-md-on-warning-container">
                        <StatusDot status="warning" size="small" />
                        生效目录已变化，请前往「连接配置」核对并重新保存草稿。
                      </span>
                      {activeTab !== 'config' && (
                        <Button
                          type="button"
                          variant="text"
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
                <TabsList
                  variant="primary"
                  role="tablist"
                  aria-label="工作区视图切换"
                  className="border-t border-md-outline-variant/50 border-b-0 px-3 sm:px-5"
                >
                  {(
                    (isScopedReadonly
                      ? [['onboard', '本环境租户', 'i-ri-team-line', '', false]]
                      : [
                          ['onboard', '开通与租户', 'i-ri-rocket-line', '', false],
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
                      <TabButton
                        key={tab}
                        id={`aiops-tab-${tab}`}
                        role="tab"
                        aria-label={label}
                        aria-selected={isCurrent}
                        aria-controls={isCurrent ? `aiops-panel-${tab}` : undefined}
                        tabIndex={isCurrent || (showWizard && idx === 0) ? 0 : -1}
                        active={isCurrent}
                        count={badge || undefined}
                        warnDot={warnDot}
                        icon={
                          <span
                            aria-hidden="true"
                            className={`${iconClass} hidden size-4 shrink-0 sm:inline-block`}
                          />
                        }
                        onClick={() => {
                          setShowWizard(false)
                          setActiveTab(tab)
                        }}
                        onKeyDown={(event) => {
                          let next: WorkspaceTab | undefined
                          if (event.key === 'ArrowRight') {
                            next = list[(idx + 1) % list.length]?.[0]
                          } else if (event.key === 'ArrowLeft') {
                            next = list[(idx - 1 + list.length) % list.length]?.[0]
                          } else if (event.key === 'Home') {
                            next = list[0]?.[0]
                          } else if (event.key === 'End') {
                            next = list[list.length - 1]?.[0]
                          }
                          if (next) {
                            event.preventDefault()
                            setShowWizard(false)
                            setActiveTab(next)
                            document.getElementById(`aiops-tab-${next}`)?.focus()
                          }
                        }}
                      >
                        <span className="sm:hidden">
                          {{ onboard: '租户', releases: '版本', config: '连接', ops: '记录' }[tab]}
                        </span>
                        <span className="hidden sm:inline">{label}</span>
                      </TabButton>
                    )
                  })}
                </TabsList>
              </Surface>

              {showWizard && (
                <div className="space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-[16px] bg-md-primary-container/60 px-4 py-3 text-md-on-primary-container">
                    <div className="flex items-center gap-2.5">
                      <span aria-hidden="true" className="i-ri-server-line size-4 shrink-0" />
                      <span className="md-body-medium font-medium">
                        当前处于「接入新服务器」自助向导模式；点击上方任意标签页或右侧按钮可随时返回常规工作区。
                      </span>
                    </div>
                    <Button
                      type="button"
                      variant="text"
                      size="small"
                      onClick={() => setShowWizard(false)}
                    >
                      返回工作区
                    </Button>
                  </div>
                  <OnboardingWizard
                    key={`${wizardStrictTarget ? 'strict' : 'resume'}:${draft?.id || selected || ''}`}
                    initialEnvironment={draft?.id || selected || ''}
                    initialName={draft?.name || ''}
                    initialApiDomain={
                      draft?.company_gateway_url
                        ? draft.company_gateway_url.replace(/^https?:\/\//, '')
                        : ''
                    }
                    strictTargetEnvironment={wizardStrictTarget}
                    onClose={() => {
                      setShowWizard(false)
                      setWizardStrictTarget(false)
                    }}
                    onOpenAdvancedConfig={() => {
                      setShowWizard(false)
                      setWizardStrictTarget(false)
                      setActiveTab('config')
                    }}
                    onOpenLegacyOnboard={() => {
                      setShowWizard(false)
                      setWizardStrictTarget(false)
                      setActiveTab('onboard')
                    }}
                  />
                </div>
              )}

              {/* ================================================================= */}
              {/* TAB 1: 开通与租户（默认首屏 —— 极简、单焦点、一眼知道怎么下手）      */}
              {/* ================================================================= */}
              {!showWizard && activeTab === 'onboard' && (
                <EnvironmentOnboardTab
                  key={selected}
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
                  tasks={tasks}
                  tasksLoaded={tasksLoaded}
                  errorTenant={taskListError ? '' : errorTenant}
                  taskError={taskListError || taskError}
                  onValidate={validateTenant}
                  consumerSources={consumerSources}
                  consumerSource={consumerSource}
                  onboardCaseRef={onboardCaseRef}
                  onboardCaseInvalid={onboardCaseInvalid}
                  onboardInitial={onboardInitial}
                  onboardLaunchingTenant={onboardLaunchingTenant}
                  expandedTenants={expandedTenants}
                  onOneClickOnboard={oneClickOnboardTenant}
                  onPreflight={(readback) => void preflight(readback)}
                  onGoToTab={setActiveTab}
                  onRefreshOverview={() => {
                    void refreshOverview()
                    if (!isScopedReadonly) void siteTasks()
                  }}
                  onSiteTasks={(payload, id) => void siteTasks(payload, id)}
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
              {!showWizard &&
                activeTab === 'releases' &&
                (selected ? (
                  <EnvironmentReleasesPanel
                    environment={selected}
                    environmentName={draft?.name || selected}
                    isControl={Boolean(selectedOverview?.is_control || selected === '41')}
                    onOpenWizard={() => {
                      setWizardStrictTarget(true)
                      setShowWizard(true)
                    }}
                  />
                ) : (
                  <div
                    id="aiops-panel-releases"
                    role="tabpanel"
                    aria-labelledby="aiops-tab-releases"
                  >
                    <Surface
                      as="section"
                      variant="lowest"
                      radius="2xl"
                      aria-label="版本与发版状态"
                      className="flex flex-wrap items-center justify-between gap-4 border border-dashed border-md-outline-variant px-6 py-6"
                    >
                      <p className="md-body-medium text-md-on-surface-variant">
                        {data.can_create
                          ? '当前处于新建环境草稿模式，保存环境后即可查看版本目录与发版状态。'
                          : '当前暂无已分配环境，请联系管理员授权后刷新目录。'}
                      </p>
                      {data.can_create && (
                        <Button
                          type="button"
                          variant="tonal"
                          size="small"
                          onClick={() => setActiveTab('config')}
                        >
                          前往连接配置
                        </Button>
                      )}
                    </Surface>
                  </div>
                ))}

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
                  taskError={taskListError || taskError}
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
