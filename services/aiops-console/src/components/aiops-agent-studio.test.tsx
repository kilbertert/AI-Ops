import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Shortcut } from '../lib/manage'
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
    workspace_id: null,
    native_managed: true,
    channel: 'connected',
    channel_note: null,
  },
]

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

  it('edits localized shortcuts and uses the listed revision for publish and disable', async () => {
    const app_id = baseOperatorStudio.app_id
    const languages = ['zh', 'zh-Hant', 'en', 'de', 'fr', 'es', 'pt', 'vi', 'mn', 'th', 'km']
    let row: Shortcut = {
      shortcut_id: 'sc_1', code: 'diagnose', revision: 3, status: 'draft', published_version: null,
      intent: 'knowledge', kind: 'button', sort_order: 20, requires_order: false, jump_path: '/old',
      image_url: null, labels: { zh: '诊断' }, descriptions: {}, question_templates: {},
    }
    const writes: Record<string, unknown>[] = []
    const reads: Record<string, unknown>[] = []
    let conflict = true
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      const body = JSON.parse(init.body)
      switch (body.action) {
        case 'studio-apps': return Response.json({ apps: baseApps })
        case 'operator-studio': return Response.json(baseOperatorStudio)
        case 'shortcuts':
          reads.push(body)
          return Response.json({ shortcuts: [row], supported_languages: languages, business_entry: 'operator' })
        case 'shortcut-save':
          writes.push(body)
          if (conflict) {
            conflict = false
            return Response.json({ error: { code: 'SHORTCUT_REVISION_CONFLICT' } }, { status: 409 })
          }
          row = { ...row, ...body, revision: 7 }
          return Response.json({ shortcut: row })
        case 'shortcut-action':
          writes.push(body)
          row = {
            ...row,
            status: body.shortcut_action === 'disable' ? 'disabled' : 'published',
            revision: row.revision + 1,
          }
          return Response.json({})
        default: return Response.json({})
      }
    }))
    render(<AgentStudio />)
    fireEvent.click(await screen.findByRole('tab', { name: '快捷指令' }))
    const click = async (name: string) => fireEvent.click(await screen.findByRole('button', { name }))
    await click('编辑')
    expect(reads[0]).toEqual({ action: 'shortcuts', app_id })
    expect(screen.getByLabelText('页面路径')).toBeTruthy()
    await click('预设提示词')
    expect(screen.queryByLabelText('页面路径')).toBeNull()
    expect(screen.getByLabelText('提示词（必填）')).toBeTruthy()
    await click('选择订单')
    expect(screen.getByRole('tablist', { name: '文案语言' }).querySelectorAll('[role="tab"]')).toHaveLength(11)
    expect((screen.getByLabelText('意图') as HTMLSelectElement).value).toBe('order_issue')
    // Re-clicking active order mode preserves explicit intent selection (e.g. knowledge)
    fireEvent.change(screen.getByLabelText('意图'), { target: { value: 'knowledge' } })
    await click('选择订单')
    expect((screen.getByLabelText('意图') as HTMLSelectElement).value).toBe('knowledge')
    fireEvent.change(screen.getByLabelText('意图'), { target: { value: 'order_issue' } })
    expect(screen.getByText(/客户端会自动附带所选订单号发送给助手/)).toBeTruthy()
    const orderQuestionInput = screen.getByLabelText('选单后默认提问（可选）') as HTMLTextAreaElement
    expect(orderQuestionInput.placeholder).toContain('无需填写订单号')
    // Optional default question in order mode: zh label alone already counts as 1/11 covered
    expect(screen.getByText(/已配 1\/11 语.*待补/)).toBeTruthy()
    // Filling non-zh default question without zh must fail closed and switch back to zh
    fireEvent.click(screen.getByRole('tab', { name: 'English' }))
    fireEvent.change(screen.getByLabelText('名称', { exact: true }), { target: { value: ' Diagnose ' } })
    fireEvent.change(screen.getByLabelText('选单后默认提问', { exact: true }), { target: { value: 'Check order' } })
    fireEvent.change(screen.getByLabelText('说明'), { target: { value: '   ' } })
    await click('保存草稿')
    expect(screen.getByText('填写其他语言的选单后默认提问时，请同时填写简体中文默认提问')).toBeTruthy()
    expect(writes).toHaveLength(0)
    fireEvent.change(screen.getByLabelText('选单后默认提问（可选）'), { target: { value: '诊断订单' } })
    expect(screen.getByText(/已配 2\/11 语.*待补/)).toBeTruthy()
    await click('保存草稿')
    expect(await screen.findByText(/快捷指令的修订或状态已变化/)).toBeTruthy()
    expect(writes[0]).toEqual({
      action: 'shortcut-save', app_id, shortcut_id: 'sc_1', expected_revision: 3, sort_order: 20,
      intent: 'order_issue', kind: 'button', requires_order: true, jump_path: null, image_url: null,
      labels: { zh: '诊断', en: 'Diagnose' }, descriptions: {}, question_templates: { zh: '诊断订单', en: 'Check order' },
    })
    row = { ...row, revision: 6 }
    await click('返回列表')
    await click('编辑')
    // Order mode allows saving directly without default question (aligned with backend require_zh=False)
    await click('选择订单')
    expect((screen.getByLabelText('意图') as HTMLSelectElement).value).toBe('order_issue')
    await click('保存草稿')
    expect(writes[1]).toEqual({
      action: 'shortcut-save', app_id, shortcut_id: 'sc_1', expected_revision: 6, sort_order: 20,
      intent: 'order_issue', kind: 'button', requires_order: true, jump_path: null, image_url: null,
      labels: { zh: '诊断' }, descriptions: {}, question_templates: {},
    })
    await click('编辑')
    await click('预设提示词')
    expect((screen.getByLabelText('意图') as HTMLSelectElement).value).toBe('knowledge')
    await click('保存草稿')
    expect(screen.getByText('请填写简体中文名称和提示词')).toBeTruthy()
    const tabs = Array.from(screen.getByRole('tablist', { name: '文案语言' }).querySelectorAll('button'))
    const names: Record<string, string> = {}
    const prompts: Record<string, string> = {}
    for (const [index, tab] of tabs.entries()) {
      fireEvent.click(tab)
      const tag = languages[index]
      names[tag] = tag === 'zh' ? '诊断入口' : `label-${tag}`
      prompts[tag] = tag === 'zh' ? '诊断订单' : `question-${tag}`
      fireEvent.change(screen.getByLabelText(/^名称/), { target: { value: names[tag] } })
      fireEvent.change(screen.getByLabelText(/^提示词/), { target: { value: prompts[tag] } })
    }
    expect(screen.getByText('已配 11/11 语')).toBeTruthy()
    await click('保存草稿')
    expect(writes[2]).toMatchObject({ expected_revision: 7, requires_order: false, jump_path: null, intent: 'knowledge', labels: names, question_templates: prompts })
    expect(writes[2]).not.toHaveProperty('requires_period')
    await click('编辑')
    await click('周期报告')
    expect(screen.queryByLabelText(/^提示词/)).toBeNull()
    expect(screen.queryByLabelText('页面路径')).toBeNull()
    expect(screen.getByText(/周.月日期范围、可选场站与 .docx\/.xlsx 导出格式/)).toBeTruthy()
    await click('保存草稿')
    expect(writes[3]).toMatchObject({
      requires_period: true, requires_order: false, question_templates: {}, jump_path: null,
    })
    await click('编辑')
    expect(screen.getByRole('button', { name: '周期报告' }).getAttribute('aria-pressed')).toBe('true')
    await click('选择订单')
    await click('保存草稿')
    expect(writes[4]).toMatchObject({ requires_period: false, requires_order: true })
    await click('发布生效')
    await click('停用')
    expect(await screen.findByText('已停用', { exact: true })).toBeTruthy()
    await click('恢复启用')
    expect(await screen.findByText('已发布', { exact: true })).toBeTruthy()
    expect(writes.slice(5)).toEqual([
      { action: 'shortcut-action', app_id, shortcut_action: 'publish', shortcut_id: 'sc_1', expected_revision: 7 },
      { action: 'shortcut-action', app_id, shortcut_action: 'disable', shortcut_id: 'sc_1', expected_revision: 8 },
      { action: 'shortcut-action', app_id, shortcut_action: 'restore', code: 'diagnose' },
    ])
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
      expect(screen.getByRole('button', { name: /客户端客服/ })).toBeTruthy()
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
      expect(screen.getByText(/第 1 步 · 订单详情/)).toBeTruthy()
      expect(screen.getByText('stopped')).toBeTruthy()
      expect(screen.getByText('BMS_OVERTEMP')).toBeTruthy()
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

  it('manages consumer knowledge access, workflow link, and consumer draft preview in the same console', async () => {
    const calls: { action: string; payload: Record<string, unknown> }[] = []
    let workspaceAllowed = false
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        const action = String(body.action || '')
        calls.push({ action, payload: body })

        if (action === 'workspace') return workspaceAllowed ? Response.json({}) : Response.json({ reason: '无法切换空间' }, { status: 403 })
        if (action === 'studio-apps') {
          return new Response(JSON.stringify({ apps: [baseApps[0], { ...baseApps[1], tenant_id: '2002', workspace_id: 'ws-2002' }] }), { status: 200 })
        }
        if (action === 'operator-studio') {
          return new Response(JSON.stringify(baseOperatorStudio), { status: 200 })
        }
        if (action === 'status') {
          return new Response(
            JSON.stringify({
              managed: true,
              entry: 'consumer',
              published: true,
              version_no: 4,
              route_revision: 9,
              model: 'qwen-max',
              channel: 'connected',
            }),
            { status: 200 },
          )
        }
        if (action === 'knowledge') {
          return new Response(
            JSON.stringify({
              libraries: [
                { id: 'kb-faq', name: '趋视常见问答库', allowed: true },
                { id: 'kb-promo', name: '活动说明库', allowed: false },
              ],
            }),
            { status: 200 },
          )
        }
        if (action === 'knowledge-access') {
          return new Response(JSON.stringify({ ok: true }), { status: 200 })
        }
        if (action === 'trial') {
          return new Response(
            JSON.stringify({ trial_id: 'tr_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb' }),
            { status: 200 },
          )
        }
        if (action === 'trial-result') {
          return new Response(
            JSON.stringify({
              status: 'completed',
              result: { report: { summary: '客服预览答复：支持微信与支付宝扫码充电。' } },
            }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    render(<AgentStudio />)

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /客户端客服/ })).toBeTruthy()
    })

    // 切换至客户端客服卡片
    fireEvent.click(screen.getByRole('button', { name: /客户端客服/ }))

    await waitFor(() => {
      expect(screen.getByText('租户知识库对客授权')).toBeTruthy()
      expect(screen.getByText('趋视常见问答库')).toBeTruthy()
    })

    const assign = vi.fn()
    vi.stubGlobal('window', Object.create(window, { location: { value: { assign } } }))
    const canvas = screen.getByRole('button', { name: /打开工作流画布/ })
    fireEvent.click(canvas)
    await screen.findByText('无法切换空间')
    expect(assign).not.toHaveBeenCalled()
    workspaceAllowed = true
    fireEvent.click(canvas)
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/app/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/workflow'))
    expect(calls.filter((call) => call.action === 'workspace').map((call) => call.payload.workspace_id)).toEqual(['ws-2002', 'ws-2002'])

    // 授权知识库开关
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
    })

    // 客户端草稿预览
    fireEvent.change(screen.getByLabelText('客服预览问题'), {
      target: { value: '支持哪些支付方式？' },
    })
    fireEvent.click(screen.getByRole('button', { name: '开始预览' }))
    await waitFor(() => {
      expect(screen.getByText('客服预览答复：支持微信与支付宝扫码充电。')).toBeTruthy()
    })
  })

  it('opens the canvas directly when the consumer app has no workspace', async () => {
    const actions: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (_, init) => {
      const { action } = JSON.parse(init.body)
      actions.push(action)
      return Response.json(action === 'studio-apps' ? { apps: [{ ...baseApps[1], workspace_id: null }] } : {})
    }))
    render(<AgentStudio />)
    const canvas = await screen.findByRole('button', { name: '打开工作流画布' })
    expect(screen.queryByRole('combobox', { name: /切换历史受管实例/ })).toBeNull()
    const assign = vi.fn()
    vi.stubGlobal('window', Object.create(window, { location: { value: { assign } } }))
    fireEvent.click(canvas)
    expect(assign).toHaveBeenCalledWith('/app/' + baseApps[1].app_id + '/workflow')
    expect(actions).not.toContain('workspace')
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
    const requestedStatusIds: string[] = []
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
        if (action === 'status') {
          requestedStatusIds.push(String(body.app_id || ''))
          return new Response(
            JSON.stringify({
              app_id: body.app_id,
              managed: true,
              entry: 'consumer',
              published: body.app_id === liveConsumer.app_id,
              version_no: body.app_id === liveConsumer.app_id ? 4 : null,
              route_revision: 4,
              channel: 'connected',
            }),
            { status: 200 },
          )
        }
        if (action === 'knowledge-access') {
          return new Response(JSON.stringify({ libraries: [] }), { status: 200 })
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
      expect(aside.querySelector(`[title="${draftConsumer.app_id}"]`)).toBeNull()
      expect(requestedStatusIds).toContain(liveConsumer.app_id)
    })
    fireEvent.change(screen.getByLabelText('筛选租户或环境'), { target: { value: 'consumer-draft-app' } })
    expect(aside.querySelector(`[title="${liveConsumer.app_id}"]`)).toBeTruthy()
    expect(aside.querySelectorAll('button')).toHaveLength(2)
    fireEvent.click(screen.getByRole('combobox', { name: /切换历史受管实例（共 2 个）/ }))
    fireEvent.click(screen.getByRole('option', { name: /consumer-draft-app/ }))
    await waitFor(() => {
      expect(aside.querySelector(`[title="${liveConsumer.app_id}"]`)).toBeNull()
      expect(aside.querySelector(`[title="${draftConsumer.app_id}"]`)).toBeTruthy()
      expect(requestedStatusIds).toContain(draftConsumer.app_id)
    })
  })

  it('shows an explicit alert banner when deep-linked ?app= is absent from managed catalogue', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        if (body.action === 'studio-apps') {
          return new Response(JSON.stringify({ apps: baseApps }), { status: 200 })
        }
        if (body.action === 'operator-studio') {
          return new Response(JSON.stringify(baseOperatorStudio), { status: 200 })
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    const onClearTarget = vi.fn()
    render(
      <AgentStudio
        initialTarget={{ appId: 'unregistered-copy-99', entry: 'operator' }}
        onClearTarget={onClearTarget}
      />,
    )

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('unregistered-copy-99')
    fireEvent.click(screen.getByRole('button', { name: '清除提示' }))
    expect(onClearTarget).toHaveBeenCalledTimes(1)
  })

  it('reports the sibling consumer workspace for a selected operator without one', async () => {
    const operator = { ...baseApps[0], workspace_id: '' }
    const apps = [
      { ...baseApps[1], environment: 'other', app_id: 'other-env', workspace_id: 'wrong-env' },
      { ...baseApps[1], tenant_id: 'other', app_id: 'other-tenant', workspace_id: 'wrong-tenant' },
      operator, baseApps[1],
    ]
    vi.stubGlobal('fetch', vi.fn(async (_, init) => (
      Response.json(JSON.parse(init.body).action === 'studio-apps' ? { apps } : baseOperatorStudio)
    )))
    const onActiveWorkspaceChange = vi.fn()
    render(<AgentStudio initialTarget={{ appId: operator.app_id }} onActiveWorkspaceChange={onActiveWorkspaceChange} />)
    await waitFor(() => expect(onActiveWorkspaceChange).toHaveBeenLastCalledWith('ws-41'))
  })

  it('preserves tenant workspace from sibling consumer app when selecting an empty native-init operator slot', async () => {
    const consumerOnly = {
      ...baseApps[1],
      app_id: 'consumer-only-41-3003',
      environment: '41',
      tenant_id: '3003',
      tenant_name: '空管家租户',
      workspace_id: 'ws-tenant-3003',
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        if (body.action === 'studio-apps') {
          return new Response(JSON.stringify({ apps: [consumerOnly] }), { status: 200 })
        }
        if (body.action === 'operator-studio') {
          return new Response(
            JSON.stringify({
              ...baseOperatorStudio,
              app_id: 'native-operator-41-3003',
              tenant_id: '3003',
              tenant_name: '空管家租户',
              published: false,
            }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    const onActiveWorkspaceChange = vi.fn()
    render(
      <AgentStudio
        initialTarget={{ environment: '41', tenantId: '3003', entry: 'operator' }}
        onActiveWorkspaceChange={onActiveWorkspaceChange}
      />,
    )

    await waitFor(() => {
      expect(onActiveWorkspaceChange).toHaveBeenLastCalledWith('ws-tenant-3003')
    })
  })

  it('inspects read-only tool contract without toggling selection, resolves missing prereqs, and loads official SOP baseline via confirmation', async () => {
    const richStudio = {
      ...baseOperatorStudio,
      published_prompt: '你是趋视只读充电故障管家（旧版冻结提示词）。',
      default_sop: '官方最新管家 SOP 基准：当问题涉及商城结算时先调 cpms_order_settlement 再调 cpms_order_settlement_check。',
      published_tools: ['cpms_order_detail'],
      available_tools: [
        {
          name: 'cpms_order_detail',
          title: '订单详情',
          description: 'Read authorized order detail.',
          category: '订单',
          summary: '读取授权订单的基础状态与金额字段。',
          applies_to: ['order'],
          requires_tools: [],
          inputs: [
            { name: 'order_no', description: '待查询充电订单号', type: 'string', source: 'model', required: true },
          ],
          outputs: [
            { path: 'orderNo', type: 'string', description: '充电订单号' },
          ],
          output_shape: { orderNo: 'string' },
          limitations: ['仅读取当前租户已授权订单。'],
          sop_guidance: '所有订单类问题均先查询订单详情确认基础状态。',
        },
        {
          name: 'cpms_order_settlement',
          title: '订单商城结算明细',
          description: 'Read station settlement evidence.',
          category: '结算',
          summary: '读取订单对应的场站清分结果与通道费率配置。',
          applies_to: ['order'],
          requires_tools: ['cpms_order_detail'],
          inputs: [
            { name: 'order_no', description: '待查询充电订单号', type: 'string', source: 'model', required: true },
            { name: 'tenant_id', description: '当前租户编号', type: 'string', source: 'system', required: true },
          ],
          outputs: [
            { path: 'settlement.rateOfPayment', type: 'number', description: '平台通道费率（比例，如 0.006）' },
            { path: 'items[].rateOfPayment', type: 'number', description: '商户承担的通道费金额' },
            { path: 'items[].elecLossFee', type: 'number', description: '商户承担的电损费用' },
            { path: 'items[].settlementFee', type: 'number', description: '商户最终应结算金额' },
            { path: 'settlement.totalFee', type: 'number', description: '订单结算总金额' },
            { path: 'settlement.electricityFee', type: 'number', description: '订单电费总额' },
            { path: 'settlement.serviceFee', type: 'number', description: '订单服务费总额' },
          ],
          output_shape: {
            settlement: { rateOfPayment: 'number', totalFee: 'number' },
            items: [{ rateOfPayment: 'number', elecLossFee: 'number', settlementFee: 'number' }],
          },
          limitations: ['不返回敏感银行卡或实名信息。'],
          sop_guidance: '用户咨询场站分账/结算金额时，须同时结合订单详情与结算明细，并区分费率比例与通道费金额。',
        },
        {
          name: 'cpms_order_settlement_check',
          title: '订单结算规则校验',
          description: 'Run deterministic settlement rules.',
          category: '结算',
          summary: '基于订单详情与结算明细执行规则 1-6 确定性结算验算。',
          applies_to: ['order'],
          requires_tools: ['cpms_order_detail', 'cpms_order_settlement'],
          inputs: [
            { name: 'order_no', description: '待验算充电订单号', type: 'string', source: 'model', required: true },
          ],
          outputs: [
            { path: 'matched', type: 'boolean', description: '是否全部命中预期结算规则' },
          ],
          output_shape: { matched: 'boolean' },
          limitations: ['调用前必须已启用订单详情和订单商城结算明细。'],
          sop_guidance: '核算分账金额是否有差异时，必须以规则校验结论为准，不得手工心算替代。',
        },
      ],
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        if (body.action === 'studio-apps') {
          return new Response(JSON.stringify({ apps: baseApps }), { status: 200 })
        }
        if (body.action === 'operator-studio') {
          return new Response(JSON.stringify(richStudio), { status: 200 })
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    render(<AgentStudio />)
    const settlementCheckbox = (await screen.findByLabelText('启用工具：订单商城结算明细')) as HTMLInputElement
    expect(settlementCheckbox.checked).toBe(false)

    // Clicking "查看接口结构" opens contract dialog WITHOUT toggling checkbox
    fireEvent.click(screen.getByRole('button', { name: '查看接口结构：订单商城结算明细' }))
    const dialog = await screen.findByRole('dialog', { name: '工具接口结构：订单商城结算明细' })
    expect(settlementCheckbox.checked).toBe(false)
    expect(dialog.textContent).toContain('模型提取')
    expect(dialog.textContent).toContain('系统注入')
    expect(dialog.textContent).toContain('平台通道费率（比例，如 0.006）')
    expect(dialog.textContent).toContain('商户承担的通道费金额')
    expect(dialog.textContent).toContain('无需把英文字段名整段复制到提示词')

    // Filter output fields inside the contract dialog
    fireEvent.change(screen.getByLabelText('筛选输出字段'), { target: { value: 'elecLossFee' } })
    expect(dialog.textContent).toContain('items[].elecLossFee')
    expect(dialog.textContent).not.toContain('settlement.totalFee')

    // Append SOP guidance idempotently
    fireEvent.click(screen.getByRole('button', { name: '追加到当前 SOP 草稿' }))
    const promptInput = screen.getByLabelText('管家 SOP 系统提示词') as HTMLTextAreaElement
    expect(promptInput.value).toContain('用户咨询场站分账/结算金额时')
    expect(screen.getByRole('button', { name: '草稿已包含此建议' }).hasAttribute('disabled')).toBe(true)

    // Close dialog
    fireEvent.click(screen.getByRole('button', { name: '关闭' }))
    expect(screen.queryByRole('dialog', { name: '工具接口结构：订单商城结算明细' })).toBeNull()

    // Enabling cpms_order_settlement_check alone triggers missing prerequisite warning & one-click repair
    fireEvent.click(screen.getByLabelText('启用工具：订单结算规则校验'))
    expect(screen.getByText(/当前已选工具缺少前置依赖：订单商城结算明细/)).toBeTruthy()
    expect(screen.getByText(/当前 SOP 草稿尚未提及该工具指引/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '一键补选前置工具' }))
    expect((screen.getByLabelText('启用工具：订单商城结算明细') as HTMLInputElement).checked).toBe(true)
    expect(screen.queryByText(/当前已选工具缺少前置依赖/)).toBeNull()

    // Identifier-boundary check: mentioning cpms_order_settlement_check must NOT suppress hint for cpms_order_settlement
    fireEvent.change(promptInput, { target: { value: '只提到了 cpms_order_settlement_check 工具。' } })
    expect(screen.getByText(/已启用「订单商城结算明细」，但当前 SOP 草稿尚未提及该工具指引/)).toBeTruthy()

    // Open official SOP baseline reference dialog and load into draft with confirmation gate
    fireEvent.click(screen.getByRole('button', { name: '查看官方 SOP 基准' }))
    const sopDialog = await screen.findByRole('dialog', { name: '官方最新管家 SOP 基准' })
    expect(sopDialog.textContent).toContain('官方最新管家 SOP 基准：当问题涉及商城结算时')
    fireEvent.click(screen.getByRole('button', { name: '载入官方基准到草稿' }))

    // Underlying SOP reference dialog closes before confirmation dialog opens (no stacked Escape conflict)
    expect(screen.queryByRole('dialog', { name: '官方最新管家 SOP 基准' })).toBeNull()
    const confirmButton = await screen.findByRole('button', { name: '确认载入草稿' })
    expect(promptInput.value).not.toBe(richStudio.default_sop)
    fireEvent.click(confirmButton)
    await waitFor(() => {
      expect(promptInput.value).toBe(richStudio.default_sop)
    })
  })

  it('locks environment-unsupported tools from selection and select-all while keeping contract inspection open', async () => {
    const partialEnvStudio = {
      ...baseOperatorStudio,
      app_id: 'native-operator-jiejia-2001',
      environment: 'jiejia',
      environment_name: '捷佳四轮国内充电',
      tenant_id: '2001',
      tenant_name: '捷佳',
      remote_managed: true,
      published_tools: ['cpms_order_detail'],
      environment_supported_tools: ['cpms_order_detail', 'cpms_order_billing'],
      environment_tool_sync_required: true,
      available_tools: [
        {
          name: 'cpms_order_detail',
          title: '订单详情',
          description: 'Read order detail.',
          category: '订单',
          summary: '读取订单详情。',
          supported_by_environment: true,
          unavailable_reason: '',
          inputs: [{ name: 'order_no', description: '订单号', type: 'string', source: 'model', required: true }],
          outputs: [{ path: 'orderNo', type: 'string', description: '订单号' }],
        },
        {
          name: 'cpms_order_billing',
          title: '计费明细',
          description: 'Read billing.',
          category: '费用',
          summary: '读取计费明细。',
          supported_by_environment: true,
          unavailable_reason: '',
          inputs: [{ name: 'order_no', description: '订单号', type: 'string', source: 'model', required: true }],
          outputs: [{ path: 'payAmount', type: 'number', description: '实付金额' }],
        },
        {
          name: 'cpms_order_settlement',
          title: '商城结算明细',
          description: 'Read settlement.',
          category: '结算分析',
          summary: '读取场站商城清分结果。',
          supported_by_environment: false,
          unavailable_reason: '当前环境执行节点模板尚未包含该工具，请先升级该环境并同步执行节点工具包',
          requires_tools: ['cpms_order_detail'],
          inputs: [{ name: 'order_no', description: '订单号', type: 'string', source: 'model', required: true }],
          outputs: [{ path: 'settlement.settlementAmount', type: 'number', description: '结算金额' }],
        },
      ],
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        if (body.action === 'studio-apps') {
          return new Response(JSON.stringify({ apps: [baseApps[2]] }), { status: 200 })
        }
        if (body.action === 'operator-studio') {
          return new Response(JSON.stringify(partialEnvStudio), { status: 200 })
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    render(<AgentStudio initialTarget={{ appId: 'native-operator-jiejia-2001', entry: 'operator' }} />)
    const settlementCheckbox = (await screen.findByLabelText('启用工具：商城结算明细')) as HTMLInputElement
    expect(settlementCheckbox.disabled).toBe(true)
    expect(settlementCheckbox.checked).toBe(false)
    expect(screen.getByText(/当前环境执行节点模板尚未包含「商城结算明细」/)).toBeTruthy()
    expect(screen.getByText('需升级环境节点')).toBeTruthy()

    // Clicking "全选可用" selects only supported tools, leaving unsupported tools unchecked
    fireEvent.click(screen.getByRole('button', { name: '全选可用' }))
    expect((screen.getByLabelText('启用工具：计费明细') as HTMLInputElement).checked).toBe(true)
    expect(settlementCheckbox.checked).toBe(false)

    // Contract inspection dialog remains accessible and surfaces the environment unavailability notice
    fireEvent.click(screen.getByRole('button', { name: '查看接口结构：商城结算明细' }))
    const dialog = await screen.findByRole('dialog', { name: '工具接口结构：商城结算明细' })
    expect(dialog.textContent).toContain('当前环境执行节点模板尚未包含该工具')
    expect(dialog.textContent).toContain('settlement.settlementAmount')
  })

  it('dismisses ToolContractDialog on Escape and DefaultSopReferenceDialog on overlay scrim click', async () => {
    const dialogStudio = {
      ...baseOperatorStudio,
      default_sop: '官方最新管家 SOP 基准：按证据工具逐项核对，不编造未返回的字段。',
      available_tools: [
        {
          name: 'cpms_order_detail',
          title: '订单详情',
          description: 'Read authorized order detail.',
          category: '订单',
          summary: '读取授权订单的基础诊断字段。',
          inputs: [
            { name: 'order_no', description: '待查询充电订单号', type: 'string', source: 'model', required: true },
          ],
          outputs: [{ path: 'orderNo', type: 'string', description: '充电订单号' }],
        },
      ],
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
        if (body.action === 'studio-apps') {
          return new Response(JSON.stringify({ apps: baseApps }), { status: 200 })
        }
        if (body.action === 'operator-studio') {
          return new Response(JSON.stringify(dialogStudio), { status: 200 })
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    render(<AgentStudio />)

    // 1. Open ToolContractDialog and dismiss via Escape key on document
    fireEvent.click(await screen.findByRole('button', { name: '查看接口结构：订单详情' }))
    expect(await screen.findByRole('dialog', { name: '工具接口结构：订单详情' })).toBeTruthy()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('dialog', { name: '工具接口结构：订单详情' })).toBeNull()

    // 2. Open DefaultSopReferenceDialog, confirm clicking dialog body keeps it open, and dismiss via scrim click
    fireEvent.click(screen.getByRole('button', { name: '查看官方 SOP 基准' }))
    const sopDialog = await screen.findByRole('dialog', { name: '官方最新管家 SOP 基准' })
    const scrim = sopDialog.parentElement
    expect(scrim).toBeTruthy()

    fireEvent.mouseDown(sopDialog)
    fireEvent.click(sopDialog)
    expect(screen.getByRole('dialog', { name: '官方最新管家 SOP 基准' })).toBeTruthy()

    fireEvent.mouseDown(scrim!)
    fireEvent.click(scrim!)
    expect(screen.queryByRole('dialog', { name: '官方最新管家 SOP 基准' })).toBeNull()
  })
})
