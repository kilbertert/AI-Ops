import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import AgentStudio from './aiops-agent-studio'

const baseApps = [
  {
    app_id: 'native-operator-41-1001',
    environment: '41',
    environment_name: '主环境 41',
    tenant_id: '1001',
    tenant_name: '趋视自营',
    entry: 'operator' as const,
    agent_name: '趋视管家',
    published: true,
    version_no: 2,
    route_revision: 5,
    remote_managed: false,
    model: 'qwen-plus',
    engine: 'node',
    workspace_id: 'ws-41',
    native_managed: true,
    channel: 'connected',
    channel_note: null,
  },
  {
    app_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    environment: '41',
    environment_name: '主环境 41',
    tenant_id: '1001',
    tenant_name: '趋视自营',
    entry: 'consumer' as const,
    agent_name: '趋视客服',
    published: true,
    version_no: 4,
    route_revision: 9,
    remote_managed: false,
    model: 'qwen-max',
    engine: 'dify',
    workspace_id: 'ws-41',
    native_managed: false,
    channel: 'connected',
    channel_note: null,
  },
  {
    app_id: 'native-operator-jiejia-2001',
    environment: 'jiejia',
    environment_name: '捷佳四轮国内充电',
    tenant_id: '2001',
    tenant_name: '捷佳',
    entry: 'operator' as const,
    agent_name: '捷佳管家',
    published: true,
    version_no: 1,
    route_revision: 2,
    remote_managed: true,
    model: 'qwen-plus',
    engine: 'node',
    workspace_id: null,
    native_managed: true,
    channel: 'connected',
    channel_note: null,
  },
]

const baseConsumerStudio = {
  managed: true,
  app_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
  environment: '41',
  environment_name: '主环境 41',
  tenant_id: '1001',
  tenant_name: '趋视自营',
  remote_managed: false,
  native_managed: false,
  engine: 'dify',
  published: true,
  version_no: 4,
  route_revision: 9,
  instruction: '你是趋视客户端只读充电客服，仅按知识库与本人订单证据作答。',
  opening_statement: '您好，欢迎咨询趋视充电客服！',
  suggested_questions: ['如何扫码启动充电？', '如何查看充电费用明细？'],
  maximum_iterations: 5,
  knowledge_base_ids: ['kb-faq'],
  live_order_status: true,
  live_billing_record: true,
  available_knowledge_bases: [
    { id: 'kb-faq', name: '趋视常见问答库', allowed: true },
    { id: 'kb-promo', name: '活动说明库', allowed: false },
  ],
  model: 'qwen-max',
  channel: 'connected',
  channel_note: null,
}

const baseOperatorStudio = {
  managed: true,
  app_id: 'native-operator-41-1001',
  environment: '41',
  environment_name: '主环境 41',
  tenant_id: '1001',
  tenant_name: '趋视自营',
  remote_managed: false,
  native_managed: true,
  published: true,
  version_no: 2,
  route_revision: 5,
  published_prompt: '你是趋视只读充电故障管家，严格依据工具证据作答。',
  published_tools: ['cpms_order_detail', 'cpms_order_billing'],
  available_tools: [
    {
      name: 'cpms_order_detail',
      title: '订单详情',
      description: '读取授权订单的基础诊断字段',
      category: '订单',
    },
    {
      name: 'cpms_order_billing',
      title: '计费明细',
      description: '读取订单电费、服务费与优惠明细',
      category: '费用',
    },
    {
      name: 'cpms_order_settlement',
      title: '商城结算明细',
      description: '读取商城清分与费率配置',
      category: '清分',
    },
  ],
  model: 'qwen-plus',
  model_options: { max_tokens: 4096 },
  channel: 'connected',
  can_diagnose: true,
  readiness_reason: '节点在线可诊断',
}

