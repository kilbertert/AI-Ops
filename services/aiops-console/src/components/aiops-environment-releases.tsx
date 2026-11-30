import { Button } from './ui/button'
import { Popover, PopoverContent, PopoverTrigger } from './ui/popover'
import { Fragment, type ReactNode, useEffect, useRef, useState } from 'react'
import { manage } from '../lib/manage'
import { LiquidGlassSurface } from './liquid-glass'

type IngressDiff = {
  changed: boolean
  added_routes: string[]
  removed_routes: string[]
}

type ChangelogSection = {
  category: string
  items: string[]
}

type ReleaseCatalogEntry = {
  tag: string
  version: string
  revision: string
  short_sha: string
  full_version: string
  released_at: string
  summary: string
  changelog_sections?: ChangelogSection[]
  ingress_routes: string[]
  ingress_diff: IngressDiff
  tool_ingress_sha256?: string
  tool_ingress_changed?: boolean
  pool_python_minors?: string[]
  image_ref?: string
  image_digest?: string
  image_repo?: string
  image_tag?: string
  image_ready?: boolean
  distribution_mode?: 'oci' | 'unbuilt'
}

type RollbackTarget = {
  version: string
  revision: string
  release_name: string
  runtime_mode?: string
  image_digest?: string
  recorded_at: number | null
  has_nginx_backup: boolean
}

type ReleaseJobStep = {
  step: string
  state: 'pending' | 'running' | 'passed' | 'failed' | 'skipped'
  reason?: string
}

type ReleaseJob = {
  job_id?: string
  environment?: string
  action?: string
  state?: 'queued' | 'running' | 'completed' | 'failed'
  passed?: boolean
  failed_step?: string
  error_code?: string
  steps?: ReleaseJobStep[]
  from_version?: string
  to_version?: string
  target_tag?: string
  nginx_changed?: boolean
  tool_nginx_changed?: boolean
  untouched_config_verified?: boolean
  rolled_back_automatically?: boolean
  smoke_passed?: boolean
  health_ok?: boolean
  current_version?: string
  current_image_digest?: string
  business_mutations?: string
  created_at?: number
  updated_at?: number
  request?: Record<string, unknown>
  result?: Record<string, unknown>
}

type ReleaseOverview = {
  schema: string
  environment: string
  is_control: boolean
  control_version: string
  enrolled: boolean
  gateway_url: string
  current_version: string
  current_revision: string
  python_minor: string
  runtime_mode?: 'docker' | 'venv' | ''
  current_image_digest?: string
  current_image_ref?: string
  docker_available?: boolean | null
  business_mutations: string
  health_ok: boolean | null
  last_probed_at: number | null
  current_ingress_routes: string[]
  tool_ingress_present?: boolean
  current_tool_ingress_sha256?: string
  rollback_target: RollbackTarget | null
  catalog_updated_at: number | null
  available_releases: ReleaseCatalogEntry[]
  latest_release: ReleaseCatalogEntry | null
  update_available: boolean
  history: ReleaseJob[]
}

const STEP_TITLES: Record<string, string> = {
  probe_target: '探测线上健康、运行态与入口',
  resolve_artifact: '校验官方标签与不可变镜像摘要',
  install_release: '国内镜像仓拉取镜像并预检',
  sync_nginx_ingress: '对比同步受控 Nginx 入口并 nginx -t',
  switch_and_verify: '原子切换容器镜像、重启核验并检测配置零改动',
  public_smoke: '公网 HTTPS 401/200 冒烟验证',
  verify_previous_release: '核对上一版本镜像与备份完整性',
  allowlist: '配置控制面访问白名单',
  execution_node: '配置环境专属执行节点',
  cold_install_and_onboard: '客户机 OCI 容器冷装',
  customer_nginx: '安装客户侧受控 Nginx 入口',
  live_probe: '首次公网探活校验',
  enable_registry: '激活控制面环境接入目录',
  sync_target_runtime: '同步目标环境运行态',
  activate_node_route: '启用节点诊断路由',
}

const ACTION_TITLES: Record<string, string> = {
  release_probe: '实时版本探测',
  environment_upgrade: '无损滚动升级',
  environment_rollback: '版本回退',
  infra_provision: '初始基建冷装',
  publish_environment: '环境正式启用',
}

const CHANGE_ACTIONS = new Set([
  'environment_upgrade',
  'environment_rollback',
  'infra_provision',
  'publish_environment',
])

const RELEASE_PREP_RE = /^chore\(release\)\s*:/i

function formatEpoch(sec: number | null | undefined): string {
  if (!sec || !Number.isFinite(sec)) return '—'
  try {
    return new Date(sec * 1000).toLocaleString('zh-CN', { hour12: false })
  } catch {
    return String(sec)
  }
}

function hasUnconfirmedPostSwitchState(job: ReleaseJob | null | undefined): boolean {
  return job?.state === 'failed'
    && job.failed_step === 'public_smoke'
    && job.steps?.some(step => step.step === 'switch_and_verify' && step.state === 'passed') === true
}

const POST_SWITCH_REFRESH_HINT = '公网冒烟验证或状态回写未完成，页面版本与回滚目标可能仍是旧记录。请先点击「刷新实时版本」核实，再决定下一步。'

function postSwitchWarning(job: ReleaseJob | undefined): string {
  if (!hasUnconfirmedPostSwitchState(job)) return ''
  if (job?.action === 'environment_upgrade') {
    return `目标机已完成版本切换，但升级尚未确认：${POST_SWITCH_REFRESH_HINT}`
  }
  if (job?.action === 'environment_rollback') {
    return `目标机已切换至回滚版本，但回滚尚未确认：${POST_SWITCH_REFRESH_HINT}`
  }
  return ''
}

function latestPostSwitchWarning(history: ReleaseJob[], activeJob: ReleaseJob | null): string {
  const decisive = (job: ReleaseJob) => {
    const change = job.action === 'environment_upgrade' || job.action === 'environment_rollback'
    return (change && hasUnconfirmedPostSwitchState(job))
      || ((change || job.action === 'release_probe') && job.state === 'completed' && job.passed)
  }
  // History uses the control plane's job ordering. Use a newer polled result while the
  // overview catches up, without comparing the worker's probe clock to job timestamps.
  const latest = history.find(decisive)
  const activeIsNewer = activeJob
    && decisive(activeJob)
    && (!latest || (activeJob.updated_at != null && latest.updated_at != null
      && activeJob.updated_at > latest.updated_at))
  return postSwitchWarning(activeJob && activeIsNewer ? activeJob : latest)
}

function shortSemver(versionText: string | null | undefined): string {
  const raw = String(versionText || '').trim()
  if (!raw) return ''
  const base = raw.split('+', 1)[0].trim()
  if (!base) return raw
  return base.startsWith('v') ? base : `v${base}`
}

