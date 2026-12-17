import type { KeyboardEvent } from 'react'
import type {
  ConfirmDialogState,
  OperatorStudioDetail,
  OperatorToolDeclaration,
  PreviewPayload,
  StudioAppItem,
} from './studio-types'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { entryLabels, manage } from '../lib/manage'
import OperatorRunLogs, { operatorReasonLabel, operatorToolName } from './aiops-operator-run-logs'
import { ShortcutsEditor } from './aiops-shortcuts-editor'
import { VersionActionsMenu } from './studio-entry-cards'
import {
  buildAppendedSopPrompt,
  DefaultSopReferenceDialog,
  promptMentionsToolName,
  ToolContractDialog,
} from './studio-tool-contract-panel'
import {
  extractPreviewLimitations,
  extractPreviewSummary,
  extractPreviewTools,
  formatEnvBadge,
  formatPreviewFailure,
  MAX_PROMPT_LENGTH,
  sameToolSelection,
  TERMINAL_PREVIEW_STATUSES,
} from './studio-types'
import { Button } from './ui/button'
import { Checkbox } from './ui/checkbox'
import { Chip } from './ui/chip'
import { Input } from './ui/input'
import { StatusDot } from './ui/status-dot'
import { Surface } from './ui/surface'
import { TabButton, TabsList } from './ui/tabs'
import { Textarea } from './ui/textarea'

const OPERATOR_TABS = [
  { key: 'studio', label: '编排与预览', icon: 'i-ri-equalizer-line' },
  { key: 'logs', label: '运行日志与步骤追踪', icon: 'i-ri-file-list-3-line' },
  { key: 'shortcuts', label: '快捷指令', icon: 'i-ri-flashlight-line' },
] as const

