import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import OperatorRunLogs, { type OperatorRunRecord } from './aiops-operator-run-logs'

const stubManageFetch = (runs: OperatorRunRecord[], scopeMode: 'self' | 'tenant_admin' = 'tenant_admin') => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
      if (body.action === 'run-logs') {
        return Response.json({ scope_mode: scopeMode, page: 1, has_more: false, items: runs })
      }
      if (body.action === 'run-log') {
        const hit = runs.find((r) => r.run_id === body.run_id)
        return hit ? Response.json(hit) : Response.json({ error: { code: 'OPERATOR_RUN_NOT_FOUND' } }, { status: 404 })
      }
      return Response.json({ ok: true })
    }),
  )
}

describe('OperatorRunLogs UX redesign', () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('eliminates undefined timestamps, cleans legacy feeTemplate JSON, translates enums/units without currency hallucination, and shows milestone breakdown', async () => {
    const legacyNativeRun: OperatorRunRecord = {
      run_id: 'run_1b9PJpd75kSU-BFhy7AS1LCEpu4GocYBUvsAhXzVVd4',
      qa_id: 'qa_8b451c5e6f9e4586b4f1c5c8339ace81',
      created_at: '2026-12-08T02:15:46.921080+00:00',
      claimed_at: '2026-12-08T02:15:46.921080+00:00',
      completed_at: '2026-12-08T02:16:29.061797+00:00',
      expires_at: '2026-12-08T02:18:46.921080+00:00',
      state: 'succeeded',
      elapsed_ms: 40540,
      elapsed_source: 'trace',
      result_expired: true,
      delivery_mode: 'diagnosis',
      source: 'native',
      agent_version: '5f396dbb551a42b8a5ae54aa68506f6157accf3b7597e4c0f739b23975863cd1',
      agent_version_observed: '5f396dbb551a42b8a5ae54aa68506f6157accf3b7597e4c0f739b23975863cd1',
      gateway_version: '1.58.1+29b40665fd3c',
      node_build: 'native',
      question: '帮我检测 (REDACTED) 这个订单的充电异常',
      order_no: '2130017878100213761',
      environment: 'jiejia',
      language: 'zh',
      expected_node_id: 'native-inproc',
      actual_node_id: 'native-inproc',
      result_sha256: 'b8aa202e44e4aa0c1122334455667788',
      evidence_tools: ['cpms_order_detail', 'cpms_order_tariff', 'cpms_charging_timeline', 'cpms_order_process_stats'],
      tool_summaries: {
        cpms_order_detail: {
          状态: '1',
          应付: '42.41',
          实付: '42.41',
          电量: '32.63',
        },
        cpms_order_tariff: {
          费率模板: '[{"name":"广东省江高百货充电0.8+服0.5","ty',
          分时: '1项',
        },
        cpms_charging_timeline: {
          记录数: '617',
          返回: '64',
          截断: 'true',
        },
        cpms_order_process_stats: {
          样本数: '64',
          平均功率: '0.58',
          时序完整: 'false',
        },
      },
      trace: [
        { phase: 'issued', status: 'running', elapsed_ms: 0 },
        { phase: 'tool', tool: 'cpms_order_detail', status: 'succeeded', elapsed_ms: 3520 },
        { phase: 'tool', tool: 'cpms_charging_timeline', status: 'succeeded', elapsed_ms: 7150 },
        { phase: 'tool', tool: 'cpms_order_tariff', status: 'succeeded', elapsed_ms: 10380 },
        { phase: 'tool', tool: 'cpms_order_process_stats', status: 'succeeded', elapsed_ms: 19370 },
        { phase: 'completed', status: 'succeeded', elapsed_ms: 40540, detail: 'native-edge-relay' },
      ],
    }

    stubManageFetch([legacyNativeRun])
    const { container } = render(
      <OperatorRunLogs
        appId="11111111-1111-4111-8111-111111111111"
        platformView
        tenantId="1990990768688599040"
        tenantName="捷佳"
        environmentName="捷佳四轮国内充电"
      />,
    )

    fireEvent.click(await screen.findByRole('button', { name: '查看运行' }))
    await screen.findByRole('heading', { name: '运行详情' })

    // 彻底消除 undefined 与残缺 JSON，也不臆造货币符号
    expect(container.textContent).not.toContain('undefined')
    expect(container.textContent).not.toContain('[{"name"')
    expect(container.textContent).not.toContain('¥')
    expect(container.textContent).not.toContain('42.41 元')

    // 脱敏标记柔和呈现 + 订单号与语义化摘要
    expect(screen.getByText('已脱敏单号')).toBeTruthy()
    expect(screen.getByText('2130017878100213761')).toBeTruthy()
    expect(screen.getByText('订单状态')).toBeTruthy()
    expect(screen.getByText('已结束')).toBeTruthy()
    expect(screen.getByText('32.63 kWh')).toBeTruthy()
    expect(screen.getByText('0.58 kW')).toBeTruthy()
    expect(screen.getByText('广东省江高百货充电0.8+服0.5')).toBeTruthy()
    expect(screen.getByText('已截断')).toBeTruthy()
    expect(screen.getByText('不完整')).toBeTruthy()

    // 历史记录未采集 duration_ms 时按累计里程碑解释 21.17s 差值，不伪造单步耗时
    expect(screen.getByText(/历史记录未采集单步工具耗时/)).toBeTruthy()
    expect(screen.getByText(/末次工具后模型分析与生成耗时 21.17 秒/)).toBeTruthy()

    // 技术详情默认折叠且含精确 UTC
    const detailsEl = container.querySelector('details')
    expect(detailsEl?.hasAttribute('open')).toBe(false)
    expect(screen.getAllByText('2026-12-08T02:15:46.921080+00:00').length).toBeGreaterThanOrEqual(1)
  })

  it('hides agent-only metadata for periodic reports and renders queue/generation breakdown', async () => {
    const periodicRun: OperatorRunRecord = {
      run_id: 'par_057ac2aa747e478cb01556a75d3df037',
      qa_id: null,
      created_at: '2026-12-08T02:15:25.158032+00:00',
      claimed_at: '2026-12-08T02:15:25.168474+00:00',
      completed_at: '2026-12-08T02:15:26.696912+00:00',
      expires_at: '2026-12-08T02:30:26.696912+00:00',
      state: 'succeeded',
      elapsed_ms: 1530,
      elapsed_source: 'recorded_timestamps',
      result_expired: false,
      delivery_mode: 'diagnosis',
      source: 'periodic_report',
      agent_version: null,
      gateway_version: null,
      node_build: null,
      question: '运维周期可用报告（周报 2026-12-07 至 2026-12-13）',
      language: 'zh',
      trace: [
        { phase: 'dispatch', detail: 'queued', at: '2026-12-08T02:15:25.158032+00:00', elapsed_ms: 0 },
        { phase: 'dispatch', detail: 'running', at: '2026-12-08T02:15:25.168474+00:00', elapsed_ms: 10 },
        { phase: 'completed', at: '2026-12-08T02:15:26.696912+00:00', elapsed_ms: 1538 },
      ],
    }

    stubManageFetch([periodicRun])
    render(<OperatorRunLogs appId="11111111-1111-4111-8111-111111111111" />)

    fireEvent.click(await screen.findByRole('button', { name: '查看运行' }))
    await screen.findByRole('heading', { name: '运行详情' })

    expect(screen.getByText('执行进度记录')).toBeTruthy()
    expect(screen.getByText('排队等待')).toBeTruthy()
    expect(screen.getByText('报告生成')).toBeTruthy()
    expect(screen.getByText('周期报告任务入队')).toBeTruthy()
    expect(screen.getByText('开始生成周期报告')).toBeTruthy()
    expect(screen.getByText('周期报告生成完成')).toBeTruthy()

    // 周期报告不应展示不适用的智能体字段
    expect(screen.queryByText(/执行节点/)).toBeNull()
    expect(screen.queryByText(/结果指纹/)).toBeNull()
    expect(screen.queryByText(/证据工具/)).toBeNull()
  })

  it.each(['measured', 'untimed', 'absent'] as const)('attributes a %s review trace', async (reviewTiming) => {
    const measuredRun: OperatorRunRecord = {
      run_id: 'run_2222222222222222222222222222222222222222222',
      qa_id: 'qa_measured_1',
      created_at: '2026-12-08T02:20:00.000000+00:00',
      state: 'succeeded',
      elapsed_ms: 10000,
      elapsed_source: 'trace',
      result_expired: false,
      delivery_mode: 'diagnosis',
      source: 'native',
      agent_version: null,
      agent_version_observed: 'aaaa1111bbbb2222cccc3333dddd4444',
      agent_version_gap: 'not_confirmed',
      gateway_version: '1.58.2+abcdef123456',
      node_build: 'native',
      expected_node_id: 'node-a',
      actual_node_id: 'node-b',
      question: '查看订单金额',
      order_no: 'ORD-20261208',
      trace: [
        { phase: 'issued', status: 'running', at: '2026-12-08T02:20:00+00:00', elapsed_ms: 0 },
        { phase: 'tool', tool: 'cpms_order_detail', status: 'running', at: '2026-12-08T02:20:01+00:00', elapsed_ms: 1000 },
        { phase: 'tool', tool: 'cpms_order_detail', status: 'succeeded', at: '2026-12-08T02:20:03+00:00', elapsed_ms: 3000, duration_ms: 2000 },
        { phase: 'review', status: 'running', at: '2026-12-08T02:20:08+00:00', elapsed_ms: 8000 },
        { phase: 'review', status: 'succeeded', detail: 'allowed', at: '2026-12-08T02:20:09+00:00', elapsed_ms: 9000, duration_ms: 1000 },
        { phase: 'completed', status: 'succeeded', at: '2026-12-08T02:20:10+00:00', elapsed_ms: 10000 },
      ],
    }

    if (reviewTiming === 'absent') {
      measuredRun.trace = measuredRun.trace?.filter((event) => event.phase !== 'review')
    } else if (reviewTiming === 'untimed') {
      const review = measuredRun.trace?.find((event) => event.phase === 'review' && event.status === 'succeeded')
      if (review) delete review.duration_ms
    }

    stubManageFetch([measuredRun], 'self')
    render(<OperatorRunLogs appId="11111111-1111-4111-8111-111111111111" />)

    fireEvent.click(await screen.findByRole('button', { name: '查看运行' }))
    await screen.findByRole('heading', { name: '运行详情' })

    // 成对 running + succeeded 折叠为 1 步
    expect(screen.getAllByText(/订单详情/)).toHaveLength(1)
    expect(screen.getByText('耗时 2.00 秒')).toBeTruthy()
    const measured = reviewTiming === 'measured'
    const breakdownLabel = measured
      ? '耗时构成：工具取证 2.00 秒，事实复核 1.00 秒，模型推理与调度 7.00 秒'
      : '耗时构成：工具取证 2.00 秒，其余耗时（未单独采集） 8.00 秒'
    expect(screen.getByRole('img', { name: breakdownLabel })).toBeTruthy()
    if (!measured) expect(screen.queryByText('模型推理与调度')).toBeNull()

    // 异常自动上提到顶部告警条（无需展开技术详情）
    expect(screen.getByText(/执行节点不一致：预期 node-a，实际 node-b/)).toBeTruthy()
    expect(screen.getByText(/智能体版本未核对一致：节点回报版本未核对一致/)).toBeTruthy()
  })

  it('keeps question span flex-growing in list, aligns periodic end-to-end total, and preserves evidence_only completion tone', async () => {
    const periodicQueued: OperatorRunRecord = {
      run_id: 'par_11111111111111111111111111111111',
      qa_id: null,
      created_at: '2026-12-08T02:15:20.000000+00:00',
      claimed_at: '2026-12-08T02:15:25.000000+00:00',
      completed_at: '2026-12-08T02:15:27.000000+00:00',
      state: 'succeeded',
      elapsed_ms: 2000,
      elapsed_source: 'recorded_timestamps',
      result_expired: false,
      delivery_mode: 'diagnosis',
      source: 'periodic_report',
      agent_version: null,
      gateway_version: null,
      node_build: null,
      question: '运维周期可用报告（日报）',
      trace: [
        { phase: 'dispatch', detail: 'queued', at: '2026-12-08T02:15:20+00:00', elapsed_ms: 0 },
        { phase: 'dispatch', detail: 'running', at: '2026-12-08T02:15:25+00:00', elapsed_ms: 5000 },
        { phase: 'completed', at: '2026-12-08T02:15:27+00:00', elapsed_ms: 7000 },
      ],
    }
    const evidenceOnlyRun: OperatorRunRecord = {
      run_id: 'run_3333333333333333333333333333333333333333333',
      qa_id: 'qa_evidence_only',
      created_at: '2026-12-08T02:16:00.000000+00:00',
      state: 'succeeded',
      elapsed_ms: 5000,
      elapsed_source: 'trace',
      result_expired: false,
      delivery_mode: 'evidence_only',
      review_reason: 'model_failed',
      source: 'native',
      agent_version: 'aaaa1111bbbb2222cccc3333dddd4444',
      gateway_version: '1.58.2',
      node_build: 'native',
      question: '核对异常订单',
      order_no: 'ORD-EVID-1',
      trace: [{ phase: 'completed', status: 'succeeded', at: '2026-12-08T02:16:05+00:00', elapsed_ms: 5000 }],
    }

    stubManageFetch([periodicQueued, evidenceOnlyRun], 'self')
    render(<OperatorRunLogs appId="11111111-1111-4111-8111-111111111111" />)

    const questionSpan = await screen.findByText('核对异常订单')
    expect(questionSpan.className).toContain('flex-1')
    expect(questionSpan.className).toContain('min-w-0')

    const viewButtons = screen.getAllByRole('button', { name: '查看运行' })
    fireEvent.click(viewButtons[0])
    await screen.findByRole('heading', { name: '运行详情' })
    expect(screen.getByText('总耗时 7.00 秒')).toBeTruthy()
    expect(screen.getByText('端到端总计（含排队） 7.00 秒')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '返回列表' }))
    const nextButtons = await screen.findAllByRole('button', { name: '查看运行' })
    fireEvent.click(nextButtons[1])
    await screen.findByRole('heading', { name: '运行详情' })
    expect(screen.getAllByText('仅交付证据（诊断未完成）').length).toBeGreaterThanOrEqual(2)
    expect(screen.queryByText('诊断完成并交付')).toBeNull()
  })

  it('expands real per-step execution details, renders checks table and JSON toggle, cleans legacy settlement JSON summaries, and searches across step details', async () => {
    const settlementRun: OperatorRunRecord = {
      run_id: 'run_4444444444444444444444444444444444444444444',
      qa_id: 'qa_settlement_1',
      created_at: '2026-12-07T10:04:26.000000+00:00',
      completed_at: '2026-12-07T10:04:47.380000+00:00',
      state: 'succeeded',
      elapsed_ms: 21380,
      elapsed_source: 'trace',
      result_expired: false,
      delivery_mode: 'diagnosis',
      source: 'native',
      agent_version: 'aaaa1111bbbb2222cccc3333dddd4444',
      agent_version_observed: 'aaaa1111bbbb2222cccc3333dddd4444',
      gateway_version: '1.58.3+abcdef123456',
      node_build: 'native',
      question: '检查订单结算差异',
      order_no: 'ORD-SETTLE-9001',
      evidence_tools: ['cpms_order_settlement', 'cpms_order_settlement_check'],
      tool_summaries: {
        cpms_order_settlement: {
          状态: 'ready',
          结算单: '{"mallOrderStatus":"3","settleme',
          模式: '{"effective_mode":0,"label":"电费单',
        },
        cpms_order_settlement_check: {
          结论: '发现商城结算单账面清分不一致，不能判整单结算通过',
          检查: '10项',
          限制: '平台抽成比例取自当前店铺等级配置（shop_level），商城未',
        },
      },
      trace: [
        { phase: 'issued', status: 'running', at: '2026-12-07T10:04:26+00:00', elapsed_ms: 0 },
        {
          phase: 'tool',
          tool: 'cpms_order_settlement',
          status: 'succeeded',
          at: '2026-12-07T10:04:34+00:00',
          elapsed_ms: 8590,
          duration_ms: 799,
        },
        {
          phase: 'tool',
          tool: 'cpms_order_settlement_check',
          status: 'succeeded',
          at: '2026-12-07T10:04:37+00:00',
          elapsed_ms: 11010,
          duration_ms: 387,
        },
        {
          phase: 'completed',
          status: 'succeeded',
          at: '2026-12-07T10:04:47+00:00',
          elapsed_ms: 21380,
        },
      ],
      step_details: [
        {
          index: 1,
          tool: 'cpms_order_settlement',
          status: 'succeeded',
          arguments: { order_no: 'ORD-SETTLE-9001' },
          data: {
            settlement_state: 'ready',
            settlement_mode: { effective_mode: 0, label: '电费单结' },
            settlement: { mallOrderStatus: '3', settlementAmount: '2.64' },
          },
          refusal: null,
          truncated: false,
        },
        {
          index: 2,
          tool: 'cpms_order_settlement_check',
          status: 'succeeded',
          arguments: { order_no: 'ORD-SETTLE-9001' },
          data: {
            conclusion: '发现商城结算单账面清分不一致，不能判整单结算通过',
            limitations: ['平台抽成比例取自当前店铺等级配置（shop_level），商城未落盘历史比例快照'],
            checks: [
              {
                label: '运营商实得电费核验',
                formula: '电费 - 抽成',
                calculated: '1.64',
                recorded: '1.64',
                difference: '0.00',
                status: '通过',
              },
              {
                label: '商城结算单账面清分',
                formula: '结算金额 + 平台抽成 = 实付',
                calculated: '3.53',
                recorded: '3.46',
                difference: '0.07',
                status: '不一致',
                reason: '税费 0.07 未计入清分基数',
              },
            ],
          },
          refusal: null,
          truncated: false,
        },
      ],
    }

    stubManageFetch([settlementRun], 'tenant_admin')
    const { container } = render(
      <OperatorRunLogs
        appId="11111111-1111-4111-8111-111111111111"
        platformView
        tenantId="1990990768688599040"
        tenantName="捷佳"
        environmentName="捷佳四轮国内充电"
      />,
    )

    fireEvent.click(await screen.findByRole('button', { name: '查看运行' }))
    await screen.findByRole('heading', { name: '运行详情' })

    // 1. 历史残缺 JSON 摘要清洗，绝不露出残缺大括号
    expect(container.textContent).not.toContain('{"mallOrderStatus"')
    expect(container.textContent).not.toContain('{"effective_mode"')
    expect(screen.getByText('已就绪')).toBeTruthy()
    expect(screen.getByText('电费单独结算')).toBeTruthy()
    expect(screen.getByText('商城状态 3')).toBeTruthy()

    // 2. 默认折叠，点击“展开详情”可查看核验项表格、完整限制与原始 JSON 切换
    expect(container.querySelector('[data-aiops-step-detail-panel="true"]')).toBeNull()
    const expandButtons = screen.getAllByRole('button', { name: '展开详情' })
    expect(expandButtons).toHaveLength(2)
    fireEvent.click(expandButtons[1])
    expect(screen.getByText('核验项明细（共 2 项）')).toBeTruthy()
    expect(screen.getByText('商城结算单账面清分')).toBeTruthy()
    expect(screen.getByText(/税费 0\.07 未计入清分基数/)).toBeTruthy()
    expect(screen.getByText('平台抽成比例取自当前店铺等级配置（shop_level），商城未落盘历史比例快照')).toBeTruthy()

    // 切换到原始 JSON 视图
    fireEvent.click(screen.getByRole('button', { name: '原始 JSON' }))
    expect(screen.getByText(/"settlement_check"|"cpms_order_settlement_check"/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '结构化视图' }))
    fireEvent.click(screen.getByRole('button', { name: '收起详情' }))
    expect(container.querySelector('[data-aiops-step-detail-panel="true"]')).toBeNull()

    // 3. 按步内详情关键词搜索：包装字段名如 "truncated"/"false" 不得误命中，真实内容词自动展开高亮
    const searchInput = screen.getByRole('searchbox', { name: '搜索执行步骤与详情' })
    fireEvent.change(searchInput, { target: { value: 'truncated' } })
    expect(screen.getByText('未找到包含「truncated」的步骤或执行明细')).toBeTruthy()
    fireEvent.change(searchInput, { target: { value: '清分基数' } })
    expect(screen.getByText('命中 1 / 4 步')).toBeTruthy()
    expect(container.querySelectorAll('[data-aiops-step-detail-panel="true"]')).toHaveLength(1)
    expect(container.querySelectorAll('mark').length).toBeGreaterThanOrEqual(1)

    // 搜索自动展开后仍允许用户手动收起，并支持 Escape 一键清空搜索恢复全部步骤
    fireEvent.click(screen.getByRole('button', { name: '收起详情' }))
    expect(container.querySelector('[data-aiops-step-detail-panel="true"]')).toBeNull()
    fireEvent.keyDown(searchInput, { key: 'Escape' })
    expect(screen.getAllByRole('button', { name: '展开详情' })).toHaveLength(2)

    // 无命中时给出空态并可一键清除
    fireEvent.change(searchInput, { target: { value: '完全不存在的关键词XYZ' } })
    expect(screen.getByText('未找到包含「完全不存在的关键词XYZ」的步骤或执行明细')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '清除搜索条件' }))
    expect(screen.getAllByRole('button', { name: '展开详情' })).toHaveLength(2)

    // 全部展开 / 全部收起
    fireEvent.click(screen.getByRole('button', { name: '全部展开' }))
    expect(container.querySelectorAll('[data-aiops-step-detail-panel="true"]')).toHaveLength(2)
    fireEvent.click(screen.getByRole('button', { name: '全部收起' }))
    expect(container.querySelectorAll('[data-aiops-step-detail-panel="true"]')).toHaveLength(0)
  })

  it('does not bind a refused step_detail onto a succeeded trace step', async () => {
    const mismatchStatusRun: OperatorRunRecord = {
      run_id: 'run_5555555555555555555555555555555555555555555',
      qa_id: 'qa_status_pair',
      created_at: '2026-12-08T03:00:00.000000+00:00',
      state: 'succeeded',
      elapsed_ms: 4000,
      elapsed_source: 'trace',
      result_expired: false,
      delivery_mode: 'diagnosis',
      source: 'native',
      agent_version: 'aaaa1111bbbb2222cccc3333dddd4444',
      gateway_version: '1.58.3',
      node_build: 'native',
      question: '检查订单详情',
      order_no: '2130017878100213761',
      trace: [
        {
          phase: 'tool',
          tool: 'cpms_order_detail',
          status: 'succeeded',
          at: '2026-12-08T03:00:02+00:00',
          elapsed_ms: 2000,
          duration_ms: 500,
        },
      ],
      step_details: [
        {
          index: 1,
          tool: 'cpms_order_detail',
          status: 'refused',
          arguments: { orderNo: 'bad' },
          refusal: { code: 'INVALID_TOOL_ARGUMENTS', message: '参数非法' },
          data: null,
        },
        {
          index: 2,
          tool: 'cpms_order_detail',
          status: 'succeeded',
          arguments: { orderNo: '2130017878100213761' },
          data: { orderNo: '2130017878100213761', totalAmount: '12.50' },
          refusal: null,
        },
      ],
    }

    stubManageFetch([mismatchStatusRun], 'self')
    render(<OperatorRunLogs appId="11111111-1111-4111-8111-111111111111" />)

    fireEvent.click(await screen.findByRole('button', { name: '查看运行' }))
    await screen.findByRole('heading', { name: '运行详情' })
    const buttons = screen.getAllByRole('button', { name: '展开详情' })
    // 1. 成功步骤绑定正确数据，不会被 refused 明细劫持；2. 未写 trace 的 refused 仍独立保留并可展开
    expect(buttons).toHaveLength(2)
    fireEvent.click(buttons[0])
    expect(screen.getByText('12.50')).toBeTruthy()
    expect(screen.queryByText(/拒绝码：/)).toBeNull()

    fireEvent.click(buttons[1])
    expect(screen.getByText(/调用被拒 · 订单详情/)).toBeTruthy()
    expect(screen.getByText(/拒绝码：.*INVALID_TOOL_ARGUMENTS/)).toBeTruthy()
  })
})
