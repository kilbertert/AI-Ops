import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import {
  cleanReleaseSummary,
  hasUnconfirmedPostSwitchState,
  jobStatusMeta,
  latestPostSwitchWarning,
  postSwitchWarning,
  ReleaseChangelogBody,
  shortSemver,
  type ReleaseCatalogEntry,
  type ReleaseJob,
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
})
