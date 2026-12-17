'use client'

import type { AgentNodeType } from '@/app/components/workflow/nodes/agent/types'
import type { ToolNodeType } from '@/app/components/workflow/nodes/tool/types'
import type { Node } from '@/app/components/workflow/types'
import type { Shortcut, ShortcutDraftPayload, ShortcutList, Status } from '@/service/aiops-management'
import { Button } from '@langgenius/dify-ui/button'
import { Checkbox } from '@langgenius/dify-ui/checkbox'
import {
  Drawer,
  DrawerBackdrop,
  DrawerCloseButton,
  DrawerContent,
  DrawerPopup,
  DrawerPortal,
  DrawerTitle,
  DrawerTrigger,
  DrawerViewport,
} from '@langgenius/dify-ui/drawer'
import { Input } from '@langgenius/dify-ui/input'
import { Textarea } from '@langgenius/dify-ui/textarea'
import { useCallback, useEffect, useRef, useState } from 'react'
import { ManagedPublish } from '@/app/components/aiops-management'
import { manage } from '@/service/aiops-management'
import { fetchWorkflowDraft } from '@/service/workflow'

type Props = {
  status: Status
  save: () => Promise<unknown>
  sync: () => Promise<unknown>
  disabled?: boolean
  nodes: Node[]
  updateNode: (payload: { id: string; data: Record<string, unknown> }) => void
}
const finished = new Set(['completed', 'failed', 'cancelled', 'expired', 'inconclusive'])

