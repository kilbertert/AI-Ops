import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const mockCatalogue = {
  registry_revision: 30,
  can_create: true,
  effective: [
    {
      id: 'jiejia',
      name: '捷佳四轮国内充电',
      enabled: true,
      gateway_url: 'https://api.example.test',
      cpms_base_url: 'https://cpms.example.test',
      company_gateway_url: '',
      tenants: [{ id: '2001', name: '捷佳', enabled: true }],
    },
  ],
  drafts: [
    {
      environment: 'jiejia',
      revision: 1,
      registry_changed: false,
      draft: {
        id: 'jiejia',
        name: '捷佳四轮国内充电',
        enabled: true,
        gateway_url: 'https://api.example.test',
        cpms_base_url: 'https://cpms.example.test',
        company_gateway_url: '',
        deployment_target: 'jiejia',
        credential_ref: 'jiejia-env',
        timezone: 'Asia/Shanghai',
        tenants: [{ id: '2001', name: '捷佳', enabled: true }],
      },
    },
  ],
  overview: {
    schema: '1',
    control_environment: '41',
    control_execution_environment: '41',
    control_version: '1.43.23',
    generated_at: 1795690000,
    registry_revision: 30,
    environments: [
      {
        id: 'jiejia',
        name: '捷佳四轮国内充电',
        is_control: false,
        status: 'active',
        enabled: true,
        draft_revision: 1,
        registry_changed: false,
        tenant_count: 1,
        enabled_tenant_count: 1,
        active_route_count: 1,
        nodes: [],
        tenants: [],
        latest_task: null,
      },
    ],
  },
}

const mockReleases = {
  schema: '1',
  environment: 'jiejia',
  is_control: false,
  control_version: '1.43.23',
  enrolled: true,
  gateway_url: 'https://api.example.test',
  current_version: '1.43.23+c4dfba594c69',
  current_revision: 'c4dfba594c69',
  python_minor: '3.12',
  runtime_mode: 'docker',
  current_image_digest: 'sha256:c7c4fa2248130000000000000000000000000000000000000000000000000000',
  current_image_ref: 'qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:c7c4fa224813',
  docker_available: true,
  business_mutations: 'disabled',
  health_ok: true,
  last_probed_at: 1795690000,
  current_ingress_routes: [],
  rollback_target: null,
  catalog_updated_at: 1795690000,
  available_releases: [
    {
      tag: 'v1.43.23',
      version: '1.43.23',
      revision: 'c4dfba594c69',
      short_sha: 'c4dfba594c69',
      full_version: '1.43.23+c4dfba594c69',
      released_at: '2026-11-28T00:00:00Z',
      summary: 'Docker OCI release',
      ingress_routes: [],
      ingress_diff: { changed: false, added_routes: [], removed_routes: [] },
      pool_python_minors: ['3.12'],
    },
  ],
  latest_release: null,
  update_available: false,
  history: [],
}