export function OperatorStudioWorkspace({
  app,
  initEnvironment,
  initTenantId,
  platformView = false,
  onRequestConfirm,
  onAppUpdated,
}: {
  app?: StudioAppItem
  initEnvironment?: string
  initTenantId?: string
  platformView?: boolean
  onRequestConfirm: (state: ConfirmDialogState) => void
  onAppUpdated: (patch: Partial<StudioAppItem> & { app_id: string }) => void
}) {
  const [studio, setStudio] = useState<OperatorStudioDetail | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [draftPrompt, setDraftPrompt] = useState('')
  const [draftTools, setDraftTools] = useState<string[]>([])
  const [subTab, setSubTab] = useState<'studio' | 'logs' | 'shortcuts'>('studio')
  const [busy, setBusy] = useState(false)
  const [statusMessage, setStatusMessage] = useState('')
  const [inspectingToolName, setInspectingToolName] = useState<string | null>(null)
  const [showDefaultSop, setShowDefaultSop] = useState(false)

  // Preview state
  const [question, setQuestion] = useState('')
  const [orderNo, setOrderNo] = useState('')
  const [conversationId, setConversationId] = useState('')
  const [trialId, setTrialId] = useState('')
  const [previewBusy, setPreviewBusy] = useState(false)
  const [previewStatus, setPreviewStatus] = useState('')
  const [previewSummary, setPreviewSummary] = useState('')
  const [previewTools, setPreviewTools] = useState<string[]>([])
  const [previewLimitations, setPreviewLimitations] = useState('')
  const [previewError, setPreviewError] = useState('')
  const activeTrialRef = useRef<{ appId: string; trialId: string }>({ appId: '', trialId: '' })

  useEffect(() => {
    activeTrialRef.current = { appId: studio?.app_id || app?.app_id || '', trialId }
  }, [studio?.app_id, app?.app_id, trialId])

  useEffect(
    () => () => {
      const current = activeTrialRef.current
      if (current.appId && current.trialId) {
        void manage('operator-preview-cancel', {
          app_id: current.appId,
          trial_id: current.trialId,
        }).catch(() => {})
      }
    },
    [],
  )

  const loadStudio = useCallback(async () => {
    setLoading(true)
    setLoadError('')
    try {
      const reqPayload: Record<string, unknown> = app?.app_id
        ? { app_id: app.app_id }
        : initEnvironment && initTenantId
          ? { environment: initEnvironment, tenant_id: initTenantId }
          : {}
      const data = (await manage('operator-studio', reqPayload)) as OperatorStudioDetail
      const normalized: OperatorStudioDetail = {
        ...data,
        published_prompt: typeof data.published_prompt === 'string' ? data.published_prompt : '',
        published_tools: Array.isArray(data.published_tools) ? data.published_tools : [],
        available_tools: Array.isArray(data.available_tools) ? data.available_tools : [],
        default_sop: typeof data.default_sop === 'string' ? data.default_sop : '',
      }
      setStudio(normalized)
      setDraftPrompt(normalized.published_prompt)
      setDraftTools(normalized.published_tools)
      onAppUpdated({
        app_id: normalized.app_id,
        published: normalized.published,
        version_no: normalized.version_no ?? null,
        route_revision: normalized.route_revision,
        model: normalized.model,
        remote_managed: normalized.remote_managed,
        native_managed: normalized.native_managed,
      })
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : '读取管家工作台失败')
    } finally {
      setLoading(false)
    }
  }, [app?.app_id, initEnvironment, initTenantId, onAppUpdated])

  useEffect(() => {
    void loadStudio()
  }, [loadStudio])

  // Poll operator preview result
  useEffect(() => {
    const activeAppId = studio?.app_id
    if (!trialId || !activeAppId) return
    let active = true
    let timer: ReturnType<typeof setTimeout>
    const poll = async () => {
      try {
        const res = (await manage('operator-preview-result', {
          app_id: activeAppId,
          trial_id: trialId,
        })) as PreviewPayload
        if (!active) return
        const st = String(res.status || '')
        setPreviewStatus(st)
        if (TERMINAL_PREVIEW_STATUSES.has(st)) {
          setTrialId('')
          if (st === 'completed' || st === 'succeeded') {
            setPreviewSummary(
              extractPreviewSummary(res) || '预览已完成，未返回文本摘要，可前往运行日志查看明细。',
            )
            setPreviewTools(extractPreviewTools(res))
            setPreviewLimitations(extractPreviewLimitations(res))
            setPreviewError('')
          } else if (st === 'cancelled') {
            setPreviewSummary('')
            setPreviewTools([])
            setPreviewLimitations('')
            setPreviewError('预览已停止')
          } else {
            const summary = extractPreviewSummary(res)
            setPreviewSummary(summary)
            setPreviewTools(extractPreviewTools(res))
            setPreviewLimitations(extractPreviewLimitations(res))
            setPreviewError(formatPreviewFailure(res))
          }
        } else {
          timer = setTimeout(poll, 1000)
        }
      } catch (e) {
        if (!active) return
        setPreviewError(e instanceof Error ? e.message : '预览结果暂时不可读，正在重试…')
        timer = setTimeout(poll, 3000)
      }
    }
    void poll()
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [trialId, studio?.app_id])

  const toolTitleMap = useMemo(() => {
    const map: Record<string, string> = {}
    for (const tool of studio?.available_tools ?? []) {
      if (tool.title) map[tool.name] = tool.title
    }
    return map
  }, [studio?.available_tools])

  if (loading && !studio) {
    return (
      <Surface
        variant="lowest"
        radius="2xl"
        className="border border-md-outline-variant/60 p-6 shadow-md-1"
      >
        <p role="status" className="md-body-medium text-md-on-surface-variant">
          正在读取管家工作台配置…
        </p>
      </Surface>
    )
  }

  if (loadError && !studio) {
    return (
      <Surface
        variant="lowest"
        radius="2xl"
        className="flex flex-col gap-3 border border-md-outline-variant/60 p-6 shadow-md-1"
      >
        <p role="alert" className="md-body-medium font-medium text-md-error">
          {loadError}
        </p>
        <div>
          <Button variant="outlined" size="small" onClick={() => void loadStudio()}>
            重试加载
          </Button>
        </div>
      </Surface>
    )
  }

  if (!studio) return null

  const envBadge = formatEnvBadge(studio.environment_name, studio.environment, studio.tenant_name)
  const targetLabel = envBadge ? `${envBadge} · ${entryLabels.operator}` : entryLabels.operator
  const dirty =
    draftPrompt !== studio.published_prompt || !sameToolSelection(draftTools, studio.published_tools)
  const promptTooLong = draftPrompt.length > MAX_PROMPT_LENGTH
  const promptEmpty = draftPrompt.trim().length === 0

  const executePublish = async () => {
    setBusy(true)
    setStatusMessage('')
    try {
      const res = (await manage('operator-studio-publish', {
        app_id: studio.app_id,
        revision: studio.route_revision,
        prompt: draftPrompt,
        tools: draftTools,
      })) as {
        app_id: string
        version_no: number
        route_revision: number
        published: boolean
        published_prompt?: string
        published_tools?: string[]
      }
      const nextPrompt = typeof res.published_prompt === 'string' ? res.published_prompt : draftPrompt
      const nextTools = Array.isArray(res.published_tools) ? res.published_tools : draftTools
      setStudio((prev) =>
        prev
          ? {
              ...prev,
              published: true,
              version_no: res.version_no,
              route_revision: res.route_revision,
              published_prompt: nextPrompt,
              published_tools: nextTools,
            }
          : prev,
      )
      setDraftPrompt(nextPrompt)
      setDraftTools(nextTools)
      onAppUpdated({
        app_id: res.app_id || studio.app_id,
        published: true,
        version_no: res.version_no,
        route_revision: res.route_revision,
      })
      setStatusMessage(`已发布到${targetLabel}（正式 V${res.version_no}），本次 SOP 与工具配置已生效`)
    } catch (e) {
      setStatusMessage(
        `${e instanceof Error ? e.message : '发布未完成'}；发布未确认成功，请刷新核对正式版本`,
      )
    } finally {
      setBusy(false)
    }
  }

  const requestPublish = () => {
    if (promptEmpty || promptTooLong || busy) return
    if (studio.remote_managed) {
      onRequestConfirm({
        title: '确认发布至远端生产环境',
        description: `确认将当前管家 SOP 系统提示词与已选工具（${draftTools.length} 个）发布到【${targetLabel}】生产环境？`,
        confirmLabel: '确认发布',
        action: executePublish,
      })
      return
    }
    void executePublish()
  }

  const availableToolMap = new Map(studio.available_tools.map((item) => [item.name, item]))
  const supportedTools = studio.available_tools.filter((item) => item.supported_by_environment !== false)
  const unsupportedTools = studio.available_tools.filter((item) => item.supported_by_environment === false)

  const toggleTool = (toolName: string, checked: boolean) => {
    if (checked && availableToolMap.get(toolName)?.supported_by_environment === false) return
    setDraftTools((prev) => {
      if (checked) return prev.includes(toolName) ? prev : [...prev, toolName]
      return prev.filter((item) => item !== toolName)
    })
  }

  const enableTools = (toolNames: string[]) => {
    const allowed = toolNames.filter((name) => availableToolMap.get(name)?.supported_by_environment !== false)
    if (!allowed.length) return
    setDraftTools((prev) => {
      const next = [...prev]
      for (const name of allowed) {
        if (!next.includes(name)) next.push(name)
      }
      return next
    })
  }

  const appendToolSopGuidance = (tool: OperatorToolDeclaration) => {
    const guidance = (tool.sop_guidance || '').trim()
    if (!guidance) return
    if (draftPrompt.includes(guidance)) {
      setStatusMessage(`当前草稿已包含「${tool.title || tool.name}」的推荐 SOP 要点`)
      return
    }
    const label = tool.title || operatorToolName(tool.name, toolTitleMap)
    const nextPrompt = buildAppendedSopPrompt(draftPrompt, tool, label)
    if (!nextPrompt) return
    if (nextPrompt.length > MAX_PROMPT_LENGTH) {
      setStatusMessage(`追加后将超过 ${MAX_PROMPT_LENGTH} 字符上限，请先精简当前草稿`)
      return
    }
    setDraftPrompt(nextPrompt)
    setStatusMessage(`已将「${label}」的推荐 SOP 要点追加至草稿（未发布）`)
  }

  const requestApplyDefaultSop = () => {
    const baseline = studio.default_sop || ''
    if (!baseline) return
    const apply = async () => {
      setDraftPrompt(baseline)
      setShowDefaultSop(false)
      setStatusMessage('已将官方最新版 SOP 基准载入草稿（尚未发布，请预览确认后再发布）')
    }
    if (draftPrompt.trim() && draftPrompt.trim() !== baseline.trim()) {
      setShowDefaultSop(false)
      onRequestConfirm({
        title: '用官方最新 SOP 基准替换当前草稿？',
        description: '当前草稿中与官方基准不同的自定义提示词将被替换为官方最新版 SOP（仅修改本地草稿，不会立即影响线上正式版本）。',
        confirmLabel: '确认载入草稿',
        action: apply,
      })
      return
    }
    void apply()
  }

  const missingPrereqs = Array.from(
    new Set(
      draftTools.flatMap((name) => {
        const decl = availableToolMap.get(name)
        return (decl?.requires_tools ?? []).filter((req) => !draftTools.includes(req))
      }),
    ),
  )
  const enableableMissingPrereqs = missingPrereqs.filter(
    (name) => availableToolMap.get(name)?.supported_by_environment !== false,
  )
  const unsyncedGuidanceTools = studio.available_tools.filter((tool) => {
    if (!draftTools.includes(tool.name) || !tool.sop_guidance) return false
    const inDefaultSop = Boolean(studio.default_sop && promptMentionsToolName(studio.default_sop, tool.name))
    if (!inDefaultSop) return false
    return !promptMentionsToolName(draftPrompt, tool.name) && !draftPrompt.includes(tool.sop_guidance.trim())
  })
  const inspectingTool = inspectingToolName ? availableToolMap.get(inspectingToolName) ?? null : null

  const startPreview = async () => {
    if (!question.trim() || promptEmpty || promptTooLong) return
    setPreviewBusy(true)
    setPreviewError('')
    setPreviewSummary('')
    setPreviewTools([])
    setPreviewLimitations('')
    setPreviewStatus('queued')
    try {
      const payload: Record<string, unknown> = {
        app_id: studio.app_id,
        prompt: draftPrompt,
        tools: draftTools,
        question: question.trim(),
      }
      if (orderNo.trim()) payload.order_no = orderNo.trim()
      if (conversationId) payload.conversation_id = conversationId
      const res = (await manage('operator-preview', payload)) as PreviewPayload
      if (!res.trial_id) throw new Error('预览服务未返回有效的试运行编号')
      if (res.conversation_id) setConversationId(res.conversation_id)
      setPreviewStatus(res.status || 'running')
      setTrialId(res.trial_id)
    } catch (e) {
      setPreviewStatus('')
      setPreviewError(e instanceof Error ? e.message : '预览未能开始')
    } finally {
      setPreviewBusy(false)
    }
  }

  const cancelPreview = async () => {
    if (!trialId) return
    setPreviewBusy(true)
    try {
      await manage('operator-preview-cancel', { app_id: studio.app_id, trial_id: trialId })
      setTrialId('')
      setPreviewStatus('cancelled')
      setPreviewError('预览已停止')
    } catch (e) {
      setPreviewError(e instanceof Error ? e.message : '停止预览失败，请重试')
    } finally {
      setPreviewBusy(false)
    }
  }

  const promptPercent = Math.min(100, Math.round((draftPrompt.length / MAX_PROMPT_LENGTH) * 100))
  const hasToolCallouts =
    unsupportedTools.length > 0 ||
    Boolean(studio.environment_tool_sync_required) ||
    missingPrereqs.length > 0 ||
    unsyncedGuidanceTools.length > 0

  const handleTabKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    let nextIndex = -1
    if (event.key === 'ArrowRight') nextIndex = (index + 1) % OPERATOR_TABS.length
    else if (event.key === 'ArrowLeft')
      nextIndex = (index - 1 + OPERATOR_TABS.length) % OPERATOR_TABS.length
    else if (event.key === 'Home') nextIndex = 0
    else if (event.key === 'End') nextIndex = OPERATOR_TABS.length - 1
    if (nextIndex === -1) return
    event.preventDefault()
    const nextTab = OPERATOR_TABS[nextIndex]
    setSubTab(nextTab.key)
    document.getElementById(`operator-tab-${nextTab.key}`)?.focus()
  }

  return (
    <div className="flex flex-col gap-5">
      <Surface
        as="section"
        variant="lowest"
        radius="2xl"
        aria-label="管家端状态与发布栏"
        data-aiops-studio-entry="operator"
        data-aiops-app={studio.app_id}
        data-aiops-environment={studio.environment}
        className="flex flex-col gap-4 border border-md-outline-variant/60 px-6 pt-5 pb-0 shadow-md-1"
      >
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 flex-1 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="md-title-large text-md-on-surface">
                {app?.agent_name || `${studio.tenant_name || studio.tenant_id} · 管家`}
              </h2>
              {envBadge && (
                <Chip
                  data-aiops-env-badge="true"
                  tone={studio.remote_managed ? 'warning' : 'neutral'}
                  variant="tonal"
                  size="sm"
                  dot={studio.remote_managed}
                >
                  {studio.remote_managed ? `远端生产 · ${envBadge}` : envBadge}
                </Chip>
              )}
              <Chip
                tone={studio.published && studio.version_no ? 'success' : 'neutral'}
                variant="tonal"
                size="sm"
                dot={Boolean(studio.published && studio.version_no)}
              >
                {studio.published && studio.version_no ? `正式 V${studio.version_no}` : '尚未发布'}
              </Chip>
              {studio.native_managed && (
                <Chip tone="primary" variant="tonal" size="sm">
                  原生
                </Chip>
              )}
              {dirty && (
                <Chip
                  role="status"
                  data-aiops-dirty="true"
                  tone="warning"
                  variant="tonal"
                  size="sm"
                  dot
                >
                  有未发布修改
                </Chip>
              )}
            </div>
            <p className="md-body-small text-md-on-surface-variant">
              {studio.model || '平台默认模型'} ·{' '}
              {studio.model_options?.max_tokens
                ? `${studio.model_options.max_tokens} token`
                : '输出上限：模型默认'}{' '}
              · 修订 #{studio.route_revision}
              {studio.readiness_reason ? ` · ${studio.readiness_reason}` : ''}
            </p>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            {dirty && (
              <Button
                variant="text"
                size="small"
                disabled={busy}
                onClick={() => {
                  setDraftPrompt(studio.published_prompt)
                  setDraftTools(studio.published_tools)
                  setStatusMessage('已还原为当前已发布配置')
                }}
              >
                放弃未发布改动
              </Button>
            )}
            <Button
              variant="filled"
              size="small"
              disabled={busy || promptEmpty || promptTooLong}
              onClick={requestPublish}
            >
              <span aria-hidden="true" className="i-ri-rocket-2-line size-4" />
              {busy ? '发布中…' : '发布到管家'}
            </Button>
            <VersionActionsMenu
              appId={studio.app_id}
              revision={studio.route_revision}
              published={studio.published}
              remoteManaged={studio.remote_managed}
              targetLabel={targetLabel}
              busy={busy}
              onBusyChange={setBusy}
              onMessage={setStatusMessage}
              onChanged={loadStudio}
              onRequestConfirm={onRequestConfirm}
            />
          </div>
        </div>

        {statusMessage && (
          <div
            role="status"
            className="flex items-center gap-2 rounded-[12px] bg-md-surface-container-low px-3.5 py-2 md-body-small text-md-on-surface-variant"
          >
            <span aria-hidden="true" className="i-ri-information-line size-4 shrink-0 text-md-primary" />
            <span>{statusMessage}</span>
          </div>
        )}

        <TabsList
          variant="primary"
          aria-label="管家工作台视图"
          className="-mx-6 border-t border-b-0 border-md-outline-variant/60 px-4"
        >
          {OPERATOR_TABS.map((tab, index) => (
            <TabButton
              key={tab.key}
              id={`operator-tab-${tab.key}`}
              role="tab"
              active={subTab === tab.key}
              aria-selected={subTab === tab.key}
              aria-controls={`operator-panel-${tab.key}`}
              tabIndex={subTab === tab.key ? 0 : -1}
              icon={tab.icon}
              onClick={() => setSubTab(tab.key)}
              onKeyDown={(e) => handleTabKeyDown(e, index)}
            >
              {tab.label}
            </TabButton>
          ))}
        </TabsList>
      </Surface>

      <div
        role="tabpanel"
        id={`operator-panel-${subTab}`}
        aria-labelledby={`operator-tab-${subTab}`}
      >
        {subTab === 'shortcuts' ? (
          <Surface
            variant="lowest"
            radius="2xl"
            className="border border-md-outline-variant/60 p-5 shadow-md-1"
          >
            <ShortcutsEditor key={studio.app_id} appId={studio.app_id} disabled={busy} />
          </Surface>
        ) : subTab === 'logs' ? (
          <OperatorRunLogs
            appId={studio.app_id}
            embedded
            toolTitles={toolTitleMap}
            platformView={platformView}
            tenantId={studio.tenant_id || app?.tenant_id}
            tenantName={studio.tenant_name || app?.tenant_name}
            environmentName={
              studio.environment_name ||
              app?.environment_name ||
              studio.environment ||
              app?.environment
            }
          />
        ) : (
          <div className="grid gap-5 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)] xl:items-start">
            <div className="flex flex-col gap-5">
              <Surface
                variant="lowest"
                radius="xl"
                className="flex flex-col gap-4 border border-md-outline-variant/60 p-5 shadow-md-1"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <h3 className="md-title-medium text-md-on-surface">管家 SOP 系统提示词</h3>
                    <p className="md-body-small text-md-on-surface-variant">
                      编辑后可先在右侧使用当前草稿试运行预览，确认无误再一键发布冻结至生产节点清单。
                    </p>
                  </div>
                  {studio.default_sop && (
                    <Button
                      variant="tonal"
                      size="small"
                      className="shrink-0"
                      disabled={busy}
                      onClick={() => setShowDefaultSop(true)}
                    >
                      <span aria-hidden="true" className="i-ri-book-open-line size-4" />
                      查看官方 SOP 基准
                    </Button>
                  )}
                </div>

                <div className="flex items-center gap-3">
                  <div
                    aria-hidden="true"
                    className="h-1.5 flex-1 overflow-hidden rounded-full bg-md-surface-container-highest"
                  >
                    <div
                      className={[
                        'h-full rounded-full transition-[width,background-color] duration-200',
                        promptTooLong
                          ? 'bg-md-error'
                          : promptPercent >= 85
                            ? 'bg-md-warning'
                            : 'bg-md-primary',
                      ].join(' ')}
                      style={{ width: `${promptPercent}%` }}
                    />
                  </div>
                  <Chip
                    tone={promptTooLong ? 'error' : promptPercent >= 85 ? 'warning' : 'neutral'}
                    variant="tonal"
                    size="sm"
                    className="font-mono tabular-nums"
                  >
                    {draftPrompt.length.toLocaleString()} / {MAX_PROMPT_LENGTH.toLocaleString()}
                  </Chip>
                </div>

                <Textarea
                  aria-label="管家 SOP 系统提示词"
                  value={draftPrompt}
                  onChange={(e) => setDraftPrompt(e.target.value)}
                  rows={13}
                  placeholder="输入管家诊断 SOP 与回答边界规则…"
                  aria-invalid={promptEmpty || promptTooLong || undefined}
                  className="font-mono text-[13px] leading-[1.6]"
                />
                {promptEmpty && (
                  <p
                    role="alert"
                    className="rounded-[12px] bg-md-warning-container/75 px-3.5 py-2.5 md-body-small font-medium text-md-on-warning-container"
                  >
                    系统提示词不能为空，请填写后再预览或发布。
                  </p>
                )}
                {promptTooLong && (
                  <p
                    role="alert"
                    className="rounded-[12px] bg-md-error-container px-3.5 py-2.5 md-body-small font-medium text-md-on-error-container"
                  >
                    系统提示词已超过 {MAX_PROMPT_LENGTH} 字符上限，请精简后再保存发布。
                  </p>
                )}
              </Surface>

              <Surface
                variant="lowest"
                radius="xl"
                className="flex flex-col gap-4 border border-md-outline-variant/60 p-5 shadow-md-1"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <h3 className="md-title-medium text-md-on-surface">受控只读诊断工具</h3>
                    <p className="md-body-small text-md-on-surface-variant">
                      来源为服务端权威工具声明，所有工具均在受控只读权限边界内运行。
                    </p>
                  </div>
                  <div className="flex shrink-0 flex-wrap items-center gap-2">
                    <Chip tone="neutral" variant="tonal" size="sm" className="tabular-nums">
                      {unsupportedTools.length > 0
                        ? `已启用 ${draftTools.length} / ${supportedTools.length} 可用（共 ${studio.available_tools.length} 项）`
                        : `已启用 ${draftTools.length} / ${studio.available_tools.length}`}
                    </Chip>
                    <Button
                      variant="text"
                      size="small"
                      disabled={busy || !supportedTools.length}
                      onClick={() => setDraftTools(supportedTools.map((t) => t.name))}
                    >
                      {unsupportedTools.length > 0 ? '全选可用' : '全选'}
                    </Button>
                  </div>
                </div>

                {hasToolCallouts && (
                  <div className="flex flex-col gap-2">
                    {(unsupportedTools.length > 0 || studio.environment_tool_sync_required) && (
                      <div
                        role="status"
                        className="flex items-start gap-2.5 rounded-[12px] bg-md-warning-container/70 px-3.5 py-2.5 md-body-small text-md-on-warning-container"
                      >
                        <span
                          aria-hidden="true"
                          className="i-ri-error-warning-line mt-0.5 size-4 shrink-0"
                        />
                        <span>
                          {unsupportedTools.length > 0
                            ? `当前环境执行节点模板尚未包含「${unsupportedTools
                                .map((item) => item.title || operatorToolName(item.name, toolTitleMap))
                                .join('、')}」（共 ${unsupportedTools.length} 项），已自动锁定勾选以免发布失败；请先前往「环境与租户 → 版本与发版」升级该环境并同步执行节点工具包。仍可点击「查看接口结构」查阅字段说明。`
                            : '检测到当前环境执行节点工具包指纹与模板不一致，请先前往「环境与租户 → 版本与发版」同步升级该环境与执行节点后再发布。'}
                        </span>
                      </div>
                    )}

                    {missingPrereqs.length > 0 && (
                      <div
                        role="status"
                        className="flex flex-wrap items-center justify-between gap-2.5 rounded-[12px] bg-md-warning-container/70 px-3.5 py-2.5 md-body-small text-md-on-warning-container"
                      >
                        <span>
                          当前已选工具缺少前置依赖：
                          {missingPrereqs
                            .map((name) => operatorToolName(name, toolTitleMap))
                            .join('、')}
                          （未启用时运行时将被拒绝）
                        </span>
                        {enableableMissingPrereqs.length > 0 && (
                          <Button
                            variant="tonal"
                            size="small"
                            disabled={busy}
                            onClick={() => enableTools(enableableMissingPrereqs)}
                          >
                            一键补选前置工具
                          </Button>
                        )}
                      </div>
                    )}

                    {unsyncedGuidanceTools.length > 0 && (
                      <div
                        role="status"
                        className="rounded-[12px] bg-md-primary-container/50 px-3.5 py-2.5 md-body-small text-md-on-primary-container"
                      >
                        已启用「
                        {unsyncedGuidanceTools
                          .map((item) => item.title || operatorToolName(item.name, toolTitleMap))
                          .join('、')}
                        」，但当前 SOP 草稿尚未提及该工具指引；可点卡片「查看接口结构」核对字段并追加推荐要点，或对照「查看官方 SOP 基准」补充。
                      </div>
                    )}
                  </div>
                )}

                {!studio.available_tools.length ? (
                  <p className="md-body-medium text-md-on-surface-variant">暂无可用工具声明</p>
                ) : (
                  <div className="grid gap-3 sm:grid-cols-2">
                    {studio.available_tools.map((tool) => {
                      const checked = draftTools.includes(tool.name)
                      const unsupported = tool.supported_by_environment === false
                      const title = tool.title || operatorToolName(tool.name)
                      const inputCount = tool.inputs?.length ?? 0
                      const outputCount = tool.outputs?.length ?? 0
                      const hasContract = Boolean(
                        tool.summary ||
                          tool.inputs?.length ||
                          tool.outputs?.length ||
                          tool.output_shape,
                      )
                      return (
                        <div
                          key={tool.name}
                          className={[
                            'flex flex-col justify-between gap-3 rounded-[14px] border p-3.5 transition-colors',
                            checked
                              ? 'border-md-primary/60 bg-md-primary-container/25'
                              : unsupported
                                ? 'border-md-outline-variant/50 bg-md-surface-container-low/75'
                                : 'border-md-outline-variant/70 bg-md-surface-container-lowest hover:border-md-outline',
                          ].join(' ')}
                        >
                          <label
                            className={`flex items-start gap-3 ${
                              unsupported && !checked
                                ? 'cursor-not-allowed opacity-70'
                                : 'cursor-pointer'
                            }`}
                          >
                            <Checkbox
                              aria-label={`启用工具：${title}`}
                              checked={checked}
                              disabled={busy || (unsupported && !checked)}
                              onCheckedChange={(val) => toggleTool(tool.name, val)}
                              className="mt-0.5"
                            />
                            <div className="min-w-0 flex-1 space-y-1">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="md-title-small text-md-on-surface">{title}</span>
                                {tool.category && (
                                  <Chip tone="neutral" variant="tonal" size="sm">
                                    {tool.category}
                                  </Chip>
                                )}
                                {unsupported && (
                                  <Chip tone="warning" variant="tonal" size="sm">
                                    需升级环境节点
                                  </Chip>
                                )}
                              </div>
                              <div className="truncate font-mono md-body-small text-md-on-surface-variant">
                                {tool.name}
                              </div>
                              {(tool.summary || tool.description) && (
                                <p className="line-clamp-2 md-body-small text-md-on-surface-variant">
                                  {tool.summary || tool.description}
                                </p>
                              )}
                            </div>
                          </label>
                          {hasContract && (
                            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-md-outline-variant/50 pt-2.5 pl-7">
                              <span className="md-label-medium text-md-on-surface-variant tabular-nums">
                                {inputCount} 入参 · {outputCount} 出参字段
                              </span>
                              <Button
                                variant="text"
                                size="small"
                                className="!h-7 !px-2.5"
                                onClick={() => setInspectingToolName(tool.name)}
                                aria-label={`查看接口结构：${title}`}
                              >
                                查看接口结构
                              </Button>
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                )}
              </Surface>
            </div>

            <Surface
              as="section"
              variant="lowest"
              radius="2xl"
              aria-label="管家原生预览"
              className="flex flex-col gap-4 border border-md-outline-variant/60 p-5 shadow-md-1 xl:sticky xl:top-20"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="flex min-w-0 flex-1 items-center gap-3">
                  <span
                    aria-hidden="true"
                    className="flex size-9 shrink-0 items-center justify-center rounded-[12px] bg-md-primary-container text-md-on-primary-container"
                  >
                    <span className="i-ri-sparkling-2-line size-5" />
                  </span>
                  <div className="min-w-0">
                    <h3 className="md-title-medium text-md-on-surface">管家原生预览</h3>
                    <p className="md-body-small text-md-on-surface-variant">
                      直接使用当前草稿 SOP 与已选工具发起只读试运行
                    </p>
                  </div>
                </div>
                {conversationId && (
                  <Button
                    variant="text"
                    size="small"
                    disabled={previewBusy || !!trialId}
                    onClick={() => {
                      setConversationId('')
                      setPreviewSummary('')
                      setPreviewTools([])
                      setPreviewLimitations('')
                      setPreviewError('')
                      setPreviewStatus('')
                    }}
                  >
                    <span aria-hidden="true" className="i-ri-chat-new-line size-4" />
                    新对话
                  </Button>
                )}
              </div>

              {previewError && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-[12px] bg-md-error-container px-3.5 py-2.5 md-body-small font-medium text-md-on-error-container"
                >
                  <span aria-hidden="true" className="i-ri-error-warning-line mt-0.5 size-4 shrink-0" />
                  <span>{previewError}</span>
                </div>
              )}

              <div
                role="status"
                aria-label="管家预览结果"
                className="flex min-h-[260px] max-h-[420px] flex-col gap-3 overflow-y-auto rounded-[16px] bg-md-surface-container-low p-4 md-body-medium text-md-on-surface"
              >
                {previewSummary ? (
                  <>
                    <div className="whitespace-pre-wrap leading-relaxed text-md-on-surface">
                      {previewSummary}
                    </div>
                    {previewTools.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5 border-t border-md-outline-variant/50 pt-3">
                        <span className="md-label-medium text-md-on-surface-variant">证据工具：</span>
                        {previewTools.map((tool) => (
                          <Chip key={tool} tone="primary" variant="tonal" size="sm">
                            {operatorToolName(tool, toolTitleMap)}
                          </Chip>
                        ))}
                      </div>
                    )}
                    {previewLimitations && (
                      <p className="rounded-[12px] bg-md-surface-container px-3.5 py-2.5 md-body-small text-md-on-surface-variant">
                        限制说明：{previewLimitations}
                      </p>
                    )}
                  </>
                ) : (
                  <div className="flex flex-1 flex-col items-center justify-center gap-2 py-8 text-center">
                    <span
                      aria-hidden="true"
                      className="i-ri-sparkling-2-line size-7 text-md-on-surface-variant/50"
                    />
                    <p className="max-w-xs md-body-small text-md-on-surface-variant">
                      {trialId
                        ? '正在等待只读诊断节点返回预览结果…'
                        : '输入测试问题后点击「开始预览」，将展示本次草稿生成的诊断摘要与证据来源。'}
                    </p>
                  </div>
                )}
              </div>

              <div className="flex flex-col gap-3 border-t border-md-outline-variant/50 pt-4">
                <div className="flex flex-col gap-1.5">
                  <label
                    htmlFor="operator-preview-order"
                    className="md-label-medium text-md-on-surface-variant"
                  >
                    订单号（可选，查单时填写）
                  </label>
                  <Input
                    id="operator-preview-order"
                    aria-label="管家预览订单号"
                    value={orderNo}
                    onChange={(e) => setOrderNo(e.target.value)}
                    disabled={previewBusy || !!trialId}
                    maxLength={64}
                    placeholder="输入当前账号可见的订单号"
                  />
                </div>

                <div className="flex flex-col gap-1.5">
                  <label
                    htmlFor="operator-preview-question"
                    className="md-label-medium text-md-on-surface-variant"
                  >
                    测试问题
                  </label>
                  <Textarea
                    id="operator-preview-question"
                    aria-label="管家预览问题"
                    value={question}
                    onChange={(e) => setQuestion(e.target.value)}
                    disabled={previewBusy || !!trialId}
                    maxLength={4000}
                    rows={3}
                    placeholder="例如：帮我核对这笔充电订单的电费与服务费明细，看看有没有异常跳停"
                  />
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      variant="filled"
                      tone={trialId ? 'destructive' : 'default'}
                      size="medium"
                      disabled={
                        previewBusy ||
                        (!trialId && (!question.trim() || promptEmpty || promptTooLong))
                      }
                      onClick={() => void (trialId ? cancelPreview() : startPreview())}
                    >
                      <span
                        aria-hidden="true"
                        className={
                          trialId ? 'i-ri-stop-circle-line size-4' : 'i-ri-send-plane-line size-4'
                        }
                      />
                      {trialId ? '停止预览' : previewBusy ? '提交中…' : '开始预览'}
                    </Button>
                    {trialId && (
                      <span
                        role="status"
                        className="inline-flex items-center gap-1.5 md-label-medium text-md-primary"
                      >
                        <StatusDot status="normal" size="small" />
                        预览进行中（{operatorReasonLabel(previewStatus || 'running')}）…
                      </span>
                    )}
                  </div>
                  <Button variant="text" size="small" onClick={() => setSubTab('logs')}>
                    查看运行日志 →
                  </Button>
                </div>
              </div>
            </Surface>
          </div>
        )}
      </div>

      {inspectingTool && (
        <ToolContractDialog
          tool={inspectingTool}
          draftTools={draftTools}
          draftPrompt={draftPrompt}
          toolTitleMap={toolTitleMap}
          onClose={() => setInspectingToolName(null)}
          onEnableTools={enableTools}
          onAppendSopGuidance={appendToolSopGuidance}
        />
      )}

      {showDefaultSop && studio.default_sop && (
        <DefaultSopReferenceDialog
          defaultSop={studio.default_sop}
          draftPrompt={draftPrompt}
          onClose={() => setShowDefaultSop(false)}
          onApplyDefaultSop={requestApplyDefaultSop}
        />
      )}
    </div>
  )
}
