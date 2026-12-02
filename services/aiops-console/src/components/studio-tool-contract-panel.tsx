import type { OperatorToolDeclaration } from './studio-types'
import { useEffect, useMemo, useState } from 'react'
import { operatorToolName } from './aiops-operator-run-logs'
import { MAX_PROMPT_LENGTH } from './studio-types'
import { Button } from './ui/button'
import { Input } from './ui/input'

const APPLIES_TO_LABELS: Record<string, string> = {
  order: '订单诊断',
  conversation: '对话与场站',
  operator_conversation: '管家会话',
}

const INPUT_SOURCE_LABELS: Record<string, string> = {
  model: '模型提取',
  system: '系统注入',
}

const FIELD_TYPE_LABELS: Record<string, string> = {
  scalar: '标量',
  object: '对象',
  array: '数组',
  string: '字符串',
  number: '数值',
  integer: '整数',
  boolean: '布尔',
}

async function copyText(text: string): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      return false
    }
  }
  return false
}

function isIdentChar(ch: string | undefined): boolean {
  if (!ch) return false
  const code = ch.charCodeAt(0)
  return (
    (code >= 48 && code <= 57) ||
    (code >= 65 && code <= 90) ||
    (code >= 97 && code <= 122) ||
    code === 95
  )
}

export function promptMentionsToolName(prompt: string, toolName: string): boolean {
  if (!prompt || !toolName) return false
  let start = 0
  while (start < prompt.length) {
    const idx = prompt.indexOf(toolName, start)
    if (idx === -1) return false
    const before = idx > 0 ? prompt[idx - 1] : undefined
    const after = idx + toolName.length < prompt.length ? prompt[idx + toolName.length] : undefined
    if (!isIdentChar(before) && !isIdentChar(after)) return true
    start = idx + toolName.length
  }
  return false
}

export function buildAppendedSopPrompt(
  draftPrompt: string,
  tool: OperatorToolDeclaration,
  label: string,
): string | null {
  const guidance = (tool.sop_guidance || '').trim()
  if (!guidance) return null
  const block = `\n\n- ${label}（${tool.name}）：${guidance}`
  return draftPrompt.trim() ? `${draftPrompt.trimEnd()}${block}` : block.trimStart()
}

