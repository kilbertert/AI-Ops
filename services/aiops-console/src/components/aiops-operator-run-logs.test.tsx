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

  it('collapses paired running+succeeded tool events, shows exact duration breakdown, and promotes node/version anomalies to top alerts', async () => {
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

    stubManageFetch([measuredRun], 'self')
    render(<OperatorRunLogs appId="11111111-1111-4111-8111-111111111111" />)

    fireEvent.click(await screen.findByRole('button', { name: '查看运行' }))
    await screen.findByRole('heading', { name: '运行详情' })

    // 成对 running + succeeded 折叠为 1 步
    expect(screen.getAllByText(/订单详情/)).toHaveLength(1)
    expect(screen.getByText('耗时 2.00 秒')).toBeTruthy()
    expect(screen.getByText('耗时 1.00 秒')).toBeTruthy()

    // 精确耗时构成条（工具 2s + 复核 1s + 模型与调度 7s）
    expect(screen.getByText('工具取证')).toBeTruthy()
    expect(screen.getByText('事实复核')).toBeTruthy()
    expect(screen.getByText('模型推理与调度')).toBeTruthy()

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
})
