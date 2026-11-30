import type { ConfigurationViewModel } from '@/app/components/app/configuration/hooks/configuration-view-model'
import { render, screen, waitFor, within } from '@testing-library/react'
import ConfigurationView from '@/app/components/app/configuration/configuration-view'
import { Apps } from '@/app/components/apps'
import { MainNav } from '@/app/components/main-nav'
import { HomeContent } from '@/features/home/home-content/home-content'
import {
  isLoopbackEmergencyOrigin,
  resetConsoleAccessCacheForTest,
} from '@/service/aiops-management'
import { renderWithConsoleQuery } from '@/test/console/query-data'

vi.mock('@/next/navigation', async (original) => ({
  ...(await original<typeof import('@/next/navigation')>()),
  usePathname: () => window.location.pathname,
  useSearchParams: () => new URLSearchParams(window.location.search),
  useRouter: () => ({ replace: vi.fn() }),
}))
vi.mock('@/app/components/apps/list', () => ({ List: () => <p>原生列表</p> }))
vi.mock('@/app/education/expire-notice', () => ({ EducationExpireNotice: () => null }))
vi.mock('@/hooks/use-import-dsl', () => ({ useImportDSL: () => ({}) }))
vi.mock('@/app/components/main-nav/components/search-button', () => ({
  MainNavSearchButton: () => null,
}))
vi.mock('@/app/components/main-nav/components/workspace-card', () => ({
  WorkspaceCard: () => null,
}))
vi.mock('@/app/components/main-nav/components/account-section', () => ({ default: () => null }))
vi.mock('@/app/components/main-nav/components/help-menu', () => ({ default: () => null }))
vi.mock('@/app/components/step-by-step-tour/mount', () => ({ default: () => null }))
vi.mock('@/features/skills/permissions', () => ({ useCanViewSkills: () => true }))
vi.mock('@/app/components/app/app-publisher/features-wrapper', () => ({
  default: () => <p>原生发布</p>,
}))
vi.mock('@/app/components/app/configuration/config', () => ({ default: () => <p>原生配置</p> }))
vi.mock('@/app/components/app/configuration/debug', () => ({ default: () => <p>原生调试</p> }))
vi.mock('@/app/components/app/configuration/config/agent-setting-button', () => ({
  default: () => null,
}))
vi.mock('@/app/components/app/configuration/config-prompt/conversation-history/edit-modal', () => ({
  default: () => null,
}))
vi.mock('@/app/components/app/configuration/dataset-config/select-dataset', () => ({
  default: () => null,
}))
vi.mock('@/app/components/base/features/new-feature-panel', () => ({ default: () => null }))
vi.mock(
  '@/app/components/header/account-setting/model-provider-page/model-parameter-modal',
  () => ({ default: () => null }),
)
vi.mock('@/app/components/workflow/plugin-dependency', () => ({ default: () => null }))

const replace = vi.fn()
function visit(url: string) {
  vi.stubGlobal('location', Object.assign(new URL(url), { replace }))
}
beforeEach(() => {
  resetConsoleAccessCacheForTest()
  replace.mockClear()
  visit('https://console.example/apps?raw=1')
})
afterEach(() => vi.unstubAllGlobals())