export function ToolContractDialog({
  tool,
  draftTools,
  draftPrompt,
  toolTitleMap,
  onClose,
  onEnableTools,
  onAppendSopGuidance,
}: {
  tool: OperatorToolDeclaration
  draftTools: string[]
  draftPrompt: string
  toolTitleMap: Record<string, string>
  onClose: () => void
  onEnableTools: (names: string[]) => void
  onAppendSopGuidance: (tool: OperatorToolDeclaration) => void
}) {
  const [fieldFilter, setFieldFilter] = useState('')
  const [copyFeedback, setCopyFeedback] = useState('')

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  const title = tool.title || operatorToolName(tool.name, toolTitleMap)
  const inputs = tool.inputs ?? []
  const outputs = tool.outputs ?? []
  const requires = tool.requires_tools ?? []
  const missingRequires = requires.filter((req) => !draftTools.includes(req))
  const limitations = tool.limitations ?? []
  const sopGuidance = (tool.sop_guidance || '').trim()
  const guidanceAlreadyPresent = Boolean(sopGuidance && draftPrompt.includes(sopGuidance))
  const appendedPrompt = buildAppendedSopPrompt(draftPrompt, tool, title)
  const wouldExceedPromptLimit = Boolean(
    appendedPrompt && appendedPrompt.length > MAX_PROMPT_LENGTH,
  )

  const filteredOutputs = useMemo(() => {
    const q = fieldFilter.trim().toLowerCase()
    if (!q) return outputs
    return outputs.filter(
      (item) => item.path.toLowerCase().includes(q) || item.description.toLowerCase().includes(q),
    )
  }, [outputs, fieldFilter])

  const outputShapeJson = useMemo(() => {
    if (!tool.output_shape || typeof tool.output_shape !== 'object') return ''
    try {
      return JSON.stringify(tool.output_shape, null, 2)
    } catch {
      return ''
    }
  }, [tool.output_shape])

  const handleCopy = async (text: string, label: string) => {
    const ok = await copyText(text)
    setCopyFeedback(ok ? `已复制${label}` : `当前浏览器不支持自动复制，请手动选取${label}`)
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={`工具接口结构：${title}`}
        className="flex max-h-[86vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-divider-regular bg-components-panel-bg shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-divider-subtle px-5 py-4">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="system-lg-semibold text-text-primary">{title}</h3>
              {tool.category && (
                <span className="rounded-full bg-background-section-burn px-2 py-0.5 text-[11px] font-medium text-text-secondary">
                  {tool.category}
                </span>
              )}
              {(tool.applies_to ?? []).map((scope) => (
                <span
                  key={scope}
                  className="rounded-full bg-components-badge-bg-blue-light-soft px-2 py-0.5 text-[11px] font-medium text-text-accent"
                >
                  {APPLIES_TO_LABELS[scope] || scope}
                </span>
              ))}
            </div>
            <p className="font-mono text-xs text-text-tertiary">{tool.name}</p>
          </div>
          <Button variant="ghost" size="small" onClick={onClose}>
            关闭
          </Button>
        </div>

        <div className="flex flex-1 flex-col gap-4 overflow-y-auto px-5 py-4">
          {tool.supported_by_environment === false && (
            <div
              role="status"
              className="rounded-xl border border-state-warning-active/40 bg-components-badge-bg-orange-soft/75 px-3.5 py-2.5 system-xs-medium text-text-warning"
            >
              {tool.unavailable_reason ||
                '当前环境执行节点模板尚未包含该工具，暂不可勾选发布；请先前往「环境与租户 → 版本与发版」升级该环境并同步执行节点工具包。'}
            </div>
          )}

          <div className="space-y-2 rounded-xl border border-divider-subtle bg-background-section-burn/55 p-3.5">
            <p className="system-sm-medium text-text-primary">{tool.summary || tool.description}</p>
            {limitations.length > 0 && (
              <ul className="list-disc space-y-1 pl-4 system-xs-regular text-text-secondary">
                {limitations.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            )}
            <p className="system-xs-regular text-text-tertiary">
              说明：此处透传服务端声明的脱敏接口契约，仅供理解取数口径与核对回答效果；编写 SOP 时请描述业务判断规则，无需把英文字段名整段复制到提示词，以免稀释模型注意力或导致答复输出内部字段名。
            </p>
          </div>

          {requires.length > 0 && (
            <section className="space-y-2" aria-label="前置依赖工具">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h4 className="system-sm-semibold text-text-primary">前置依赖工具</h4>
                {missingRequires.length > 0 && tool.supported_by_environment !== false && (
                  <Button
                    variant="secondary"
                    size="small"
                    onClick={() => onEnableTools(missingRequires)}
                  >
                    一键补选缺失前置工具
                  </Button>
                )}
              </div>
              <div className="flex flex-wrap gap-2">
                {requires.map((req) => {
                  const enabled = draftTools.includes(req)
                  return (
                    <span
                      key={req}
                      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ${
                        enabled
                          ? 'bg-components-badge-bg-green-soft text-text-success'
                          : 'bg-components-badge-bg-orange-soft text-text-warning'
                      }`}
                    >
                      {operatorToolName(req, toolTitleMap)}
                      <span className="font-mono text-[11px] opacity-80">({req})</span>
                      <span>{enabled ? '已启用' : '未启用'}</span>
                    </span>
                  )
                })}
              </div>
            </section>
          )}

          <section className="space-y-2" aria-label="输入参数结构">
            <h4 className="system-sm-semibold text-text-primary">
              输入参数（{inputs.length}）
            </h4>
            {inputs.length === 0 ? (
              <p className="system-xs-regular text-text-tertiary">无需额外入参。</p>
            ) : (
              <div className="overflow-x-auto rounded-xl border border-divider-subtle">
                <table className="w-full border-collapse text-left text-xs">
                  <thead className="bg-background-section-burn/70 text-text-secondary">
                    <tr>
                      <th className="px-3 py-2 font-medium">参数名</th>
                      <th className="px-3 py-2 font-medium">来源</th>
                      <th className="px-3 py-2 font-medium">类型</th>
                      <th className="px-3 py-2 font-medium">必填</th>
                      <th className="px-3 py-2 font-medium">说明</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-divider-subtle">
                    {inputs.map((param) => (
                      <tr key={param.name}>
                        <td className="px-3 py-2 font-mono text-text-primary">{param.name}</td>
                        <td className="px-3 py-2 text-text-secondary">
                          {INPUT_SOURCE_LABELS[param.source] || param.source}
                        </td>
                        <td className="px-3 py-2 text-text-secondary">
                          {FIELD_TYPE_LABELS[param.type] || param.type}
                        </td>
                        <td className="px-3 py-2 text-text-secondary">
                          {param.required ? '必填' : '可选'}
                        </td>
                        <td className="px-3 py-2 text-text-secondary">{param.description}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="space-y-2" aria-label="输出字段解析">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="system-sm-semibold text-text-primary">
                输出字段解析（{outputs.length}）
              </h4>
              {outputs.length > 6 && (
                <div className="w-full sm:w-64">
                  <Input
                    aria-label="筛选输出字段"
                    value={fieldFilter}
                    onChange={(e) => setFieldFilter(e.target.value)}
                    placeholder="按字段路径或中文含义筛选…"
                  />
                </div>
              )}
            </div>
            {filteredOutputs.length === 0 ? (
              <p className="system-xs-regular text-text-tertiary">没有匹配的输出字段</p>
            ) : (
              <div className="max-h-72 overflow-auto rounded-xl border border-divider-subtle">
                <table className="w-full border-collapse text-left text-xs">
                  <thead className="sticky top-0 bg-background-section-burn text-text-secondary">
                    <tr>
                      <th className="px-3 py-2 font-medium">字段路径</th>
                      <th className="px-3 py-2 font-medium">类型</th>
                      <th className="px-3 py-2 font-medium">业务释义</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-divider-subtle">
                    {filteredOutputs.map((field) => (
                      <tr key={field.path}>
                        <td className="px-3 py-2 font-mono text-text-primary">{field.path}</td>
                        <td className="px-3 py-2 whitespace-nowrap text-text-tertiary">
                          {FIELD_TYPE_LABELS[field.type] || field.type}
                        </td>
                        <td className="px-3 py-2 text-text-secondary">{field.description}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {outputShapeJson && (
              <details className="rounded-xl border border-divider-subtle bg-background-section-burn/40 p-3">
                <summary className="cursor-pointer system-xs-semibold text-text-secondary">
                  查看只读输出 JSON 结构示例
                </summary>
                <div className="mt-2 flex justify-end">
                  <Button
                    variant="ghost"
                    size="small"
                    onClick={() => void handleCopy(outputShapeJson, 'JSON 结构')}
                  >
                    复制 JSON 结构
                  </Button>
                </div>
                <pre className="mt-1 max-h-60 overflow-auto rounded-lg bg-components-panel-bg p-3 font-mono text-[11px] leading-relaxed text-text-primary">
                  {outputShapeJson}
                </pre>
              </details>
            )}
          </section>

          {sopGuidance && (
            <section
              className="space-y-2 rounded-xl border border-divider-accent/50 bg-state-accent-hover/25 p-3.5"
              aria-label="推荐 SOP 提示词要点"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h4 className="system-sm-semibold text-text-primary">配套 SOP 提示词建议</h4>
                <div className="flex flex-wrap gap-2">
                  <Button
                    variant="ghost"
                    size="small"
                    onClick={() => void handleCopy(sopGuidance, 'SOP 建议')}
                  >
                    复制建议
                  </Button>
                  <Button
                    variant="secondary"
                    size="small"
                    disabled={guidanceAlreadyPresent || wouldExceedPromptLimit}
                    onClick={() => onAppendSopGuidance(tool)}
                  >
                    {guidanceAlreadyPresent ? '草稿已包含此建议' : '追加到当前 SOP 草稿'}
                  </Button>
                </div>
              </div>
              <p className="whitespace-pre-wrap system-xs-regular leading-relaxed text-text-secondary">
                {sopGuidance}
              </p>
              {wouldExceedPromptLimit && (
                <p className="system-xs-medium text-text-warning">
                  当前 SOP 草稿接近 {MAX_PROMPT_LENGTH} 字符上限，请先精简后再追加。
                </p>
              )}
            </section>
          )}

          {copyFeedback && (
            <p role="status" className="system-xs-medium text-text-accent">
              {copyFeedback}
            </p>
          )}
        </div>
      </div>
    </div>
  )
}

export function DefaultSopReferenceDialog({
  defaultSop,
  draftPrompt,
  onClose,
  onApplyDefaultSop,
}: {
  defaultSop: string
  draftPrompt: string
  onClose: () => void
  onApplyDefaultSop: () => void
}) {
  const [copyFeedback, setCopyFeedback] = useState('')
  const identical = draftPrompt.trim() === defaultSop.trim()

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  const handleCopy = async () => {
    const ok = await copyText(defaultSop)
    setCopyFeedback(ok ? '已复制官方基准 SOP 全文' : '当前浏览器不支持自动复制，请手动选取复制')
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="官方最新管家 SOP 基准"
        className="flex max-h-[86vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-divider-regular bg-components-panel-bg shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-divider-subtle px-5 py-4">
          <div className="space-y-1">
            <h3 className="system-lg-semibold text-text-primary">官方最新管家 SOP 基准</h3>
            <p className="system-xs-regular text-text-tertiary">
              {identical
                ? '当前草稿与服务端内置最新版 SOP 一致。'
                : '老租户已发布的提示词不会随发版自动覆盖；你可对照下方最新基准（含商城结算清分模块）按需摘录或一键载入草稿。'}
            </p>
          </div>
          <Button variant="ghost" size="small" onClick={onClose}>
            关闭
          </Button>
        </div>

        <div className="flex flex-1 flex-col gap-3 overflow-y-auto px-5 py-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-mono text-xs text-text-tertiary">
              共 {defaultSop.length} 字符
            </span>
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" size="small" onClick={() => void handleCopy()}>
                复制全文
              </Button>
              <Button
                variant="primary"
                size="small"
                disabled={identical}
                onClick={onApplyDefaultSop}
              >
                {identical ? '当前草稿已是最新版' : '载入官方基准到草稿'}
              </Button>
            </div>
          </div>

          {copyFeedback && (
            <p role="status" className="system-xs-medium text-text-accent">
              {copyFeedback}
            </p>
          )}

          <pre className="flex-1 overflow-auto rounded-xl border border-divider-subtle bg-background-section-burn/55 p-4 font-mono text-xs leading-relaxed whitespace-pre-wrap text-text-primary">
            {defaultSop}
          </pre>
        </div>
      </div>
    </div>
  )
}
