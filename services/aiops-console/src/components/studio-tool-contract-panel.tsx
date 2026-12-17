import type { OperatorToolDeclaration } from './studio-types'
import { useMemo, useState } from 'react'
import { operatorToolName } from './aiops-operator-run-logs'
import { MAX_PROMPT_LENGTH } from './studio-types'
import { Button } from './ui/button'
import { Chip } from './ui/chip'
import {
  Dialog,
  DialogBody,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from './ui/dialog'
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
    <Dialog
      open
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose()
      }}
      size="xl"
      aria-label={`工具接口结构：${title}`}
    >
      <DialogHeader
        onClose={onClose}
        closeLabel="关闭对话框"
        className="border-b border-md-outline-variant/60 pb-4"
      >
        <div className="flex flex-wrap items-center gap-2">
          <DialogTitle className="md-title-large">{title}</DialogTitle>
          {tool.category && (
            <Chip tone="neutral" variant="tonal" size="sm">
              {tool.category}
            </Chip>
          )}
          {(tool.applies_to ?? []).map((scope) => (
            <Chip key={scope} tone="primary" variant="tonal" size="sm">
              {APPLIES_TO_LABELS[scope] || scope}
            </Chip>
          ))}
        </div>
        <DialogDescription className="font-mono md-body-small text-md-on-surface-variant">
          {tool.name}
        </DialogDescription>
      </DialogHeader>

      <DialogBody className="flex flex-col gap-5 py-5">
        {tool.supported_by_environment === false && (
          <div
            role="status"
            className="flex items-start gap-2.5 rounded-[14px] bg-md-warning-container px-4 py-3 md-body-small text-md-on-warning-container"
          >
            <span aria-hidden="true" className="i-ri-error-warning-line mt-0.5 size-4 shrink-0" />
            <span>
              {tool.unavailable_reason ||
                '当前环境执行节点模板尚未包含该工具，暂不可勾选发布；请先前往「环境与租户 → 版本与发版」升级该环境并同步执行节点工具包。'}
            </span>
          </div>
        )}

        <div className="space-y-2.5 rounded-[16px] bg-md-surface-container-low p-4">
          <p className="md-body-medium font-medium text-md-on-surface">
            {tool.summary || tool.description}
          </p>
          {limitations.length > 0 && (
            <ul className="list-disc space-y-1 pl-5 md-body-small text-md-on-surface-variant">
              {limitations.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          )}
          <p className="md-body-small text-md-on-surface-variant">
            说明：此处透传服务端声明的脱敏接口契约，仅供理解取数口径与核对回答效果；编写 SOP 时请描述业务判断规则，无需把英文字段名整段复制到提示词，以免稀释模型注意力或导致答复输出内部字段名。
          </p>
        </div>

        {requires.length > 0 && (
          <section className="space-y-2.5" aria-label="前置依赖工具">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="md-title-small text-md-on-surface">前置依赖工具</h3>
              {missingRequires.length > 0 && tool.supported_by_environment !== false && (
                <Button
                  variant="tonal"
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
                  <Chip
                    key={req}
                    tone={enabled ? 'success' : 'warning'}
                    variant="tonal"
                    size="md"
                    dot
                  >
                    <span>{operatorToolName(req, toolTitleMap)}</span>
                    <span className="font-mono md-label-small opacity-80">({req})</span>
                    <span className="md-label-medium">{enabled ? '已启用' : '未启用'}</span>
                  </Chip>
                )
              })}
            </div>
          </section>
        )}

        <section className="space-y-2.5" aria-label="输入参数结构">
          <h3 className="md-title-small text-md-on-surface">输入参数（{inputs.length}）</h3>
          {inputs.length === 0 ? (
            <p className="md-body-small text-md-on-surface-variant">无需额外入参。</p>
          ) : (
            <div className="overflow-x-auto rounded-[14px] border border-md-outline-variant/60 bg-md-surface-container-lowest">
              <table className="w-full border-collapse text-left">
                <thead className="bg-md-surface-container-low md-label-medium text-md-on-surface-variant">
                  <tr>
                    <th className="px-3.5 py-2.5 font-medium">参数名</th>
                    <th className="px-3.5 py-2.5 font-medium">来源</th>
                    <th className="px-3.5 py-2.5 font-medium">类型</th>
                    <th className="px-3.5 py-2.5 font-medium">必填</th>
                    <th className="px-3.5 py-2.5 font-medium">说明</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-md-outline-variant/50 md-body-small">
                  {inputs.map((param) => (
                    <tr
                      key={param.name}
                      className="transition-colors hover:bg-md-surface-container-low/50"
                    >
                      <td className="px-3.5 py-2.5 font-mono text-md-on-surface">{param.name}</td>
                      <td className="px-3.5 py-2.5 whitespace-nowrap text-md-on-surface-variant">
                        {INPUT_SOURCE_LABELS[param.source] || param.source}
                      </td>
                      <td className="px-3.5 py-2.5 whitespace-nowrap text-md-on-surface-variant">
                        {FIELD_TYPE_LABELS[param.type] || param.type}
                      </td>
                      <td className="px-3.5 py-2.5 whitespace-nowrap text-md-on-surface-variant">
                        {param.required ? '必填' : '可选'}
                      </td>
                      <td className="px-3.5 py-2.5 text-md-on-surface-variant">
                        {param.description}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="space-y-2.5" aria-label="输出字段解析">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h3 className="md-title-small text-md-on-surface">
              输出字段解析（{outputs.length}）
            </h3>
            {outputs.length > 6 && (
              <div className="w-full sm:w-72">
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
            <p className="md-body-small text-md-on-surface-variant">没有匹配的输出字段</p>
          ) : (
            <div className="max-h-72 overflow-auto rounded-[14px] border border-md-outline-variant/60 bg-md-surface-container-lowest">
              <table className="w-full border-collapse text-left">
                <thead className="sticky top-0 bg-md-surface-container-low md-label-medium text-md-on-surface-variant">
                  <tr>
                    <th className="px-3.5 py-2.5 font-medium">字段路径</th>
                    <th className="px-3.5 py-2.5 font-medium">类型</th>
                    <th className="px-3.5 py-2.5 font-medium">业务释义</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-md-outline-variant/50 md-body-small">
                  {filteredOutputs.map((field) => (
                    <tr
                      key={field.path}
                      className="transition-colors hover:bg-md-surface-container-low/50"
                    >
                      <td className="px-3.5 py-2.5 font-mono text-md-on-surface">{field.path}</td>
                      <td className="px-3.5 py-2.5 whitespace-nowrap text-md-on-surface-variant">
                        {FIELD_TYPE_LABELS[field.type] || field.type}
                      </td>
                      <td className="px-3.5 py-2.5 text-md-on-surface-variant">
                        {field.description}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {outputShapeJson && (
            <details className="rounded-[14px] bg-md-surface-container-low p-3.5">
              <summary className="md-focus-ring cursor-pointer rounded-[8px] md-label-large text-md-on-surface">
                查看只读输出 JSON 结构示例
              </summary>
              <div className="mt-2.5 flex justify-end">
                <Button
                  variant="text"
                  size="small"
                  onClick={() => void handleCopy(outputShapeJson, 'JSON 结构')}
                >
                  <span aria-hidden="true" className="i-ri-file-copy-line size-4" />
                  复制 JSON 结构
                </Button>
              </div>
              <pre className="mt-1.5 max-h-60 overflow-auto rounded-[14px] bg-md-surface-container p-3.5 font-mono text-[13px] leading-relaxed text-md-on-surface">
                {outputShapeJson}
              </pre>
            </details>
          )}
        </section>

        {sopGuidance && (
          <section
            className="space-y-2.5 rounded-[16px] bg-md-primary-container/35 p-4"
            aria-label="推荐 SOP 提示词要点"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="md-title-small text-md-on-surface">配套 SOP 提示词建议</h3>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  variant="text"
                  size="small"
                  onClick={() => void handleCopy(sopGuidance, 'SOP 建议')}
                >
                  复制建议
                </Button>
                <Button
                  variant="tonal"
                  size="small"
                  disabled={guidanceAlreadyPresent || wouldExceedPromptLimit}
                  onClick={() => onAppendSopGuidance(tool)}
                >
                  {guidanceAlreadyPresent ? '草稿已包含此建议' : '追加到当前 SOP 草稿'}
                </Button>
              </div>
            </div>
            <p className="whitespace-pre-wrap md-body-medium leading-relaxed text-md-on-surface-variant">
              {sopGuidance}
            </p>
            {wouldExceedPromptLimit && (
              <p className="md-body-small font-medium text-md-warning">
                当前 SOP 草稿接近 {MAX_PROMPT_LENGTH} 字符上限，请先精简后再追加。
              </p>
            )}
          </section>
        )}

        {copyFeedback && (
          <p role="status" className="md-label-medium text-md-primary">
            {copyFeedback}
          </p>
        )}
      </DialogBody>

      <DialogFooter className="border-t border-md-outline-variant/60">
        <Button variant="text" size="medium" onClick={onClose}>
          关闭
        </Button>
      </DialogFooter>
    </Dialog>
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

  const handleCopy = async () => {
    const ok = await copyText(defaultSop)
    setCopyFeedback(ok ? '已复制官方基准 SOP 全文' : '当前浏览器不支持自动复制，请手动选取复制')
  }

  return (
    <Dialog
      open
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose()
      }}
      size="lg"
      aria-label="官方最新管家 SOP 基准"
    >
      <DialogHeader
        onClose={onClose}
        closeLabel="关闭对话框"
        className="border-b border-md-outline-variant/60 pb-4"
      >
        <DialogTitle className="md-title-large">官方最新管家 SOP 基准</DialogTitle>
        <DialogDescription>
          {identical
            ? '当前草稿与服务端内置最新版 SOP 一致。'
            : '老租户已发布的提示词不会随发版自动覆盖；你可对照下方最新基准（含商城结算清分模块）按需摘录或一键载入草稿。'}
        </DialogDescription>
      </DialogHeader>

      <DialogBody className="flex flex-col gap-3 py-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Chip tone="neutral" variant="tonal" size="sm" className="font-mono tabular-nums">
            共 {defaultSop.length.toLocaleString()} 字符
          </Chip>
          {copyFeedback && (
            <span role="status" className="md-label-medium text-md-primary">
              {copyFeedback}
            </span>
          )}
        </div>

        <pre className="min-h-60 flex-1 overflow-auto rounded-[14px] bg-md-surface-container p-4 font-mono text-[13px] leading-relaxed whitespace-pre-wrap text-md-on-surface">
          {defaultSop}
        </pre>
      </DialogBody>

      <DialogFooter className="border-t border-md-outline-variant/60">
        <Button variant="text" size="medium" onClick={onClose}>
          关闭
        </Button>
        <Button variant="outlined" size="medium" onClick={() => void handleCopy()}>
          <span aria-hidden="true" className="i-ri-file-copy-line size-4" />
          复制全文
        </Button>
        <Button
          variant="filled"
          size="medium"
          disabled={identical}
          onClick={onApplyDefaultSop}
        >
          {identical ? '当前草稿已是最新版' : '载入官方基准到草稿'}
        </Button>
      </DialogFooter>
    </Dialog>
  )
}