const sampleRunSummary = {
  run_id: 'run_0123456789abcdef0123456789abcdef0123456789a',
  qa_id: 'qa_12345',
  created_at: '2026-11-29T01:00:00Z',
  claimed_at: '2026-11-29T01:00:01Z',
  completed_at: '2026-11-29T01:00:04Z',
  state: 'succeeded',
  elapsed_ms: 3420,
  elapsed_source: 'node',
  result_expired: false,
  delivery_mode: 'diagnosis',
  review_reason: 'unsupported_currency',
  source: 'operator',
  agent_version: 'v2',
  agent_version_observed: 'v2',
  gateway_version: '1.44.1',
  node_build: 'node-20261129',
  question: '订单 ORD-8801 为什么提前停充？',
  order_no: 'ORD-8801',
  language: 'zh-CN',
  environment: '41',
  expected_node_id: 'node-41-a',
  actual_node_id: 'node-41-a',
  result_sha256: '0123456789abcdef9999999999999999',
  history_run_count: 1,
  evidence_tools: ['cpms_order_detail', 'cpms_order_settlement'],
  tool_summaries: {
    cpms_order_detail: { status: 'stopped', reason: 'BMS_OVERTEMP' },
  },
  trace: [
    { phase: 'dispatch', at: '01:00:01', elapsed_ms: 120, detail: 'tools=2' },
    {
      phase: 'tool',
      at: '01:00:02',
      elapsed_ms: 1200,
      duration_ms: 950,
      tool: 'cpms_order_detail',
      status: 'succeeded',
    },
    {
      phase: 'review',
      at: '01:00:03',
      elapsed_ms: 2800,
      duration_ms: 400,
      status: 'succeeded',
      detail: 'unsupported_currency',
    },
    { phase: 'completed', at: '01:00:04', elapsed_ms: 3420 },
  ],
}

