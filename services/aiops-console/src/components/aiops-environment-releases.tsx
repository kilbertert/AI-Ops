import { Button } from './ui/button'
import { Checkbox } from './ui/checkbox'
import { Chip } from './ui/chip'
import { Popover, PopoverContent, PopoverTrigger } from './ui/popover'
import { SegmentedControl, SegmentedOption } from './ui/segmented-control'
import { StatusDot } from './ui/status-dot'
import { Surface } from './ui/surface'
import { useEffect, useRef, useState } from 'react'
import { manage } from '../lib/manage'
import {
  ACTION_TITLES,
  boolField,
  CHANGE_ACTIONS,
  cleanReleaseSummary,
  formatEpoch,
  hasUnconfirmedPostSwitchState,
  jobStatusMeta,
  latestPostSwitchWarning,
  postSwitchWarning,
  ReleaseChangelogBody,
  shortSemver,
  STEP_TITLES,
  stringField,
  type ReleaseJob,
  type ReleaseOverview,
} from './aiops-environment-releases-shared'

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
  const releaseListboxRef = useRef<HTMLDivElement>(null)
  const releaseSearchRef = useRef<HTMLInputElement>(null)
  const pendingPickerFocusRef = useRef<'first' | 'last' | 'selected' | null>(null)
  busyRef.current = busy

  function restoreReleaseTriggerFocus() {
    document.getElementById('aiops-release-picker-trigger')?.focus()
  }

  function getReleasePickerOptions(): HTMLButtonElement[] {
    return Array.from(
      releaseListboxRef.current?.querySelectorAll<HTMLButtonElement>(
        'button[role="option"]:not(:disabled)',
      ) ?? [],
    )
  }

  function closeReleasePicker(restoreFocus = false) {
    setReleasePickerOpen(false)
    setReleaseQuery('')
    if (restoreFocus) restoreReleaseTriggerFocus()
  }

  useEffect(() => {
    if (!releasePickerOpen) return
    const target = pendingPickerFocusRef.current
    pendingPickerFocusRef.current = null
    if (!target) return
    const options = getReleasePickerOptions()
    if (!options.length) return
    if (target === 'last') {
      options[options.length - 1]?.focus()
    } else if (target === 'selected') {
      const current = options.find((el) => el.getAttribute('aria-selected') === 'true')
      ;(current ?? options[0])?.focus()
    } else {
      options[0]?.focus()
    }
  }, [releasePickerOpen])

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
      className="space-y-6"
    >
      {error && (
        <div
          role="alert"
          className="flex items-start gap-3 rounded-[16px] border border-md-error/30 bg-md-error-container px-4 py-3.5 md-body-medium text-md-on-error-container"
        >
          <span
            aria-hidden="true"
            className="mt-0.5 i-ri-error-warning-fill size-5 shrink-0 text-md-error"
          />
          <span>{error}</span>
        </div>
      )}
      {recoveryWarning && recoveryWarning !== error && (
        <div
          role="alert"
          className="flex items-start gap-3 rounded-[16px] border border-md-error/30 bg-md-error-container px-4 py-3.5 md-body-medium text-md-on-error-container"
        >
          <span
            aria-hidden="true"
            className="mt-0.5 i-ri-error-warning-fill size-5 shrink-0 text-md-error"
          />
          <span>{recoveryWarning}</span>
        </div>
      )}
      {notice && (
        <div
          role="status"
          className="flex items-start gap-3 rounded-[16px] border border-md-success/30 bg-md-success-container px-4 py-3.5 md-body-medium text-md-on-success-container"
        >
          <span
            aria-hidden="true"
            className="mt-0.5 i-ri-checkbox-circle-fill size-5 shrink-0 text-md-success"
          />
          <span>{notice}</span>
        </div>
      )}

      {/* 区块 1：M3 当前环境运行状态英雄卡 */}
      <Surface
        as="section"
        variant="lowest"
        radius="2xl"
        className="overflow-hidden border border-md-outline-variant/60 shadow-md-1"
      >
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-md-outline-variant/60 px-6 py-5">
          <div className="flex min-w-0 items-start gap-3.5">
            <span
              aria-hidden="true"
              className="flex size-11 shrink-0 items-center justify-center rounded-[14px] bg-md-primary-container text-md-on-primary-container"
            >
              <span className="i-ri-git-branch-line size-5" />
            </span>
            <div className="min-w-0 space-y-1.5">
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <h3 className="md-title-large text-md-on-surface">
                  {environmentName || environment}（{environment}）
                </h3>
                {currentMatchedTag && (
                  <span className="md-headline-small font-mono text-md-primary">
                    {currentMatchedTag}
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {!envIsControl && overview?.current_version && overview?.latest_release && (
                  overview.update_available ? (
                    <Chip tone="warning" size="sm" icon="i-ri-arrow-up-circle-line">
                      可升级至 {overview.latest_release.tag}
                    </Chip>
                  ) : (
                    <Chip tone="success" size="sm" icon="i-ri-checkbox-circle-fill">
                      已是最新正式版
                    </Chip>
                  )
                )}
                <Chip
                  tone="primary"
                  size="sm"
                  icon="i-ri-shield-check-line"
                  title="只读诊断边界（business_mutations: disabled）：禁止修改订单、配置、重算或重启业务服务"
                >
                  只读诊断保护
                </Chip>
                <span className="md-body-small text-md-on-surface-variant tabular-nums">
                  最近探测：{formatEpoch(overview?.last_probed_at)}
                </span>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {!envIsControl && overview?.enrolled && rollbackTarget && (
              <Button
                type="button"
                variant="outlined"
                tone="destructive"
                size="small"
                aria-expanded={confirmRollback}
                aria-controls="aiops-release-rollback-confirm"
                disabled={busy || loading}
                onClick={() => setConfirmRollback((prev) => !prev)}
              >
                <span aria-hidden="true" className="i-ri-arrow-go-back-line size-4" />
                回退至上一版本
              </Button>
            )}
            <Button
              type="button"
              variant="tonal"
              size="small"
              disabled={busy || loading}
              onClick={() => void handleProbeLive()}
            >
              <span
                aria-hidden="true"
                className={`i-ri-refresh-line size-4 ${busy || loading ? 'animate-spin' : ''}`}
              />
              {busy ? '探测中…' : '刷新实时版本'}
            </Button>
          </div>
        </div>

        {/* 紧急回退二次确认条（按需展开） */}
        {!envIsControl && overview?.enrolled && rollbackTarget && confirmRollback && (
          <div
            id="aiops-release-rollback-confirm"
            className="mx-6 mt-5 flex flex-wrap items-center justify-between gap-4 rounded-[16px] border border-md-error/30 bg-md-error-container/75 p-4 text-md-on-error-container"
          >
            <div className="space-y-1">
              <div className="flex items-center gap-2 md-title-small">
                <span
                  aria-hidden="true"
                  className="i-ri-alert-line size-4 shrink-0 text-md-error"
                />
                <span>
                  确认将 <strong className="font-semibold">{environmentName || environment}</strong>{' '}
                  回退至上一已验版本{' '}
                  <code className="rounded-[6px] bg-md-surface-container-lowest/80 px-1.5 py-0.5 font-mono md-body-small text-md-on-surface">
                    {rollbackTarget.version}
                  </code>
                  ？
                </span>
              </div>
              <p className="md-body-small text-md-on-error-container/85 tabular-nums">
                备份记录：{formatEpoch(rollbackTarget.recorded_at)} · Nginx 备份：
                {rollbackTarget.has_nginx_backup ? '含备份将自动联动恢复' : '无需回退 Nginx'}
                · 不影响业务库与租户配置
              </p>
            </div>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="outlined"
                size="small"
                onClick={() => setConfirmRollback(false)}
              >
                取消
              </Button>
              <Button
                type="button"
                variant="filled"
                tone="destructive"
                size="small"
                disabled={busy}
                onClick={() => void handleRollback()}
              >
                确认执行回滚
              </Button>
            </div>
          </div>
        )}

        <div className="grid gap-3.5 p-6 sm:grid-cols-3">
          <div className="rounded-[16px] bg-md-surface-container-low p-4">
            <div className="flex items-center justify-between gap-2">
              <span className="md-label-medium text-md-on-surface-variant">线上当前版本</span>
              {currentMatchedTag && (
                <Chip size="sm" tone="neutral" className="font-mono">
                  {currentMatchedTag}
                </Chip>
              )}
            </div>
            <div className="mt-2 font-mono md-title-small break-all text-md-on-surface">
              {overview?.current_version || (loading ? '加载中…' : '尚未探测（请点击刷新）')}
            </div>
          </div>

          <div className="rounded-[16px] bg-md-surface-container-low p-4">
            <div className="md-label-medium text-md-on-surface-variant">运行与健康状态</div>
            <div className="mt-2 flex items-center gap-2 md-title-small text-md-on-surface">
              <StatusDot
                status={
                  overview?.health_ok === true
                    ? 'success'
                    : overview?.health_ok === false
                      ? 'error'
                      : 'default'
                }
                size="medium"
              />
              <span>
                {overview?.health_ok === true
                  ? '运行正常'
                  : overview?.health_ok === false
                    ? '健康异常'
                    : '待探测'}
              </span>
            </div>
            <div className="mt-1 truncate font-mono md-body-small text-md-on-surface-variant">
              {overview?.runtime_mode === 'docker'
                ? `Docker 容器 · ${overview?.current_image_digest ? overview.current_image_digest.slice(0, 19) : '不可变 OCI 镜像'}`
                : overview?.runtime_mode === 'venv'
                  ? `Python ${overview?.python_minor || '3.12'} venv`
                  : overview?.python_minor
                    ? `Python ${overview.python_minor}`
                    : '—'}
            </div>
          </div>

          <div className="rounded-[16px] bg-md-surface-container-low p-4">
            <div className="flex items-center justify-between gap-2">
              <div className="md-label-medium text-md-on-surface-variant">公网 HTTPS 入口</div>
              {overview?.gateway_url && (
                <button
                  type="button"
                  aria-label={`复制 ${overview.gateway_url}`}
                  onClick={() => copyGatewayUrl(overview.gateway_url)}
                  className={`md-state-layer md-focus-ring inline-flex cursor-pointer items-center gap-1 rounded-full px-2.5 py-0.5 md-label-small transition-colors ${
                    gatewayCopied
                      ? 'bg-md-success-container text-md-on-success-container'
                      : 'bg-md-surface-container-high text-md-on-surface-variant hover:text-md-on-surface'
                  }`}
                >
                  <span
                    aria-hidden="true"
                    className={`size-3.5 ${gatewayCopied ? 'i-ri-check-line' : 'i-ri-file-copy-line'}`}
                  />
                  <span>{gatewayCopied ? '已复制' : '复制'}</span>
                </button>
              )}
            </div>
            <div className="mt-2 truncate font-mono md-body-medium text-md-on-surface">
              {overview?.gateway_url || '—'}
            </div>
          </div>
        </div>
      </Surface>

      {/* 控制面 41 说明横幅 */}
      {envIsControl && (
        <section className="flex items-start gap-4 rounded-[20px] border border-md-primary/25 bg-md-primary-container/35 p-5 text-md-on-surface">
          <span
            aria-hidden="true"
            className="flex size-10 shrink-0 items-center justify-center rounded-[12px] bg-md-primary-container text-md-on-primary-container"
          >
            <span className="i-ri-shield-keyhole-line size-5" />
          </span>
          <div className="space-y-1">
            <h3 className="md-title-medium text-md-on-surface">控制面 41 发布说明</h3>
            <p className="md-body-medium text-md-on-surface-variant">
              41 为主控制面节点，按平台开发共识仅经受保护 GitHub CD 工作流发布与回滚，不在当前管理页自升级；下方可查阅官方正式版本的完整更新说明。
            </p>
          </div>
        </section>
      )}

      {/* 未自助接入客户主机提示 */}
      {!envIsControl && !overview?.enrolled ? (
        <Surface
          as="section"
          variant="lowest"
          radius="2xl"
          className="flex flex-wrap items-center justify-between gap-4 border border-dashed border-md-outline p-6"
        >
          <div className="flex items-start gap-3.5">
            <span
              aria-hidden="true"
              className="flex size-11 shrink-0 items-center justify-center rounded-[14px] bg-md-warning-container text-md-on-warning-container"
            >
              <span className="i-ri-rocket-line size-5" />
            </span>
            <div className="space-y-1">
              <h3 className="md-title-medium text-md-on-surface">该客户主机尚未完成自助接入</h3>
              <p className="md-body-medium text-md-on-surface-variant">
                Day-2 无损升级与回退复用主机钉扎指纹 SSH 通道；请先在「5 步自助开通向导」完成主机引导与冷装。
              </p>
            </div>
          </div>
          {onOpenWizard && (
            <Button type="button" variant="filled" size="large" onClick={onOpenWizard}>
              打开 5 步自助开通向导
            </Button>
          )}
        </Surface>
      ) : (
        /* 区块 2：M3 升级与更新说明卡片 */
        <Surface
          as="section"
          variant="lowest"
          radius="2xl"
          className="space-y-5 border border-md-outline-variant/60 p-6 shadow-md-1"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-start gap-3.5">
              <span
                aria-hidden="true"
                className="flex size-10 shrink-0 items-center justify-center rounded-[12px] bg-md-primary-container text-md-on-primary-container"
              >
                <span
                  className={
                    envIsControl ? 'i-ri-file-list-3-line size-5' : 'i-ri-arrow-up-circle-line size-5'
                  }
                />
              </span>
              <div className="space-y-0.5">
                <h3 className="md-title-large text-md-on-surface">
                  {envIsControl ? '官方正式版本目录与更新日志' : '升级环境版本'}
                </h3>
                <p className="md-body-medium text-md-on-surface-variant">
                  {envIsControl
                    ? '查看各正式版本的变更摘要与完整发布说明。'
                    : '选择官方正式版查看本次更新内容，平滑切换容器镜像并自动核验入口与公网健康。'}
                </p>
              </div>
            </div>
            {releases.length > 0 && (
              <Chip size="sm" tone="neutral" className="tabular-nums">
                共 {releases.length} 个正式版
              </Chip>
            )}
          </div>

          {/* 目标版本选择器 */}
          <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="md-label-large text-md-on-surface">
                {envIsControl ? '查看正式版本' : '目标官方正式版本'}
              </span>
              {overview?.catalog_updated_at && (
                <span className="md-body-small text-md-on-surface-variant tabular-nums">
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
                id="aiops-release-picker-trigger"
                role="combobox"
                aria-label="目标官方正式版本"
                aria-expanded={releasePickerOpen}
                aria-haspopup="listbox"
                aria-controls="aiops-release-picker-listbox"
                disabled={busy || releases.length === 0}
                onKeyDown={(event) => {
                  if (event.key === 'ArrowDown') {
                    event.preventDefault()
                    if (!releasePickerOpen) {
                      pendingPickerFocusRef.current = 'selected'
                      setReleasePickerOpen(true)
                    } else {
                      const options = getReleasePickerOptions()
                      const current = options.find((el) => el.getAttribute('aria-selected') === 'true')
                      ;(current ?? options[0])?.focus()
                    }
                  } else if (event.key === 'ArrowUp') {
                    event.preventDefault()
                    if (!releasePickerOpen) {
                      pendingPickerFocusRef.current = 'last'
                      setReleasePickerOpen(true)
                    } else {
                      const options = getReleasePickerOptions()
                      options[options.length - 1]?.focus()
                    }
                  } else if (event.key === 'Home' && releasePickerOpen) {
                    event.preventDefault()
                    getReleasePickerOptions()[0]?.focus()
                  } else if (event.key === 'End' && releasePickerOpen) {
                    event.preventDefault()
                    const options = getReleasePickerOptions()
                    options[options.length - 1]?.focus()
                  } else if (event.key === 'Escape' && releasePickerOpen) {
                    event.preventDefault()
                    event.stopPropagation()
                    closeReleasePicker(true)
                  }
                }}
                className="md-focus-ring flex min-h-[48px] w-full cursor-pointer items-center justify-between gap-3 rounded-[14px] border border-md-outline bg-md-surface-container-lowest px-4 py-2 text-left text-md-on-surface transition-colors hover:border-md-on-surface disabled:cursor-not-allowed disabled:opacity-45"
              >
                {selectedRelease ? (
                  <span className="flex min-w-0 flex-1 items-center gap-2.5">
                    <span className="shrink-0 font-mono md-title-medium text-md-on-surface">
                      {selectedRelease.tag}
                    </span>
                    {overview?.current_version === selectedRelease.full_version ? (
                      <Chip size="sm" tone="success">
                        当前线上
                      </Chip>
                    ) : overview?.latest_release?.tag === selectedRelease.tag ? (
                      <Chip size="sm" tone="primary">
                        最新
                      </Chip>
                    ) : null}
                    {!envIsControl && !selectedRelease.image_ready && (
                      <Chip size="sm" tone="warning">
                        镜像构建中
                      </Chip>
                    )}
                    <span className="min-w-0 truncate md-body-medium text-md-on-surface-variant">
                      {cleanReleaseSummary(selectedRelease)}
                    </span>
                  </span>
                ) : (
                  <span className="md-body-medium text-md-on-surface-variant">
                    等待同步官方标签目录…
                  </span>
                )}
                <span
                  aria-hidden="true"
                  className={`i-ri-arrow-down-s-line size-5 shrink-0 text-md-on-surface-variant transition-transform ${
                    releasePickerOpen ? 'rotate-180 text-md-primary' : ''
                  }`}
                />
              </PopoverTrigger>

              <PopoverContent
                placement="bottom-start"
                sideOffset={6}
                className="w-full max-w-[calc(100vw-2rem)] overflow-hidden p-0!"
              >
                <div className="border-b border-md-outline-variant/60 bg-md-surface-container p-3">
                  {releases.length > 5 ? (
                    <div className="relative">
                      <span
                        aria-hidden="true"
                        className="pointer-events-none absolute top-1/2 left-3 i-ri-search-line size-4 -translate-y-1/2 text-md-on-surface-variant"
                      />
                      <input
                        ref={releaseSearchRef}
                        type="search"
                        aria-label="搜索官方正式版本"
                        placeholder="搜索版本号（如 v1.46.0）、SHA 或更新内容…"
                        value={releaseQuery}
                        onChange={(e) => setReleaseQuery(e.target.value)}
                        onKeyDown={(event) => {
                          if (event.key === 'ArrowDown') {
                            event.preventDefault()
                            getReleasePickerOptions()[0]?.focus()
                          } else if (event.key === 'ArrowUp') {
                            event.preventDefault()
                            const options = getReleasePickerOptions()
                            options[options.length - 1]?.focus()
                          } else if (event.key === 'Escape') {
                            event.preventDefault()
                            event.stopPropagation()
                            closeReleasePicker(true)
                          }
                        }}
                        className="h-9 w-full rounded-[12px] border border-md-outline-variant bg-md-surface-container-lowest pr-8 pl-9 md-body-small text-md-on-surface placeholder:text-md-on-surface-variant/85 focus:border-md-primary focus:ring-2 focus:ring-md-primary/20 focus:outline-none"
                      />
                      {releaseQuery && (
                        <button
                          type="button"
                          aria-label="清空版本搜索"
                          onClick={() => {
                            setReleaseQuery('')
                            releaseSearchRef.current?.focus()
                          }}
                          onKeyDown={(event) => {
                            if (event.key === 'Escape') {
                              event.preventDefault()
                              event.stopPropagation()
                              closeReleasePicker(true)
                            }
                          }}
                          className="absolute top-1/2 right-2 inline-flex size-6 -translate-y-1/2 cursor-pointer items-center justify-center rounded-full text-md-on-surface-variant hover:text-md-on-surface focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-md-primary"
                        >
                          <span aria-hidden="true" className="i-ri-close-line size-4" />
                        </button>
                      )}
                    </div>
                  ) : (
                    <div className="px-1 md-label-medium text-md-on-surface-variant">
                      选择官方正式版（共 {releases.length} 个）
                    </div>
                  )}
                </div>

                <div
                  ref={releaseListboxRef}
                  id="aiops-release-picker-listbox"
                  role="listbox"
                  aria-label="官方正式版本列表"
                  onKeyDown={(event) => {
                    const options = getReleasePickerOptions()
                    if (!options.length) {
                      if (event.key === 'Escape') {
                        event.preventDefault()
                        event.stopPropagation()
                        closeReleasePicker(true)
                      }
                      return
                    }
                    const currentIdx = options.indexOf(document.activeElement as HTMLButtonElement)
                    if (event.key === 'ArrowDown') {
                      event.preventDefault()
                      const nextIdx = currentIdx < 0 ? 0 : (currentIdx + 1) % options.length
                      options[nextIdx]?.focus()
                    } else if (event.key === 'ArrowUp') {
                      event.preventDefault()
                      const prevIdx = currentIdx <= 0 ? options.length - 1 : currentIdx - 1
                      options[prevIdx]?.focus()
                    } else if (event.key === 'Home') {
                      event.preventDefault()
                      options[0]?.focus()
                    } else if (event.key === 'End') {
                      event.preventDefault()
                      options[options.length - 1]?.focus()
                    } else if (event.key === 'Escape') {
                      event.preventDefault()
                      event.stopPropagation()
                      closeReleasePicker(true)
                    }
                  }}
                  className="max-h-80 space-y-1 overflow-y-auto p-2"
                >
                  {filteredReleases.length === 0 ? (
                    <p className="py-6 text-center md-body-small text-md-on-surface-variant">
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
                            closeReleasePicker(true)
                          }}
                          className={`md-state-layer flex w-full cursor-pointer items-start justify-between gap-3 rounded-[12px] px-3.5 py-3 text-left transition-colors focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-md-primary ${
                            isSelected
                              ? 'bg-md-secondary-container/75 text-md-on-secondary-container'
                              : 'text-md-on-surface hover:bg-md-surface-container'
                          }`}
                        >
                          <div className="min-w-0 flex-1 space-y-1.5">
                            {/* Line 1: version tag + concise status chips */}
                            <div className="flex flex-wrap items-center gap-2">
                              <span
                                className={`font-mono md-title-small ${
                                  isSelected ? 'text-md-primary' : 'text-md-on-surface'
                                }`}
                              >
                                {item.tag}
                              </span>
                              {isCurrent && (
                                <Chip size="sm" tone="success">
                                  当前运行
                                </Chip>
                              )}
                              {isLatest && (
                                <Chip size="sm" tone="primary">
                                  最新
                                </Chip>
                              )}
                              {!envIsControl && itemIngressChanged && (
                                <Chip size="sm" tone="warning">
                                  含入口更新
                                </Chip>
                              )}
                              {!envIsControl && !item.image_ready && (
                                <Chip size="sm" tone="neutral">
                                  镜像构建中
                                </Chip>
                              )}
                            </div>
                            {/* Line 2: changelog preview + short SHA & date */}
                            <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                              <p className="min-w-0 flex-1 truncate md-body-small text-md-on-surface-variant">
                                {cleanReleaseSummary(item)}
                              </p>
                              <span className="shrink-0 font-mono md-label-small text-md-on-surface-variant tabular-nums">
                                {item.short_sha || item.full_version}
                                {item.released_at ? ` · ${item.released_at.slice(0, 10)}` : ''}
                              </span>
                            </div>
                          </div>
                          {isSelected && (
                            <span
                              aria-hidden="true"
                              className="mt-0.5 i-ri-check-line size-4 shrink-0 text-md-primary"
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
            <div className="space-y-4 rounded-[16px] bg-md-surface-container-low p-5">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-md-outline-variant/60 pb-3">
                <div className="flex flex-wrap items-center gap-2.5">
                  <span
                    aria-hidden="true"
                    className="i-ri-file-list-3-line size-4 text-md-primary"
                  />
                  <h4 className="md-title-medium text-md-on-surface">
                    {selectedRelease.tag} 版本更新说明
                  </h4>
                  <span className="rounded-[8px] bg-md-surface-container-high px-2 py-0.5 font-mono md-label-medium text-md-on-surface-variant">
                    {selectedRelease.full_version}
                  </span>
                  {selectedRelease.released_at && (
                    <span className="md-body-small text-md-on-surface-variant tabular-nums">
                      {selectedRelease.released_at.slice(0, 10)}
                    </span>
                  )}
                </div>

                {intermediateReleases.length > 1 && (
                  <div className="flex flex-wrap items-center gap-2">
                    <Chip size="sm" tone="primary" className="tabular-nums">
                      距当前线上跨越 {intermediateReleases.length} 个正式版
                    </Chip>
                    <button
                      type="button"
                      aria-expanded={showIntermediateNotes}
                      aria-controls="aiops-release-changelog-content"
                      onClick={() => setShowIntermediateNotes((prev) => !prev)}
                      className="md-focus-ring cursor-pointer rounded-[6px] px-1.5 py-0.5 md-label-large text-md-primary hover:underline"
                    >
                      {showIntermediateNotes
                        ? `仅看 ${selectedRelease.tag}`
                        : `查看区间全部 ${intermediateReleases.length} 个版本说明`}
                    </button>
                  </div>
                )}
              </div>

              <div id="aiops-release-changelog-content">
                {showIntermediateNotes && intermediateReleases.length > 1 ? (
                  <div className="max-h-96 space-y-4 overflow-y-auto pr-1">
                    {intermediateReleases.map((rel) => (
                      <div
                        key={rel.tag}
                        className="space-y-2 border-b border-md-outline-variant/50 pb-4 last:border-b-0 last:pb-0"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono md-title-small text-md-on-surface">
                            {rel.tag}
                          </span>
                          {rel.released_at && (
                            <span className="md-body-small text-md-on-surface-variant tabular-nums">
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
            </div>
          )}

          {/* 入口变更预检与 M3 升级操作栏（仅已接入客户环境可见） */}
          {!envIsControl && selectedRelease && (
            <>
              <div
                className={`rounded-[16px] p-4 ${
                  hasIngressChange
                    ? 'border border-md-warning/35 bg-md-warning-container/50 text-md-on-warning-container'
                    : 'bg-md-surface-container text-md-on-surface'
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2.5">
                  <div className="flex items-center gap-2.5">
                    <span
                      aria-hidden="true"
                      className={`size-4 shrink-0 ${
                        hasIngressChange
                          ? 'i-ri-alert-line text-md-warning'
                          : 'i-ri-lock-line text-md-success'
                      }`}
                    />
                    <span className="md-label-large">
                      {hasIngressChange
                        ? '检测到受控 Nginx 入口变更（升级时自动备份并经 nginx -t 校验同步）'
                        : '入口路由无变化 · 客户配置、业务库与密钥受零触碰保护（异常自动回退原版本）'}
                    </span>
                  </div>
                  {selectedRelease.image_ready && selectedRelease.image_digest && (
                    <span className="font-mono md-body-small text-md-on-surface-variant">
                      OCI {selectedRelease.image_digest.slice(0, 19)}
                    </span>
                  )}
                </div>

                {hasIngressChange && (
                  <div className="mt-3 space-y-2 border-t border-md-outline-variant/50 pt-3">
                    {selectedRelease.ingress_diff.added_routes.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5 md-body-small">
                        <span>新增放行路由：</span>
                        {selectedRelease.ingress_diff.added_routes.map((r) => (
                          <code
                            key={r}
                            className="rounded-[8px] bg-md-success-container px-2 py-0.5 font-mono text-md-on-success-container"
                          >
                            {r}
                          </code>
                        ))}
                      </div>
                    )}
                    {selectedRelease.ingress_diff.removed_routes.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5 md-body-small">
                        <span>移除路由：</span>
                        {selectedRelease.ingress_diff.removed_routes.map((r) => (
                          <code
                            key={r}
                            className="rounded-[8px] bg-md-error-container px-2 py-0.5 font-mono text-md-on-error-container"
                          >
                            {r}
                          </code>
                        ))}
                      </div>
                    )}
                    {selectedRelease.tool_ingress_changed && (
                      <div className="md-body-small text-md-on-warning-container">
                        工具回调白名单入口将随本版本自动原子同步。
                      </div>
                    )}
                  </div>
                )}
              </div>

              <div className="space-y-3.5 pt-1">
                <div className="flex flex-wrap items-center justify-between gap-4">
                  {!confirmUpgrade ? (
                    <div className="flex flex-wrap items-center gap-3">
                      <Button
                        type="button"
                        variant="filled"
                        size="large"
                        disabled={
                          busy || !selectedRelease || !selectedRelease.image_ready || sameAsCurrent
                        }
                        onClick={() => setConfirmUpgrade(true)}
                      >
                        <span aria-hidden="true" className="i-ri-rocket-2-line size-4" />
                        {sameAsCurrent
                          ? '当前已是该版本'
                          : !selectedRelease?.image_ready
                            ? '等待该版本 OCI 镜像发布…'
                            : '一键无损滚动升级'}
                      </Button>
                      {!sameAsCurrent && !selectedRelease?.image_ready && (
                        <span className="flex items-center gap-1.5 md-body-small text-md-on-surface-variant">
                          <span aria-hidden="true" className="i-ri-information-line size-4" />
                          <span>
                            新版本定版后镜像约需数分钟推送至镜像仓，推送完成后刷新页面即可升级
                          </span>
                        </span>
                      )}
                    </div>
                  ) : (
                    <span className="md-label-large text-md-primary">请确认下方升级参数</span>
                  )}

                  <label className="flex cursor-pointer items-center gap-2.5 md-body-medium text-md-on-surface-variant select-none">
                    <Checkbox
                      checked={forceDrain}
                      disabled={
                        busy || !selectedRelease || !selectedRelease.image_ready || sameAsCurrent
                      }
                      onCheckedChange={(checked) => setForceDrain(checked)}
                    />
                    <span>强制立即切换（跳过在飞诊断排空等待）</span>
                  </label>
                </div>

                {confirmUpgrade && (
                  <div className="flex flex-wrap items-center justify-between gap-4 rounded-[16px] border border-md-primary/35 bg-md-primary-container/60 p-4 text-md-on-primary-container">
                    <span className="md-body-medium">
                      确认将{' '}
                      <strong className="font-semibold">{environmentName || environment}</strong>{' '}
                      无损升级至{' '}
                      <strong className="font-mono font-semibold">
                        {selectedRelease.full_version}
                      </strong>
                      ？
                      {forceDrain
                        ? '（已勾选强制立即切换，将跳过在飞诊断排空等待；不动客户配置与数据，失败自动回退）'
                        : '（默认先等待在飞诊断排空再切换；不动客户配置与数据，失败自动回退）'}
                    </span>
                    <div className="flex items-center gap-2">
                      <Button
                        type="button"
                        variant="outlined"
                        size="small"
                        onClick={() => setConfirmUpgrade(false)}
                      >
                        取消
                      </Button>
                      <Button
                        type="button"
                        variant="filled"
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
        </Surface>
      )}

      {/* 实时流水线与回执 */}
      {activeJob && (
        <Surface
          as="section"
          variant="lowest"
          radius="2xl"
          className="space-y-4 border border-md-primary/35 p-6 shadow-md-1"
        >
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-md-outline-variant/60 pb-3.5">
            <div className="flex items-center gap-2.5">
              <span aria-hidden="true" className={`size-5 ${jobStatusMeta(activeJob).iconClass}`} />
              <h3 className="md-title-medium text-md-on-surface">
                {ACTION_TITLES[activeJob.action || ''] || activeJob.action}进度 ·{' '}
                {activeJob.job_id || '实时'}
              </h3>
            </div>
            <span
              className={`inline-flex items-center rounded-full px-3 py-1 md-label-medium ${jobStatusMeta(activeJob).badgeClass}`}
            >
              {jobStatusMeta(activeJob).label}
            </span>
          </div>
          {Array.isArray(activeJob.steps) && activeJob.steps.length > 0 && (
            <div className="space-y-2">
              {activeJob.steps.map((s) => (
                <div
                  key={s.step}
                  className={`flex flex-wrap items-center justify-between gap-3 rounded-[14px] px-4 py-3 md-body-medium ${
                    s.state === 'passed'
                      ? 'bg-md-success-container/45 text-md-on-success-container'
                      : s.state === 'failed'
                        ? 'bg-md-error-container/55 text-md-on-error-container'
                        : s.state === 'running'
                          ? 'bg-md-primary-container/55 text-md-on-primary-container'
                          : 'bg-md-surface-container-low text-md-on-surface-variant'
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    <span
                      aria-hidden="true"
                      className={`size-4 shrink-0 ${
                        s.state === 'passed'
                          ? 'i-ri-checkbox-circle-fill text-md-success'
                          : s.state === 'failed'
                            ? 'i-ri-close-circle-fill text-md-error'
                            : s.state === 'running'
                              ? 'i-ri-loader-2-line animate-spin text-md-primary'
                              : 'i-ri-time-line text-md-on-surface-variant'
                      }`}
                    />
                    <span className="font-medium">{STEP_TITLES[s.step] || s.step}</span>
                  </span>
                  <span className="md-label-medium">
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
            <div className="space-y-2 rounded-[16px] border border-md-success/30 bg-md-success-container/45 p-4 md-body-small text-md-on-success-container">
              {activeJob.from_version && activeJob.to_version && (
                <div className="md-label-large">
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
              <div className="text-md-on-success-container/80">
                诚实边界：业务语义准确率当前为 <strong className="font-semibold">unconfirmed</strong>
                （自动化只证明进程健康、只读契约与公网 401/200 路由，不替代真实故障签收）。
              </div>
            </div>
          )}
        </Surface>
      )}

      {/* 区块 3：M3 本环境变更与探测记录卡片 */}
      {(!envIsControl || allHistory.length > 0) && (
        <Surface
          as="section"
          variant="lowest"
          radius="2xl"
          className="overflow-hidden border border-md-outline-variant/60 shadow-md-1"
        >
          <div className="flex flex-wrap items-center justify-between gap-4 border-b border-md-outline-variant/60 px-6 py-5">
            <div className="flex items-start gap-3">
              <span
                aria-hidden="true"
                className="flex size-9 shrink-0 items-center justify-center rounded-[12px] bg-md-secondary-container text-md-on-secondary-container"
              >
                <span className="i-ri-history-line size-4" />
              </span>
              <div className="space-y-0.5">
                <h3 className="md-title-medium text-md-on-surface">本环境变更与探测记录</h3>
                <p className="md-body-small text-md-on-surface-variant">
                  仅记录对 {environmentName || environment} 执行过的升级、回退、初始部署与实时探测操作
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              <SegmentedControl size="sm" aria-label="筛选环境操作记录">
                <SegmentedOption
                  selected={historyFilter === 'all'}
                  onClick={() => setHistoryFilter('all')}
                >
                  全部记录（{allHistory.length}）
                </SegmentedOption>
                <SegmentedOption
                  selected={historyFilter === 'changes'}
                  onClick={() => setHistoryFilter('changes')}
                >
                  仅看变更（{changeHistory.length}）
                </SegmentedOption>
              </SegmentedControl>
              <Button
                type="button"
                variant="outlined"
                size="small"
                disabled={loading}
                onClick={() => void loadOverview(environment)}
              >
                <span
                  aria-hidden="true"
                  className={`i-ri-refresh-line size-3.5 ${loading ? 'animate-spin' : ''}`}
                />
                刷新记录
              </Button>
            </div>
          </div>

          {displayedHistory.length === 0 ? (
            <p className="px-6 py-8 text-center md-body-medium text-md-on-surface-variant">
              {historyFilter === 'changes'
                ? '本环境暂无版本升级、回退或部署变更记录。'
                : '本环境暂无操作记录。'}
            </p>
          ) : (
            <div className="divide-y divide-md-outline-variant/50">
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
                    className="flex flex-wrap items-center justify-between gap-3 px-6 py-3.5 transition-colors hover:bg-md-surface-container-low/70"
                  >
                    <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2.5">
                      <span
                        aria-hidden="true"
                        className={`size-4 shrink-0 ${status.iconClass}`}
                      />
                      <span className="md-label-large text-md-on-surface">
                        {ACTION_TITLES[item.action || ''] || item.action}
                      </span>

                      {tag && (
                        <span className="rounded-[8px] bg-md-surface-container-high px-2 py-0.5 font-mono md-label-medium text-md-on-surface-variant">
                          {tag}
                        </span>
                      )}

                      {item.from_version && item.to_version ? (
                        <span className="rounded-[8px] bg-md-surface-container-low px-2 py-0.5 font-mono md-body-small text-md-on-surface-variant">
                          {item.from_version} → {item.to_version}
                        </span>
                      ) : reqTargetVer &&
                        (item.action === 'environment_upgrade' ||
                          item.action === 'environment_rollback') ? (
                        <span className="font-mono md-body-small text-md-on-surface-variant">
                          目标 {reqTargetVer}
                        </span>
                      ) : null}

                      {item.action === 'release_probe' && probedVer && (
                        <span className="font-mono md-body-small text-md-on-surface-variant">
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
                          <span className="font-mono md-body-small text-md-on-surface-variant">
                            {gatewayUrl}
                          </span>
                        )}

                      {(item.nginx_changed || item.tool_nginx_changed) && (
                        <Chip size="sm" tone="primary">
                          入口已同步
                        </Chip>
                      )}
                      {item.rolled_back_automatically && (
                        <Chip size="sm" tone="warning">
                          已自动回退兜底
                        </Chip>
                      )}
                    </div>

                    <div className="flex shrink-0 items-center gap-3 tabular-nums">
                      <span
                        className={`inline-flex items-center rounded-full px-2.5 py-0.5 md-label-medium ${status.badgeClass}`}
                      >
                        {status.label}
                      </span>
                      <span className="md-body-small text-md-on-surface-variant">
                        {formatEpoch(item.updated_at || item.created_at)}
                      </span>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </Surface>
      )}
    </div>
  )
}
