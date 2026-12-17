import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import EnvironmentReleasesPanel from './aiops-environment-releases'
import {
  categoryBadgeClass,
  cleanReleaseSummary,
  hasUnconfirmedPostSwitchState,
  jobStatusMeta,
  latestPostSwitchWarning,
  postSwitchWarning,
  ReleaseChangelogBody,
  shortSemver,
  type ReleaseCatalogEntry,
  type ReleaseJob,
  type ReleaseOverview,
} from './aiops-environment-releases-shared'

function makeEntry(overrides: Partial<ReleaseCatalogEntry> = {}): ReleaseCatalogEntry {
  return {
    tag: 'v1.49.1',
    version: '1.49.1',
    revision: '550a4c31',
    short_sha: '550a4c31',
    full_version: '1.49.1+550a4c31',
    released_at: '2026-12-01T00:00:00Z',
    summary: '',
    ingress_routes: [],
    ingress_diff: { changed: false, added_routes: [], removed_routes: [] },
    ...overrides,
  }
}

describe('aiops-environment-releases shared helpers', () => {
  afterEach(() => {
    cleanup()
    vi.unstubAllGlobals()
  })
  it('normalizes semver labels and strips build metadata', () => {
    expect(shortSemver('1.49.1+550a4c31')).toBe('v1.49.1')
    expect(shortSemver('v1.49.1')).toBe('v1.49.1')
    expect(shortSemver('')).toBe('')
    expect(shortSemver(null)).toBe('')
  })

  it('cleans release-prep summaries using changelog fallback', () => {
    expect(
      cleanReleaseSummary(
        makeEntry({
          summary: 'chore(release): prepare v1.49.1',
          changelog_sections: [
            { category: '修复', items: ['**运行日志**：保留反引号 `json` 字段'] },
          ],
        }),
      ),
    ).toBe('运行日志：保留反引号 json 字段')

    expect(
      cleanReleaseSummary(makeEntry({ summary: 'chore(release): prepare v1.49.1' })),
    ).toBe('官方正式发布版（更新说明待控制面目录同步）')
  })

  it('detects unconfirmed post-switch state and clears after successful probe', () => {
    const failedUpgrade: ReleaseJob = {
      action: 'environment_upgrade',
      state: 'failed',
      failed_step: 'public_smoke',
      updated_at: 200,
      steps: [
        { step: 'switch_and_verify', state: 'passed' },
        { step: 'public_smoke', state: 'failed' },
      ],
    }
    const passedProbe: ReleaseJob = {
      action: 'release_probe',
      state: 'completed',
      passed: true,
      updated_at: 300,
    }

    expect(hasUnconfirmedPostSwitchState(failedUpgrade)).toBe(true)
    expect(postSwitchWarning(failedUpgrade)).toContain('目标机已完成版本切换，但升级尚未确认')
    expect(latestPostSwitchWarning([failedUpgrade], null)).toContain('刷新实时版本')
    expect(latestPostSwitchWarning([failedUpgrade], passedProbe)).toBe('')
  })

  it.each([false, true])('warns after central toolpack sync fails (template changed: %s)', (changed) => {
    const failedUpgrade: ReleaseJob = {
      action: 'environment_upgrade',
      state: 'failed',
      failed_step: 'switch_and_verify',
      updated_at: 200,
      result: {
        rolled_back_automatically: false,
        operator_manifest_changed: changed,
        node_synced: false,
      },
    }

    expect(hasUnconfirmedPostSwitchState(failedUpgrade)).toBe(true)
    expect(postSwitchWarning(failedUpgrade)).toContain('中央执行节点工具包同步未确认')
    expect(latestPostSwitchWarning([failedUpgrade], null)).toContain('刷新实时版本')
    expect(hasUnconfirmedPostSwitchState({ ...failedUpgrade, result: {} })).toBe(false)
    expect(hasUnconfirmedPostSwitchState({ ...failedUpgrade, state: 'completed' })).toBe(false)
    expect(hasUnconfirmedPostSwitchState({ ...failedUpgrade, action: 'environment_rollback' })).toBe(false)
  })

  it('maps job status metadata consistently', () => {
    expect(jobStatusMeta({ state: 'queued' }).label).toBe('排队待执行')
    expect(jobStatusMeta({ state: 'running' }).label).toBe('执行中…')
    expect(jobStatusMeta({ state: 'completed', passed: true }).label).toBe('通过')
    expect(jobStatusMeta({ state: 'failed', error_code: 'DRAIN_TIMEOUT' }).label).toBe(
      '失败（DRAIN_TIMEOUT）',
    )
  })

  it('renders changelog sections with inline code and toggles collapse past 6 items', () => {
    const onToggle = vi.fn()
    const sections = [
      {
        category: '新增',
        items: [
          '**功能 A**：支持 `aiops-app-bundle/1` 单事务发布',
          '条目 2',
          '条目 3',
          '条目 4',
          '条目 5',
          '条目 6',
          '条目 7',
        ],
      },
    ]

    const { rerender } = render(
      <ReleaseChangelogBody
        sections={sections}
        fallbackSummary="fallback"
        expanded={false}
        onToggleExpand={onToggle}
      />,
    )

    expect(screen.getByText('aiops-app-bundle/1')).toBeTruthy()
    expect(screen.queryByText('条目 7')).toBeNull()
    const expandBtn = screen.getByRole('button', { name: /展开全部 7 条更新内容/ })
    fireEvent.click(expandBtn)
    expect(onToggle).toHaveBeenCalledTimes(1)

    rerender(
      <ReleaseChangelogBody
        sections={sections}
        fallbackSummary="fallback"
        expanded={true}
        onToggleExpand={onToggle}
      />,
    )
    expect(screen.getByText('条目 7')).toBeTruthy()
  })

  it('maps changelog categories to M3 tonal container classes without legacy indigo-soft token', () => {
    const expectedByCategory: Array<[string, string]> = [
      ['新增', 'bg-md-primary-container text-md-on-primary-container'],
      ['修复', 'bg-md-success-container text-md-on-success-container'],
      ['变更', 'bg-md-secondary-container text-md-on-secondary-container'],
      ['注意事项', 'bg-md-warning-container text-md-on-warning-container'],
      ['安全', 'bg-md-error-container text-md-on-error-container'],
      ['移除', 'bg-md-error-container text-md-on-error-container'],
      ['其他', 'bg-md-surface-container-high text-md-on-surface-variant'],
    ]

    for (const [category, expectedClasses] of expectedByCategory) {
      const classes = categoryBadgeClass(category)
      expect(classes).toBe(expectedClasses)
      expect(classes).not.toContain('bg-components-badge-bg-indigo-soft')
      expect(classes).not.toContain('bg-components-badge-')
    }

    const { container } = render(
      <ReleaseChangelogBody
        sections={expectedByCategory.map(([category]) => ({
          category,
          items: [`${category}变更示例`],
        }))}
        fallbackSummary="fallback"
        expanded={true}
        onToggleExpand={vi.fn()}
      />,
    )

    for (const [category, expectedClasses] of expectedByCategory) {
      const badge = screen.getByText(category)
      for (const token of expectedClasses.split(' ')) {
        expect(badge.className).toContain(token)
      }
    }
    expect(container.innerHTML).not.toContain('bg-components-badge-bg-indigo-soft')
  })

  it('invokes onOpenWizard when clicking the unenrolled host wizard CTA in EnvironmentReleasesPanel', async () => {
    const unenrolledOverview: ReleaseOverview = {
      schema: '1',
      environment: 'jiejia',
      is_control: false,
      control_version: '1.49.1',
      enrolled: false,
      gateway_url: 'https://api.example.test',
      current_version: '',
      current_revision: '',
      python_minor: '3.12',
      business_mutations: 'disabled',
      health_ok: null,
      last_probed_at: null,
      current_ingress_routes: [],
      rollback_target: null,
      catalog_updated_at: null,
      available_releases: [],
      latest_release: null,
      update_available: false,
      history: [],
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify(unenrolledOverview), { status: 200 })),
    )

    const onOpenWizard = vi.fn()
    render(
      <EnvironmentReleasesPanel
        environment="jiejia"
        environmentName="捷佳四轮国内充电"
        isControl={false}
        onOpenWizard={onOpenWizard}
      />,
    )

    expect(await screen.findByText('该客户主机尚未完成自助接入')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '打开 5 步自助开通向导' }))
    expect(onOpenWizard).toHaveBeenCalledTimes(1)
  })
})