describe('AgentStudio', () => {
  afterEach(() => {
    cleanup()
    vi.unstubAllGlobals()
  })

  it('renders dual-entry directory, edits operator SOP/tools, publishes, and manages versions', async () => {
    const calls: { action: string; payload: Record<string, unknown> }[] = []
    let currentStudio = { ...baseOperatorStudio }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        const action = String(body.action || '')
        calls.push({ action, payload: body })

        if (action === 'studio-apps') {
          return new Response(JSON.stringify({ apps: baseApps }), { status: 200 })
        }
        if (action === 'operator-studio') {
          return new Response(JSON.stringify(currentStudio), { status: 200 })
        }
        if (action === 'operator-studio-publish') {
          currentStudio = {
            ...currentStudio,
            version_no: 3,
            route_revision: 6,
            published: true,
            published_prompt: String(body.prompt),
            published_tools: body.tools as string[],
          }
          return new Response(
            JSON.stringify({
              app_id: currentStudio.app_id,
              version_no: 3,
              route_revision: 6,
              published: true,
              published_prompt: currentStudio.published_prompt,
              published_tools: currentStudio.published_tools,
            }),
            { status: 200 },
          )
        }
        if (action === 'versions') {
          return new Response(JSON.stringify({ versions: [3, 2, 1] }), { status: 200 })
        }
        if (action === 'version') {
          if (body.version_no) {
            currentStudio = {
              ...currentStudio,
              version_no: Number(body.version_no),
              route_revision: currentStudio.route_revision + 1,
              published: true,
            }
          } else {
            currentStudio = {
              ...currentStudio,
              published: false,
              route_revision: currentStudio.route_revision + 1,
            }
          }
          return new Response(JSON.stringify({ ok: true }), { status: 200 })
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    render(<AgentStudio />)

    // 双端目录与默认选中管家端加载完成
    await waitFor(() => {
      expect(screen.getByText('趋视管家')).toBeTruthy()
      expect(screen.getByRole('button', { name: /客户端客服.*正式 V4/ })).toBeTruthy()
      expect(screen.getByLabelText('管家 SOP 系统提示词')).toBeTruthy()
    })

    // 初始无未发布修改
    expect(screen.queryByText('有未发布修改')).toBeNull()

    // 编辑 SOP 并勾选新工具 → 触发 dirty 提示
    const promptInput = screen.getByLabelText('管家 SOP 系统提示词') as HTMLTextAreaElement
    fireEvent.change(promptInput, {
      target: { value: '你是趋视只读管家 v3，新增商城结算核对规则。' },
    })
    fireEvent.click(screen.getByLabelText('启用工具：商城结算明细'))

    expect(screen.getByText('有未发布修改')).toBeTruthy()

    // 发布到管家
    fireEvent.click(screen.getByRole('button', { name: /发布到管家/ }))
    await waitFor(() => {
      expect(screen.getByText(/已发布到.*正式 V3/)).toBeTruthy()
    })
    expect(screen.queryByText('有未发布修改')).toBeNull()

    const pubCall = calls.find((c) => c.action === 'operator-studio-publish')
    expect(pubCall?.payload).toMatchObject({
      app_id: 'native-operator-41-1001',
      revision: 5,
      prompt: '你是趋视只读管家 v3，新增商城结算核对规则。',
      tools: ['cpms_order_detail', 'cpms_order_billing', 'cpms_order_settlement'],
    })

    // 版本操作：撤回 + 查历史 + 恢复 V2
    fireEvent.click(screen.getByRole('button', { name: '版本操作' }))
    fireEvent.click(screen.getByRole('button', { name: '撤回当前正式版本' }))
    await waitFor(() => {
      expect(screen.getByText(/正式版本已从.*撤回/)).toBeTruthy()
    })

    fireEvent.click(screen.getByRole('button', { name: '版本操作' }))
    fireEvent.click(screen.getByRole('button', { name: '查看历史' }))
    await waitFor(() => {
      expect(calls.some((c) => c.action === 'versions')).toBe(true)
    })
    fireEvent.click(screen.getByRole('combobox', { name: '历史版本' }))
    fireEvent.click(screen.getByRole('option', { name: 'V2' }))
    fireEvent.click(screen.getByRole('button', { name: '恢复所选版本' }))

    await waitFor(() => {
      expect(screen.getByText(/历史版本 V2 已恢复/)).toBeTruthy()
    })
    const restoreCall = calls.find(
      (c) => c.action === 'version' && c.payload.version_no === 2,
    )
    expect(restoreCall).toBeTruthy()
  })

  it('requires AlertDialog confirmation before publishing or retracting a remote_managed operator app', async () => {
    const calls: string[] = []
    const remoteStudio = {
      ...baseOperatorStudio,
      app_id: 'native-operator-jiejia-2001',
      environment: 'jiejia',
      environment_name: '捷佳四轮国内充电',
      tenant_id: '2001',
      tenant_name: '捷佳',
      remote_managed: true,
      version_no: 1,
      route_revision: 2,
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        const action = String(body.action || '')
        calls.push(action)
        if (action === 'studio-apps') {
          return new Response(JSON.stringify({ apps: baseApps }), { status: 200 })
        }
        if (action === 'operator-studio') {
          return new Response(JSON.stringify(remoteStudio), { status: 200 })
        }
        if (action === 'operator-studio-publish') {
          return new Response(
            JSON.stringify({
              app_id: remoteStudio.app_id,
              version_no: 2,
              route_revision: 3,
              published: true,
              published_prompt: body.prompt,
              published_tools: body.tools,
            }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({ ok: true }), { status: 200 })
      }),
    )

    render(
      <AgentStudio
        initialTarget={{
          appId: 'native-operator-jiejia-2001',
          environment: 'jiejia',
          tenantId: '2001',
          entry: 'operator',
        }}
      />,
    )

    await waitFor(() => {
      expect(screen.getByText(/远端生产 · 捷佳四轮国内充电/)).toBeTruthy()
    })

    // 点击发布应先弹确认框，不直接发请求
    fireEvent.click(screen.getByRole('button', { name: /发布到管家/ }))
    expect(screen.getByRole('alertdialog')).toBeTruthy()
    expect(calls.includes('operator-studio-publish')).toBe(false)

    // 取消后依然不发请求
    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    expect(screen.queryByRole('alertdialog')).toBeNull()
    expect(calls.includes('operator-studio-publish')).toBe(false)

    // 再次点击并确认发布
    fireEvent.click(screen.getByRole('button', { name: /发布到管家/ }))
    fireEvent.click(screen.getByRole('button', { name: '确认发布' }))
    await waitFor(() => {
      expect(calls.includes('operator-studio-publish')).toBe(true)
      expect(screen.getByText(/已发布到.*正式 V2/)).toBeTruthy()
    })
  })

  it('runs native JSON polling operator preview, supports cancel, and renders run logs detail', async () => {
    const calls: { action: string; payload: Record<string, unknown> }[] = []
    let pollCount = 0

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        const action = String(body.action || '')
        calls.push({ action, payload: body })

        if (action === 'studio-apps') {
          return new Response(JSON.stringify({ apps: [baseApps[0]] }), { status: 200 })
        }
        if (action === 'operator-studio') {
          return new Response(JSON.stringify(baseOperatorStudio), { status: 200 })
        }
        if (action === 'operator-preview') {
          pollCount = 0
          return new Response(
            JSON.stringify({
              trial_id: 'tr_0123456789abcdef0123456789abcdef',
              status: 'running',
              conversation_id: 'conv_native_001',
            }),
            { status: 200 },
          )
        }
        if (action === 'operator-preview-result') {
          pollCount += 1
          if (body.trial_id === 'tr_0123456789abcdef0123456789abcdef' && pollCount === 1) {
            return new Response(
              JSON.stringify({
                trial_id: body.trial_id,
                status: 'completed',
                result: {
                  report: {
                    summary: '核验结论：订单 ORD-8801 因 BMS 过温保护停充，电费与服务费一致。',
                    evidence_tools: ['cpms_order_detail', 'cpms_order_billing'],
                    limitations: '仅核对已落库账单，不证明电表原始计量。',
                  },
                },
              }),
              { status: 200 },
            )
          }
          return new Response(
            JSON.stringify({ trial_id: body.trial_id, status: 'running' }),
            { status: 200 },
          )
        }
        if (action === 'operator-preview-cancel') {
          return new Response(
            JSON.stringify({ trial_id: body.trial_id, status: 'cancelled' }),
            { status: 200 },
          )
        }
        if (action === 'run-logs') {
          return new Response(
            JSON.stringify({ items: [sampleRunSummary], has_more: false }),
            { status: 200 },
          )
        }
        if (action === 'run-log') {
          return new Response(JSON.stringify(sampleRunSummary), { status: 200 })
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    render(<AgentStudio />)

    await waitFor(() => {
      expect(screen.getByLabelText('管家预览问题')).toBeTruthy()
    })

    // 1. 发起原生 JSON 轮询预览并展示诊断摘要与证据工具
    fireEvent.change(screen.getByLabelText('管家预览问题'), {
      target: { value: '核对 ORD-8801 停充原因与电费' },
    })
    fireEvent.change(screen.getByLabelText('管家预览订单号'), {
      target: { value: 'ORD-8801' },
    })
    fireEvent.click(screen.getByRole('button', { name: /开始预览/ }))

    await waitFor(() => {
      expect(
        screen.getByText(/核验结论：订单 ORD-8801 因 BMS 过温保护停充/),
      ).toBeTruthy()
      expect(screen.getByText(/仅核对已落库账单/)).toBeTruthy()
    })

    const previewCall = calls.find((c) => c.action === 'operator-preview')
    expect(previewCall?.payload).toMatchObject({
      app_id: 'native-operator-41-1001',
      question: '核对 ORD-8801 停充原因与电费',
      order_no: 'ORD-8801',
    })

    // 2. 切换至运行日志 Tab 并查看单次步骤与 tool_summaries 追踪明细
    fireEvent.click(screen.getByRole('tab', { name: '运行日志与步骤追踪' }))
    await waitFor(() => {
      expect(screen.getByText('ORD-8801')).toBeTruthy()
      expect(screen.getByRole('button', { name: '查看运行' })).toBeTruthy()
    })

    fireEvent.click(screen.getByRole('button', { name: '查看运行' }))
    await waitFor(() => {
      expect(screen.getByText('运行详情')).toBeTruthy()
      expect(screen.getByText(/第 1 次调用 订单详情：成功/)).toBeTruthy()
      expect(screen.getByText(/status=stopped · reason=BMS_OVERTEMP/)).toBeTruthy()
      expect(screen.getByText(/复核观察（答复已交付）：答复添加了来源未提供的币种/)).toBeTruthy()
    })
  })

  it('cancels an active operator preview via operator-preview-cancel', async () => {
    const cancelled: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        const action = String(body.action || '')
        if (action === 'studio-apps') {
          return new Response(JSON.stringify({ apps: [baseApps[0]] }), { status: 200 })
        }
        if (action === 'operator-studio') {
          return new Response(JSON.stringify(baseOperatorStudio), { status: 200 })
        }
        if (action === 'operator-preview') {
          return new Response(
            JSON.stringify({
              trial_id: 'tr_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
              status: 'running',
            }),
            { status: 200 },
          )
        }
        if (action === 'operator-preview-result') {
          return new Response(
            JSON.stringify({ trial_id: body.trial_id, status: 'running' }),
            { status: 200 },
          )
        }
        if (action === 'operator-preview-cancel') {
          cancelled.push(String(body.trial_id))
          return new Response(
            JSON.stringify({ trial_id: body.trial_id, status: 'cancelled' }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    render(<AgentStudio />)
    await waitFor(() => {
      expect(screen.getByLabelText('管家预览问题')).toBeTruthy()
    })

    fireEvent.change(screen.getByLabelText('管家预览问题'), {
      target: { value: '检查最近 7 天离线设备' },
    })
    fireEvent.click(screen.getByRole('button', { name: /开始预览/ }))

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /停止预览/ })).toBeTruthy()
    })

    fireEvent.click(screen.getByRole('button', { name: /停止预览/ }))
    await waitFor(() => {
      expect(cancelled).toEqual(['tr_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'])
      expect(screen.getByText('预览已停止')).toBeTruthy()
    })
  })

  it('manages consumer native form, KB auth/selection linkage, publish to native engine, preview, and version rollback', async () => {
    const calls: { action: string; payload: Record<string, unknown> }[] = []
    let currentConsumer = {
      ...baseConsumerStudio,
      available_knowledge_bases: baseConsumerStudio.available_knowledge_bases.map((k) => ({ ...k })),
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        const action = String(body.action || '')
        calls.push({ action, payload: body })

        if (action === 'studio-apps') {
          return new Response(JSON.stringify({ apps: baseApps }), { status: 200 })
        }
        if (action === 'operator-studio') {
          return new Response(JSON.stringify(baseOperatorStudio), { status: 200 })
        }
        if (action === 'consumer-studio') {
          return new Response(JSON.stringify(currentConsumer), { status: 200 })
        }
        if (action === 'knowledge-access') {
          currentConsumer = {
            ...currentConsumer,
            available_knowledge_bases: currentConsumer.available_knowledge_bases.map((row) =>
              row.id === body.knowledge_base_id ? { ...row, allowed: Boolean(body.allowed) } : row,
            ),
          }
          return new Response(JSON.stringify({ ok: true }), { status: 200 })
        }
        if (action === 'consumer-studio-publish') {
          currentConsumer = {
            ...currentConsumer,
            engine: 'native',
            published: true,
            version_no: 5,
            route_revision: 10,
            instruction: String(body.instruction),
            opening_statement: String(body.opening_statement || ''),
            suggested_questions: (body.suggested_questions as string[]) || [],
            maximum_iterations: Number(body.maximum_iterations),
            knowledge_base_ids: (body.knowledge_base_ids as string[]) || [],
            live_order_status: Boolean(body.live_order_status),
            live_billing_record: Boolean(body.live_billing_record),
          }
          return new Response(
            JSON.stringify({
              app_id: currentConsumer.app_id,
              engine: 'native',
              version_no: 5,
              route_revision: 10,
              published: true,
              instruction: currentConsumer.instruction,
              opening_statement: currentConsumer.opening_statement,
              suggested_questions: currentConsumer.suggested_questions,
              maximum_iterations: currentConsumer.maximum_iterations,
              knowledge_base_ids: currentConsumer.knowledge_base_ids,
              live_order_status: currentConsumer.live_order_status,
              live_billing_record: currentConsumer.live_billing_record,
            }),
            { status: 200 },
          )
        }
        if (action === 'consumer-studio-preview') {
          return new Response(
            JSON.stringify({ trial_id: 'tr_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', status: 'running' }),
            { status: 200 },
          )
        }
        if (action === 'trial-result') {
          return new Response(
            JSON.stringify({
              status: 'completed',
              result: {
                report: {
                  summary: '原生客服预览答复：支持微信与支付宝扫码充电。',
                  evidence_tools: ['knowledge'],
                },
              },
            }),
            { status: 200 },
          )
        }
        if (action === 'versions') {
          return new Response(JSON.stringify({ versions: [5, 4, 3] }), { status: 200 })
        }
        if (action === 'version') {
          if (body.version_no === 4) {
            currentConsumer = {
              ...currentConsumer,
              engine: 'dify',
              version_no: 4,
              route_revision: 11,
              published: true,
            }
          }
          return new Response(JSON.stringify({ ok: true }), { status: 200 })
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    render(<AgentStudio />)

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /客户端客服.*正式 V4/ })).toBeTruthy()
    })

    // 切换至客户端客服卡片
    fireEvent.click(screen.getByRole('button', { name: /客户端客服.*正式 V4/ }))

    await waitFor(() => {
      expect(screen.getByText('Dify 兼容引擎')).toBeTruthy()
      expect(screen.getByLabelText('客户端客服系统指令')).toBeTruthy()
      expect(screen.getByText('趋视常见问答库')).toBeTruthy()
    })
    expect(screen.queryByText('有未发布修改')).toBeNull()

    // UUID 存量应用保留低优先级折叠兼容旧画布入口
    const legacyLink = screen.getByRole('link', { name: /打开旧画布（兼容）/ })
    expect(legacyLink.getAttribute('href')).toBe(
      '/app/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/workflow',
    )

    // 1. 知识库授权与选库联动：未授权时「本应用选用」禁用；开启对客授权后即可勾选
    const promoSelect = screen.getByLabelText('本应用选用：活动说明库') as HTMLInputElement
    expect(promoSelect.disabled).toBe(true)

    fireEvent.click(screen.getByLabelText('允许对客：活动说明库'))
    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.action === 'knowledge-access' &&
            c.payload.knowledge_base_id === 'kb-promo' &&
            c.payload.allowed === true,
        ),
      ).toBe(true)
      expect((screen.getByLabelText('本应用选用：活动说明库') as HTMLInputElement).disabled).toBe(
        false,
      )
    })

    fireEvent.click(screen.getByLabelText('本应用选用：活动说明库'))

    // 2. 编辑表单字段（指令、开场白、预设问题增删、迭代上限、业务能力开关）触发 dirty
    fireEvent.change(screen.getByLabelText('客户端客服系统指令'), {
      target: { value: '你是趋视原生引擎充电客服 v5，严格遵守只读边界。' },
    })
    fireEvent.change(screen.getByLabelText('客服开场白'), {
      target: { value: '您好，欢迎体验原生充电客服！' },
    })
    fireEvent.click(screen.getByRole('button', { name: '删除预设问题 2' }))
    fireEvent.click(screen.getByRole('button', { name: /添加预设问题/ }))
    fireEvent.change(screen.getByLabelText('预设问题 2'), {
      target: { value: '充电枪拔不出怎么办？' },
    })
    fireEvent.change(screen.getByLabelText('最大迭代次数'), {
      target: { value: '6' },
    })
    fireEvent.click(screen.getByLabelText('启用本人订单费用与账务查询'))

    expect(screen.getByText('有未发布修改')).toBeTruthy()

    // 3. 使用未发布草稿发起站内原生客服预览
    fireEvent.change(screen.getByLabelText('客服预览问题'), {
      target: { value: '支持哪些支付方式？' },
    })
    fireEvent.click(screen.getByRole('button', { name: /开始预览/ }))
    await waitFor(() => {
      expect(screen.getByText('原生客服预览答复：支持微信与支付宝扫码充电。')).toBeTruthy()
    })
    const previewCall = calls.find((c) => c.action === 'consumer-studio-preview')
    expect(previewCall?.payload).toMatchObject({
      app_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
      instruction: '你是趋视原生引擎充电客服 v5，严格遵守只读边界。',
      maximum_iterations: 6,
      knowledge_base_ids: ['kb-faq', 'kb-promo'],
      live_order_status: true,
      live_billing_record: false,
      question: '支持哪些支付方式？',
    })

    // 4. 一键发布切入原生引擎
    fireEvent.click(screen.getByRole('button', { name: /发布到客户端客服/ }))
    await waitFor(() => {
      expect(screen.getByText(/正式 V5 · 原生引擎/)).toBeTruthy()
      expect(screen.getAllByText('原生引擎').length).toBeGreaterThan(0)
    })
    expect(screen.queryByText('有未发布修改')).toBeNull()

    const publishCall = calls.find((c) => c.action === 'consumer-studio-publish')
    expect(publishCall?.payload).toMatchObject({
      app_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
      revision: 9,
      instruction: '你是趋视原生引擎充电客服 v5，严格遵守只读边界。',
      opening_statement: '您好，欢迎体验原生充电客服！',
      suggested_questions: ['如何扫码启动充电？', '充电枪拔不出怎么办？'],
      maximum_iterations: 6,
      knowledge_base_ids: ['kb-faq', 'kb-promo'],
      live_order_status: true,
      live_billing_record: false,
    })

    // 5. 版本操作：恢复历史版本 V4 秒级切回 Dify 兼容引擎
    fireEvent.click(screen.getByRole('button', { name: '版本操作' }))
    fireEvent.click(screen.getByRole('button', { name: '查看历史' }))
    await waitFor(() => {
      expect(calls.some((c) => c.action === 'versions')).toBe(true)
    })
    fireEvent.click(screen.getByRole('combobox', { name: '历史版本' }))
    fireEvent.click(screen.getByRole('option', { name: 'V4' }))
    fireEvent.click(screen.getByRole('button', { name: '恢复所选版本' }))

    await waitFor(() => {
      expect(screen.getByText(/历史版本 V4 已恢复/)).toBeTruthy()
      expect(screen.getByText('Dify 兼容引擎')).toBeTruthy()
    })
  })

  it('requires AlertDialog for remote native consumer publish, hides legacy canvas link, and cancels preview', async () => {
    const calls: { action: string; payload: Record<string, unknown> }[] = []
    const remoteConsumerApp = {
      app_id: 'native-consumer-jiejia-2001',
      environment: 'jiejia',
      environment_name: '捷佳四轮国内充电',
      tenant_id: '2001',
      tenant_name: '捷佳',
      entry: 'consumer' as const,
      agent_name: '捷佳客服',
      published: true,
      version_no: 1,
      route_revision: 3,
      remote_managed: true,
      model: 'qwen-max',
      engine: 'native',
      workspace_id: null,
      native_managed: true,
      channel: 'connected',
      channel_note: null,
    }
    const remoteConsumerStudio = {
      ...baseConsumerStudio,
      app_id: 'native-consumer-jiejia-2001',
      environment: 'jiejia',
      environment_name: '捷佳四轮国内充电',
      tenant_id: '2001',
      tenant_name: '捷佳',
      remote_managed: true,
      native_managed: true,
      engine: 'native',
      version_no: 1,
      route_revision: 3,
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        const action = String(body.action || '')
        calls.push({ action, payload: body })

        if (action === 'studio-apps') {
          return new Response(JSON.stringify({ apps: [remoteConsumerApp] }), { status: 200 })
        }
        if (action === 'consumer-studio') {
          return new Response(JSON.stringify(remoteConsumerStudio), { status: 200 })
        }
        if (action === 'consumer-studio-publish') {
          return new Response(
            JSON.stringify({
              app_id: remoteConsumerStudio.app_id,
              engine: 'native',
              version_no: 2,
              route_revision: 4,
              published: true,
              instruction: body.instruction,
              opening_statement: body.opening_statement,
              suggested_questions: body.suggested_questions,
              maximum_iterations: body.maximum_iterations,
              knowledge_base_ids: body.knowledge_base_ids,
              live_order_status: body.live_order_status,
              live_billing_record: body.live_billing_record,
            }),
            { status: 200 },
          )
        }
        if (action === 'consumer-studio-preview') {
          return new Response(
            JSON.stringify({ trial_id: 'tr_dddddddddddddddddddddddddddddddd', status: 'running' }),
            { status: 200 },
          )
        }
        if (action === 'trial-result') {
          return new Response(
            JSON.stringify({ trial_id: body.trial_id, status: 'running' }),
            { status: 200 },
          )
        }
        if (action === 'trial-cancel') {
          return new Response(
            JSON.stringify({ trial_id: body.trial_id, status: 'cancelled' }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({ ok: true }), { status: 200 })
      }),
    )

    render(
      <AgentStudio
        initialTarget={{
          appId: 'native-consumer-jiejia-2001',
          environment: 'jiejia',
          tenantId: '2001',
          entry: 'consumer',
        }}
      />,
    )

    await waitFor(() => {
      expect(screen.getByText(/远端生产 · 捷佳四轮国内充电/)).toBeTruthy()
      expect(screen.getAllByText('原生引擎').length).toBeGreaterThan(0)
    })

    // 非 UUID 原生 ID 不显示旧版 Dify 画布兼容链接
    expect(screen.queryByRole('link', { name: /打开旧画布（兼容）/ })).toBeNull()

    // 远端发布先弹 AlertDialog 确认
    fireEvent.click(screen.getByRole('button', { name: /发布到客户端客服/ }))
    expect(screen.getByRole('alertdialog')).toBeTruthy()
    expect(calls.some((c) => c.action === 'consumer-studio-publish')).toBe(false)

    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    expect(screen.queryByRole('alertdialog')).toBeNull()
    expect(calls.some((c) => c.action === 'consumer-studio-publish')).toBe(false)

    fireEvent.click(screen.getByRole('button', { name: /发布到客户端客服/ }))
    fireEvent.click(screen.getByRole('button', { name: '确认发布' }))
    await waitFor(() => {
      expect(calls.some((c) => c.action === 'consumer-studio-publish')).toBe(true)
      expect(screen.getByText(/正式 V2 · 原生引擎/)).toBeTruthy()
    })

    // 启动预览后支持 trial-cancel 随时停止
    fireEvent.change(screen.getByLabelText('客服预览问题'), {
      target: { value: '怎么开发票？' },
    })
    fireEvent.click(screen.getByRole('button', { name: /开始预览/ }))
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /停止预览/ })).toBeTruthy()
    })
    fireEvent.click(screen.getByRole('button', { name: /停止预览/ }))
    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.action === 'trial-cancel' &&
            c.payload.trial_id === 'tr_dddddddddddddddddddddddddddddddd',
        ),
      ).toBe(true)
      expect(screen.getByText('预览已停止')).toBeTruthy()
    })
  })

  it('displays translated refusal reason when operator preview returns error_code', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        const action = String(body.action || '')
        if (action === 'studio-apps') {
          return new Response(JSON.stringify({ apps: [baseApps[0]] }), { status: 200 })
        }
        if (action === 'operator-studio') {
          return new Response(JSON.stringify(baseOperatorStudio), { status: 200 })
        }
        if (action === 'operator-preview') {
          return new Response(
            JSON.stringify({
              trial_id: 'tr_cccccccccccccccccccccccccccccccc',
              status: 'running',
            }),
            { status: 200 },
          )
        }
        if (action === 'operator-preview-result') {
          return new Response(
            JSON.stringify({
              trial_id: body.trial_id,
              status: 'failed',
              error_code: 'OPERATOR_ORDER_REQUIRED',
              error_message: '请提供要排查的订单号',
            }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    render(<AgentStudio />)
    await waitFor(() => {
      expect(screen.getByLabelText('管家预览问题')).toBeTruthy()
    })

    fireEvent.change(screen.getByLabelText('管家预览问题'), {
      target: { value: '帮我查这笔订单为什么失败' },
    })
    fireEvent.click(screen.getByRole('button', { name: /开始预览/ }))

    await waitFor(() => {
      expect(screen.getByRole('alert').textContent).toContain('缺少订单号')
      expect(screen.getByRole('alert').textContent).toContain('OPERATOR_ORDER_REQUIRED')
    })
  })

  it('preserves multiple managed consumer apps for the same tenant and keeps published app selectable', async () => {
    const liveConsumer = {
      ...baseApps[1],
      app_id: '00000000-0000-4000-8000-000000000001',
      agent_name: 'consumer-live-app',
      published: true,
      version_no: 4,
    }
    const draftConsumer = {
      ...baseApps[1],
      app_id: 'ffffffff-ffff-4000-8000-ffffffffffff',
      agent_name: 'consumer-draft-app',
      published: false,
      version_no: null,
    }
    const requestedConsumerIds: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        const action = String(body.action || '')
        if (action === 'studio-apps') {
          // Intentionally place draft after live to mirror backend app_id sort order
          return new Response(JSON.stringify({ apps: [baseApps[0], liveConsumer, draftConsumer] }), {
            status: 200,
          })
        }
        if (action === 'operator-studio') {
          return new Response(JSON.stringify(baseOperatorStudio), { status: 200 })
        }
        if (action === 'consumer-studio') {
          const id = String(body.app_id || '')
          requestedConsumerIds.push(id)
          return new Response(
            JSON.stringify({
              ...baseConsumerStudio,
              app_id: id,
              published: id === liveConsumer.app_id,
              version_no: id === liveConsumer.app_id ? 4 : null,
            }),
            { status: 200 },
          )
        }
        if (action === 'versions') {
          return new Response(JSON.stringify({ versions: [] }), { status: 200 })
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    render(
      <AgentStudio
        initialTarget={{
          environment: baseApps[1].environment,
          tenantId: baseApps[1].tenant_id,
          entry: 'consumer',
        }}
      />,
    )

    const aside = screen.getByLabelText('受管智能体目录')
    await waitFor(() => {
      expect(aside.querySelector(`[title="${liveConsumer.app_id}"]`)).toBeTruthy()
      expect(aside.querySelector(`[title="${draftConsumer.app_id}"]`)).toBeTruthy()
    })

    // Published live consumer app appears before unpublished draft and is selected first
    const liveEl = aside.querySelector(`[title="${liveConsumer.app_id}"]`)!
    const draftEl = aside.querySelector(`[title="${draftConsumer.app_id}"]`)!
    expect(Boolean(liveEl.compareDocumentPosition(draftEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true)
    await waitFor(() => {
      expect(requestedConsumerIds).toContain(liveConsumer.app_id)
    })
    const draftBtn = draftEl.closest('button')
    expect(draftBtn).toBeTruthy()
    fireEvent.click(draftBtn!)

    await waitFor(() => {
      expect(requestedConsumerIds).toContain(draftConsumer.app_id)
    })
  })

  it('blocks consumer publish when a selected KB loses customer access until unselected', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        const action = String(body.action || '')
        if (action === 'studio-apps') {
          return new Response(JSON.stringify({ apps: [baseApps[1]] }), { status: 200 })
        }
        if (action === 'consumer-studio') {
          return new Response(JSON.stringify(baseConsumerStudio), { status: 200 })
        }
        if (action === 'knowledge-access') {
          return new Response(JSON.stringify({ ok: true }), { status: 200 })
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    render(<AgentStudio />)
    await waitFor(() => {
      expect(screen.getByLabelText('允许对客：趋视常见问答库')).toBeTruthy()
    })

    // 撤销已选用知识库的对客授权 -> 立即告警且阻断发布按钮
    fireEvent.click(screen.getByLabelText('允许对客：趋视常见问答库'))
    await waitFor(() => {
      expect(screen.getByText(/存在未授权对客或已失效的知识库引用/)).toBeTruthy()
    })
    expect((screen.getByRole('button', { name: /发布到客户端客服/ }) as HTMLButtonElement).disabled).toBe(
      true,
    )

    // 取消选用该库后解除阻断
    fireEvent.click(screen.getByLabelText('本应用选用：趋视常见问答库'))
    await waitFor(() => {
      expect(screen.queryByText(/存在未授权对客或已失效的知识库引用/)).toBeNull()
    })
    expect((screen.getByRole('button', { name: /发布到客户端客服/ }) as HTMLButtonElement).disabled).toBe(
      false,
    )
  })
})