describe('AI-Ops Standalone Console', () => {
  beforeEach(() => {
    window.history.pushState(null, '', '/aiops/environments')
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = init?.body ? JSON.parse(String(init.body)) : {}
        if (body.action === 'studio-apps') return Response.json({ apps: [], platform_account: true })
        if (body.action === 'environment-drafts') {
          return new Response(JSON.stringify(mockCatalogue), { status: 200 })
        }
        if (body.action === 'environment-wizard' && body.wizard_action === 'release_overview') {
          return new Response(JSON.stringify(mockReleases), { status: 200 })
        }
        return new Response(
          JSON.stringify({ tasks: [], sources: [], plans: [] }),
          { status: 200 },
        )
      }),
    )
  })

  afterEach(() => {
    cleanup()
    window.sessionStorage.clear()
    document.documentElement.dataset.theme = 'light'
    vi.unstubAllGlobals()
  })

  it.each(['/aiops', '/aiops/', '/aiops/studio', '/'])('opens Studio at %s without directory permission', async (path) => {
    window.history.pushState(null, '', path)
    vi.stubGlobal('fetch', vi.fn(async (_, init) => {
      const { action } = JSON.parse(init.body)
      if (action === 'environments') return Response.json({ reason: '没有目录授权' }, { status: 403 })
      return Response.json({ apps: [], platform_account: false })
    }))
    render(<App />)
    await screen.findByText('当前登录环境暂无获授权的受管智能体')
    expect(screen.queryByRole('button', { name: '环境与租户' })).toBeNull()
    expect(screen.queryByText('没有目录授权')).toBeNull()
    expect(screen.queryByRole('link', { name: '底层容器排障' })).toBeNull()
    const assign = vi.fn()
    vi.stubGlobal('window', Object.create(window, { location: { value: { assign } } }))
    fireEvent.click(screen.getByRole('button', { name: '知识库' }))
    expect(assign).toHaveBeenCalledWith('/datasets')
  })

  it('recovers a disabled environment only after directory permission is confirmed', async () => {
    window.history.pushState(null, '', '/aiops/studio')
    let grant!: (response: Response) => void
    vi.stubGlobal('fetch', vi.fn(async (_, init) => {
      const { action } = JSON.parse(init.body)
      if (action === 'environments') return new Promise<Response>((resolve) => { grant = resolve })
      if (action === 'studio-apps') return Response.json({ reason: '仅允许环境目录管理' }, { status: 403 })
      return Response.json(mockCatalogue)
    }))
    render(<App />)
    await screen.findByText(/仅允许环境目录管理/)
    expect(window.location.pathname).toBe('/aiops/studio')
    grant(Response.json({}))
    await waitFor(() => expect(window.location.pathname).toBe('/aiops/environments'))
  })

  it.each([
    ['button', '知识库', '/__aiops/knowledge-open?workspace=ws%2Fother'],
    ['link', '底层容器排障', '/apps?raw=1'],
  ])('opens %s %s only after switching to the deep-linked workspace', async (role, name, destination) => {
    window.history.pushState(null, '', '/aiops/studio?app=other')
    const requests: string[] = []
    let switched = false
    vi.stubGlobal('fetch', vi.fn(async (_, init) => {
      const body = JSON.parse(init.body)
      if (body.action === 'environments') throw new TypeError('offline')
      if (body.action === 'studio-apps') return Response.json({
        platform_account: true,
        apps: ['default', 'other'].map((id) => ({
          app_id: id, agent_name: id, environment: '41', tenant_id: id,
          tenant_name: id, entry: 'consumer', workspace_id: 'ws/' + id,
        })),
      })
      if (body.action === 'workspace') {
        requests.push(body.workspace_id)
        return switched ? Response.json({}) : Response.json({ reason: '空间未授权' }, { status: 403 })
      }
      return Response.json({})
    }))
    render(<App />)
    expect((await screen.findByRole('link', { name: '底层容器排障' })).getAttribute('href')).toBe('/apps?raw=1')
    expect(screen.queryByRole('button', { name: '环境与租户' })).toBeNull()
    const assign = vi.fn()
    vi.stubGlobal('window', Object.create(window, { location: { value: { assign } } }))
    const control = screen.getByRole(role, { name })
    if (role === 'link') {
      // Observe the browser default after React handles the click, without navigating jsdom.
      const observeDefault = vi.fn((event: MouseEvent) => {
        const prevented = event.defaultPrevented
        event.preventDefault()
        return prevented
      })
      document.addEventListener('click', observeDefault, { once: true })
      fireEvent.click(control, { ctrlKey: true })
      expect(observeDefault).toHaveReturnedWith(false)
      expect(requests).toEqual([])
    }
    fireEvent.click(control)
    if (role === 'link') {
      expect(control.getAttribute('aria-disabled')).toBe('true')
      fireEvent.click(control)
    }
    expect((await screen.findByRole('alert')).textContent).toContain('空间未授权')
    expect(requests).toEqual(['ws/other'])
    expect(assign).not.toHaveBeenCalled()
    switched = true
    fireEvent.click(control)
    await waitFor(() => expect(assign).toHaveBeenCalledWith(destination))
    expect(requests).toEqual(['ws/other', 'ws/other'])
  })

  it('renders standalone header, environments list, and release panel without Dify dependencies', async () => {
    render(<App />)

    expect(screen.getByText('AI-Ops 管理工作台')).toBeTruthy()
    expect(screen.queryByRole('link', { name: '返回 Dify 控制台' })).toBeNull()
    const backLink = await screen.findByRole('link', { name: '底层容器排障' })
    expect(backLink.getAttribute('href')).toBe('/apps?raw=1')

    await waitFor(() => {
      expect(screen.getAllByText(/捷佳四轮国内充电/).length).toBeGreaterThan(0)
    })

    fireEvent.click(screen.getByText('版本与发版'))
    await waitFor(() => {
      expect(screen.getAllByText(/1\.43\.23\+c4dfba594c69/).length).toBeGreaterThan(0)
    })
    expect(screen.queryByRole('button', { name: '回退至上一版本' })).toBeNull()
    expect(screen.queryByText('一键安全回滚')).toBeNull()
  })

  it.each([true, false])('gates raw container access for a directory admin (platform: %s)', async (platform) => {
    const tenantOverview = {
      id: '2001',
      name: '捷佳',
      admission: 'enabled',
      effective_enabled: true,
      draft_enabled: true,
      workspace: { id: 'c8c0a12f-7e0c-4564-8f40-cb1bc212bca0', state: 'ready', source: 'runtime' },
      knowledge: { knowledge_base_id: 'kb-1', connection_id: 'conn-1', active_grants: 1, state: 'ready' },
      apps: {
        operator: { app_id: 'op-1', version_no: 2, state: 'active', source: 'runtime' },
        consumer: { app_id: 'con-1', version_no: 1, state: 'active', source: 'runtime' },
      },
      capabilities: {
        consumer: { state: 'passed', error_code: '', observed_at: 1795690000, task_id: 't1' },
        order: { state: 'passed', error_code: '', observed_at: 1795690000, task_id: 't1' },
        offline: { state: 'passed', error_code: '', observed_at: 1795690000, task_id: 't1' },
      },
      accuracy_confirmed: false,
      latest_task: null,
    }

    // 场景 1：41 控制面会话查看 jiejia -> 只显示「切换至此环境登录」，不混排工作区
    const foreignSessionCatalogue = {
      ...mockCatalogue,
      session_environment: '41',
      overview: {
        ...mockCatalogue.overview,
        session_environment: '41',
        environments: [
          { ...mockCatalogue.overview.environments[0], tenants: [tenantOverview] },
        ],
      },
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = init?.body ? JSON.parse(String(init.body)) : {}
        if (body.action === 'studio-apps') return Response.json({ apps: [], platform_account: platform })
        if (body.action === 'environments') return Response.json({})
        if (body.action === 'environment-drafts') {
          return new Response(JSON.stringify(foreignSessionCatalogue), { status: 200 })
        }
        return new Response(JSON.stringify({ tasks: [], sources: [], plans: [] }), { status: 200 })
      }),
    )
    const { unmount } = render(<App />)
    await waitFor(() => {
      expect(screen.getByText('切换至此环境登录')).toBeTruthy()
    })
    expect(screen.queryByRole('button', { name: '底层容器排障' })).toBeNull()
    unmount()

    // 同环境可进入知识库；仅平台账号可打开底层容器。
    const customerScopedCatalogue = {
      ...mockCatalogue,
      can_create: false,
      session_environment: 'jiejia',
      drafts: [],
      overview: {
        ...mockCatalogue.overview,
        session_environment: 'jiejia',
        control_environment: '',
        environments: [
          { ...mockCatalogue.overview.environments[0], tenants: [tenantOverview] },
        ],
      },
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = init?.body ? JSON.parse(String(init.body)) : {}
        if (body.action === 'studio-apps') return Response.json({ apps: [], platform_account: platform })
        if (body.action === 'environments') return Response.json({})
        if (body.action === 'environment-drafts') {
          return new Response(JSON.stringify(customerScopedCatalogue), { status: 200 })
        }
        return new Response(JSON.stringify({ tasks: [], sources: [], plans: [] }), { status: 200 })
      }),
    )
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: '详情' }))
    await waitFor(() => {
      expect(screen.getByText('进入知识库')).toBeTruthy()
      expect(screen.getByRole('link', { name: '打开画布' }).getAttribute('href')).toBe(
        '/app/con-1/workflow',
      )
    })
    expect(screen.getByRole('button', { name: '环境与租户' })).toBeTruthy()
    if (!platform) {
      expect(screen.queryByRole('link', { name: '底层容器排障' })).toBeNull()
      expect(screen.queryByRole('button', { name: '底层容器排障' })).toBeNull()
      return
    }
    await screen.findByRole('button', { name: '底层容器排障' })
    const assign = vi.fn()
    vi.stubGlobal('window', Object.create(window, { location: { value: { assign } } }))
    fireEvent.click(screen.getByRole('link', { name: '底层容器排障' }))
    expect(assign).toHaveBeenCalledWith('/apps?raw=1')
    expect(vi.mocked(fetch).mock.calls.some(([, init]) =>
      JSON.parse(String(init?.body || '{}')).action === 'workspace')).toBe(false)
    assign.mockClear()
    fireEvent.click(screen.getByRole('button', { name: '底层容器排障' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/apps?raw=1'))
    expect(fetch).toHaveBeenCalledWith('/__aiops/manage', expect.objectContaining({
      body: JSON.stringify({ action: 'workspace', workspace_id: tenantOverview.workspace.id }),
    }))
    fireEvent.click(screen.getByRole('button', { name: '环境操作' }))
    expect(screen.queryByText('接入新服务器')).toBeNull()
    expect(screen.queryByText('切换至此环境登录')).toBeNull()
  })

  it('switches between Environments and Agent Studio from top bar and tenant row', async () => {
    const tenantOverview = {
      id: '2001',
      name: '捷佳',
      admission: 'enabled',
      effective_enabled: true,
      draft_enabled: true,
      workspace: { id: 'c8c0a12f-7e0c-4564-8f40-cb1bc212bca0', state: 'ready', source: 'runtime' },
      knowledge: { knowledge_base_id: 'kb-1', connection_id: 'conn-1', active_grants: 1, state: 'ready' },
      apps: {
        operator: { app_id: 'native-operator-jiejia-2001', version_no: 2, state: 'active', source: 'runtime' },
        consumer: { app_id: 'con-1', version_no: 1, state: 'active', source: 'runtime' },
      },
      capabilities: {
        consumer: { state: 'passed', error_code: '', observed_at: 1795690000, task_id: 't1' },
        order: { state: 'passed', error_code: '', observed_at: 1795690000, task_id: 't1' },
        offline: { state: 'passed', error_code: '', observed_at: 1795690000, task_id: 't1' },
      },
      accuracy_confirmed: false,
      latest_task: null,
    }

    const catalogueWithTenant = {
      ...mockCatalogue,
      session_environment: 'jiejia',
      overview: {
        ...mockCatalogue.overview,
        session_environment: 'jiejia',
        environments: [
          { ...mockCatalogue.overview.environments[0], tenants: [tenantOverview] },
        ],
      },
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = init?.body ? JSON.parse(String(init.body)) : {}
        if (body.action === 'environment-drafts') {
          return new Response(JSON.stringify(catalogueWithTenant), { status: 200 })
        }
        if (body.action === 'studio-apps') {
          return new Response(
            JSON.stringify({
              platform_account: true,
              apps: [
                {
                  app_id: 'native-operator-jiejia-2001',
                  environment: 'jiejia',
                  environment_name: '捷佳四轮国内充电',
                  tenant_id: '2001',
                  tenant_name: '捷佳',
                  entry: 'operator',
                  agent_name: '捷佳管家',
                  published: true,
                  version_no: 2,
                  route_revision: 3,
                  remote_managed: false,
                  model: 'qwen-plus',
                  native_managed: true,
                },
              ],
            }),
            { status: 200 },
          )
        }
        if (body.action === 'operator-studio') {
          return new Response(
            JSON.stringify({
              managed: true,
              app_id: 'native-operator-jiejia-2001',
              environment: 'jiejia',
              environment_name: '捷佳四轮国内充电',
              tenant_id: '2001',
              tenant_name: '捷佳',
              remote_managed: false,
              native_managed: true,
              published: true,
              version_no: 2,
              route_revision: 3,
              published_prompt: '捷佳 SOP',
              published_tools: ['cpms_order_detail'],
              available_tools: [
                { name: 'cpms_order_detail', title: '订单详情', description: '读取订单详情' },
              ],
              model: 'qwen-plus',
              model_options: {},
            }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({ tasks: [], sources: [], plans: [] }), { status: 200 })
      }),
    )

    window.history.pushState(null, '', '/aiops/environments')
    render(<App />)

    await waitFor(() => {
      expect(screen.getAllByRole('button', { name: '智能体工作台' }).length).toBeGreaterThanOrEqual(2)
    })

    // 点击租户行中的「智能体工作台」直达对应租户管家
    const buttons = screen.getAllByRole('button', { name: '智能体工作台' })
    fireEvent.click(buttons[buttons.length - 1]!)

    await waitFor(() => {
      expect(screen.getByText('捷佳管家')).toBeTruthy()
      expect((screen.getByLabelText('管家 SOP 系统提示词') as HTMLTextAreaElement).value).toBe(
        '捷佳 SOP',
      )
    })

    // 点击顶栏「环境与租户」切回
    fireEvent.click(screen.getByRole('button', { name: '环境与租户' }))
    fireEvent.click(await screen.findByRole('button', { name: '详情' }))
    await waitFor(() => {
      expect(screen.getByRole('button', { name: '底层容器排障' })).toBeTruthy()
    })
  })

  it('supports keyboard tab navigation and config tab edit, reset, and save lifecycle', async () => {
    const savedBodies: Record<string, unknown>[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
        if (body.action === 'environment-drafts') {
          return new Response(JSON.stringify(mockCatalogue), { status: 200 })
        }
        if (body.action === 'environment-wizard' && body.wizard_action === 'release_overview') {
          return new Response(JSON.stringify(mockReleases), { status: 200 })
        }
        if (body.action === 'environment-draft-save') {
          savedBodies.push(body)
          return new Response(JSON.stringify({ revision: 2 }), { status: 200 })
        }
        if (body.action === 'environment-overview') {
          return new Response(JSON.stringify(mockCatalogue.overview), { status: 200 })
        }
        return new Response(JSON.stringify({ tasks: [], sources: [], plans: [] }), { status: 200 })
      }),
    )

    window.history.pushState(null, '', '/aiops/environments')
    render(<App />)

    const onboardTab = await waitFor(() => {
      const tab = document.getElementById('aiops-tab-onboard')
      expect(tab).toBeTruthy()
      return tab!
    })
    expect(onboardTab.getAttribute('role')).toBe('tab')
    expect(onboardTab.getAttribute('aria-selected')).toBe('true')
    expect(onboardTab.getAttribute('aria-controls')).toBe('aiops-panel-onboard')
    expect(document.getElementById('aiops-panel-onboard')?.getAttribute('role')).toBe('tabpanel')

    // 键盘右键依次切换：onboard -> releases -> config
    fireEvent.keyDown(onboardTab, { key: 'ArrowRight' })
    const releasesTab = document.getElementById('aiops-tab-releases')!
    await waitFor(() => {
      expect(releasesTab.getAttribute('aria-selected')).toBe('true')
    })

    fireEvent.keyDown(releasesTab, { key: 'ArrowRight' })
    const configTab = document.getElementById('aiops-tab-config')!
    await waitFor(() => {
      expect(configTab.getAttribute('aria-selected')).toBe('true')
      expect(document.getElementById('aiops-panel-config')?.getAttribute('aria-labelledby')).toBe(
        'aiops-tab-config',
      )
    })

    // 键盘左键返回 releases，再点击切回「连接配置」
    fireEvent.keyDown(configTab, { key: 'ArrowLeft' })
    await waitFor(() => {
      expect(releasesTab.getAttribute('aria-selected')).toBe('true')
    })
    fireEvent.click(configTab)

    const nameInput = (await screen.findByLabelText('环境名称')) as HTMLInputElement
    expect(nameInput.value).toBe('捷佳四轮国内充电')

    // 修改草稿后显示未保存标记与「还原修改」
    fireEvent.change(nameInput, { target: { value: '捷佳四轮更新版' } })
    expect(screen.getByText('存在未保存修改')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '还原修改' }))
    expect(nameInput.value).toBe('捷佳四轮国内充电')
    expect(screen.queryByRole('button', { name: '还原修改' })).toBeNull()

    // 再次修改并提交保存草稿
    fireEvent.change(nameInput, { target: { value: '捷佳四轮新草稿' } })
    fireEvent.click(screen.getByRole('button', { name: '保存草稿' }))
    await waitFor(() => {
      expect(screen.getByText('草稿已保存，当前生效设置未改变。')).toBeTruthy()
    })
    expect(savedBodies).toHaveLength(1)
    expect((savedBodies[0]?.draft as { name?: string })?.name).toBe('捷佳四轮新草稿')
  })

  it('renders ops tab nodes, environment overview table, and filters tasks', async () => {
    const opsCatalogue = {
      ...mockCatalogue,
      overview: {
        ...mockCatalogue.overview,
        environments: [
          {
            ...mockCatalogue.overview.environments[0],
            is_control: true,
            nodes: [
              {
                source: 'heartbeat',
                node_id: 'node-41',
                status: 'online',
                observed_at: 1795690000,
                age_seconds: 5,
                version: '1.43.23',
                tool_contract: 'v1',
                schemas: ['qumall'],
                tools_compatible: true,
                available_tools: ['cpms_order_detail'],
              },
            ],
          },
        ],
      },
    }
    const mockTasks = [
      {
        id: 'task-onboard-1',
        action: 'tenant-onboard',
        tenant_id: '2001',
        environment: 'jiejia',
        plan_id: 'plan-1',
        state: 'observed',
        cancel_requested: false,
        error_code: '',
        result: { ready_to_publish: true, validation_task_id: 'task-val-1', stages: [] },
      },
      {
        id: 'task-preflight-1',
        action: 'site-preflight',
        environment: 'jiejia',
        plan_id: 'plan-1',
        state: 'observed',
        cancel_requested: false,
        error_code: '',
        result: {},
      },
    ]

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
        if (body.action === 'environment-drafts') {
          return new Response(JSON.stringify(opsCatalogue), { status: 200 })
        }
        if (body.action === 'environment-task') {
          return new Response(JSON.stringify({ tasks: mockTasks }), { status: 200 })
        }
        return new Response(JSON.stringify({ tasks: [], sources: [], plans: [] }), { status: 200 })
      }),
    )

    window.history.pushState(null, '', '/aiops/environments')
    render(<App />)

    await waitFor(() => {
      expect(document.getElementById('aiops-tab-ops')).toBeTruthy()
    })
    fireEvent.click(document.getElementById('aiops-tab-ops')!)

    await waitFor(() => {
      expect(document.getElementById('aiops-panel-ops')?.getAttribute('role')).toBe('tabpanel')
      expect(screen.getByText('运行节点与工具')).toBeTruthy()
      expect(screen.getByText('node-41')).toBeTruthy()
      expect(screen.getByText('1 个工具兼容')).toBeTruthy()
      expect(screen.getByText('环境总览')).toBeTruthy()
      expect(screen.getByText('共 2 条')).toBeTruthy()
    })

    // 切换任务筛选：一键开通与发布 vs 单步与核验
    const lifecycleBtn = screen.getByRole('button', { name: '一键开通与发布 (1)' })
    fireEvent.click(lifecycleBtn)
    expect(lifecycleBtn.getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByText('task-onboard-1')).toBeTruthy()
    expect(screen.queryByText('task-preflight-1')).toBeNull()

    const singleBtn = screen.getByRole('button', { name: '单步与核验 (1)' })
    fireEvent.click(singleBtn)
    expect(singleBtn.getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByText('task-preflight-1')).toBeTruthy()
    expect(screen.queryByText('task-onboard-1')).toBeNull()
  })

  it('triggers infra_provision directly in onboarding wizard Step 3 without retired pool status call', async () => {
    const wizardActions: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
        if (body.action === 'environment-drafts') {
          return new Response(JSON.stringify(mockCatalogue), { status: 200 })
        }
        if (body.action === 'environment-wizard') {
          wizardActions.push(String(body.wizard_action || ''))
          if (body.wizard_action === 'infra_provision') {
            return new Response(
              JSON.stringify({
                job_id: 'job-infra-1',
                state: 'completed',
                environment: 'acme',
                passed: true,
                failed_step: '',
                steps: [{ step: 'live_probe', state: 'passed', anon_assistant_status: 401, upms_tenant_list_status: 200 }],
              }),
              { status: 200 },
            )
          }
        }
        return new Response(JSON.stringify({ tasks: [], sources: [], plans: [] }), { status: 200 })
      }),
    )

    window.history.pushState(null, '', '/aiops/environments')
    render(<App />)

    fireEvent.click(await screen.findByRole('button', { name: '环境操作' }))
    fireEvent.click(await screen.findByRole('button', { name: '接入新服务器' }))
    fireEvent.change(screen.getByLabelText('环境代号'), { target: { value: 'acme' } })
    fireEvent.change(screen.getByLabelText('服务器公网 IP'), { target: { value: '203.0.113.10' } })
    fireEvent.change(screen.getByLabelText('客户 API 域名'), {
      target: { value: 'api.acme.example.com' },
    })

    fireEvent.click(screen.getByRole('button', { name: /3\. 基建与部署/ }))
    expect(screen.queryByText(/控制面离线制品池已就绪条目数/)).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '一键配套周边基建并探活' }))
    await waitFor(() => {
      expect(
        screen.getByText('白名单、专属执行节点、客户机冷装、双 Nginx 扩展与即刻探活已全部通过！'),
      ).toBeTruthy()
    })

    expect(wizardActions).toEqual(['infra_provision'])
  })

  it('defaults force_drain checkbox to unchecked and forwards boolean in environment_upgrade', async () => {
    const upgradePayloads: Record<string, unknown>[] = []
    const releasesWithUpdate = {
      ...mockReleases,
      update_available: true,
      available_releases: [
        {
          tag: 'v1.43.24',
          version: '1.43.24',
          revision: 'd5efba594c70',
          short_sha: 'd5efba594c70',
          full_version: '1.43.24+d5efba594c70',
          released_at: '2026-11-29T00:00:00Z',
          summary: 'In-flight drain guard release',
          ingress_routes: [],
          ingress_diff: { changed: false, added_routes: [], removed_routes: [] },
          pool_python_minors: ['3.12'],
          image_ready: true,
          image_digest: 'sha256:d5efba594c700000000000000000000000000000000000000000000000000000',
        },
        ...mockReleases.available_releases,
      ],
      latest_release: {
        tag: 'v1.43.24',
        version: '1.43.24',
        revision: 'd5efba594c70',
        short_sha: 'd5efba594c70',
        full_version: '1.43.24+d5efba594c70',
        released_at: '2026-11-29T00:00:00Z',
        summary: 'In-flight drain guard release',
        ingress_routes: [],
        ingress_diff: { changed: false, added_routes: [], removed_routes: [] },
        pool_python_minors: ['3.12'],
        image_ready: true,
        image_digest: 'sha256:d5efba594c700000000000000000000000000000000000000000000000000000',
      },
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
        if (body.action === 'environment-drafts') {
          return new Response(JSON.stringify(mockCatalogue), { status: 200 })
        }
        if (body.action === 'environment-wizard' && body.wizard_action === 'release_overview') {
          return new Response(JSON.stringify(releasesWithUpdate), { status: 200 })
        }
        if (body.action === 'environment-wizard' && body.wizard_action === 'environment_upgrade') {
          upgradePayloads.push((body.wizard_payload || {}) as Record<string, unknown>)
          return new Response(
            JSON.stringify({
              job_id: `wizjob_${upgradePayloads.length}`,
              environment: 'jiejia',
              action: 'environment_upgrade',
              state: 'completed',
              passed: true,
              to_version: '1.43.24+d5efba594c70',
              steps: [],
            }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({ tasks: [], sources: [], plans: [] }), { status: 200 })
      }),
    )

    window.history.pushState(null, '', '/aiops/environments')
    render(<App />)

    await waitFor(() => {
      expect(screen.getByText('版本与发版')).toBeTruthy()
    })
    fireEvent.click(screen.getByText('版本与发版'))

    const checkbox = (await screen.findByLabelText(
      '强制立即切换（跳过在飞诊断排空等待）',
    )) as HTMLInputElement
    expect(checkbox.checked).toBe(false)

    // 1. 默认不勾选时发起升级 -> 省略可选 force_drain 字段，保持对旧版控制面混合版本兼容
    fireEvent.click(screen.getByRole('button', { name: '一键无损滚动升级' }))
    fireEvent.click(screen.getByRole('button', { name: '确认执行升级' }))
    await waitFor(() => {
      expect(upgradePayloads).toHaveLength(1)
    })
    expect(upgradePayloads[0]).toEqual({
      environment: 'jiejia',
      target_tag: 'v1.43.24',
    })

    // 2. 勾选强制立即切换后发起升级 -> 透传 force_drain: true
    fireEvent.click(checkbox)
    expect(checkbox.checked).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: '一键无损滚动升级' }))
    fireEvent.click(screen.getByRole('button', { name: '确认执行升级' }))
    await waitFor(() => {
      expect(upgradePayloads).toHaveLength(2)
    })
    expect(upgradePayloads[1]).toEqual({
      environment: 'jiejia',
      target_tag: 'v1.43.24',
      force_drain: true,
    })
  })

  it.each([
    { action: 'environment_upgrade', switchPassed: true, message: /目标机已完成版本切换，但升级尚未确认.*刷新实时版本/ },
    { action: 'environment_rollback', switchPassed: true, message: /目标机已切换至回滚版本，但回滚尚未确认.*刷新实时版本/ },
    { action: 'environment_upgrade', switchPassed: false, message: /升级阻断（switch_and_verify）/ },
    { action: 'environment_upgrade', switchPassed: false, centralSyncFailed: true, message: /中央执行节点工具包同步未确认.*刷新实时版本/ },
  ])('distinguishes release failure before and after host switch: $action $switchPassed $centralSyncFailed', async ({
    action, switchPassed, centralSyncFailed, message,
  }) => {
    const isUpgrade = action === 'environment_upgrade'
    const target = {
      ...mockReleases.available_releases[0],
      tag: 'v1.43.24',
      version: '1.43.24',
      full_version: '1.43.24+d5efba594c70',
      image_ready: true,
    }
    const overview = {
      ...mockReleases,
      available_releases: [target, ...mockReleases.available_releases],
      latest_release: target,
      update_available: true,
      rollback_target: {
        version: '1.43.22+9e2ab7187f4c',
        revision: '9e2ab7187f4c',
        release_name: 'sha256:c081a637d5b1',
        recorded_at: 1795835725,
        has_nginx_backup: false,
      },
    }
    const actions: string[] = []
    const failedResponse = {
      job_id: 'wizjob_000000000000000000000099',
      action,
      environment: 'jiejia',
      passed: false,
      state: 'failed',
      failed_step: switchPassed ? 'public_smoke' : 'switch_and_verify',
      error_code: switchPassed
        ? isUpgrade ? 'POST_UPGRADE_PUBLIC_SMOKE_FAILED' : 'POST_ROLLBACK_PUBLIC_SMOKE_FAILED'
        : centralSyncFailed ? 'CENTRAL_NODE_SYNC_FAILED' : 'TARGET_SWITCH_VERIFY_ROLLED_BACK',
      result: centralSyncFailed
        ? { rolled_back_automatically: false, operator_manifest_changed: true, node_synced: false }
        : undefined,
      steps: [
        { step: 'switch_and_verify', state: switchPassed ? 'passed' : 'failed' },
        { step: 'public_smoke', state: switchPassed ? 'failed' : 'pending' },
      ],
    }
    vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => {
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
      if (body.action === 'environment-drafts') {
        return new Response(JSON.stringify(mockCatalogue), { status: 200 })
      }
      if (body.action === 'environment-wizard') {
        actions.push(String(body.wizard_action))
        if (body.wizard_action === 'release_overview') {
          return new Response(JSON.stringify(overview), { status: 200 })
        }
        if (body.wizard_action === action) {
          return new Response(JSON.stringify({ ...failedResponse, state: 'queued', steps: [] }), { status: 200 })
        }
        if (body.wizard_action === 'infra_status') {
          expect(body.wizard_payload).toEqual({ environment: 'jiejia', action, job_id: failedResponse.job_id })
          return new Response(JSON.stringify(failedResponse), { status: 200 })
        }
      }
      return new Response(JSON.stringify({ tasks: [], sources: [], plans: [] }), { status: 200 })
    }))

    window.history.pushState(null, '', '/aiops/environments')
    render(<App />)
    fireEvent.click(await screen.findByText('版本与发版'))
    fireEvent.click(await screen.findByRole('button', {
      name: isUpgrade ? '一键无损滚动升级' : '回退至上一版本',
    }))
    fireEvent.click(screen.getByRole('button', {
      name: isUpgrade ? '确认执行升级' : '确认执行回滚',
    }))
    expect(await screen.findByText(message, undefined, { timeout: 4000 })).toBeTruthy()
    expect(actions.filter(candidate => candidate === action)).toHaveLength(1)
    expect(actions.filter(candidate => candidate === 'infra_status')).toHaveLength(1)
    expect(actions).not.toContain('release_probe')
    expect(screen.queryByText(/升级完成：|已安全回滚至上一版本/)).toBeNull()
  })

  it.each([false, true])('restores release caution on return unless a later probe passed: %s', async (probed) => {
    const partialRollback = {
      job_id: 'wizjob_000000000000000000000098',
      action: 'environment_rollback',
      environment: 'jiejia',
      state: 'failed',
      passed: false,
      failed_step: 'public_smoke',
      updated_at: 1795835725,
      steps: [{ step: 'switch_and_verify', state: 'passed' }],
    }
    const newerProbe = {
      job_id: 'wizjob_000000000000000000000099',
      action: 'release_probe',
      environment: 'jiejia',
      state: probed ? 'completed' : 'failed',
      passed: probed,
      updated_at: 1795835726,
      current_version: '1.43.23+c4dfba594c69',
    }
    vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => {
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
      if (body.action === 'environment-drafts') {
        return new Response(JSON.stringify(mockCatalogue), { status: 200 })
      }
      if (body.action === 'environment-wizard' && body.wizard_action === 'release_overview') {
        return new Response(JSON.stringify({ ...mockReleases, history: [newerProbe, partialRollback] }), { status: 200 })
      }
      return new Response(JSON.stringify({ tasks: [], sources: [], plans: [] }), { status: 200 })
    }))
    window.history.pushState(null, '', '/aiops/environments')
    render(<App />)
    fireEvent.click(await screen.findByText('版本与发版'))
    expect((await screen.findAllByText(mockReleases.current_version)).length).toBeGreaterThan(0)
    const hint = /目标机已切换至回滚版本，但回滚尚未确认.*刷新实时版本/
    if (probed) {
      expect(screen.queryByText(hint)).toBeNull()
    } else {
      expect(await screen.findByText(hint)).toBeTruthy()
    }
  })

  it('renders structured changelog, compact rollback trigger, and live-synchronized probe/change history', async () => {
    const rollbackPayloads: Record<string, unknown>[] = []
    const richOverview = {
      ...mockReleases,
      update_available: true,
      rollback_target: {
        version: '1.43.22+9e2ab7187f4c',
        revision: '9e2ab7187f4c0000000000000000000000000000',
        release_name: 'sha256:c081a637d5b1',
        runtime_mode: 'docker',
        recorded_at: 1795835725,
        has_nginx_backup: false,
      },
      latest_release: {
        tag: 'v1.46.0',
        version: '1.46.0',
        revision: 'd79968d08a8d33276dbf2a1cbc0d5b537401f3ef',
        short_sha: 'd79968d08a8d',
        full_version: '1.46.0+d79968d08a8d',
        released_at: '2026-11-29T16:25:37+00:00',
        summary: 'chore(release): prepare v1.46.0 release metadata (#1863)',
        changelog_sections: [
          {
            category: '新增',
            items: ['**客户边缘单跳签名只读工具端点**：新增 `POST /v1/internal/remote-tools/execute` 防篡改校验。'],
          },
          {
            category: '修复',
            items: ['**回滚单元恢复**：同步恢复升级前旧单元。'],
          },
        ],
        ingress_routes: [],
        ingress_diff: { changed: false, added_routes: [], removed_routes: [] },
        image_ready: true,
        image_digest: 'sha256:0a9e385d6a9b555cc927b758740c31a604f9dc771b73160866cc1b8f3947c6df',
      },
      available_releases: [
        {
          tag: 'v1.46.0',
          version: '1.46.0',
          revision: 'd79968d08a8d33276dbf2a1cbc0d5b537401f3ef',
          short_sha: 'd79968d08a8d',
          full_version: '1.46.0+d79968d08a8d',
          released_at: '2026-11-29T16:25:37+00:00',
          summary: 'chore(release): prepare v1.46.0 release metadata (#1863)',
          changelog_sections: [
            {
              category: '新增',
              items: ['**客户边缘单跳签名只读工具端点**：新增 `POST /v1/internal/remote-tools/execute` 防篡改校验。'],
            },
            {
              category: '修复',
              items: ['**回滚单元恢复**：同步恢复升级前旧单元。'],
            },
          ],
          ingress_routes: [],
          ingress_diff: { changed: false, added_routes: [], removed_routes: [] },
          image_ready: true,
          image_digest: 'sha256:0a9e385d6a9b555cc927b758740c31a604f9dc771b73160866cc1b8f3947c6df',
        },
        ...mockReleases.available_releases,
      ],
      history: [
        {
          job_id: 'wizjob_000000000000000000000000',
          environment: 'jiejia',
          action: 'release_probe',
          state: 'queued',
          passed: false,
          updated_at: 1795969955,
        },
        {
          job_id: 'wizjob_000000000000000000000001',
          environment: 'jiejia',
          action: 'release_probe',
          state: 'completed',
          passed: true,
          current_version: '1.43.23+c4dfba594c69',
          health_ok: true,
          updated_at: 1795969948,
        },
        {
          job_id: 'wizjob_000000000000000000000002',
          environment: 'jiejia',
          action: 'environment_upgrade',
          state: 'completed',
          passed: true,
          target_tag: 'v1.43.23',
          from_version: '1.43.22+9e2ab7187f4c',
          to_version: '1.43.23+c4dfba594c69',
          updated_at: 1795835740,
        },
      ],
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
        if (body.action === 'environment-drafts') {
          return new Response(JSON.stringify(mockCatalogue), { status: 200 })
        }
        if (body.action === 'environment-wizard' && body.wizard_action === 'release_overview') {
          return new Response(JSON.stringify(richOverview), { status: 200 })
        }
        if (body.action === 'environment-wizard' && body.wizard_action === 'environment_rollback') {
          rollbackPayloads.push((body.wizard_payload || {}) as Record<string, unknown>)
          return new Response(
            JSON.stringify({
              job_id: 'wizjob_000000000000000000000099',
              environment: 'jiejia',
              action: 'environment_rollback',
              state: 'completed',
              passed: true,
              to_version: '1.43.22+9e2ab7187f4c',
              steps: [],
            }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({ tasks: [], sources: [], plans: [] }), { status: 200 })
      }),
    )

    window.history.pushState(null, '', '/aiops/environments')
    render(<App />)

    await waitFor(() => {
      expect(screen.getByText('版本与发版')).toBeTruthy()
    })
    fireEvent.click(screen.getByText('版本与发版'))

    // 1. 展示结构化 Changelog，且不再显示原始 chore(release) 提交标题或独立“一键安全回滚”大卡片
    expect(await screen.findByText('v1.46.0 版本更新说明')).toBeTruthy()
    expect(screen.getByText('客户边缘单跳签名只读工具端点')).toBeTruthy()
    expect(screen.getByText('回滚单元恢复')).toBeTruthy()
    expect(screen.queryByText(/prepare v1\.46\.0 release metadata/)).toBeNull()
    expect(screen.queryByText('一键安全回滚')).toBeNull()

    // 2. 记录区展示探测版本与健康状态、中文化排队状态，并支持「仅看变更」过滤
    expect(screen.getByText('本环境变更与探测记录')).toBeTruthy()
    expect(screen.getAllByText('排队待执行').length).toBeGreaterThan(0)
    expect(screen.getByText(/线上 1\.43\.23\+c4dfba594c69 · 健康正常/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /仅看变更/ }))
    expect(screen.queryByText(/线上 1\.43\.23\+c4dfba594c69 · 健康正常/)).toBeNull()
    expect(screen.getByText(/1\.43\.22\+9e2ab7187f4c → 1\.43\.23\+c4dfba594c69/)).toBeTruthy()

    // 3. 顶部次级「回退至上一版本」按需展开二次确认并提交 environment_rollback
    fireEvent.click(screen.getByRole('button', { name: '回退至上一版本' }))
    fireEvent.click(screen.getByRole('button', { name: '确认执行回滚' }))
    await waitFor(() => {
      expect(rollbackPayloads).toHaveLength(1)
    })
    expect(rollbackPayloads[0]).toEqual({
      environment: 'jiejia',
      confirm_rollback: true,
    })
  })

  it.each([
    { nativeStatus: 200, expectFallback: false },
    { nativeStatus: 502, expectFallback: true },
  ])('provides header sign-out for all accounts (native logout status=$nativeStatus)', async ({
    nativeStatus,
    expectFallback,
  }) => {
    window.history.pushState(null, '', '/aiops/studio')
    const calledUrls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        calledUrls.push(String(url))
        if (url === '/console/api/logout') {
          return Response.json(
            nativeStatus === 200 ? { result: 'success' } : { result: 'error' },
            { status: nativeStatus },
          )
        }
        if (url === '/__aiops/login/logout') {
          return Response.json({ ok: true }, { status: 200 })
        }
        const body = init?.body ? JSON.parse(String(init.body)) : {}
        if (body.action === 'environments') return Response.json({ reason: '无权' }, { status: 403 })
        return Response.json({ apps: [], platform_account: false })
      }),
    )
    render(<App />)
    await screen.findByText('当前登录环境暂无获授权的受管智能体')
    const assign = vi.fn()
    vi.stubGlobal('window', Object.create(window, { location: { value: { assign } } }))
    fireEvent.click(screen.getByRole('button', { name: '退出登录' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/signin'))
    expect(calledUrls).toContain('/console/api/logout')
    if (expectFallback) {
      expect(calledUrls).toContain('/__aiops/login/logout')
    } else {
      expect(calledUrls).not.toContain('/__aiops/login/logout')
    }
  })

  it('surfaces an error and stays on page when both logout endpoints fail', async () => {
    window.history.pushState(null, '', '/aiops/studio')
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === '/console/api/logout') return Response.json({ result: 'error' }, { status: 502 })
        if (url === '/__aiops/login/logout') return Response.json({ ok: false }, { status: 503 })
        const body = init?.body ? JSON.parse(String(init.body)) : {}
        if (body.action === 'environments') return Response.json({ reason: '无权' }, { status: 403 })
        return Response.json({ apps: [], platform_account: false })
      }),
    )
    render(<App />)
    await screen.findByText('当前登录环境暂无获授权的受管智能体')
    const assign = vi.fn()
    vi.stubGlobal('window', Object.create(window, { location: { value: { assign } } }))
    fireEvent.click(screen.getByRole('button', { name: '退出登录' }))
    expect((await screen.findByRole('alert')).textContent).toContain('退出登录失败，请稍后重试')
    expect(assign).not.toHaveBeenCalled()
  })

  it.each(['tenant_admin', 'self'] as const)('shows operator run logs for %s scope (ADR-0390)', async (scope) => {
    window.history.pushState(null, '', '/aiops/studio')
    const platform = scope === 'tenant_admin'
    const appId = platform ? 'native-operator-jiejia-1990990768688599040' : 'native-operator-41-59'
    const environment = platform ? 'jiejia' : '41'
    const environmentName = platform ? '捷佳四轮国内充电' : '41 测试环境'
    const tenantId = platform ? '1990990768688599040' : '59'
    const tenantName = platform ? '捷佳' : '优链充'
    const sampleRunId = platform ? `par_${'a'.repeat(32)}` : `run_${'A'.repeat(43)}`
    const run = {
      run_id: sampleRunId,
      qa_id: 'qa_1',
      created_at: platform ? '2026-11-27T03:13:34.034832+00:00' : '2026-11-27T03:13:34Z',
      state: platform ? 'failed' : 'succeeded',
      reason: platform ? 'DIAGNOSIS_INTERRUPTED_BY_RESTART' : null,
      elapsed_ms: 1200,
      elapsed_source: 'trace',
      result_expired: false,
      trace: [],
      source: platform ? 'periodic_report' : 'native',
      agent_version: 'v2',
      gateway_version: '1.47.0',
      node_build: 'native',
      question: platform ? '运维周期可用报告（周报）' : '捷佳订单为什么扣费异常',
      order_no: 'ORD-JJ-99',
    }
    let failWithUpgrade = false

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = init?.body ? JSON.parse(String(init.body)) : {}
        if (body.action === 'environments') {
          return Response.json({ environments: [] })
        }
        if (body.action === 'studio-apps') {
          return Response.json({
            platform_account: platform,
            apps: [
              {
                app_id: appId,
                environment,
                environment_name: environmentName,
                tenant_id: tenantId,
                tenant_name: tenantName,
                entry: 'operator',
                agent_name: platform ? 'operator-jiejia' : 'operator-41',
                published: true,
                version_no: 2,
                route_revision: 2,
                remote_managed: platform,
                model: 'deepseek-v4-1-flash-261017',
                workspace_id: platform ? 'ws-jiejia' : 'ws-41',
                native_managed: true,
                channel: 'connected',
              },
            ],
          })
        }
        if (body.action === 'operator-studio') {
          return Response.json({
            managed: true,
            app_id: appId,
            environment,
            environment_name: environmentName,
            tenant_id: tenantId,
            tenant_name: tenantName,
            remote_managed: platform,
            native_managed: true,
            published: true,
            version_no: 2,
            route_revision: 2,
            published_prompt: '你是充电管家',
            published_tools: ['cpms_order_detail'],
            available_tools: [
              { name: 'cpms_order_detail', title: '订单基础详情', description: '查询订单详情', category: '订单基础' },
            ],
            model: 'deepseek-v4-1-flash-261017',
            model_options: [],
            channel: 'connected',
            can_diagnose: !platform,
            readiness_reason: platform ? '当前智能体运行于独立客户节点' : '',
          })
        }
        if (body.action === 'run-log' && body.run_id === sampleRunId) return Response.json(run)
        if (body.action === 'run-logs') {
          if (failWithUpgrade) {
            return Response.json(
              { error: { code: 'ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE' } },
              { status: 403 },
            )
          }
          return Response.json({
            scope_mode: scope,
            page: 1,
            has_more: false,
            items: [run],
          })
        }
        return Response.json({ ok: true })
      }),
    )

    render(<App />)
    fireEvent.click(await screen.findByText('运行日志与步骤追踪'))
    const logs = within(await screen.findByRole('region', { name: '管家运行日志' }))
    const viewRun = await logs.findByRole('button', { name: '查看运行' })
    const attribution = '捷佳四轮国内充电 · 捷佳（1990990768688599040）'
    const badge = `归属租户：${attribution}`
    const cells = within(logs.getByRole('row', { name: new RegExp(run.question) }))
    const expectedLocalStart = (() => {
      const d = new Date(run.created_at)
      const p = (n: number) => String(n).padStart(2, '0')
      return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
    })()
    expect(cells.getByRole('cell', { name: expectedLocalStart }).title).toBe(run.created_at)
    if (platform) {
      expect(logs.getByText(badge)).toBeTruthy()
      expect(logs.getByText(/平台排障视图：仅只读展示 捷佳（1990990768688599040） 在此智能体下/)).toBeTruthy()
      expect(logs.getByRole('columnheader', { name: '所属租户' })).toBeTruthy()
      const tenantCell = cells.getByRole('cell', { name: '捷佳 1990990768688599040' })
      expect(tenantCell.title).toBe('捷佳（1990990768688599040）')
    } else {
      expect(logs.getByText('仅显示本人在当前应用、当前权限范围内的运行记录。耗时截至最后已采集阶段，时间默认按本地时区显示。')).toBeTruthy()
      expect(logs.queryByText(/^归属租户：/)).toBeNull()
      expect(logs.queryByRole('columnheader', { name: '所属租户' })).toBeNull()
      expect(cells.queryByText(tenantId)).toBeNull()
    }

    fireEvent.click(viewRun)
    await logs.findByRole('heading', { name: '运行详情' })
    expect(logs.getByText(run.created_at)).toBeTruthy()
    if (!platform) {
      expect(logs.queryByText(/^归属租户：/)).toBeNull()
      expect(logs.queryByText(/^所属租户：/)).toBeNull()
      return
    }
    expect(logs.getByText('来源：周期报告')).toBeTruthy()
    expect(logs.getByText(/终态原因：服务重启中断运行/)).toBeTruthy()
    expect(logs.getAllByText(badge)).toHaveLength(1)
    fireEvent.click(logs.getByRole('button', { name: '返回列表' }))
    await logs.findByRole('button', { name: '查看运行' })

    failWithUpgrade = true
    fireEvent.click(screen.getByRole('button', { name: '刷新日志' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('目标客户节点网关版本较低')
  })

  const disabled95Catalogue = {
    registry_revision: 29,
    session_environment: '41',
    can_create: true,
    effective: [
      {
        id: '95',
        name: '95测试环境',
        enabled: false,
        gateway_url: 'https://localhost:9501',
        cpms_base_url: 'https://localhost:9502',
        company_gateway_url: 'https://localhost:9503',
        tenants: [
          { id: '1001', name: '租户甲', enabled: false },
          { id: '1002', name: '租户乙', enabled: false },
        ],
      },
    ],
    drafts: [
      {
        environment: '95',
        revision: 20,
        registry_changed: false,
        draft: {
          id: '95',
          name: '95测试环境',
          enabled: false,
          gateway_url: 'https://localhost:9501',
          cpms_base_url: 'https://localhost:9502',
          company_gateway_url: 'https://localhost:9503',
          deployment_target: 'host-95',
          credential_ref: 'config-95',
          timezone: 'Asia/Shanghai',
          tenants: [
            { id: '1001', name: '租户甲', enabled: false },
            { id: '1002', name: '租户乙', enabled: false },
          ],
        },
      },
    ],
    overview: {
      schema: 'aiops-environment-overview/1',
      session_environment: '41',
      control_environment: '41',
      control_execution_environment: 'production-41',
      control_version: '1.52.0',
      generated_at: 1796278000,
      registry_revision: 29,
      environments: [
        {
          id: '95',
          name: '95测试环境',
          is_control: false,
          status: 'disabled',
          enabled: false,
          draft_revision: 20,
          registry_changed: false,
          tenant_count: 2,
          enabled_tenant_count: 0,
          active_route_count: 0,
          nodes: [
            {
              source: 'task_receipt',
              node_id: 'test-node',
              status: 'observed',
              observed_at: 1796277000,
              version: '1.40.4+9c1b35a57d84',
              remote_hostname: 'test-node',
              service_user_present: true,
              installation: 'installed',
              task_id: 'task_prev',
              task_action: 'site-preflight',
            },
          ],
          tenants: [
            {
              id: '1001',
              name: '租户甲',
              admission: 'disabled',
              effective_enabled: false,
              draft_enabled: false,
              workspace: { id: 'ws-tenant-a', state: 'created', source: 'runtime' },
              knowledge: { knowledge_base_id: '', connection_id: '', active_grants: 0, state: 'unprepared' },
              apps: {
                operator: { app_id: '', version_no: null, state: 'unprepared', source: 'none' },
                consumer: { app_id: '', version_no: null, state: 'unprepared', source: 'none' },
              },
              capabilities: {
                consumer: { state: 'expired', error_code: '', observed_at: 1795600000, task_id: 't-old' },
                order: { state: 'expired', error_code: '', observed_at: 1795600000, task_id: 't-old' },
                offline: { state: 'expired', error_code: '', observed_at: 1795600000, task_id: 't-old' },
              },
              accuracy_confirmed: false,
              latest_task: null,
            },
            {
              id: '1002',
              name: '租户乙',
              admission: 'disabled',
              effective_enabled: false,
              draft_enabled: false,
              workspace: { id: 'ws-tenant-b', state: 'created', source: 'runtime' },
              knowledge: { knowledge_base_id: '', connection_id: '', active_grants: 0, state: 'unprepared' },
              apps: {
                operator: { app_id: '', version_no: null, state: 'unprepared', source: 'none' },
                consumer: { app_id: '', version_no: null, state: 'unprepared', source: 'none' },
              },
              capabilities: {
                consumer: { state: 'expired', error_code: '', observed_at: 1795600000, task_id: 't-old' },
                order: { state: 'expired', error_code: '', observed_at: 1795600000, task_id: 't-old' },
                offline: { state: 'expired', error_code: '', observed_at: 1795600000, task_id: 't-old' },
              },
              accuracy_confirmed: false,
              latest_task: null,
            },
          ],
          latest_task: null,
        },
      ],
    },
  }

  it('supports true one-click onboarding with unified tenant list, friendly error guidance, and zero stale badges on disabled tenants', async () => {
    const calls: Record<string, unknown>[] = []
    const blockedTask = {
      id: 'task_11111111111111111111111111111111',
      action: 'tenant-onboard',
      tenant_id: '1001',
      environment: '95',
      plan_id: 'plan_11111111111111111111111111111111',
      state: 'blocked',
      cancel_requested: false,
      error_code: 'ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH',
      result: {
        stages: [
          { id: 'task_prep', action: 'candidate-prepare', state: 'observed', error_code: '' },
          {
            id: 'task_inst',
            action: 'candidate-install',
            state: 'blocked',
            error_code: 'ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH',
          },
        ],
      },
    }

    let planCounter = 0
    let sourceVersion = 3
    let sourceId = '11111111-1111-4111-8111-111111111111'
    vi.stubGlobal('confirm', vi.fn(() => true))
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
        calls.push(body)
        if (body.action === 'environment-drafts') {
          return Response.json(disabled95Catalogue)
        }
        if (body.action === 'environment-plan') {
          planCounter += 1
          return Response.json({
            id: `plan_new_${String(planCounter).padStart(32, '0')}`,
            state: 'blocked',
            executable: false,
            draft_revision: 20,
            registry_revision: 29,
            checks: [{ id: 'references', state: 'passed' }],
          })
        }
        if (body.action === 'environment-task') {
          if (body.consumer_sources === true) {
            return Response.json({
              sources: [
                {
                  app_id: sourceId,
                  name: 'consumer-11111111-1111-4111-8111-111111111111',
                  tenant_id: '2000',
                  tenant_name: '示例客服',
                  version_no: sourceVersion,
                },
              ],
            })
          }
          if (body.onboard_plan) {
            return Response.json({
              id: `task_new_${String(planCounter).padStart(32, '0')}`,
              action: 'tenant-onboard',
              tenant_id: body.tenant_id,
              environment: '95',
              plan_id: body.onboard_plan,
              state: 'queued',
              cancel_requested: false,
              error_code: '',
              result: { stages: [] },
            })
          }
          return Response.json({ tasks: [blockedTask] })
        }
        return Response.json({ apps: [], platform_account: true })
      }),
    )

    window.history.pushState(null, '', '/aiops/environments')
    render(<App />)

    // 1) 每个租户只出现一次，不重复堆叠；停用租户不显示「过期」能力标签与「切换至此环境登录」
    await screen.findByRole('button', { name: '重新一键开通：租户甲（1001）' })
    fireEvent.click(screen.getByRole('button', { name: '开通选项' }))
    await waitFor(() => expect(screen.getByRole('combobox', { name: '客服模板版本' }).textContent).toContain('示例客服 · 智能客服模板 (v3)'))
    fireEvent.click(screen.getByRole('button', { name: '收起开通选项' }))
    expect(screen.getAllByText('租户甲')).toHaveLength(1)
    expect(screen.getAllByText('租户乙')).toHaveLength(1)
    expect(screen.queryByText(/智能客服：过期/)).toBeNull()
    expect(screen.queryByText('切换至此环境登录')).toBeNull()
    expect(screen.queryByText('停用安装')).toBeNull()

    // 2) 失败任务展示通俗中文阶段名与中文排障说明
    expect(screen.getByText('同步环境服务配置：')).toBeTruthy()
    expect(screen.getByText(/目标环境的管家工具与本次配置不兼容/)).toBeTruthy()

    // 3) 点击「重新一键开通」无需先手动预检或选模板，自动串联 environment-plan + onboard_plan
    fireEvent.click(screen.getByRole('button', { name: '重新一键开通：租户甲（1001）' }))
    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.action === 'environment-task' &&
            c.onboard_plan === `plan_new_${'1'.padStart(32, '0')}` &&
            c.tenant_id === '1001' &&
            c.source_app_id === '11111111-1111-4111-8111-111111111111' &&
            c.source_version === 3,
        ),
      ).toBe(true)
    })
    // 新任务排队后，已被替代的旧受阻卡片不再显示重复的「重新一键开通」按钮
    expect(screen.queryByRole('button', { name: '重新一键开通' })).toBeNull()

    // 4) 对另一租户再次一键开通时仍向服务端刷新 plan，绝不卡死在客户端过期 plan 缓存
    sourceVersion = 4
    fireEvent.click(screen.getByRole('button', { name: '一键开通：租户乙（1002）' }))
    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.action === 'environment-task' &&
            c.onboard_plan === `plan_new_${'2'.padStart(32, '0')}` &&
            c.tenant_id === '1002' && c.source_version === 4,
        ),
      ).toBe(true)
    })
    expect(calls.filter((c) => c.action === 'environment-plan' && c.environment === '95')).toHaveLength(2)
    // 模板撤下后，即使重复确认也不能绕过显式重选。
    sourceId = 'second-template'
    fireEvent.click(screen.getByRole('button', { name: '开通选项' }))
    fireEvent.click(screen.getByRole('button', { name: '刷新模板' }))
    await screen.findByText('原模板不可用，请重新选择')
    expect(calls.filter((c) => c.onboard_plan)).toHaveLength(2)

  })
  it.each(['observed', 'expired'])('continues registered tenant from its %s receipt without reinstalling or activating', async (state) => {
    const requests: Record<string, unknown>[] = []
    const parent = {
      id: 'parent', plan_id: 'old', action: 'tenant-onboard', tenant_id: '1001', state,
      cancel_requested: false, error_code: '', result: { ready_to_publish: false,
        stages: [{ action: 'candidate-register', id: 'registration-1001', state: 'observed' }] },
    }
    const validation = {
      ...parent, action: 'candidate-validate', id: 'validation-1001', plan_id: 'fresh', state: 'observed',
      result: { checks: ['consumer', 'order', 'offline'].map((capability) => ({ capability, state: 'passed' })) },
    }
    const confirm = vi.fn(() => true)
    vi.stubGlobal('confirm', confirm)
    vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body || '{}'))
      requests.push(body)
      if (body.action === 'environment-drafts') return Response.json(disabled95Catalogue)
      if (body.action === 'environment-plan') return Response.json({ id: 'fresh', state: 'blocked', checks: [] })
      if (body.action === 'environment-task') {
        if (body.consumer_sources) return Response.json({ sources: [] })
        if (body.registration_task) return Response.json(validation)
        if (body.validation_task) return Response.json({ ...parent, action: 'environment-publish', state: 'queued', id: 'publication' })
        return Response.json({ tasks: [parent, { ...parent, id: 'old-failure', state: 'blocked', result: {} }] })
      }
      return Response.json({ apps: [], platform_account: true })
    }))
    render(<App />)
    const row = within(await screen.findByRole('listitem', { name: '租户：租户甲（1001）' }))
    await row.findByText('待业务验证')
    expect(row.queryByRole('button', { name: /一键开通|启用服务/ })).toBeNull()
    expect(screen.getByRole('button', { name: '一键开通：租户乙（1002）' })).toBeTruthy()
    fireEvent.click(row.getByRole('button', { name: '验证业务' }))
    const input = row.getByLabelText('验收案例编号') as HTMLInputElement
    expect(input.value).toBe('')
    const submit = row.getByRole('button', { name: '开始验证' }) as HTMLButtonElement
    expect(submit.disabled).toBe(true)
    fireEvent.change(input, { target: { value: 'CASE-12' } })
    confirm.mockReturnValueOnce(false)
    fireEvent.click(submit)
    expect(requests.some((r) => r.registration_task || r.onboard_plan)).toBe(false)
    fireEvent.click(submit)
    await row.findByText('待确认启用')
    expect(requests.filter((r) => r.registration_task)).toEqual([{
      action: 'environment-task', registration_task: 'registration-1001', validation_plan: 'fresh',
      capabilities: ['consumer', 'order', 'offline'], case_ref: 'CASE-12',
    }])
    expect(requests.some((r) => r.onboard_plan || r.validation_task)).toBe(false)
    confirm.mockReturnValueOnce(false)
    fireEvent.click(row.getByRole('button', { name: '启用服务' }))
    expect(requests.some((r) => r.validation_task)).toBe(false)
    fireEvent.click(row.getByRole('button', { name: '启用服务' }))
    await row.findByText('发布中')
    expect(requests.filter((r) => r.validation_task)).toEqual([{
      action: 'environment-task', validation_task: validation.id, publication_plan: 'fresh', confirm_readonly: true,
      confirm_customer_knowledge: true, acceptance_ref: 'readonly-diagnosis',
    }])
  })

  it.each(['blocked', 'expired'])('allows a confirmed reprepare when an isolated %s validation has no registration in the recent task page', async (state) => {
    const calls: Record<string, unknown>[] = []
    const task = { id: 'missing-validation', action: 'candidate-validate', tenant_id: '1001', state,
      updated_at: 10, result: {}, cancel_requested: false, error_code: '', plan_id: 'old' }
    const overview = structuredClone(disabled95Catalogue.overview)
    Object.assign(overview.environments[0].tenants[0], { latest_task: task })
    const page = Array.from({ length: 20 }, (_, n) => ({ ...task, id: `other-${n}`, tenant_id: '1002', state: 'observed' }))
    page[0].state = 'running'
    const confirm = vi.fn(() => true)
    vi.stubGlobal('confirm', confirm)
    vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body || '{}'))
      calls.push(body)
      if (body.action === 'environment-drafts') return Response.json({ ...disabled95Catalogue, overview })
      if (body.action === 'environment-overview') return Response.json(overview)
      if (body.action === 'environment-plan') return Response.json({ id: 'fresh', state: 'blocked', checks: [] })
      if (body.action === 'environment-task') {
        if (body.consumer_sources) return Response.json({ sources: [{ app_id: 'source', version_no: 2, name: '示例客服' }] })
        if (body.id) return Response.json(task)
        if (body.onboard_plan) return Response.json({ ...task, action: 'tenant-onboard', id: 'new', state: 'queued' })
        return Response.json({ tasks: page })
      }
      return Response.json({ apps: [], platform_account: true })
    }))
    render(<App />)
    const row = within(await screen.findByRole('listitem', { name: '租户：租户甲（1001）' }))
    fireEvent.click(await row.findByRole('button', { name: '读取任务记录' }))
    await row.findByRole('button', { name: '查看运行记录' })
    fireEvent.click(row.getByRole('button', { name: '详情' }))
    expect(row.queryByRole('button', { name: '按当前配置重新准备' })).toBeNull()

    page[0].state = 'observed'
    fireEvent.click(screen.getByRole('button', { name: '刷新' }))
    fireEvent.click(await row.findByRole('button', { name: '读取任务记录' }))
    const recover = await row.findByRole('button', { name: '按当前配置重新准备' })
    expect(row.getByText(/当前记录中找不到原登记/)).toBeTruthy()
    expect(row.queryByRole('button', { name: /验证业务|一键开通|启用服务/ })).toBeNull()
    confirm.mockReturnValueOnce(false)
    fireEvent.click(recover)
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('重新准备、安装并登记'))
    expect(calls.some((req) => req.action === 'environment-plan' || req.onboard_plan)).toBe(false)
    fireEvent.click(recover)
    await row.findByText('开通中')
    expect(calls.filter((req) => req.onboard_plan)).toEqual([{
      action: 'environment-task', onboard_plan: 'fresh', tenant_id: '1001',
      source_app_id: 'source', source_version: 2,
    }])
    expect(calls.some((req) => req.validation_task || req.registration_task)).toBe(false)
  })

  it.each([true, false])('requires admission and recovers the missing tenant task by id (platform: %s)', async (platform) => {
    const requests: Record<string, unknown>[] = []
    const missing = { id: 'missing-a', action: 'tenant-onboard', tenant_id: '1001', state: 'queued', updated_at: 30,
      error_code: '', cancel_requested: false, result: {}, plan_id: 'p' }
    const overview = structuredClone(disabled95Catalogue.overview)
    Object.assign(overview.environments[0].tenants[0], { latest_task: missing })
    const page = Array.from({ length: 20 }, (_, i) => ({ ...missing, id: `other-${i}`, tenant_id: '1002',
      state: 'observed', result: { ready_to_publish: true, validation_task_id: 'validation-b' } }))
    let available = false
    let authorized = true
    vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body || '{}'))
      requests.push(body)
      if (body.action === 'environment-drafts') return authorized
        ? Response.json({ ...disabled95Catalogue, overview }) : Response.json({ reason: '目录已撤权' }, { status: 403 })
      if (body.action === 'environment-overview') return available ? Response.json(overview)
        : Response.json({ reason: '总览暂不可用' }, { status: 503 })
      if (body.action === 'environment-task') {
        if (body.consumer_sources) return Response.json({ sources: [] })
        if (body.id) return Response.json(body.cancel ? { ...missing, state: 'cancelled' } : missing)
        return Response.json({ tasks: page })
      }
      return Response.json({ apps: [], platform_account: platform })
    }))
    render(<App />)
    const a = within(await screen.findByRole('listitem', { name: '租户：租户甲（1001）' }))
    await a.findByRole('button', { name: '读取任务记录' })
    fireEvent.click(screen.getByRole('button', { name: '刷新' }))
    await screen.findByText('总览暂不可用')
    expect(screen.queryByRole('button', { name: /一键开通|启用服务|验证业务/ })).toBeNull()
    expect(a.getByText('待核对')).toBeTruthy()
    available = true
    fireEvent.click(screen.getByRole('button', { name: '重试读取运行状态' }))
    fireEvent.click(await a.findByRole('button', { name: '读取任务记录' }))
    fireEvent.click(await a.findByRole('button', { name: '取消任务' }))
    await a.findByText('已取消')
    expect(requests.filter((r) => r.id)).toEqual([
      { action: 'environment-task', id: 'missing-a' },
      { action: 'environment-task', id: 'missing-a', cancel: true },
    ])
    expect(Boolean(screen.queryByRole('button', { name: '启用服务' }))).toBe(platform)
    authorized = false
    fireEvent.click(screen.getByRole('button', { name: '环境操作' }))
    fireEvent.click(screen.getByRole('button', { name: '刷新目录' }))
    await screen.findByText('目录已撤权')
    expect(screen.queryByText('租户甲')).toBeNull()
    expect(screen.queryByText('租户乙')).toBeNull()
  })

  it.each(['overview', 'list', 'both'])('hides the old directory during reauthorization after a tenant refresh 403 (%s)', async (denied) => {
    let refreshed = false
    let reads = 0
    let finish: ((response: Response) => void) | undefined
    vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body || '{}'))
      if (body.action === 'environment-drafts') {
        reads++
        if (reads === 1) return Response.json(disabled95Catalogue)
        return new Promise<Response>((resolve) => { finish = resolve })
      }
      if (body.action === 'environment-overview') {
        return denied !== 'list' ? Response.json({ reason: '权限已变更' }, { status: 403 })
          : Response.json(disabled95Catalogue.overview)
      }
      if (body.action === 'environment-task') {
        if (body.consumer_sources) return Response.json({ sources: [] })
        return refreshed && denied !== 'overview' ? Response.json({ reason: '拒绝读取' }, { status: 403 })
          : Response.json({ tasks: [] })
      }
      return Response.json({ apps: [], platform_account: true })
    }))
    render(<App />)
    await screen.findByRole('button', { name: '一键开通：租户甲（1001）' })
    refreshed = true
    fireEvent.click(screen.getByRole('button', { name: '刷新' }))
    await waitFor(() => expect(reads).toBe(2))
    expect(screen.queryByText('租户甲')).toBeNull()
    expect(screen.queryByRole('tab', { name: '连接配置' })).toBeNull()
    finish!(Response.json({ reason: '目录授权已撤回' }, { status: 403 }))
    await screen.findByText('目录授权已撤回')
    expect(screen.queryByText('租户乙')).toBeNull()
    expect(reads).toBe(2)
  })

  it('keeps unsaved input when tenant refresh cannot reach the service', async () => {
    let failed = false
    let directoryReads = 0
    vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body || '{}'))
      if (body.action === 'environment-drafts') {
        directoryReads++
        return Response.json(disabled95Catalogue)
      }
      if (body.action === 'environment-overview') throw new TypeError('offline')
      if (body.action === 'environment-task') {
        if (body.consumer_sources) return Response.json({ sources: [] })
        return failed ? Response.json({ reason: '暂时不能读取任务' }, { status: 503 }) : Response.json({ tasks: [] })
      }
      return Response.json({ apps: [], platform_account: true })
    }))
    render(<App />)
    await screen.findByRole('button', { name: '一键开通：租户甲（1001）' })
    fireEvent.click(screen.getByRole('tab', { name: '连接配置' }))
    fireEvent.change(screen.getByLabelText('环境名称'), { target: { value: '尚未保存的名称' } })
    fireEvent.click(screen.getByRole('tab', { name: '开通与租户' }))
    failed = true
    fireEvent.click(screen.getByRole('button', { name: '刷新' }))
    await screen.findByText('暂时不能读取任务')
    expect(screen.queryByRole('button', { name: /一键开通|启用服务|验证业务/ })).toBeNull()
    fireEvent.click(screen.getByRole('tab', { name: '连接配置' }))
    expect((screen.getByLabelText('环境名称') as HTMLInputElement).value).toBe('尚未保存的名称')
    expect(directoryReads).toBe(1)
  })

  it.each(['activated', 'restored'])('rereads authoritative admission when a publication reaches %s', async (phase) => {
    const activating = phase === 'activated'
    const overview = structuredClone(disabled95Catalogue.overview)
    const env = overview.environments[0]
    const setAdmission = (enabled: boolean) => {
      env.enabled = enabled
      env.enabled_tenant_count = enabled ? 1 : 0
      env.tenants[0].effective_enabled = enabled
      env.tenants[0].admission = enabled ? 'enabled' : 'disabled'
    }
    setAdmission(!activating)
    let terminal = false
    let reads = 0
    let finishRead: ((value: Response) => void) | undefined
    vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body || '{}'))
      if (body.action === 'environment-drafts') return Response.json({ ...disabled95Catalogue, overview })
      if (body.action === 'environment-overview') {
        reads++
        return new Promise<Response>((resolve) => { finishRead = resolve })
      }
      if (body.action === 'environment-task') {
        if (body.consumer_sources) return Response.json({ sources: [] })
        return Response.json({ tasks: [{ id: 'publication', action: 'environment-publish', tenant_id: '1001',
          state: terminal ? 'observed' : 'running', cancel_requested: false, error_code: '', plan_id: 'p',
          result: { phase: terminal ? phase : (activating ? 'activate' : 'restoring'), activated: terminal && activating } }] })
      }
      return Response.json({ apps: [], platform_account: true })
    }))
    const intervals = vi.spyOn(globalThis, 'setInterval')
    try {
      render(<App />)
      const a = within(await screen.findByRole('listitem', { name: '租户：租户甲（1001）' }))
      await a.findByRole('button', { name: '停止并恢复' })
      const poll = await waitFor(() => {
        const timer = intervals.mock.calls.find(([, delay]) => delay === 5000)?.[0]
        expect(typeof timer).toBe('function')
        return timer as () => void
      })
      terminal = true
      poll()
      await waitFor(() => expect(reads).toBe(1))
      await a.findByText('待核对')
      setAdmission(activating)
      finishRead!(Response.json(overview))
      await a.findByText(activating ? '已启用' : '已撤回')
      expect(screen.getByRole('button', { name: '一键开通：租户乙（1002）' })).toBeTruthy()
    } finally {
      intervals.mockRestore()
    }
  })

  it('toggles M3 light/dark theme via Top App Bar and renders zero legacy SVG refraction filters', async () => {
    render(<App />)

    const toggleButton = await screen.findByRole('button', { name: '切换深浅色主题' })
    expect(document.documentElement.dataset.theme).toBe('light')
    expect(toggleButton.getAttribute('title')).toContain('浅色模式')
    expect(document.querySelector('#aiops-liquid-pill')).toBeNull()
    expect(document.querySelector('#aiops-liquid-surface')).toBeNull()
    expect(document.querySelector('svg filter')).toBeNull()

    fireEvent.click(toggleButton)
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(toggleButton.getAttribute('title')).toContain('深色模式')

    fireEvent.click(toggleButton)
    expect(document.documentElement.dataset.theme).toBe('light')
    expect(toggleButton.getAttribute('title')).toContain('浅色模式')
  })

  it('opens the 5-step onboarding wizard from the unenrolled host CTA on the releases tab without leaking another environment draft', async () => {
    window.sessionStorage.setItem(
      'aiops-onboarding-wizard-draft:v1',
      JSON.stringify({
        step: 3,
        envId: 'other-env',
        customerName: '其他已存草稿客户',
        serverIp: '198.51.100.9',
        selectedTenantId: '9999',
        selectedTenantName: '旧租户',
      }),
    )
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
        if (body.action === 'studio-apps') return Response.json({ apps: [], platform_account: true })
        if (body.action === 'environment-drafts') {
          return new Response(JSON.stringify(mockCatalogue), { status: 200 })
        }
        if (body.action === 'environment-wizard' && body.wizard_action === 'release_overview') {
          return new Response(
            JSON.stringify({
              ...mockReleases,
              enrolled: false,
              is_control: false,
            }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({ tasks: [], sources: [], plans: [] }), { status: 200 })
      }),
    )

    window.history.pushState(null, '', '/aiops/environments')
    render(<App />)

    const releasesTab = await screen.findByRole('tab', { name: '版本与发版' })
    fireEvent.click(releasesTab)

    expect(await screen.findByText('该客户主机尚未完成自助接入')).toBeTruthy()
    const openWizardButton = await screen.findByRole('button', { name: '打开 5 步自助开通向导' })
    fireEvent.click(openWizardButton)

    const wizardRegion = await screen.findByRole('region', { name: '新客户 5 步自助开通向导' })
    expect(wizardRegion).toBeTruthy()
    const stepOneButton = within(wizardRegion).getByRole('button', { name: /1\. 接入主机/ })
    expect(stepOneButton.getAttribute('aria-current')).toBe('step')
    expect((within(wizardRegion).getByLabelText('环境代号') as HTMLInputElement).value).toBe('jiejia')
    expect((within(wizardRegion).getByLabelText('客户名称') as HTMLInputElement).value).toBe('捷佳四轮国内充电')
    expect((within(wizardRegion).getByLabelText('服务器公网 IP') as HTMLInputElement).value).toBe('')
  })

})
