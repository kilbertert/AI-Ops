import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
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
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = init?.body ? JSON.parse(String(init.body)) : {}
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
    vi.unstubAllGlobals()
  })

  it('renders standalone header, environments list, and release panel without Dify dependencies', async () => {
    render(<App />)

    expect(screen.getByText('AI-Ops 管理工作台')).toBeTruthy()
    const backLink = screen.getByRole('link', { name: '返回 Dify 控制台' })
    expect(backLink.getAttribute('href')).toBe('/apps')

    await waitFor(() => {
      expect(screen.getAllByText(/捷佳四轮国内充电/).length).toBeGreaterThan(0)
    })

    fireEvent.click(screen.getByText('版本与发版'))
    await waitFor(() => {
      expect(screen.getAllByText(/1\.43\.23\+c4dfba594c69/).length).toBeGreaterThan(0)
    })
  })

  it('shows environment login switch on foreign env and workspace buttons on current env', async () => {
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
    expect(screen.queryByText('进入工作区')).toBeNull()
    unmount()

    // 场景 2：jiejia system 会话查看 jiejia -> 只读展示当前环境与租户，显示「进入工作区」与「进入知识库」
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
        if (body.action === 'environment-drafts') {
          return new Response(JSON.stringify(customerScopedCatalogue), { status: 200 })
        }
        return new Response(JSON.stringify({ tasks: [], sources: [], plans: [] }), { status: 200 })
      }),
    )
    render(<App />)
    await waitFor(() => {
      expect(screen.getByText('进入工作区')).toBeTruthy()
      expect(screen.getByText('进入知识库')).toBeTruthy()
      expect(screen.getByRole('link', { name: '打开画布' }).getAttribute('href')).toBe(
        '/app/con-1/workflow',
      )
    })
    expect(screen.queryByText('5 步自助开通向导')).toBeNull()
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
    await waitFor(() => {
      expect(screen.getByText('进入工作区')).toBeTruthy()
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

    fireEvent.click(await screen.findByRole('button', { name: '5 步自助开通向导' }))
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

    // 1. 默认不勾选时发起升级 -> 透传 force_drain: false
    fireEvent.click(screen.getByRole('button', { name: '一键无损滚动升级' }))
    fireEvent.click(screen.getByRole('button', { name: '确认执行升级' }))
    await waitFor(() => {
      expect(upgradePayloads).toHaveLength(1)
    })
    expect(upgradePayloads[0]).toEqual({
      environment: 'jiejia',
      target_tag: 'v1.43.24',
      force_drain: false,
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
})