function cleanReleaseSummary(entry: ReleaseCatalogEntry): string {
  const rawSummary = (entry.summary || '').trim()
  if (rawSummary && !RELEASE_PREP_RE.test(rawSummary)) {
    return rawSummary
  }
  const sections = entry.changelog_sections || []
  for (const sec of sections) {
    const first = sec.items?.[0]?.trim()
    if (first) {
      const stripped = first.replace(/\*\*/g, '').replace(/`/g, '').trim()
      return stripped.length > 120 ? `${stripped.slice(0, 119)}…` : stripped
    }
  }
  if (RELEASE_PREP_RE.test(rawSummary)) {
    return '官方正式发布版（更新说明待控制面目录同步）'
  }
  return '官方正式发布版'
}

function categoryBadgeClass(category: string): string {
  switch (category) {
    case '新增':
      return 'bg-components-badge-bg-blue-light-soft text-text-accent'
    case '修复':
      return 'bg-components-badge-bg-green-soft text-text-success'
    case '变更':
      return 'bg-components-badge-bg-indigo-soft text-text-accent'
    case '注意事项':
      return 'bg-components-badge-bg-orange-soft text-text-warning'
    case '安全':
    case '移除':
      return 'bg-components-badge-bg-red-soft text-text-destructive'
    default:
      return 'bg-background-section-burn text-text-secondary'
  }
}

function renderInlineCode(text: string): ReactNode {
  const parts = text.split(/(`[^`]+`)/g)
  return parts.map((part, idx) => {
    if (part.startsWith('`') && part.endsWith('`') && part.length >= 2) {
      return (
        <code
          key={idx}
          className="mx-0.5 rounded bg-background-section-burn px-1 py-0.5 font-mono text-[11px] text-text-primary"
        >
          {part.slice(1, -1)}
        </code>
      )
    }
    return <Fragment key={idx}>{part}</Fragment>
  })
}

function renderFormattedChangelogItem(raw: string): ReactNode {
  const leadBold = raw.match(/^\*\*(.+?)\*\*([：:]?)(.*)$/)
  if (leadBold) {
    const title = leadBold[1]
    const sep = leadBold[2] || ''
    const rest = (leadBold[3] || '').trim()
    return (
      <>
        <strong className="font-semibold text-text-primary">{renderInlineCode(title)}</strong>
        {rest ? (
          <>
            <span className="text-text-tertiary">{sep || '：'}</span>
            <span className="text-text-secondary">{renderInlineCode(rest.replace(/\*\*/g, ''))}</span>
          </>
        ) : null}
      </>
    )
  }
  return <span className="text-text-secondary">{renderInlineCode(raw.replace(/\*\*/g, ''))}</span>
}

function stringField(obj: Record<string, unknown> | undefined, key: string): string {
  const value = obj?.[key]
  return typeof value === 'string' ? value.trim() : ''
}

function boolField(obj: Record<string, unknown> | undefined, key: string): boolean | undefined {
  const value = obj?.[key]
  return typeof value === 'boolean' ? value : undefined
}

function jobStatusMeta(job: ReleaseJob): {
  label: string
  badgeClass: string
  iconClass: string
} {
  if (job.state === 'queued') {
    return {
      label: '排队待执行',
      badgeClass: 'bg-components-badge-bg-orange-soft text-text-warning',
      iconClass: 'i-ri-time-line text-text-warning',
    }
  }
  if (job.state === 'running') {
    return {
      label: '执行中…',
      badgeClass: 'bg-components-badge-bg-blue-light-soft text-text-accent',
      iconClass: 'i-ri-loader-2-line animate-spin text-text-accent',
    }
  }
  if (job.passed) {
    return {
      label: '通过',
      badgeClass: 'bg-components-badge-bg-green-soft text-text-success',
      iconClass: 'i-ri-checkbox-circle-fill text-text-success',
    }
  }
  if (job.state === 'failed') {
    const detail = job.error_code || job.failed_step || '异常'
    return {
      label: `失败（${detail}）`,
      badgeClass: 'bg-components-badge-bg-red-soft text-text-destructive',
      iconClass: 'i-ri-close-circle-fill text-text-destructive',
    }
  }
  return {
    label: job.state || '已记录',
    badgeClass: 'bg-components-badge-bg-gray-soft text-text-tertiary',
    iconClass: 'i-ri-time-line text-text-tertiary',
  }
}

function ReleaseChangelogBody({
  sections,
  fallbackSummary,
  expanded,
  onToggleExpand,
}: {
  sections: ChangelogSection[]
  fallbackSummary: string
  expanded: boolean
  onToggleExpand: () => void
}) {
  const totalItems = sections.reduce((acc, sec) => acc + sec.items.length, 0)
  if (totalItems === 0) {
    return <p className="text-xs leading-relaxed text-text-secondary">{fallbackSummary}</p>
  }

  const MAX_COLLAPSED = 6
  let remaining = expanded ? Number.POSITIVE_INFINITY : MAX_COLLAPSED
  const visibleSections: ChangelogSection[] = []
  for (const sec of sections) {
    if (remaining <= 0) break
    const slice = sec.items.slice(0, remaining)
    if (slice.length > 0) {
      visibleSections.push({ category: sec.category, items: slice })
      remaining -= slice.length
    }
  }

  return (
    <div className="space-y-2.5">
      {visibleSections.map((sec) => (
        <div key={sec.category} className="space-y-1.5">
          <div className="flex items-center gap-1.5">
            <span
              className={`inline-flex items-center rounded-md px-2 py-0.5 text-[11px] font-medium ${categoryBadgeClass(sec.category)}`}
            >
              {sec.category}
            </span>
          </div>
          <ul className="space-y-1.5 pl-1">
            {sec.items.map((item, idx) => (
              <li
                key={`${sec.category}-${idx}`}
                className="flex items-start gap-2 text-xs leading-relaxed"
              >
                <span
                  aria-hidden="true"
                  className="mt-2 size-1 shrink-0 rounded-full bg-text-quaternary"
                />
                <span className="min-w-0 flex-1 break-words">
                  {renderFormattedChangelogItem(item)}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ))}
      {totalItems > MAX_COLLAPSED && (
        <button
          type="button"
          onClick={onToggleExpand}
          className="inline-flex cursor-pointer items-center gap-1 text-xs font-medium text-text-accent hover:underline"
        >
          <span>{expanded ? '收起部分说明' : `展开全部 ${totalItems} 条更新内容`}</span>
          <span
            aria-hidden="true"
            className={`size-3.5 transition-transform ${
              expanded ? 'i-ri-arrow-down-s-line rotate-180' : 'i-ri-arrow-down-s-line'
            }`}
          />
        </button>
      )}
    </div>
  )
}

export default function EnvironmentReleasesPanel({
  environment,
  environmentName,
  isControl,
  onOpenWizard,
}: {
  environment: string
  environmentName: string
  isControl: boolean
  onOpenWizard?: () => void
}) {
  const [overview, setOverview] = useState<ReleaseOverview | null>(null)
  const [selectedTag, setSelectedTag] = useState('')
  const [activeJob, setActiveJob] = useState<ReleaseJob | null>(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [confirmUpgrade, setConfirmUpgrade] = useState(false)
  const [forceDrain, setForceDrain] = useState(false)
  const [confirmRollback, setConfirmRollback] = useState(false)
  const [releasePickerOpen, setReleasePickerOpen] = useState(false)
  const [releaseQuery, setReleaseQuery] = useState('')
  const [changelogExpanded, setChangelogExpanded] = useState(false)
  const [showIntermediateNotes, setShowIntermediateNotes] = useState(false)
  const [historyFilter, setHistoryFilter] = useState<'all' | 'changes'>('all')
  const [gatewayCopied, setGatewayCopied] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const pollTokenRef = useRef(0)
  const activeWaitersRef = useRef<Map<number, () => void>>(new Map())
  const busyRef = useRef(false)
  busyRef.current = busy

  function cancelAllPendingPolls() {
    pollTokenRef.current += 1
    for (const [tid, settle] of activeWaitersRef.current.entries()) {
      window.clearTimeout(tid)
      settle()
    }
    activeWaitersRef.current.clear()
  }

  function waitWithToken(ms: number, token: number): Promise<boolean> {
    return new Promise((resolve) => {
      if (pollTokenRef.current !== token) {
        resolve(false)
        return
      }
      const tid = window.setTimeout(() => {
        activeWaitersRef.current.delete(tid)
        resolve(pollTokenRef.current === token)
      }, ms)
      activeWaitersRef.current.set(tid, () => resolve(false))
    })
  }

  useEffect(() => {
    return () => {
      cancelAllPendingPolls()
    }
  }, [])

  function copyGatewayUrl(url: string) {
    if (!url) return
    const markCopied = () => {
      setGatewayCopied(true)
      window.setTimeout(() => setGatewayCopied(false), 1500)
    }
    if (navigator.clipboard?.writeText) {
      void navigator.clipboard.writeText(url).then(markCopied).catch(markCopied)
      return
    }
    markCopied()
  }

  async function resumeBackgroundPoll(envId: string, inFlight: ReleaseJob, token: number) {
    if (!inFlight.job_id) return
    const jobAction = (inFlight.action || 'release_probe') as
      | 'release_probe'
      | 'environment_upgrade'
      | 'environment_rollback'
    setActiveJob(inFlight)
    for (let i = 0; i < 240; i++) {
      const ok = await waitWithToken(2500, token)
      if (!ok) return
      try {
        const polled = (await manage('environment-wizard', {
          wizard_action: 'infra_status',
          wizard_payload: {
            environment: envId,
            action: jobAction,
            job_id: inFlight.job_id,
          },
        })) as ReleaseJob
        if (pollTokenRef.current !== token) return
        setActiveJob(polled)
        if (polled.state === 'completed' || polled.state === 'failed') {
          await loadOverview(envId, { autoAttach: false })
          return
        }
      } catch {
        return
      }
    }
  }

  async function refreshOverviewSilently(envId: string) {
    if (!envId) return
    try {
      const res = (await manage('environment-wizard', {
        wizard_action: 'release_overview',
        wizard_payload: { environment: envId },
      })) as ReleaseOverview
      setOverview(res)
    } catch {
      // 忽略并发静默刷新抖动，主流程完成时会重新加载。
    }
  }

  async function loadOverview(envId: string, options: { autoAttach?: boolean } = {}) {
    const { autoAttach = true } = options
    if (!envId) return
    setLoading(true)
    setError('')
    try {
      const res = (await manage('environment-wizard', {
        wizard_action: 'release_overview',
        wizard_payload: { environment: envId },
      })) as ReleaseOverview
      setOverview(res)
      setSelectedTag((prev) => {
        if (prev && res.available_releases?.some((item) => item.tag === prev)) return prev
        return res.latest_release?.tag || res.available_releases?.[0]?.tag || ''
      })
      if (autoAttach && !busyRef.current) {
        const inFlight = (res.history || []).find(
          (item) => item.job_id && (item.state === 'queued' || item.state === 'running'),
        )
        if (inFlight) {
          const token = ++pollTokenRef.current
          void resumeBackgroundPoll(envId, inFlight, token)
        }
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '读取版本与发版总览失败')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    cancelAllPendingPolls()
    setBusy(false)
    setConfirmUpgrade(false)
    setForceDrain(false)
    setConfirmRollback(false)
    setReleasePickerOpen(false)
    setReleaseQuery('')
    setChangelogExpanded(false)
    setShowIntermediateNotes(false)
    setHistoryFilter('all')
    setActiveJob(null)
    setNotice('')
    setError('')
    void loadOverview(environment)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [environment])

  async function pollReleaseJob(
    jobAction: 'release_probe' | 'environment_upgrade' | 'environment_rollback',
    initial: ReleaseJob,
    token: number,
  ): Promise<ReleaseJob | null> {
    if (initial?.job_id || (Array.isArray(initial?.steps) && initial.steps.length > 0)) {
      setActiveJob(initial)
    }
    if (!initial?.job_id || initial.state === 'completed' || initial.state === 'failed') {
      return initial
    }
    void refreshOverviewSilently(environment)
    let latest = initial
    for (let i = 0; i < 240; i++) {
      const ok = await waitWithToken(2500, token)
      if (!ok) return latest
      const polled = (await manage('environment-wizard', {
        wizard_action: 'infra_status',
        wizard_payload: {
          environment,
          action: jobAction,
          job_id: initial.job_id,
        },
      })) as ReleaseJob
      if (pollTokenRef.current !== token) return latest
      latest = polled
      setActiveJob(polled)
      if (polled.state === 'completed' || polled.state === 'failed') {
        return polled
      }
    }
    return latest
  }

  async function handleProbeLive() {
    const token = ++pollTokenRef.current
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const initial = (await manage('environment-wizard', {
        wizard_action: 'release_probe',
        wizard_payload: { environment },
      })) as ReleaseJob
      if (pollTokenRef.current !== token) return
      const done = await pollReleaseJob('release_probe', initial, token)
      if (pollTokenRef.current !== token) return
      await loadOverview(environment, { autoAttach: false })
      if (pollTokenRef.current !== token) return
      if (done?.passed) {
        setNotice(`已同步 ${environmentName || environment} 最新线上运行版本与入口状态`)
      } else if (done?.state === 'running' || done?.state === 'queued') {
        setNotice('探测任务仍在后台排队或执行，完成后将自动刷新记录')
      } else {
        setError(`实时版本探测失败：${done?.error_code || '请检查目标主机连通性'}`)
      }
    } catch (e) {
      if (pollTokenRef.current === token) {
        setError(e instanceof Error ? e.message : '发起实时版本探测失败')
      }
    } finally {
      if (pollTokenRef.current === token) setBusy(false)
    }
  }

  async function handleUpgrade() {
    if (!selectedTag) {
      setError('请先选择目标官方正式版本')
      return
    }
    const token = ++pollTokenRef.current
    setConfirmUpgrade(false)
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const initial = (await manage('environment-wizard', {
        wizard_action: 'environment_upgrade',
        wizard_payload: {
          environment,
          target_tag: selectedTag,
          ...(forceDrain ? { force_drain: true } : {}),
        },
      })) as ReleaseJob
      if (pollTokenRef.current !== token) return
      const done = await pollReleaseJob('environment_upgrade', initial, token)
      if (pollTokenRef.current !== token) return
      await loadOverview(environment, { autoAttach: false })
      if (pollTokenRef.current !== token) return
      if (done?.passed) {
        setForceDrain(false)
        setNotice(
          `升级完成：${done.to_version || selectedTag} 已就绪且公网冒烟通过（客户配置零触碰核验通过）`,
        )
      } else if (done?.state === 'running' || done?.state === 'queued') {
        setNotice('升级任务仍在后台执行中，请稍候查看实时进度')
      } else if (done?.error_code?.includes('IN_FLIGHT_JOBS_ACTIVE')) {
        setError(
          `升级已安全中止：目标机仍有在飞诊断任务未结束（${done.error_code}），旧容器零中断；请稍后重试或勾选「强制立即切换」`,
        )
      } else if (hasUnconfirmedPostSwitchState(done)) {
        setError(postSwitchWarning(done || undefined))
      } else {
        const rbTip = done?.rolled_back_automatically ? '；系统已自动切回原版本兜底' : ''
        setError(`升级阻断（${done?.failed_step || done?.error_code || '未知错误'}）${rbTip}`)
      }
    } catch (e) {
      if (pollTokenRef.current === token) {
        setError(e instanceof Error ? e.message : '提交无损滚动升级失败')
      }
    } finally {
      if (pollTokenRef.current === token) setBusy(false)
    }
  }

  async function handleRollback() {
    const token = ++pollTokenRef.current
    setConfirmRollback(false)
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const initial = (await manage('environment-wizard', {
        wizard_action: 'environment_rollback',
        wizard_payload: { environment, confirm_rollback: true },
      })) as ReleaseJob
      if (pollTokenRef.current !== token) return
      const done = await pollReleaseJob('environment_rollback', initial, token)
      if (pollTokenRef.current !== token) return
      await loadOverview(environment, { autoAttach: false })
      if (pollTokenRef.current !== token) return
      if (done?.passed) {
        setNotice(`已安全回滚至上一版本 ${done.to_version || ''} 并完成健康与公网冒烟校验`)
      } else if (done?.state === 'running' || done?.state === 'queued') {
        setNotice('回退任务仍在后台执行中，请稍候查看实时进度')
      } else if (hasUnconfirmedPostSwitchState(done)) {
        setError(postSwitchWarning(done || undefined))
      } else {
        setError(`回滚失败：${done?.failed_step || done?.error_code || '请检查主机状态'}`)
      }
    } catch (e) {
      if (pollTokenRef.current === token) {
        setError(e instanceof Error ? e.message : '发起回退失败')
      }
    } finally {
      if (pollTokenRef.current === token) setBusy(false)
    }
  }

  const releases = overview?.available_releases || []
  const selectedRelease = releases.find((item) => item.tag === selectedTag) || releases[0] || null
  const normalizedReleaseQuery = releaseQuery.trim().toLowerCase()
  const filteredReleases = normalizedReleaseQuery
    ? releases.filter(
        (item) =>
          item.tag.toLowerCase().includes(normalizedReleaseQuery) ||
          item.full_version.toLowerCase().includes(normalizedReleaseQuery) ||
          item.short_sha.toLowerCase().includes(normalizedReleaseQuery) ||
          cleanReleaseSummary(item).toLowerCase().includes(normalizedReleaseQuery) ||
          (item.changelog_sections || []).some((sec) =>
            sec.items.some((line) => line.toLowerCase().includes(normalizedReleaseQuery)),
          ),
      )
    : releases
  const envIsControl = Boolean(isControl || overview?.is_control)
  const sameAsCurrent = Boolean(
    selectedRelease &&
      overview?.current_version &&
      selectedRelease.full_version === overview.current_version,
  )

  const currentIdx = overview?.current_version
    ? releases.findIndex((item) => item.full_version === overview.current_version)
    : -1
  const selectedIdx = selectedRelease
    ? releases.findIndex((item) => item.tag === selectedRelease.tag)
    : -1
  const intermediateReleases =
    !envIsControl && currentIdx > 0 && selectedIdx >= 0 && selectedIdx < currentIdx
      ? releases.slice(selectedIdx, currentIdx)
      : []

  const allHistory = overview?.history || []
  const recoveryWarning = latestPostSwitchWarning(
    overview?.environment === environment ? allHistory : [],
    activeJob?.environment === environment ? activeJob : null,
  )
  const changeHistory = allHistory.filter((item) => CHANGE_ACTIONS.has(item.action || ''))
  const displayedHistory = historyFilter === 'changes' ? changeHistory : allHistory
  const rollbackTarget = overview?.rollback_target || null
  const currentMatchedTag = overview?.current_version
    ? releases.find((item) => item.full_version === overview.current_version)?.tag ||
      shortSemver(overview.current_version)
    : ''
  const hasIngressChange = Boolean(
    selectedRelease?.ingress_diff?.changed || selectedRelease?.tool_ingress_changed,
  )

  return (
    <div
      id="aiops-panel-releases"
      role="tabpanel"
      aria-labelledby="aiops-tab-releases"
      className="space-y-5"
    >
      {error && (
        <div
          role="alert"
          className="flex items-center gap-2.5 rounded-xl border border-state-destructive-border bg-state-destructive-hover px-4 py-3 system-xs-medium text-text-destructive"
        >
          <span aria-hidden="true" className="i-ri-error-warning-fill size-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}
      {recoveryWarning && recoveryWarning !== error && (
        <div
          role="alert"
          className="flex items-center gap-2.5 rounded-xl border border-state-destructive-border bg-state-destructive-hover px-4 py-3 system-xs-medium text-text-destructive"
        >
          <span aria-hidden="true" className="i-ri-error-warning-fill size-4 shrink-0" />
          <span>{recoveryWarning}</span>
        </div>
      )}
      {notice && (
        <div
          role="status"
          className="flex items-center gap-2.5 rounded-xl border border-state-success-active/60 bg-state-success-hover px-4 py-3 system-xs-medium text-text-success"
        >
          <span aria-hidden="true" className="i-ri-checkbox-circle-fill size-4 shrink-0" />
          <span>{notice}</span>
        </div>
      )}

      {/* 区块 1：当前环境运行状态英雄卡（聚焦：当前跑什么、是否健康、有无新版、紧急回退收敛为次级按钮） */}
      <LiquidGlassSurface
        as="section"
        variant="hero"
        interactive
        className="overflow-hidden rounded-2xl"
      >
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-divider-subtle bg-background-section-burn/35 px-6 py-4">
          <div className="flex items-start gap-3">
            <span
              aria-hidden="true"
              className="aiops-glass-pill flex size-9 shrink-0 items-center justify-center rounded-xl text-text-accent"
            >
              <span className="i-ri-git-branch-line size-4" />
            </span>
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="system-md-semibold text-text-primary">
                  {environmentName || environment}（{environment}）
                </h3>
                {!envIsControl && overview?.current_version && overview?.latest_release && (
                  overview.update_available ? (
                    <span className="inline-flex items-center gap-1 rounded-full border border-state-warning-active/40 bg-components-badge-bg-orange-soft px-2.5 py-0.5 text-[11px] font-medium text-text-warning">
                      <span aria-hidden="true" className="i-ri-arrow-up-circle-line size-3" />
                      <span>可升级至 {overview.latest_release.tag}</span>
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 rounded-full bg-components-badge-bg-green-soft px-2.5 py-0.5 text-[11px] font-medium text-text-success">
                      <span aria-hidden="true" className="i-ri-checkbox-circle-fill size-3" />
                      <span>已是最新正式版</span>
                    </span>
                  )
                )}
                <span
                  title="只读诊断边界（business_mutations: disabled）：禁止修改订单、配置、重算或重启业务服务"
                  className="inline-flex items-center gap-1 rounded-full border border-divider-accent/35 bg-components-badge-bg-blue-light-soft px-2.5 py-0.5 text-[11px] font-medium text-text-accent"
                >
                  <span aria-hidden="true" className="i-ri-shield-check-line size-3" />
                  <span>只读诊断保护</span>
                </span>
              </div>
              <p className="text-[11px] text-text-tertiary tabular-nums">
                最近探测：{formatEpoch(overview?.last_probed_at)}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {!envIsControl && overview?.enrolled && rollbackTarget && (
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={busy || loading}
                onClick={() => setConfirmRollback((prev) => !prev)}
              >
                <span aria-hidden="true" className="mr-1 i-ri-arrow-go-back-line size-3.5" />
                回退至上一版本
              </Button>
            )}
            <Button
              type="button"
              variant="secondary"
              size="small"
              disabled={busy || loading}
              onClick={() => void handleProbeLive()}
            >
              <span
                aria-hidden="true"
                className={`mr-1 i-ri-refresh-line size-3.5 ${busy || loading ? 'animate-spin' : ''}`}
              />
              {busy ? '探测中…' : '刷新实时版本'}
            </Button>
          </div>
        </div>

        {/* 紧急回退二次确认条（仅在用户主动点击顶部次级“回退至上一版本”后展开，平时零干扰） */}
        {!envIsControl && overview?.enrolled && rollbackTarget && confirmRollback && (
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-state-warning-active/35 bg-components-badge-bg-orange-soft/75 px-6 py-3.5 text-xs">
            <div className="space-y-1">
              <div className="flex items-center gap-1.5 font-medium text-text-primary">
                <span
                  aria-hidden="true"
                  className="i-ri-alert-line size-4 shrink-0 text-text-warning"
                />
                <span>
                  确认将 <strong>{environmentName || environment}</strong> 回退至上一已验版本{' '}
                  <code className="font-mono">{rollbackTarget.version}</code>？
                </span>
              </div>
              <p className="text-[11px] text-text-secondary tabular-nums">
                备份记录：{formatEpoch(rollbackTarget.recorded_at)} · Nginx 备份：
                {rollbackTarget.has_nginx_backup ? '含备份将自动联动恢复' : '无需回退 Nginx'}
                · 不影响业务库与租户配置
              </p>
            </div>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() => setConfirmRollback(false)}
              >
                取消
              </Button>
              <Button
                type="button"
                variant="primary"
                size="small"
                disabled={busy}
                onClick={() => void handleRollback()}
              >
                确认执行回滚
              </Button>
            </div>
          </div>
        )}

        <div className="grid gap-3 p-5 sm:grid-cols-3">
          <div className="aiops-glass-card rounded-xl px-4 py-3">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] text-text-tertiary">线上当前版本</span>
              {currentMatchedTag && (
                <span className="rounded bg-background-section-burn px-1.5 py-0.5 font-mono text-[10px] font-medium text-text-secondary">
                  {currentMatchedTag}
                </span>
              )}
            </div>
            <div className="mt-1 font-mono system-sm-semibold break-all text-text-primary">
              {overview?.current_version || (loading ? '加载中…' : '尚未探测（请点击刷新）')}
            </div>
          </div>

          <div className="aiops-glass-card rounded-xl px-4 py-3">
            <div className="text-[11px] text-text-tertiary">运行与健康状态</div>
            <div className="mt-1 flex items-center gap-2 system-sm-medium text-text-primary">
              <span
                aria-hidden="true"
                className={`size-2 shrink-0 rounded-full ${
                  overview?.health_ok === true
                    ? 'bg-state-success-solid'
                    : overview?.health_ok === false
                      ? 'bg-state-destructive-solid'
                      : 'bg-text-quaternary'
                }`}
              />
              <span>
                {overview?.health_ok === true
                  ? '运行正常'
                  : overview?.health_ok === false
                    ? '健康异常'
                    : '待探测'}
              </span>
            </div>
            <div className="mt-0.5 truncate font-mono text-[11px] text-text-tertiary">
              {overview?.runtime_mode === 'docker'
                ? `Docker 容器 · ${overview?.current_image_digest ? overview.current_image_digest.slice(0, 19) : '不可变 OCI 镜像'}`
                : overview?.runtime_mode === 'venv'
                  ? `Python ${overview?.python_minor || '3.12'} venv`
                  : overview?.python_minor
                    ? `Python ${overview.python_minor}`
                    : '—'}
            </div>
          </div>

          <div className="aiops-glass-card rounded-xl px-4 py-3">
            <div className="flex items-center justify-between gap-2">
              <div className="text-[11px] text-text-tertiary">公网 HTTPS 入口</div>
              {overview?.gateway_url && (
                <button
                  type="button"
                  aria-label={`复制 ${overview.gateway_url}`}
                  onClick={() => copyGatewayUrl(overview.gateway_url)}
                  className={`inline-flex cursor-pointer items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-medium transition-colors ${
                    gatewayCopied
                      ? 'bg-components-badge-bg-green-soft text-text-success'
                      : 'text-text-tertiary hover:bg-components-panel-bg hover:text-text-primary'
                  }`}
                >
                  <span
                    aria-hidden="true"
                    className={`size-3 ${gatewayCopied ? 'i-ri-check-line' : 'i-ri-file-copy-line'}`}
                  />
                  <span>{gatewayCopied ? '已复制' : '复制'}</span>
                </button>
              )}
            </div>
            <div className="mt-1 truncate font-mono text-xs text-text-secondary">
              {overview?.gateway_url || '—'}
            </div>
          </div>
        </div>
      </LiquidGlassSurface>

      {/* 控制面 41 说明横幅 */}
      {envIsControl && (
        <section className="flex items-start gap-3.5 rounded-2xl border border-divider-accent/40 bg-components-badge-bg-blue-light-soft/40 p-5">
          <span
            aria-hidden="true"
            className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-components-icon-bg-blue-soft text-text-accent"
          >
            <span className="i-ri-shield-keyhole-line size-5" />
          </span>
          <div>
            <h4 className="system-sm-semibold text-text-primary">控制面 41 发布说明</h4>
            <p className="mt-1 system-xs-regular text-text-secondary">
              41 为主控制面节点，按平台开发共识仅经受保护 GitHub CD 工作流发布与回滚，不在当前管理页自升级；下方可查阅官方正式版本的完整更新说明。
            </p>
          </div>
        </section>
      )}

      {/* 未自助接入客户主机提示 */}
      {!envIsControl && !overview?.enrolled ? (
        <section className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-dashed border-divider-regular bg-components-panel-bg p-5 shadow-xs">
          <div className="flex items-start gap-3">
            <span
              aria-hidden="true"
              className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-components-icon-bg-orange-soft text-text-warning"
            >
              <span className="i-ri-rocket-line size-5" />
            </span>
            <div className="space-y-1">
              <h4 className="system-sm-semibold text-text-primary">该客户主机尚未完成自助接入</h4>
              <p className="system-xs-regular text-text-secondary">
                Day-2 无损升级与回退复用主机钉扎指纹 SSH 通道；请先在「5 步自助开通向导」完成主机引导与冷装。
              </p>
            </div>
          </div>
          {onOpenWizard && (
            <Button type="button" variant="primary" size="small" onClick={onOpenWizard}>
              打开 5 步自助开通向导
            </Button>
          )}
        </section>
      ) : (
        /* 区块 2：单栏主焦点 —— 选择版本 → 查阅本次 Changelog → 影响预检 → 一键升级 */
        <LiquidGlassSurface
          as="section"
          variant="elevated"
          interactive
          className="space-y-4 rounded-2xl p-6"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-start gap-3">
              <span
                aria-hidden="true"
                className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-components-icon-bg-blue-soft text-text-accent"
              >
                <span
                  className={
                    envIsControl ? 'i-ri-file-list-3-line size-5' : 'i-ri-arrow-up-circle-line size-5'
                  }
                />
              </span>
              <div className="space-y-0.5">
                <h4 className="system-md-semibold text-text-primary">
                  {envIsControl ? '官方正式版本目录与更新日志' : '升级环境版本'}
                </h4>
                <p className="system-xs-regular text-text-tertiary">
                  {envIsControl
                    ? '查看各正式版本的变更摘要与完整发布说明。'
                    : '选择官方正式版查看本次更新内容，平滑切换容器镜像并自动核验入口与公网健康。'}
                </p>
              </div>
            </div>
            {releases.length > 0 && (
              <span className="rounded-full bg-background-section-burn px-2.5 py-1 text-[11px] text-text-tertiary tabular-nums">
                共 {releases.length} 个正式版
              </span>
            )}
          </div>

          {/* 目标版本选择器 */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="system-xs-medium text-text-secondary">
                {envIsControl ? '查看正式版本' : '目标官方正式版本'}
              </span>
              {overview?.catalog_updated_at && (
                <span className="text-[11px] text-text-tertiary tabular-nums">
                  目录同步于 {formatEpoch(overview.catalog_updated_at)}
                </span>
              )}
            </div>

            <Popover
              open={releasePickerOpen}
              onOpenChange={(nextOpen) => {
                setReleasePickerOpen(nextOpen)
                if (!nextOpen) setReleaseQuery('')
              }}
            >
              <PopoverTrigger
                role="combobox"
                aria-label="目标官方正式版本"
                aria-expanded={releasePickerOpen}
                aria-haspopup="listbox"
                aria-controls="aiops-release-picker-listbox"
                disabled={busy || releases.length === 0}
                className="flex h-11 w-full cursor-pointer items-center justify-between gap-2.5 rounded-xl border border-divider-regular bg-components-input-bg-normal px-3.5 text-left text-xs text-text-primary transition-colors hover:border-divider-deep focus-visible:border-state-accent-solid focus-visible:ring-2 focus-visible:ring-state-accent-solid/25 focus-visible:outline-hidden disabled:cursor-not-allowed disabled:opacity-50"
              >
                {selectedRelease ? (
                  <span className="flex min-w-0 flex-1 items-center gap-2">
                    <span className="shrink-0 font-mono text-sm font-semibold text-text-primary">
                      {selectedRelease.tag}
                    </span>
                    {overview?.latest_release?.tag === selectedRelease.tag && (
                      <span className="shrink-0 rounded-full bg-components-badge-bg-blue-light-soft px-2 py-0.5 text-[10px] font-medium text-text-accent">
                        最新
                      </span>
                    )}
                    {overview?.current_version === selectedRelease.full_version && (
                      <span className="shrink-0 rounded-full bg-components-badge-bg-green-soft px-2 py-0.5 text-[10px] font-medium text-text-success">
                        当前线上
                      </span>
                    )}
                    {!envIsControl &&
                      (selectedRelease.image_ready ? (
                        <span className="shrink-0 rounded-full bg-components-badge-bg-green-soft px-2 py-0.5 text-[10px] font-medium text-text-success">
                          镜像就绪
                        </span>
                      ) : (
                        <span className="shrink-0 rounded-full bg-components-badge-bg-orange-soft px-2 py-0.5 text-[10px] font-medium text-text-warning">
                          镜像构建中
                        </span>
                      ))}
                    <span className="min-w-0 truncate text-text-secondary">
                      {cleanReleaseSummary(selectedRelease)}
                    </span>
                  </span>
                ) : (
                  <span className="text-text-quaternary">等待同步官方标签目录…</span>
                )}
                <span
                  aria-hidden="true"
                  className={`i-ri-arrow-down-s-line size-4 shrink-0 text-text-tertiary transition-transform ${
                    releasePickerOpen ? 'rotate-180 text-text-accent' : ''
                  }`}
                />
              </PopoverTrigger>

              <PopoverContent
                placement="bottom-start"
                sideOffset={6}
                className="aiops-glass-refract-surface w-(--anchor-width) max-w-[calc(100vw-2rem)] overflow-hidden p-0! shadow-xl"
              >
                <div className="border-b border-divider-subtle bg-background-section-burn/65 p-2.5">
                  {releases.length > 5 ? (
                    <div className="relative">
                      <span
                        aria-hidden="true"
                        className="pointer-events-none absolute top-1/2 left-2.5 i-ri-search-line size-3.5 -translate-y-1/2 text-text-tertiary"
                      />
                      <input
                        type="search"
                        aria-label="搜索官方正式版本"
                        placeholder="搜索版本号（如 v1.46.0）、SHA 或更新内容…"
                        value={releaseQuery}
                        onChange={(e) => setReleaseQuery(e.target.value)}
                        className="h-8 w-full rounded-lg border border-divider-subtle bg-components-panel-bg pr-7 pl-8 text-xs text-text-primary placeholder:text-text-quaternary focus:border-state-accent-solid focus:outline-hidden"
                      />
                      {releaseQuery && (
                        <button
                          type="button"
                          aria-label="清空版本搜索"
                          onClick={() => setReleaseQuery('')}
                          className="absolute top-1/2 right-2 -translate-y-1/2 cursor-pointer text-text-tertiary hover:text-text-primary"
                        >
                          <span aria-hidden="true" className="i-ri-close-line size-3.5" />
                        </button>
                      )}
                    </div>
                  ) : (
                    <div className="px-1 text-[11px] font-medium text-text-tertiary">
                      选择官方正式版（共 {releases.length} 个）
                    </div>
                  )}
                </div>

                <div
                  id="aiops-release-picker-listbox"
                  role="listbox"
                  aria-label="官方正式版本列表"
                  className="max-h-80 space-y-1 overflow-y-auto p-1.5"
                >
                  {filteredReleases.length === 0 ? (
                    <p className="py-6 text-center text-xs text-text-tertiary">
                      无匹配的官方正式版本
                    </p>
                  ) : (
                    filteredReleases.map((item) => {
                      const isSelected = selectedRelease?.tag === item.tag
                      const isLatest = overview?.latest_release?.tag === item.tag
                      const isCurrent = overview?.current_version === item.full_version
                      const itemIngressChanged = Boolean(
                        item.ingress_diff?.changed || item.tool_ingress_changed,
                      )
                      return (
                        <button
                          key={item.tag}
                          type="button"
                          role="option"
                          aria-selected={isSelected}
                          onClick={() => {
                            setSelectedTag(item.tag)
                            setConfirmUpgrade(false)
                            setChangelogExpanded(false)
                            setShowIntermediateNotes(false)
                            setReleasePickerOpen(false)
                            setReleaseQuery('')
                          }}
                          className={`flex w-full cursor-pointer items-start justify-between gap-2.5 rounded-lg border px-3 py-2.5 text-left transition-colors ${
                            isSelected
                              ? 'border-state-accent-solid/50 bg-state-accent-hover/75'
                              : 'border-transparent hover:bg-background-section-burn/80'
                          }`}
                        >
                          <div className="min-w-0 flex-1 space-y-1">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span
                                className={`font-mono text-xs font-semibold ${
                                  isSelected ? 'text-text-accent' : 'text-text-primary'
                                }`}
                              >
                                {item.tag}
                              </span>
                              <span className="rounded bg-background-section-burn px-1.5 py-0.5 font-mono text-[10px] text-text-tertiary">
                                {item.short_sha || item.full_version}
                              </span>
                              {item.released_at && (
                                <span className="text-[10px] text-text-tertiary tabular-nums">
                                  {item.released_at.slice(0, 10)}
                                </span>
                              )}
                              {isCurrent && (
                                <span className="rounded-full bg-components-badge-bg-green-soft px-1.5 py-0.5 text-[10px] font-medium text-text-success">
                                  当前运行
                                </span>
                              )}
                              {isLatest && (
                                <span className="rounded-full bg-components-badge-bg-blue-light-soft px-1.5 py-0.5 text-[10px] font-medium text-text-accent">
                                  最新
                                </span>
                              )}
                              {!envIsControl && itemIngressChanged && (
                                <span className="rounded-full bg-components-badge-bg-orange-soft px-1.5 py-0.5 text-[10px] font-medium text-text-warning">
                                  含入口更新
                                </span>
                              )}
                              {!envIsControl &&
                                (item.image_ready ? (
                                  <span className="rounded-full bg-components-badge-bg-green-soft px-1.5 py-0.5 text-[10px] font-medium text-text-success">
                                    镜像就绪
                                  </span>
                                ) : (
                                  <span className="rounded-full bg-background-section-burn px-1.5 py-0.5 text-[10px] font-medium text-text-tertiary">
                                    镜像构建中
                                  </span>
                                ))}
                            </div>
                            <p className="line-clamp-2 text-[11px] leading-snug text-text-secondary">
                              {cleanReleaseSummary(item)}
                            </p>
                          </div>
                          {isSelected && (
                            <span
                              aria-hidden="true"
                              className="mt-0.5 i-ri-check-line size-4 shrink-0 text-text-accent"
                            />
                          )}
                        </button>
                      )
                    })
                  )}
                </div>
              </PopoverContent>
            </Popover>
          </div>

          {/* 专属更新说明（Changelog）卡片 */}
          {selectedRelease && (
            <div className="space-y-3 rounded-xl border border-divider-subtle bg-components-panel-bg/80 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-divider-subtle pb-2.5">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    aria-hidden="true"
                    className="i-ri-file-list-3-line size-4 text-text-accent"
                  />
                  <h5 className="system-sm-semibold text-text-primary">
                    {selectedRelease.tag} 版本更新说明
                  </h5>
                  <span className="rounded bg-background-section-burn px-1.5 py-0.5 font-mono text-[11px] text-text-tertiary">
                    {selectedRelease.full_version}
                  </span>
                  {selectedRelease.released_at && (
                    <span className="text-[11px] text-text-tertiary tabular-nums">
                      {selectedRelease.released_at.slice(0, 10)}
                    </span>
                  )}
                </div>

                {intermediateReleases.length > 1 && (
                  <div className="flex items-center gap-2">
                    <span className="rounded-full bg-components-badge-bg-blue-light-soft px-2 py-0.5 text-[11px] font-medium text-text-accent tabular-nums">
                      距当前线上跨越 {intermediateReleases.length} 个正式版
                    </span>
                    <button
                      type="button"
                      onClick={() => setShowIntermediateNotes((prev) => !prev)}
                      className="cursor-pointer text-xs font-medium text-text-accent hover:underline"
                    >
                      {showIntermediateNotes
                        ? `仅看 ${selectedRelease.tag}`
                        : `查看区间全部 ${intermediateReleases.length} 个版本说明`}
                    </button>
                  </div>
                )}
              </div>

              {showIntermediateNotes && intermediateReleases.length > 1 ? (
                <div className="max-h-96 space-y-4 overflow-y-auto pr-1">
                  {intermediateReleases.map((rel) => (
                    <div
                      key={rel.tag}
                      className="space-y-2 border-b border-divider-subtle/70 pb-3 last:border-b-0 last:pb-0"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-semibold text-text-primary">
                          {rel.tag}
                        </span>
                        {rel.released_at && (
                          <span className="text-[11px] text-text-tertiary tabular-nums">
                            {rel.released_at.slice(0, 10)}
                          </span>
                        )}
                      </div>
                      <ReleaseChangelogBody
                        sections={rel.changelog_sections || []}
                        fallbackSummary={cleanReleaseSummary(rel)}
                        expanded
                        onToggleExpand={() => {}}
                      />
                    </div>
                  ))}
                </div>
              ) : (
                <ReleaseChangelogBody
                  sections={selectedRelease.changelog_sections || []}
                  fallbackSummary={cleanReleaseSummary(selectedRelease)}
                  expanded={changelogExpanded}
                  onToggleExpand={() => setChangelogExpanded((prev) => !prev)}
                />
              )}
            </div>
          )}

          {/* 精简升级影响预检条 + 升级主操作栏（仅已接入客户环境可见） */}
          {!envIsControl && selectedRelease && (
            <>
              <div
                className={`rounded-xl border px-4 py-3 text-xs ${
                  hasIngressChange
                    ? 'border-state-warning-active/40 bg-components-badge-bg-orange-soft/45'
                    : 'border-divider-subtle bg-background-section-burn/45'
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-text-primary">
                    <span
                      aria-hidden="true"
                      className={`size-4 shrink-0 ${
                        hasIngressChange
                          ? 'i-ri-alert-line text-text-warning'
                          : 'i-ri-lock-line text-text-success'
                      }`}
                    />
                    <span className="font-medium">
                      {hasIngressChange
                        ? '检测到受控 Nginx 入口变更（升级时自动备份并经 nginx -t 校验同步）'
                        : '入口路由无变化 · 客户配置、业务库与密钥受零触碰保护（异常自动回退原版本）'}
                    </span>
                  </div>
                  {selectedRelease.image_ready && selectedRelease.image_digest && (
                    <span className="font-mono text-[11px] text-text-tertiary">
                      OCI {selectedRelease.image_digest.slice(0, 19)}
                    </span>
                  )}
                </div>

                {hasIngressChange && (
                  <div className="mt-2.5 space-y-1.5 border-t border-divider-subtle/70 pt-2">
                    {selectedRelease.ingress_diff.added_routes.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-text-secondary">
                        <span>新增放行路由：</span>
                        {selectedRelease.ingress_diff.added_routes.map((r) => (
                          <code
                            key={r}
                            className="rounded-md bg-components-badge-bg-green-soft px-2 py-0.5 font-mono text-text-success"
                          >
                            {r}
                          </code>
                        ))}
                      </div>
                    )}
                    {selectedRelease.ingress_diff.removed_routes.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-text-secondary">
                        <span>移除路由：</span>
                        {selectedRelease.ingress_diff.removed_routes.map((r) => (
                          <code
                            key={r}
                            className="rounded-md bg-components-badge-bg-red-soft px-2 py-0.5 font-mono text-text-destructive"
                          >
                            {r}
                          </code>
                        ))}
                      </div>
                    )}
                    {selectedRelease.tool_ingress_changed && (
                      <div className="text-[11px] text-text-warning">
                        工具回调白名单入口将随本版本自动原子同步。
                      </div>
                    )}
                  </div>
                )}
              </div>

              <div className="space-y-3 pt-1">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  {!confirmUpgrade ? (
                    <div className="flex flex-wrap items-center gap-3">
                      <Button
                        type="button"
                        variant="primary"
                        disabled={
                          busy || !selectedRelease || !selectedRelease.image_ready || sameAsCurrent
                        }
                        onClick={() => setConfirmUpgrade(true)}
                      >
                        <span aria-hidden="true" className="mr-1.5 i-ri-rocket-2-line size-4" />
                        {sameAsCurrent
                          ? '当前已是该版本'
                          : !selectedRelease?.image_ready
                            ? '等待该版本 OCI 镜像发布…'
                            : '一键无损滚动升级'}
                      </Button>
                      {!sameAsCurrent && !selectedRelease?.image_ready && (
                        <span className="flex items-center gap-1 text-xs text-text-tertiary">
                          <span aria-hidden="true" className="i-ri-information-line size-3.5" />
                          <span>新版本定版后镜像约需数分钟推送至镜像仓，推送完成后刷新页面即可升级</span>
                        </span>
                      )}
                    </div>
                  ) : (
                    <span className="text-xs font-medium text-text-accent">请确认下方升级参数</span>
                  )}

                  <label className="flex cursor-pointer items-center gap-2 text-xs text-text-secondary select-none">
                    <input
                      type="checkbox"
                      checked={forceDrain}
                      disabled={
                        busy || !selectedRelease || !selectedRelease.image_ready || sameAsCurrent
                      }
                      onChange={(e) => setForceDrain(e.target.checked)}
                      className="size-3.5 rounded border-divider-deep accent-state-accent-solid disabled:cursor-not-allowed disabled:opacity-50"
                    />
                    <span>强制立即切换（跳过在飞诊断排空等待）</span>
                  </label>
                </div>

                {confirmUpgrade && (
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-state-accent-solid/45 bg-components-badge-bg-blue-light-soft p-3.5 text-xs">
                    <span className="text-text-primary">
                      确认将 <strong>{environmentName || environment}</strong> 无损升级至{' '}
                      <strong>{selectedRelease.full_version}</strong>？
                      {forceDrain
                        ? '（已勾选强制立即切换，将跳过在飞诊断排空等待；不动客户配置与数据，失败自动回退）'
                        : '（默认先等待在飞诊断排空再切换；不动客户配置与数据，失败自动回退）'}
                    </span>
                    <div className="flex gap-2">
                      <Button
                        type="button"
                        variant="secondary"
                        size="small"
                        onClick={() => setConfirmUpgrade(false)}
                      >
                        取消
                      </Button>
                      <Button
                        type="button"
                        variant="primary"
                        size="small"
                        onClick={() => void handleUpgrade()}
                      >
                        确认执行升级
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            </>
          )}
        </LiquidGlassSurface>
      )}

      {/* 实时流水线与回执 */}
      {activeJob && (
        <section className="space-y-4 rounded-2xl border border-divider-accent/50 bg-components-panel-bg p-6 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-divider-subtle pb-3">
            <div className="flex items-center gap-2">
              <span aria-hidden="true" className={`size-4 ${jobStatusMeta(activeJob).iconClass}`} />
              <h4 className="system-sm-semibold text-text-primary">
                {ACTION_TITLES[activeJob.action || ''] || activeJob.action}进度 ·{' '}
                {activeJob.job_id || '实时'}
              </h4>
            </div>
            <span
              className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${jobStatusMeta(activeJob).badgeClass}`}
            >
              {jobStatusMeta(activeJob).label}
            </span>
          </div>
          {Array.isArray(activeJob.steps) && activeJob.steps.length > 0 && (
            <div className="space-y-2">
              {activeJob.steps.map((s) => (
                <div
                  key={s.step}
                  className={`flex items-center justify-between rounded-xl border px-3.5 py-2 text-xs ${
                    s.state === 'passed'
                      ? 'border-state-success-active/35 bg-components-badge-bg-green-soft/50'
                      : s.state === 'failed'
                        ? 'border-state-destructive-border bg-components-badge-bg-red-soft/60'
                        : s.state === 'running'
                          ? 'border-divider-accent bg-components-badge-bg-blue-light-soft/60'
                          : 'border-divider-subtle bg-background-section-burn/50'
                  }`}
                >
                  <span className="flex items-center gap-2 text-text-primary">
                    <span
                      aria-hidden="true"
                      className={`size-3.5 ${
                        s.state === 'passed'
                          ? 'i-ri-checkbox-circle-fill text-text-success'
                          : s.state === 'failed'
                            ? 'i-ri-close-circle-fill text-text-destructive'
                            : s.state === 'running'
                              ? 'i-ri-loader-2-line animate-spin text-text-accent'
                              : 'i-ri-time-line text-text-tertiary'
                      }`}
                    />
                    <span>{STEP_TITLES[s.step] || s.step}</span>
                  </span>
                  <span
                    className={`font-medium ${
                      s.state === 'passed'
                        ? 'text-text-success'
                        : s.state === 'failed'
                          ? 'text-text-destructive'
                          : 'text-text-tertiary'
                    }`}
                  >
                    {s.state === 'passed'
                      ? '完成'
                      : s.state === 'failed'
                        ? '失败'
                        : s.state === 'running'
                          ? '执行中'
                          : s.state === 'skipped'
                            ? '跳过'
                            : '待执行'}
                    {s.reason ? ` (${s.reason})` : ''}
                  </span>
                </div>
              ))}
            </div>
          )}
          {activeJob.state === 'completed' && activeJob.passed && (
            <div className="space-y-2 rounded-xl border border-state-success-active/40 bg-components-badge-bg-green-soft/45 p-4 text-xs text-text-secondary">
              {activeJob.from_version && activeJob.to_version && (
                <div className="font-medium text-text-primary">
                  版本变更：<code className="font-mono">{activeJob.from_version}</code> →{' '}
                  <code className="font-mono">{activeJob.to_version}</code>
                </div>
              )}
              {typeof activeJob.untouched_config_verified === 'boolean' && (
                <div>
                  配置与数据零触碰核验：
                  {activeJob.untouched_config_verified ? '通过（SHA-256 一致）' : '未确认'} · 受控
                  Nginx 更新：{activeJob.nginx_changed ? '已同步重载' : '无变更'} · 公网冒烟：
                  {activeJob.smoke_passed ? '通过' : '未确认'}
                </div>
              )}
              <div className="text-text-tertiary">
                诚实边界：业务语义准确率当前为 <strong>unconfirmed</strong>
                （自动化只证明进程健康、只读契约与公网 401/200 路由，不替代真实故障签收）。
              </div>
            </div>
          )}
        </section>
      )}

      {/* 区块 3：本环境变更与探测记录（自动衔接排队/执行中任务并展示完整探测版本与状态） */}
      {(!envIsControl || allHistory.length > 0) && (
        <section className="overflow-hidden rounded-2xl border border-components-panel-border bg-components-panel-bg shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-divider-subtle px-6 py-4">
            <div className="flex items-start gap-2.5">
              <span
                aria-hidden="true"
                className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-lg bg-components-icon-bg-indigo-soft text-text-accent"
              >
                <span className="i-ri-history-line size-4" />
              </span>
              <div>
                <h4 className="system-sm-semibold text-text-primary">本环境变更与探测记录</h4>
                <p className="text-[11px] text-text-tertiary">
                  仅记录对 {environmentName || environment} 执行过的升级、回退、初始部署与实时探测操作
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div
                role="group"
                aria-label="筛选环境操作记录"
                className="inline-flex rounded-lg border border-divider-subtle bg-background-section-burn/70 p-0.5 text-[11px]"
              >
                <button
                  type="button"
                  onClick={() => setHistoryFilter('all')}
                  className={`cursor-pointer rounded-md px-2.5 py-1 font-medium transition-colors ${
                    historyFilter === 'all'
                      ? 'bg-components-panel-bg text-text-primary shadow-xs'
                      : 'text-text-tertiary hover:text-text-primary'
                  }`}
                >
                  全部记录（{allHistory.length}）
                </button>
                <button
                  type="button"
                  onClick={() => setHistoryFilter('changes')}
                  className={`cursor-pointer rounded-md px-2.5 py-1 font-medium transition-colors ${
                    historyFilter === 'changes'
                      ? 'bg-components-panel-bg text-text-primary shadow-xs'
                      : 'text-text-tertiary hover:text-text-primary'
                  }`}
                >
                  仅看变更（{changeHistory.length}）
                </button>
              </div>
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={loading}
                onClick={() => void loadOverview(environment)}
              >
                <span
                  aria-hidden="true"
                  className={`mr-1 i-ri-refresh-line size-3.5 ${loading ? 'animate-spin' : ''}`}
                />
                刷新记录
              </Button>
            </div>
          </div>

          {displayedHistory.length === 0 ? (
            <p className="px-6 py-6 text-center text-xs text-text-tertiary">
              {historyFilter === 'changes'
                ? '本环境暂无版本升级、回退或部署变更记录。'
                : '本环境暂无操作记录。'}
            </p>
          ) : (
            <div className="divide-y divide-divider-subtle">
              {displayedHistory.map((item) => {
                const status = jobStatusMeta(item)
                const tag =
                  item.target_tag ||
                  stringField(item.request, 'target_tag') ||
                  stringField(item.result, 'target_tag')
                const reqTargetVer =
                  stringField(item.request, 'target_full_version') ||
                  stringField(item.request, 'target_version')
                const probedVer =
                  item.current_version || stringField(item.result, 'current_version')
                const probedHealth =
                  typeof item.health_ok === 'boolean'
                    ? item.health_ok
                    : boolField(item.result, 'health_ok')
                const gatewayUrl =
                  stringField(item.result, 'gateway_url') ||
                  stringField(item.request, 'gateway_url')

                return (
                  <div
                    key={item.job_id || `${item.action}-${item.updated_at}`}
                    className="flex flex-wrap items-center justify-between gap-2 px-6 py-3 text-xs transition-colors hover:bg-background-section-burn/40"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span aria-hidden="true" className={`size-3.5 shrink-0 ${status.iconClass}`} />
                      <span className="font-medium text-text-primary">
                        {ACTION_TITLES[item.action || ''] || item.action}
                      </span>

                      {tag && (
                        <span className="rounded bg-background-section-burn px-1.5 py-0.5 font-mono text-[11px] text-text-secondary">
                          {tag}
                        </span>
                      )}

                      {item.from_version && item.to_version ? (
                        <span className="font-mono text-[11px] text-text-secondary">
                          {item.from_version} → {item.to_version}
                        </span>
                      ) : reqTargetVer &&
                        (item.action === 'environment_upgrade' ||
                          item.action === 'environment_rollback') ? (
                        <span className="font-mono text-[11px] text-text-tertiary">
                          目标 {reqTargetVer}
                        </span>
                      ) : null}

                      {item.action === 'release_probe' && probedVer && (
                        <span className="font-mono text-[11px] text-text-secondary">
                          线上 {probedVer}
                          {probedHealth === true
                            ? ' · 健康正常'
                            : probedHealth === false
                              ? ' · 健康异常'
                              : ''}
                        </span>
                      )}

                      {(item.action === 'infra_provision' ||
                        item.action === 'publish_environment') &&
                        gatewayUrl && (
                          <span className="font-mono text-[11px] text-text-tertiary">
                            {gatewayUrl}
                          </span>
                        )}

                      {(item.nginx_changed || item.tool_nginx_changed) && (
                        <span className="rounded-full bg-components-badge-bg-blue-light-soft px-2 py-0.5 text-[10px] font-medium text-text-accent">
                          入口已同步
                        </span>
                      )}
                      {item.rolled_back_automatically && (
                        <span className="rounded-full bg-components-badge-bg-orange-soft px-2 py-0.5 text-[10px] font-medium text-text-warning">
                          已自动回退兜底
                        </span>
                      )}
                    </div>

                    <div className="flex items-center gap-3 text-text-tertiary tabular-nums">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${status.badgeClass}`}
                      >
                        {status.label}
                      </span>
                      <span>{formatEpoch(item.updated_at || item.created_at)}</span>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </section>
      )}
    </div>
  )
}
