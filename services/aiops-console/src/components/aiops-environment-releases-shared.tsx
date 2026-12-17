import { Fragment, useId, type ReactNode } from 'react'

export type IngressDiff = {
  changed: boolean
  added_routes: string[]
  removed_routes: string[]
}

export type ChangelogSection = {
  category: string
  items: string[]
}

export type ReleaseCatalogEntry = {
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

export type RollbackTarget = {
  version: string
  revision: string
  release_name: string
  runtime_mode?: string
  image_digest?: string
  recorded_at: number | null
  has_nginx_backup: boolean
}

export type ReleaseJobStep = {
  step: string
  state: 'pending' | 'running' | 'passed' | 'failed' | 'skipped'
  reason?: string
}

export type ReleaseJob = {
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

export type ReleaseOverview = {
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

export const STEP_TITLES: Record<string, string> = {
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

export const ACTION_TITLES: Record<string, string> = {
  release_probe: '实时版本探测',
  environment_upgrade: '无损滚动升级',
  environment_rollback: '版本回退',
  infra_provision: '初始基建冷装',
  publish_environment: '环境正式启用',
}

export const CHANGE_ACTIONS = new Set([
  'environment_upgrade',
  'environment_rollback',
  'infra_provision',
  'publish_environment',
])

export const RELEASE_PREP_RE = /^chore\(release\)\s*:/i

export function formatEpoch(sec: number | null | undefined): string {
  if (!sec || !Number.isFinite(sec)) return '—'
  try {
    return new Date(sec * 1000).toLocaleString('zh-CN', { hour12: false })
  } catch {
    return String(sec)
  }
}

function hasUnconfirmedToolpackSync(job: ReleaseJob | null | undefined): boolean {
  // Only the post-switch central sync failure includes these fields together.
  return job?.state === 'failed'
    && job.action === 'environment_upgrade'
    && job.failed_step === 'switch_and_verify'
    && job.result?.node_synced === false
    && typeof job.result.operator_manifest_changed === 'boolean'
    && job.result.rolled_back_automatically === false
}

export function hasUnconfirmedPostSwitchState(job: ReleaseJob | null | undefined): boolean {
  return hasUnconfirmedToolpackSync(job)
    || (job?.state === 'failed'
      && job.failed_step === 'public_smoke'
      && job.steps?.some(step => step.step === 'switch_and_verify' && step.state === 'passed') === true)
}

export const POST_SWITCH_REFRESH_HINT = '公网冒烟验证或状态回写未完成，页面版本与回滚目标可能仍是旧记录。请先点击「刷新实时版本」核实，再决定下一步。'

export function postSwitchWarning(job: ReleaseJob | undefined): string {
  if (hasUnconfirmedToolpackSync(job)) {
    return '目标机已完成版本切换，但中央执行节点工具包同步未确认，系统未自动回退目标机。请先点击「刷新实时版本」并核对节点同步状态，再决定下一步。'
  }
  if (!hasUnconfirmedPostSwitchState(job)) return ''
  if (job?.action === 'environment_upgrade') {
    return `目标机已完成版本切换，但升级尚未确认：${POST_SWITCH_REFRESH_HINT}`
  }
  if (job?.action === 'environment_rollback') {
    return `目标机已切换至回滚版本，但回滚尚未确认：${POST_SWITCH_REFRESH_HINT}`
  }
  return ''
}

export function latestPostSwitchWarning(history: ReleaseJob[], activeJob: ReleaseJob | null): string {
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

export function shortSemver(versionText: string | null | undefined): string {
  const raw = String(versionText || '').trim()
  if (!raw) return ''
  const base = raw.split('+', 1)[0].trim()
  if (!base) return raw
  return base.startsWith('v') ? base : `v${base}`
}

export function cleanReleaseSummary(entry: ReleaseCatalogEntry): string {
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

export function categoryBadgeClass(category: string): string {
  switch (category) {
    case '新增':
      return 'bg-md-primary-container text-md-on-primary-container'
    case '修复':
      return 'bg-md-success-container text-md-on-success-container'
    case '变更':
      return 'bg-md-secondary-container text-md-on-secondary-container'
    case '注意事项':
      return 'bg-md-warning-container text-md-on-warning-container'
    case '安全':
    case '移除':
      return 'bg-md-error-container text-md-on-error-container'
    default:
      return 'bg-md-surface-container-high text-md-on-surface-variant'
  }
}

export function renderInlineCode(text: string): ReactNode {
  const parts = text.split(/(`[^`]+`)/g)
  return parts.map((part, idx) => {
    if (part.startsWith('`') && part.endsWith('`') && part.length >= 2) {
      return (
        <code
          key={idx}
          className="mx-0.5 rounded-[6px] bg-md-surface-container-high px-1.5 py-0.5 font-mono md-body-small text-md-on-surface"
        >
          {part.slice(1, -1)}
        </code>
      )
    }
    return <Fragment key={idx}>{part}</Fragment>
  })
}

export function renderFormattedChangelogItem(raw: string): ReactNode {
  const leadBold = raw.match(/^\*\*(.+?)\*\*([：:]?)(.*)$/)
  if (leadBold) {
    const title = leadBold[1]
    const sep = leadBold[2] || ''
    const rest = (leadBold[3] || '').trim()
    return (
      <>
        <strong className="font-semibold text-md-on-surface">{renderInlineCode(title)}</strong>
        {rest ? (
          <>
            <span className="text-md-on-surface-variant">{sep || '：'}</span>
            <span className="text-md-on-surface-variant">
              {renderInlineCode(rest.replace(/\*\*/g, ''))}
            </span>
          </>
        ) : null}
      </>
    )
  }
  return (
    <span className="text-md-on-surface-variant">{renderInlineCode(raw.replace(/\*\*/g, ''))}</span>
  )
}

export function stringField(obj: Record<string, unknown> | undefined, key: string): string {
  const value = obj?.[key]
  return typeof value === 'string' ? value.trim() : ''
}

export function boolField(obj: Record<string, unknown> | undefined, key: string): boolean | undefined {
  const value = obj?.[key]
  return typeof value === 'boolean' ? value : undefined
}

export function jobStatusMeta(job: ReleaseJob): {
  label: string
  badgeClass: string
  iconClass: string
} {
  if (job.state === 'queued') {
    return {
      label: '排队待执行',
      badgeClass: 'bg-md-warning-container text-md-on-warning-container',
      iconClass: 'i-ri-time-line text-md-warning',
    }
  }
  if (job.state === 'running') {
    return {
      label: '执行中…',
      badgeClass: 'bg-md-primary-container text-md-on-primary-container',
      iconClass: 'i-ri-loader-2-line animate-spin text-md-primary',
    }
  }
  if (job.passed) {
    return {
      label: '通过',
      badgeClass: 'bg-md-success-container text-md-on-success-container',
      iconClass: 'i-ri-checkbox-circle-fill text-md-success',
    }
  }
  if (job.state === 'failed') {
    const detail = job.error_code || job.failed_step || '异常'
    return {
      label: `失败（${detail}）`,
      badgeClass: 'bg-md-error-container text-md-on-error-container',
      iconClass: 'i-ri-close-circle-fill text-md-error',
    }
  }
  return {
    label: job.state || '已记录',
    badgeClass: 'bg-md-surface-container-high text-md-on-surface-variant',
    iconClass: 'i-ri-time-line text-md-on-surface-variant',
  }
}

export function ReleaseChangelogBody({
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
  const contentId = useId()
  const totalItems = sections.reduce((acc, sec) => acc + sec.items.length, 0)
  if (totalItems === 0) {
    return <p className="md-body-medium text-md-on-surface-variant">{fallbackSummary}</p>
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
    <div className="space-y-3.5">
      <div id={contentId} className="space-y-3.5">
        {visibleSections.map((sec) => (
          <div key={sec.category} className="space-y-2">
            <div className="flex items-center gap-2">
              <span
                className={`inline-flex items-center rounded-[8px] px-2.5 py-0.5 md-label-medium ${categoryBadgeClass(sec.category)}`}
              >
                {sec.category}
              </span>
            </div>
            <ul className="space-y-2 pl-1">
              {sec.items.map((item, idx) => (
                <li
                  key={`${sec.category}-${idx}`}
                  className="flex items-start gap-2.5 md-body-medium leading-relaxed"
                >
                  <span
                    aria-hidden="true"
                    className="mt-2 size-1.5 shrink-0 rounded-full bg-md-outline"
                  />
                  <span className="min-w-0 flex-1 break-words">
                    {renderFormattedChangelogItem(item)}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      {totalItems > MAX_COLLAPSED && (
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={contentId}
          onClick={onToggleExpand}
          className="md-state-layer md-focus-ring inline-flex cursor-pointer items-center gap-1.5 rounded-full px-3 py-1 md-label-large text-md-primary transition-colors hover:bg-md-primary-container/40"
        >
          <span>{expanded ? '收起部分说明' : `展开全部 ${totalItems} 条更新内容`}</span>
          <span
            aria-hidden="true"
            className={`size-4 transition-transform ${
              expanded ? 'i-ri-arrow-down-s-line rotate-180' : 'i-ri-arrow-down-s-line'
            }`}
          />
        </button>
      )}
    </div>
  )
}
