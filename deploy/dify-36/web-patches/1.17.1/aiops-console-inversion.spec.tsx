import type { ConfigurationViewModel } from '@/app/components/app/configuration/hooks/configuration-view-model'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { NuqsTestingAdapter } from 'nuqs/adapters/testing'
import ConfigurationView from '@/app/components/app/configuration/configuration-view'
import { Apps } from '@/app/components/apps'
import { MainNav } from '@/app/components/main-nav'
import { HomeContent } from '@/features/home/home-content/home-content'
import {
  isLoopbackEmergencyOrigin,
  resetConsoleAccessCacheForTest,
} from '@/service/aiops-management'
import * as base from '@/service/base'
import { consoleQuery } from '@/service/console'
import { createConsoleQueryClient, renderWithConsoleQuery } from '@/test/console/query-data'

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
        currentWorkspace: { role, name: 'aiops-41-Ulink' },
        accountProfile: { name },
        features: { enable_skill: true },
      },
    )
    expect(screen.getByRole('status')).toHaveTextContent('正在核验排障视图权限')
    expect(screen.queryByText('原生列表')).not.toBeInTheDocument()
    if (platform) {
      expect(await screen.findByText('原生列表')).toBeInTheDocument()
      expect(screen.getByText(/已进入底层 Dify 容器排障模式/)).toBeVisible()
      expect(screen.getByText(/平台超管已核验/)).toBeVisible()
      expect(screen.getByText(/当前工作区：aiops-41-Ulink/)).toBeVisible()
      expect(screen.queryByText(/仅平台超管可见/)).not.toBeInTheDocument()
      expect(replace).not.toHaveBeenCalled()
    } else {
      await waitFor(() => expect(replace).toHaveBeenCalledWith('/aiops/studio'))
      expect(screen.queryByText('原生列表')).not.toBeInTheDocument()
    }
    const links = await waitFor(() => {
      const all = within(screen.getByRole('navigation')).getAllByRole('link')
      expect(all.map((link) => link.getAttribute('href'))).toEqual([
        ...baseRoutes,
        ...(envStatus === 200 ? [directory] : []),
        ...(platform ? platformRoutes : []),
      ])
      return all
    })
    expect(links.length).toBeGreaterThanOrEqual(2)
    expect(screen.queryByText(/web apps/i)).not.toBeInTheDocument()
    expect(request).toHaveBeenCalledTimes(2)
  },
)

it.each([
  ['/apps?raw=1', 'https://console.example/apps?raw=1'],
  ['/datasets', 'https://console.example'],
])('switches the workspace from %s without changing its landing behavior', async (path, target) => {
  const { WorkspaceCard } = await vi.importActual<
    typeof import('@/app/components/main-nav/components/workspace-card')
  >('@/app/components/main-nav/components/workspace-card')
  const assign = vi.fn()
  vi.stubGlobal('location', Object.assign(new URL(path, 'https://console.example'), { assign }))
  const queryClient = createConsoleQueryClient()
  queryClient.setQueryData(consoleQuery.workspaces.get.queryKey(), {
    workspaces: [
      { id: 'workspace-1', name: 'Workspace One', current: true },
      { id: 'workspace-2', name: 'Workspace Two', current: false },
    ],
  })
  const request = vi.spyOn(base, 'request').mockResolvedValue(
    Response.json({ result: 'success', new_tenant: { id: 'workspace-2' } }),
  )
  try {
    renderWithConsoleQuery(
      <NuqsTestingAdapter><WorkspaceCard /></NuqsTestingAdapter>,
      { queryClient, currentWorkspace: { id: 'workspace-1', name: 'Workspace One' } },
    )
    fireEvent.click(screen.getByRole('button', { name: /Workspace One/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Workspace Two' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith(target))
    const switchRequest = request.mock.calls.find(([url]) => url.endsWith('/workspaces/switch'))?.[2]?.request
    expect(switchRequest?.method).toBe('POST')
    expect(await switchRequest?.json()).toEqual({ tenant_id: 'workspace-2' })
  } finally {
    request.mockRestore()
  }
})

it('renders /apps?raw=1 as soon as studio-apps resolves without waiting for environments', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url, init) => {
      const { action } = JSON.parse(init.body)
      if (action === 'studio-apps') return Response.json({ apps: [], platform_account: true })
      return new Promise<Response>(() => {})
    }),
  )
  renderWithConsoleQuery(<Apps />)
  expect(await screen.findByText('原生列表')).toBeInTheDocument()
  expect(replace).not.toHaveBeenCalled()
})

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
  ['', true],
  ['?raw=1', false],
])(
  'intercepts registered operator configuration via read-only studio-apps (%s)',
  async (query, shouldRedirect) => {
    visit(`https://console.example/app/id/configuration${query}`)
    const actions: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url, init) => {
        const { action } = JSON.parse(init.body)
        actions.push(action)
        if (action === 'studio-apps') {
          return Response.json({
            platform_account: true,
            apps: [{ app_id: 'a/b', entry: 'operator' }],
          })
        }
        return Response.json({}, { status: 403 })
      }),
    )
    const props = {
      contextValue: { appId: 'a/b' },
      modelConfig: { agentConfig: { tools: [] } },
    } as ConfigurationViewModel
    render(<ConfigurationView {...props} />)
    const url = '/aiops/studio?app=a%2Fb&entry=operator'
    const link = await screen.findByRole('link', { name: '前往智能体工作台管理此管家' })
    expect(link).toHaveAttribute('href', url)
    expect(screen.getByRole('link', { name: '返回底层容器列表' })).toHaveAttribute('href', '/apps?raw=1')
    expect(link.closest('[data-aiops-operator-migrated="true"]')).not.toBeNull()
    expect(screen.queryByText(/^原生(发布|配置|调试)$/)).not.toBeInTheDocument()
    expect(actions).not.toContain('status')
    if (shouldRedirect) expect(replace).toHaveBeenCalledWith(url)
    else expect(replace).not.toHaveBeenCalled()
  },
)