export function WorkflowManagedStrip({
  status,
  save,
  sync,
  nodes,
  updateNode,
  disabled = false,
}: Props) {
  const [question, setQuestion] = useState('')
  const [order, setOrder] = useState('')
  const [trial, setTrial] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [selectionBlocked, setSelectionBlocked] = useState(true)
  const currentTrialRef = useRef('')
  useEffect(() => {
    currentTrialRef.current = trial
  }, [trial])
  useEffect(() => {
    if (!trial) return
    let active = true
    let timer: ReturnType<typeof setTimeout>
    const poll = async () => {
      try {
        const result = await manage('trial-result', { app_id: status.app_id, trial_id: trial })
        if (!active) return
        if (finished.has(result.status)) {
          setMessage(
            result.result?.report?.summary ||
              (result.status === 'cancelled'
                ? '预览已停止'
                : '本次预览未完成，请核对问题、订单权限或联系平台管理员'),
          )
          setTrial('')
        } else timer = setTimeout(poll, 1000)
      } catch (e) {
        if (active) {
          setMessage(e instanceof Error ? e.message : '预览结果暂时不可读')
          timer = setTimeout(poll, 3000)
        }
      }
    }
    void poll()
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [trial, status.app_id])
  useEffect(
    () => () => {
      if (currentTrialRef.current)
        void manage('trial-cancel', {
          app_id: status.app_id,
          trial_id: currentTrialRef.current,
        }).catch(() => {})
    },
    [status.app_id],
  )
  if (!status.managed) return null
  const start = async () => {
    setBusy(true)
    setMessage('正在保存并准备预览…')
    try {
      if (!(await sync())) throw new Error('草稿未保存成功，请重试')
      const result = await manage('trial', {
        app_id: status.app_id,
        question,
        order_no: order.trim(),
      })
      setTrial(result.trial_id)
      setMessage('预览进行中…')
    } catch (e) {
      setMessage(e instanceof Error ? e.message : '预览未能开始')
    } finally {
      setBusy(false)
    }
  }
  const cancel = async () => {
    setBusy(true)
    try {
      await manage('trial-cancel', { app_id: status.app_id, trial_id: trial })
      setTrial('')
      setMessage('预览已停止')
    } catch (e) {
      setMessage(e instanceof Error ? e.message : '停止未完成，请重试')
    } finally {
      setBusy(false)
    }
  }
  const envBadge = status.environment_name
    ? status.tenant_name && status.tenant_name !== status.environment_name
      ? `${status.environment_name} · ${status.tenant_name}`
      : status.environment_name
    : ''
  const studioLink = (
    <a
      className="system-sm-medium text-text-accent underline underline-offset-4 transition-opacity hover:opacity-80"
      href={`/aiops/studio?app=${encodeURIComponent(status.app_id)}&entry=${status.entry || 'consumer'}`}
    >
      返回工作台
    </a>
  )
  return (
    <section
      aria-label="受管发布"
      data-aiops-workflow-managed={status.app_id}
      data-aiops-environment={status.environment || ''}
      className="flex items-center gap-1.5"
    >
      {status.remote_managed && envBadge && (
        <span
          data-aiops-env-badge="true"
          className="inline-flex items-center rounded-full border border-state-warning-active/40 bg-components-badge-bg-orange-soft px-2 py-0.5 system-xs-medium text-text-warning"
        >
          {envBadge}
        </span>
      )}
      {studioLink}
      <Drawer swipeDirection="right">
        <DrawerTrigger
          render={
            <Button
              variant="secondary"
              size="small"
              className="rounded-full! border-divider-regular px-3.5"
            />
          }
        >
          受管发布
        </DrawerTrigger>
        <DrawerPortal>
          <DrawerBackdrop className="fixed bg-[var(--aiops-m3-scrim)]" />
          <DrawerViewport>
            <DrawerPopup className="aiops-m3-drawer">
              <div className="flex items-center justify-between gap-3 border-b border-divider-subtle bg-components-panel-bg px-6 py-4">
                <div className="flex min-w-0 items-center gap-2.5">
                  <span
                    aria-hidden="true"
                    className="flex size-8 shrink-0 items-center justify-center rounded-xl bg-[var(--aiops-m3-primary-container)] text-[var(--aiops-m3-on-primary-container)]"
                  >
                    <span className="i-ri-rocket-2-line size-4" />
                  </span>
                  <DrawerTitle className="truncate system-lg-semibold text-text-primary">
                    {envBadge ? `受管发布 · ${envBadge}` : '受管发布'}
                  </DrawerTitle>
                </div>
                <div className="flex shrink-0 items-center gap-3">
                  {studioLink}
                  <DrawerCloseButton aria-label="关闭受管发布" />
                </div>
              </div>
              <DrawerContent>
                <div className="flex flex-col gap-4">
                  <div className="rounded-2xl border border-divider-subtle bg-components-panel-bg p-4">
                    <KnowledgeAccess
                      appId={status.app_id}
                      disabled={disabled || busy || !!trial}
                      nodes={nodes}
                      updateNode={updateNode}
                      sync={sync}
                      onBlocked={setSelectionBlocked}
                    />
                  </div>
                  <div className="rounded-2xl border border-divider-subtle bg-components-panel-bg p-4">
                    <ShortcutsEditor key={status.app_id} appId={status.app_id} disabled={disabled || busy || !!trial} />
                  </div>
                  <div className="rounded-2xl border border-divider-subtle bg-components-panel-bg p-4">
                    <ManagedPublish
                      status={status}
                      save={async () => {
                        setBusy(true)
                        try {
                          return await save()
                        } finally {
                          setBusy(false)
                        }
                      }}
                      disabled={disabled || !!trial || selectionBlocked}
                    />
                  </div>
                  <div className="flex flex-col gap-3 rounded-2xl border border-divider-subtle bg-components-panel-bg p-4">
                    <span className="system-sm-semibold text-text-primary">预览客户端客服</span>
                    {status.remote_managed ? (
                      <div
                        role="status"
                        aria-label="预览结果"
                        className="rounded-xl bg-background-section-burn/55 p-3 system-sm-regular text-text-secondary"
                      >
                        跨环境编辑模式：支持编辑提示词、知识库授权及发布/回滚至{' '}
                        {envBadge || status.environment}{' '}
                        生产；带真实业务订单的预览验证请在该业务环境内或「环境与租户 →
                        验证」中执行。
                      </div>
                    ) : (
                      <>
                        <div className="flex flex-col gap-1">
                          <span className="system-xs-medium text-text-secondary">问题</span>
                          <Textarea
                            aria-label="预览问题"
                            value={question}
                            onValueChange={setQuestion}
                            disabled={busy || !!trial}
                            maxLength={4000}
                            rows={3}
                          />
                        </div>
                        <div className="flex flex-col gap-1">
                          <span className="system-xs-medium text-text-secondary">
                            订单号（查单时填写）
                          </span>
                          <Input
                            aria-label="预览订单号"
                            value={order}
                            onValueChange={setOrder}
                            disabled={busy || !!trial}
                            maxLength={64}
                          />
                        </div>
                        <Button
                          variant="primary"
                          size="small"
                          className="rounded-full!"
                          loading={busy}
                          disabled={disabled || (!trial && (!question.trim() || selectionBlocked))}
                          onClick={trial ? cancel : start}
                        >
                          {trial ? '停止预览' : '开始预览'}
                        </Button>
                        <div
                          role="status"
                          aria-label="预览结果"
                          className="max-h-80 overflow-y-auto rounded-xl bg-background-section-burn/55 p-3 system-sm-regular whitespace-pre-wrap text-text-secondary"
                        >
                          {message}
                        </div>
                      </>
                    )}
                  </div>
                </div>
              </DrawerContent>
            </DrawerPopup>
          </DrawerViewport>
        </DrawerPortal>
      </Drawer>
    </section>
  )
}

export default WorkflowManagedStrip

function KnowledgeAccess({
  appId,
  disabled,
  nodes,
  updateNode,
  sync,
  onBlocked,
}: {
  appId: string
  disabled: boolean
  nodes: Node[]
  updateNode: Props['updateNode']
  sync: Props['sync']
  onBlocked: (blocked: boolean) => void
}) {
  const [libraries, setLibraries] = useState<{ id: string; name: string; allowed: boolean }[]>([])
  const [busy, setBusy] = useState(true)
  const [message, setMessage] = useState('')
  const [loaded, setLoaded] = useState(false)
  const [saveFailed, setSaveFailed] = useState(false)
  const node =
    nodes.find((item) => item.id === 'answer' && item.data.type === 'agent') ??
    nodes.find(
      (item) =>
        item.data.type === 'tool' &&
        'tool_name' in item.data &&
        item.data.tool_name === 'consumer_knowledge',
    )
  const nodeData = node?.data as Partial<AgentNodeType & ToolNodeType> | undefined
  const tools = nodeData?.agent_parameters?.tools?.value
  const tool = Array.isArray(tools)
    ? tools.find((item: { tool_name?: string }) => item.tool_name === 'consumer_knowledge')
    : undefined
  const settings = tool?.settings ?? nodeData?.tool_configurations
  const raw = settings?.knowledge_base_ids
  const config = raw?.type ? raw : raw?.value
  const selected: string[] =
    config?.type === 'constant' && Array.isArray(config.value)
      ? config.value.filter((id: unknown): id is string => typeof id === 'string')
      : []
  const invalid = selected.filter((id) => !libraries.some((row) => row.id === id && row.allowed))
  const blocked =
    busy ||
    !loaded ||
    saveFailed ||
    !node ||
    !selected.length ||
    selected.length > 20 ||
    invalid.length > 0
  useEffect(() => onBlocked(blocked), [blocked, onBlocked])
  // 抽屉内容只在打开时挂载，挂载即加载 = 原来的「popover 打开时加载」同一时机。
  const load = useCallback(async () => {
    setBusy(true)
    try {
      setLibraries((await manage('knowledge', { app_id: appId })).libraries ?? [])
      setLoaded(true)
      setMessage('')
    } catch (e) {
      setLoaded(false)
      setMessage(e instanceof Error ? e.message : '读取知识库失败')
    } finally {
      setBusy(false)
    }
  }, [appId])
  useEffect(() => {
    void load()
  }, [load])
  const choose = async (ids: string[]) => {
    if (!node || disabled || busy) return
    const value = { type: 'constant', value: ids }
    const next = { ...settings, knowledge_base_ids: raw?.type ? value : { ...raw, value } }
    const data = tool
      ? {
          agent_parameters: {
            ...nodeData?.agent_parameters,
            tools: {
              ...nodeData?.agent_parameters?.tools,
              value: tools.map((item: { settings?: unknown }) =>
                item === tool ? { ...item, settings: next } : item,
              ),
            },
          },
        }
      : { tool_configurations: next }
    setBusy(true)
    setSaveFailed(true)
    try {
      updateNode({ id: node.id, data })
      const saved = await sync()
      if (!saved) throw new Error('草稿未保存，请重试；本次选库尚未发布')
      const current = await fetchWorkflowDraft(`/apps/${appId}/workflows/draft`)
      const savedNode = current.graph.nodes.find((item) => item.id === node.id)
      const savedData = savedNode?.data as Partial<AgentNodeType & ToolNodeType> | undefined
      const savedSettings = tool
        ? savedData?.agent_parameters?.tools?.value?.find(
            (item: { tool_name?: string }) => item.tool_name === 'consumer_knowledge',
          )?.settings
        : savedData?.tool_configurations
      const savedRaw = savedSettings?.knowledge_base_ids
      const savedConfig = savedRaw?.type ? savedRaw : savedRaw?.value
      if (JSON.stringify(savedConfig?.value) !== JSON.stringify(ids))
        throw new Error('选库未保存或已被其他操作修改，请刷新确认')
      setSaveFailed(false)
      setMessage('本应用选库已保存为草稿，发布后才会生效')
    } catch (e) {
      setMessage(e instanceof Error ? e.message : '草稿未保存，请重试')
    } finally {
      setBusy(false)
    }
  }
  const change = async (id: string, allowed: boolean) => {
    setBusy(true)
    try {
      await manage('knowledge-access', { app_id: appId, knowledge_base_id: id, allowed })
      setLibraries((current) => current.map((row) => (row.id === id ? { ...row, allowed } : row)))
      setMessage(
        allowed ? '已允许客户端使用；请在上方为本应用选用，保存后发布' : '已停止客户端使用该知识库',
      )
    } catch (e) {
      setMessage(e instanceof Error ? e.message : '知识授权未保存')
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="flex flex-col gap-3">
      <span className="system-sm-semibold text-text-primary">本应用选用的知识库</span>
      <p className="system-xs-regular text-text-tertiary">
        在此选择本次发布要使用的库；提示词与选库一起保存、一起发布。
      </p>
      {!node && (
        <p role="alert" className="system-xs-medium text-text-destructive">
          未找到可选库的客服节点，请检查编排
        </p>
      )}
      {libraries.map((row) => (
        <label key={row.id} className="flex items-center gap-2">
          <Checkbox
            aria-label={`本应用选用：${row.name}`}
            checked={selected.includes(row.id)}
            disabled={disabled || busy || (!row.allowed && !selected.includes(row.id))}
            onCheckedChange={(checked) =>
              void choose(
                checked === true ? [...selected, row.id] : selected.filter((id) => id !== row.id),
              )
            }
          />
          <span className="system-sm-regular text-text-primary">
            {row.name}
            {!row.allowed && '（尚未允许对客）'}
          </span>
        </label>
      ))}
      {selected
        .filter((id) => !libraries.some((row) => row.id === id))
        .map((id, index) => (
          <div key={id} className="flex flex-wrap items-center justify-between gap-2">
            <span className="system-xs-medium text-text-warning">
              已失效的知识库引用 {index + 1}
            </span>
            <Button
              size="small"
              variant="secondary"
              disabled={disabled || busy}
              onClick={() => void choose(selected.filter((value) => value !== id))}
            >
              移除失效引用 {index + 1}
            </Button>
          </div>
        ))}
      {loaded && (!selected.length || invalid.length > 0) && (
        <p role="alert" className="system-xs-medium text-text-destructive">
          请为本应用选择有效且允许对客的知识库；本次提示词与选库尚未发布。
        </p>
      )}
      {saveFailed && (
        <Button size="small" disabled={disabled || busy} onClick={() => void choose(selected)}>
          重试保存选库
        </Button>
      )}
      <Button size="small" variant="secondary" disabled={busy} onClick={() => void load()}>
        刷新知识库列表
      </Button>
      <span className="system-sm-semibold text-text-primary">租户知识库对客授权</span>
      <p className="system-xs-regular text-text-tertiary">
        这里仅管理本租户的对客权限，不会改变本应用选库。关闭会立即停止所有客户端使用该库。
      </p>
      {libraries.map((row) => (
        <label key={row.id} className="flex items-center gap-2">
          <Checkbox
            aria-label={`允许对客：${row.name}`}
            checked={row.allowed}
            disabled={disabled || busy}
            onCheckedChange={(checked) => void change(row.id, checked === true)}
          />
          <span className="system-sm-regular text-text-primary">{row.name}</span>
        </label>
      ))}
      {!busy && !libraries.length && (
        <p className="system-xs-regular text-text-tertiary">当前客户暂无知识库</p>
      )}
      <span
        role="status"
        aria-label="知识授权结果"
        className="system-xs-regular text-text-secondary"
      >
        {message}
      </span>
    </div>
  )
}

const behaviorLabels = { order: '选择订单', jump: '页面导航', prompt: '预设提示词', periodic_report: '周期报告' } as const
type Behavior = keyof typeof behaviorLabels
const languageNames: Record<string, string> = {
  zh: '简体中文',
  'zh-Hant': '繁體中文',
  en: 'English',
  de: 'Deutsch',
  fr: 'Français',
  es: 'Español',
  pt: 'Português',
  vi: 'Tiếng Việt',
  mn: 'Монгол',
  th: '泰语',
  km: '高棉语',
}
const intentNames: Record<string, string> = {
  knowledge: '知识问答',
  casual: '闲聊',
  order_issue: '订单问题',
  report_fault: '故障上报',
  case_exploration: '案例探索',
  solution_discovery: '方案探索',
}
const statusNames = { draft: '草稿', published: '已发布', disabled: '已停用' }
const copyNames = { labels: '名称', descriptions: '说明', question_templates: '提示词' }
const copyKeys = ['labels', 'descriptions', 'question_templates'] as const
type CopyKey = (typeof copyKeys)[number]
type DraftFields = Pick<
  Shortcut,
  'code' | 'kind' | 'intent' | 'labels' | 'descriptions' | 'question_templates'
>
const blankDraft: DraftFields = {
  code: '',
  kind: 'button',
  intent: 'knowledge',
  labels: {},
  descriptions: {},
  question_templates: {},
}
function behaviorOf(row: Shortcut): Behavior {
  if (row.requires_period) return 'periodic_report'
  return row.jump_path ? 'jump' : row.requires_order ? 'order' : 'prompt'
}
function hasCopy(values: Record<string, string>) {
  return Object.values(values).some((text) => text.trim())
}
function copyFieldLabel(field: CopyKey, mode: Behavior, lang: string) {
  const base = field === 'question_templates' && mode === 'order' ? '选单后默认提问' : copyNames[field]
  if (lang !== 'zh') return base
  if (field === 'labels' || (field === 'question_templates' && mode === 'prompt')) return `${base}（必填）`
  if (field === 'question_templates' && mode === 'order') return `${base}（可选）`
  return base
}
function questionPlaceholder(mode: Behavior) {
  if (mode === 'order') return '例如：帮我检测这个订单的充电异常（无需填写订单号，客户端选单后自动附带）'
  if (mode === 'prompt') return '例如：帮我查看充电费用规则与常见异常处理方式'
  return undefined
}
function missingCopy(draft: DraftFields, behavior: Behavior, languages: string[]) {
  const fields = copyKeys.filter((field) => {
    if (field === 'question_templates')
      return behavior === 'prompt' || (behavior === 'order' && hasCopy(draft.question_templates))
    return field !== 'descriptions' || hasCopy(draft.descriptions)
  })
  return languages.filter((lang) => fields.some((field) => !draft[field][lang]?.trim()))
}
function cleanCopy(values: Record<string, string>) {
  return Object.fromEntries(
    Object.entries(values)
      .map(([lang, text]) => [lang, text.trim()])
      .filter(([, text]) => text),
  )
}

function ShortcutsEditor({ appId, disabled = false }: { appId: string; disabled?: boolean }) {
  const [data, setData] = useState<ShortcutList | null>(null)
  const [edit, setEdit] = useState<Shortcut | 'new' | null>(null)
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [generation, setGeneration] = useState(0)
  const refresh = () => {
    setData(null)
    setBusy(true)
    setGeneration((value) => value + 1)
  }
  useEffect(() => {
    let current = true
    setError('')
    manage('shortcuts', { app_id: appId })
      .then((result) => {
        if (!Array.isArray(result.shortcuts) || !result.supported_languages?.includes('zh'))
          throw new Error('快捷指令列表不完整，请刷新重试')
        if (current) setData(result)
      })
      .catch((e) => {
        if (current) setError(e instanceof Error ? e.message : '读取快捷指令失败，请刷新重试')
      })
      .finally(() => {
        if (current) setBusy(false)
      })
    return () => {
      current = false
    }
  }, [appId, generation])

  async function mutate(work: () => Promise<void>, message: string) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      await work()
      setEdit(null)
      setNotice(message)
      refresh()
    } catch (e) {
      setError(e instanceof Error ? e.message : '快捷指令操作失败，请重试')
      setBusy(false)
    }
  }

  function action(row: Shortcut, verb: 'publish' | 'fork_draft' | 'disable' | 'delete', message: string) {
    if (verb === 'delete' && !window.confirm(`删除草稿「${row.code}」？此操作无法撤销。`)) return
    if (verb === 'fork_draft') {
      const target = data?.remote_managed ? `在 ${data.environment} · 租户 ${data.tenant_id} ` : ''
      if (!window.confirm(`确认${target}退回草稿编辑「${row.code}」？重新发布生效前该快捷指令将暂时下线。`))
        return
    }
    if (data?.remote_managed && (verb === 'publish' || verb === 'disable')) {
      const actionName = verb === 'publish' ? '发布' : '停用'
      if (
        !window.confirm(`确认在 ${data.environment} · 租户 ${data.tenant_id} ${actionName}「${row.code}」？`)
      )
        return
    }
    void mutate(async () => {
      await manage('shortcut-action', {
        app_id: appId,
        shortcut_action: verb,
        shortcut_id: row.shortcut_id,
        expected_revision: row.revision,
      })
    }, message)
  }

  function restore(row: Shortcut) {
    if (
      data?.remote_managed &&
      !window.confirm(`确认在 ${data.environment} · 租户 ${data.tenant_id} 恢复启用「${row.code}」？`)
    )
      return
    void mutate(async () => {
      await manage('shortcut-action', {
        app_id: appId,
        shortcut_action: 'restore',
        code: row.code,
      })
    }, '指令已恢复启用')
  }

  return (
    <section aria-label="快捷指令配置" className="flex min-w-0 flex-col gap-3">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="system-md-semibold text-text-primary">快捷指令配置</h3>
        {!edit && (
          <div className="flex flex-wrap gap-2">
            <Button size="small" disabled={busy} onClick={refresh}>
              刷新指令
            </Button>
            <Button
              size="small"
              variant="primary"
              disabled={disabled || busy || !data}
              onClick={() => {
                setEdit('new')
                setError('')
                setNotice('')
              }}
            >
              新增指令
            </Button>
          </div>
        )}
      </header>
      {error && (
        <p role={data ? 'alert' : 'status'} className="system-sm-medium text-text-destructive">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="system-sm-medium text-text-success">
          {notice}
        </p>
      )}
      {busy && (
        <p role="status" className="system-sm-regular text-text-secondary">
          正在同步快捷指令…
        </p>
      )}
      {data &&
        (edit ? (
          <ShortcutForm
            initial={edit === 'new' ? null : edit}
            languages={data.supported_languages}
            operator={data.business_entry === 'operator'}
            disabled={disabled || busy}
            cancel={() => {
              setEdit(null)
              refresh()
            }}
            save={(payload) =>
              void mutate(async () => {
                await manage('shortcut-save', { ...payload, app_id: appId })
              }, '草稿已保存')
            }
          />
        ) : data.shortcuts.length === 0 ? (
          <p className="system-sm-regular text-text-secondary">当前入口还没有快捷指令</p>
        ) : (
          <ul className="flex flex-col divide-y divide-divider-subtle">
            {data.shortcuts.map((row) => {
              const behavior = behaviorOf(row)
              const total = data.supported_languages.length
              const covered = total - missingCopy(row, behavior, data.supported_languages).length
              return (
                <li key={row.shortcut_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                  <div className="min-w-0">
                    <strong className="break-words text-text-primary">{row.labels.zh || row.code}</strong>
                    <span
                      className={`ml-2 rounded-full px-2 py-0.5 system-xs-medium ${row.status === 'published' ? 'bg-components-badge-bg-green-soft text-text-success' : 'bg-components-badge-bg-gray-soft text-text-secondary'}`}
                    >
                      {statusNames[row.status]}
                    </span>
                    <div className="mt-1 break-all system-xs-regular text-text-secondary">
                      {row.code} · 排序 {row.sort_order} · {behaviorLabels[behavior]} · 已配 {covered}/{total}{' '}
                      语
                    </div>
                  </div>
                  <fieldset disabled={disabled || busy} className="flex flex-wrap gap-2">
                    {row.status === 'draft' && (
                      <>
                        <Button
                          size="small"
                          onClick={() => {
                            setEdit(row)
                            setError('')
                            setNotice('')
                          }}
                        >
                          编辑
                        </Button>
                        <Button size="small" onClick={() => action(row, 'publish', '指令已发布')}>
                          发布生效
                        </Button>
                        {row.published_version == null && (
                          <Button size="small" onClick={() => action(row, 'delete', '草稿已删除')}>
                            删除
                          </Button>
                        )}
                      </>
                    )}
                    {row.status === 'published' && (
                      <>
                        <Button
                          size="small"
                          onClick={() => action(row, 'fork_draft', '已基于发布版本新建草稿')}
                        >
                          新建草稿
                        </Button>
                        <Button size="small" onClick={() => action(row, 'disable', '指令已停用')}>
                          停用
                        </Button>
                      </>
                    )}
                    {row.status === 'disabled' && (
                      <Button size="small" onClick={() => restore(row)}>
                        恢复启用
                      </Button>
                    )}
                  </fieldset>
                </li>
              )
            })}
          </ul>
        ))}
    </section>
  )
}

function ShortcutForm({
  initial,
  operator,
  languages,
  disabled,
  cancel,
  save,
}: {
  initial: Shortcut | null
  operator: boolean
  languages: string[]
  disabled: boolean
  cancel: () => void
  save: (payload: ShortcutDraftPayload) => void
}) {
  const initialMode: Behavior = initial ? behaviorOf(initial) : 'prompt'
  const [draft, setDraft] = useState<DraftFields>(
    initial
      ? {
          ...initial,
          intent: initialMode !== 'order' && initial.intent === 'order_issue' ? 'knowledge' : initial.intent,
        }
      : blankDraft,
  )
  const [mode, setMode] = useState<Behavior>(initialMode)
  const [lang, setLang] = useState('zh')
  const [sort, setSort] = useState(String(initial?.sort_order ?? 100))
  const [path, setPath] = useState(initial?.jump_path ?? '')
  const [imageUrl, setImageUrl] = useState(initial?.image_url ?? '')
  const [error, setError] = useState('')
  const missing = missingCopy(draft, mode, languages)
  function submit() {
    const code = draft.code.trim()
    if (!/^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,63}$/.test(code))
      return setError('编码须以字母或数字开头，限 64 位，可包含 _ . : -')
    if (!draft.labels.zh?.trim() || (mode === 'prompt' && !draft.question_templates.zh?.trim())) {
      setLang('zh')
      return setError(mode === 'prompt' ? '请填写简体中文名称和提示词' : '请填写简体中文名称')
    }
    if (mode === 'order' && hasCopy(draft.question_templates) && !draft.question_templates.zh?.trim()) {
      setLang('zh')
      return setError('填写其他语言的选单后默认提问时，请同时填写简体中文默认提问')
    }
    if (!/^\d+$/.test(sort) || Number(sort) > 9999) return setError('排序须为 0 至 9999 的整数')
    if (mode === 'jump' && !/^\/(?:[^/\\\s][^\\\s]*)?$/.test(path.trim()))
      return setError('页面路径须以单个 / 开头，不能含空白或反斜线')
    if (draft.kind === 'banner' && imageUrl.trim() && !/^https?:\/\//i.test(imageUrl.trim()))
      return setError('横幅图片须使用 HTTP 或 HTTPS 地址')
    setError('')
    save({
      ...(initial ? { shortcut_id: initial.shortcut_id, expected_revision: initial.revision } : { code }),
      kind: draft.kind,
      intent: draft.intent,
      sort_order: Number(sort),
      requires_order: mode === 'order',
      ...(mode === 'periodic_report' || initial?.requires_period ? { requires_period: mode === 'periodic_report' } : {}),
      jump_path: mode === 'jump' ? path.trim() : null,
      image_url: draft.kind === 'banner' ? imageUrl.trim() || null : null,
      labels: cleanCopy(draft.labels),
      descriptions: cleanCopy(draft.descriptions),
      question_templates: mode === 'prompt' || mode === 'order' ? cleanCopy(draft.question_templates) : {},
    })
  }

  return (
    <fieldset
      disabled={disabled}
      onChange={() => setError('')}
      className="flex min-w-0 flex-col gap-3 system-sm-regular text-text-secondary"
    >
      <legend className="mb-2 font-semibold text-text-primary">
        {initial ? '编辑草稿' : '新增快捷指令'}
      </legend>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="grid gap-1.5">
          编码
          <Input
            value={draft.code}
            maxLength={64}
            disabled={!!initial}
            onValueChange={(code) => setDraft({ ...draft, code })}
          />
        </label>
        <label className="grid gap-1.5">
          排序
          <Input type="number" min={0} max={9999} value={sort} onValueChange={setSort} />
        </label>
        <label className="grid gap-1.5">
          类型
          <div className="relative">
            <select
              className="h-9 w-full appearance-none rounded-[12px] border border-divider-regular bg-components-panel-bg pr-9 pl-3 system-sm-regular text-text-primary transition-colors hover:border-text-tertiary focus:border-[var(--aiops-m3-primary)] focus:ring-2 focus:ring-[var(--aiops-m3-focus-ring)] focus:outline-none disabled:cursor-not-allowed disabled:opacity-55"
              disabled={!!initial}
              value={draft.kind}
              onChange={(e) => {
                const kind = e.target.value === 'banner' ? 'banner' : 'button'
                setDraft({
                  ...draft,
                  kind,
                  intent: kind === 'banner' && draft.intent === 'order_issue' ? 'knowledge' : draft.intent,
                })
                if (kind === 'banner') setMode('jump')
              }}
            >
              <option value="button">按钮</option>
              <option value="banner">横幅</option>
            </select>
            <svg
              aria-hidden="true"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              className="pointer-events-none absolute top-1/2 right-3 size-4 -translate-y-1/2 text-text-tertiary"
            >
              <polyline points="6 9 12 15 18 9" />
            </svg>
          </div>
        </label>
        <label className="grid gap-1.5">
          意图
          <div className="relative">
            <select
              className="h-9 w-full appearance-none rounded-[12px] border border-divider-regular bg-components-panel-bg pr-9 pl-3 system-sm-regular text-text-primary transition-colors hover:border-text-tertiary focus:border-[var(--aiops-m3-primary)] focus:ring-2 focus:ring-[var(--aiops-m3-focus-ring)] focus:outline-none disabled:cursor-not-allowed disabled:opacity-55"
              value={draft.intent}
              onChange={(e) => setDraft({ ...draft, intent: e.target.value })}
            >
              {Object.entries(intentNames)
                .filter(([key]) => key !== 'order_issue' || mode === 'order')
                .map(([key, name]) => (
                  <option key={key} value={key}>
                    {name}
                  </option>
                ))}
            </select>
            <svg
              aria-hidden="true"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              className="pointer-events-none absolute top-1/2 right-3 size-4 -translate-y-1/2 text-text-tertiary"
            >
              <polyline points="6 9 12 15 18 9" />
            </svg>
          </div>
        </label>
      </div>
      <div className="flex flex-wrap gap-2" role="group" aria-label="行为模式">
        {Object.entries(behaviorLabels).map(([key, name]) => (
          <Button
            key={key}
            size="small"
            variant={mode === key ? 'primary' : 'secondary'}
            disabled={(draft.kind === 'banner' && key !== 'jump') || (key === 'periodic_report' && !operator)}
            aria-pressed={mode === key}
            onClick={() => {
              setError('')
              setMode(key as Behavior)
              if (mode !== 'order' && key === 'order' && draft.intent === 'knowledge')
                setDraft({ ...draft, intent: 'order_issue' })
              else if (key !== 'order' && draft.intent === 'order_issue')
                setDraft({ ...draft, intent: 'knowledge' })
            }}
          >
            {name}
          </Button>
        ))}
      </div>
      {mode === 'periodic_report' && (
        <p className="system-xs-regular text-text-tertiary">仅管家端支持，点击后弹出周/月日期范围、可选场站与 .docx/.xlsx 导出格式</p>
      )}
      {mode === 'order' && (
        <p className="system-xs-regular text-text-tertiary">
          用户点击后先选择订单，客户端会自动附带所选订单号发送给助手；下方「选单后默认提问」可留空，或填写自然语言提问（无需写订单号占位符）。
        </p>
      )}
      {mode === 'jump' && (
        <label>
          页面路径
          <Input value={path} maxLength={512} placeholder="/pages/…" onValueChange={setPath} />
        </label>
      )}
      {draft.kind === 'banner' && (
        <label>
          横幅图片地址（可选）
          <Input value={imageUrl} maxLength={512} onValueChange={setImageUrl} />
        </label>
      )}
      <div role="tablist" aria-label="文案语言" className="flex flex-wrap gap-1">
        {languages.map((tag) => (
          <Button
            key={tag}
            role="tab"
            aria-selected={lang === tag}
            variant={lang === tag ? 'primary' : 'ghost'}
            size="small"
            onClick={() => setLang(tag)}
          >
            {languageNames[tag] || tag}
          </Button>
        ))}
      </div>
      <div role="tabpanel" aria-label={languageNames[lang]} className="grid gap-2">
        {copyKeys
          .filter((field) => field !== 'question_templates' || mode === 'prompt' || mode === 'order')
          .map((field) => (
            <label key={field}>
              {copyFieldLabel(field, mode, lang)}
              {field === 'question_templates' ? (
                <Textarea
                  rows={3}
                  maxLength={500}
                  placeholder={questionPlaceholder(mode)}
                  value={draft[field][lang] ?? ''}
                  onValueChange={(text) => setDraft({ ...draft, [field]: { ...draft[field], [lang]: text } })}
                />
              ) : (
                <Input
                  maxLength={500}
                  value={draft[field][lang] ?? ''}
                  onValueChange={(text) => setDraft({ ...draft, [field]: { ...draft[field], [lang]: text } })}
                />
              )}
            </label>
          ))}
      </div>
      <p className="system-xs-regular text-text-secondary">
        已配 {languages.length - missing.length}/{languages.length} 语
        {missing.length > 0 && ` · 待补：${missing.map((tag) => languageNames[tag] || tag).join('、')}`}
      </p>
      {error && (
        <p role="alert" className="system-xs-medium text-text-destructive">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button variant="primary" onClick={submit}>
          保存草稿
        </Button>
        <Button onClick={cancel}>返回列表</Button>
      </div>
    </fieldset>
  )
}
