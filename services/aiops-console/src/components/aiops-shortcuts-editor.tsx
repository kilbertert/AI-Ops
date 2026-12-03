import { useEffect, useState } from 'react'
import { manage, type Shortcut, type ShortcutDraftPayload, type ShortcutList } from '../lib/manage'
import { Button } from './ui/button'
import { Input } from './ui/input'
import { Textarea } from './ui/textarea'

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

export function ShortcutsEditor({ appId, disabled = false }: { appId: string; disabled?: boolean }) {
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
      {busy && <p role="status">正在同步快捷指令…</p>}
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
        <label>
          编码
          <Input
            value={draft.code}
            maxLength={64}
            disabled={!!initial}
            onChange={(e) => setDraft({ ...draft, code: e.target.value })}
          />
        </label>
        <label>
          排序
          <Input type="number" min={0} max={9999} value={sort} onChange={(e) => setSort(e.target.value)} />
        </label>
        <label className="grid gap-1">
          类型
          <select
            className="rounded-lg border border-divider-regular bg-components-panel-bg px-2 py-1"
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
        </label>
        <label className="grid gap-1">
          意图
          <select
            className="rounded-lg border border-divider-regular bg-components-panel-bg px-2 py-1"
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
          <Input
            value={path}
            maxLength={512}
            placeholder="/pages/…"
            onChange={(e) => setPath(e.target.value)}
          />
        </label>
      )}
      {draft.kind === 'banner' && (
        <label>
          横幅图片地址（可选）
          <Input value={imageUrl} maxLength={512} onChange={(e) => setImageUrl(e.target.value)} />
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
                  onChange={(e) =>
                    setDraft({ ...draft, [field]: { ...draft[field], [lang]: e.target.value } })
                  }
                />
              ) : (
                <Input
                  maxLength={500}
                  value={draft[field][lang] ?? ''}
                  onChange={(e) =>
                    setDraft({ ...draft, [field]: { ...draft[field], [lang]: e.target.value } })
                  }
                />
              )}
            </label>
          ))}
      </div>
      <p className="system-xs-regular">
        已配 {languages.length - missing.length}/{languages.length} 语
        {missing.length > 0 && ` · 待补：${missing.map((tag) => languageNames[tag] || tag).join('、')}`}
      </p>
      {error && (
        <p role="alert" className="text-text-destructive">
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