it('blocks unregistered cpms-node copy and links to /aiops/studio root without stale app id', async () => {
  visit('https://console.example/app/orphan/configuration')
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url, init) => {
      const { action } = JSON.parse(init.body)
      if (action === 'studio-apps') return Response.json({ platform_account: true, apps: [] })
      return Response.json({}, { status: 403 })
    }),
  )
  const props = {
    contextValue: { appId: 'orphan-copy' },
    modelConfig: { agentConfig: { tools: [{ provider_name: 'cpms-node' }] } },
  } as ConfigurationViewModel
  render(<ConfigurationView {...props} />)
  const link = await screen.findByRole('link', { name: '前往智能体工作台查看生效管家' })
  expect(link).toHaveAttribute('href', '/aiops/studio')
  expect(link.closest('[data-aiops-operator-migrated="true"]')).not.toBeNull()
  expect(screen.queryByText(/^原生(发布|配置|调试)$/)).not.toBeInTheDocument()
  await waitFor(() => expect(replace).toHaveBeenCalledWith('/aiops/studio'))
})

it('fails closed on /app/<id>/configuration when studio-apps verification fails and retries on next mount', async () => {
  visit('https://console.example/app/unknown/configuration')
  let attempts = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url, init) => {
      const { action } = JSON.parse(init.body)
      if (action === 'studio-apps') {
        attempts += 1
        if (attempts === 1) return Response.json({ reason: '网关暂时不可达' }, { status: 503 })
        return Response.json({ platform_account: false, apps: [] })
      }
      return Response.json({}, { status: 403 })
    }),
  )
  const props = {
    appPublisherProps: { debugWithMultipleModel: false },
    contextValue: { appId: 'unknown-app', mode: 'chat' },
    featuresData: {},
    isMobile: false,
    modelConfig: { agentConfig: { tools: [] } },
    showLoading: false,
  } as unknown as ConfigurationViewModel
  const first = render(<ConfigurationView {...props} />)
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent(/无法核验应用归属/)
  expect(screen.queryByText(/^原生(发布|配置|调试)$/)).not.toBeInTheDocument()
  first.unmount()

  // 服务恢复后重新挂载应重新探测，不再卡死在旧失败缓存
  render(<ConfigurationView {...props} />)
  expect(await screen.findByText('原生配置')).toBeInTheDocument()
  expect(attempts).toBe(2)
})

it('retains native editor for ordinary apps under SETUP_DISABLED while still blocking cpms-node and raw list', async () => {
  visit('https://console.example/app/plain/configuration')
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ error: { code: 'SETUP_DISABLED' } }, { status: 403 })),
  )
  const plainProps = {
    appPublisherProps: { debugWithMultipleModel: false },
    contextValue: { appId: 'plain-app', mode: 'chat' },
    featuresData: {},
    isMobile: false,
    modelConfig: { agentConfig: { tools: [] } },
    showLoading: false,
  } as unknown as ConfigurationViewModel
  const first = render(<ConfigurationView {...plainProps} />)
  expect(await screen.findByText('原生配置')).toBeInTheDocument()
  first.unmount()

  const cpmsProps = {
    ...plainProps,
    contextValue: { appId: 'cpms-app', mode: 'agent-chat' },
    modelConfig: { agentConfig: { tools: [{ provider_name: 'cpms-node' }] } },
  } as unknown as ConfigurationViewModel
  render(<ConfigurationView {...cpmsProps} />)
  expect(await screen.findByRole('link', { name: '前往智能体工作台查看生效管家' })).toHaveAttribute(
    'href',
    '/aiops/studio',
  )
  expect(screen.queryByRole('link', { name: '返回底层容器列表' })).not.toBeInTheDocument()
})

it('exempts 127.0.0.1:10009 emergency loopback from operator configuration blocker', async () => {
  visit('http://127.0.0.1:10009/app/op-1/configuration')
  const request = vi.fn()
  vi.stubGlobal('fetch', request)
  const props = {
    appPublisherProps: { debugWithMultipleModel: false },
    contextValue: { appId: 'op-1', mode: 'agent-chat' },
    featuresData: {},
    isMobile: false,
    modelConfig: { agentConfig: { tools: [{ provider_name: 'cpms-node' }] } },
    showLoading: false,
  } as unknown as ConfigurationViewModel
  render(<ConfigurationView {...props} />)
  expect(await screen.findByText('原生配置')).toBeInTheDocument()
  expect(request).not.toHaveBeenCalled()
  expect(replace).not.toHaveBeenCalled()
})