const baseRoutes = ['/aiops/studio', '/datasets']
const directory = '/aiops/environments'
const platformRoutes = ['/skills', '/integrations/model-provider']
it.each([
  ['owner', 'tenant', false, 403],
  ['admin', 'tenant', false, 403],
  ['editor', 'system', false, 403],
  ['editor', 'directory manager', false, 200],
  ['editor', 'platform', true, 200],
  ['editor', 'old bridge', undefined, 200],
] as const)(
  'separates workspace %s (%s) from server capabilities',
  async (role, name, platform, envStatus) => {
    const request = vi.fn(async (_url, init) => {
      switch (JSON.parse(init.body).action) {
        case 'studio-apps':
          return Response.json({ platform_account: platform })
        case 'environments':
          return Response.json({}, { status: envStatus })
        default:
          throw new Error('Unexpected request')
      }
    })
    vi.stubGlobal('fetch', request)
    renderWithConsoleQuery(
      <>
        <MainNav />
        <Apps />
      </>,
      {
        currentWorkspace: { role },
        accountProfile: { name },
        features: { enable_skill: true },
      },
    )
    expect(screen.getByRole('status')).toHaveTextContent('正在核验排障视图权限')
    expect(screen.queryByText('原生列表')).not.toBeInTheDocument()
    if (platform) {
      expect(await screen.findByText('原生列表')).toBeInTheDocument()
      expect(screen.getByText(/仅平台超管可见/)).toBeVisible()
      expect(replace).not.toHaveBeenCalled()
    } else {
      await waitFor(() => expect(replace).toHaveBeenCalledWith('/aiops/studio'))
      expect(screen.queryByText('原生列表')).not.toBeInTheDocument()
    }
    const links = within(screen.getByRole('navigation')).getAllByRole('link')
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      ...baseRoutes,
      ...(envStatus === 200 ? [directory] : []),
      ...(platform ? platformRoutes : []),
    ])
    expect(screen.queryByText(/web apps/i)).not.toBeInTheDocument()
    expect(request).toHaveBeenCalledTimes(2)
  },
)

it('denies the raw list when the bridge cannot verify the session', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new TypeError('offline')
    }),
  )
  renderWithConsoleQuery(<Apps />)
  await waitFor(() => expect(replace).toHaveBeenCalledWith('/aiops/studio'))
  expect(screen.queryByText('原生列表')).not.toBeInTheDocument()
})

it.each(['127.0.0.1', 'localhost'])('keeps %s:10009 on the native console', async (host) => {
  visit(`http://${host}:10009/apps`)
  const request = vi.fn()
  vi.stubGlobal('fetch', request)
  renderWithConsoleQuery(
    <>
      <HomeContent />
      <Apps />
    </>,
  )
  expect(await screen.findByText('原生列表')).toBeVisible()
  expect(screen.getByRole('link', { name: '进入本机排障视图' })).toHaveAttribute('href', '/apps')
  expect(request).not.toHaveBeenCalled()
  expect(replace).not.toHaveBeenCalled()
})

it.each(['localhost:10008', 'console.example:10009'])(
  'redirects home and non-raw apps on %s',
  (host) => {
    visit(`http://${host}/apps`)
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise<Response>(() => {})),
    )
    expect(isLoopbackEmergencyOrigin()).toBe(false)
    renderWithConsoleQuery(
      <>
        <HomeContent />
        <Apps />
      </>,
    )
    expect(replace.mock.calls).toEqual([['/aiops/studio'], ['/aiops/studio']])
    expect(screen.queryByText('原生列表')).not.toBeInTheDocument()
  },
)

it.each([
  ['operator', '', ''],
  ['consumer', 'cpms-node', '?raw=1'],
])(
  'intercepts operator configuration by entry or tool (%s, %s)',
  async (entry, provider, query) => {
    visit(`https://console.example/app/id/configuration${query}`)
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => Response.json({ entry })),
    )
    const props = {
      contextValue: { appId: 'a/b' },
      modelConfig: { agentConfig: { tools: provider ? [{ provider_name: provider }] : [] } },
    } as ConfigurationViewModel
    render(<ConfigurationView {...props} />)
    const url = '/aiops/studio?app=a%2Fb&entry=operator'
    const link = await screen.findByRole('link', { name: '前往智能体工作台管理此管家' })
    expect(link).toHaveAttribute('href', url)
    expect(link.closest('[data-aiops-operator-migrated="true"]')).not.toBeNull()
    expect(screen.queryByText(/^原生(发布|配置|调试)$/)).not.toBeInTheDocument()
    if (query) expect(replace).not.toHaveBeenCalled()
    else expect(replace).toHaveBeenCalledWith(url)
  },
)
