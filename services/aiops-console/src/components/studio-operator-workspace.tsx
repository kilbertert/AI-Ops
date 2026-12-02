import type {
  ConfirmDialogState,
  OperatorStudioDetail,
  PreviewPayload,
  StudioAppItem,
} from './studio-types'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { entryLabels, manage } from '../lib/manage'
import OperatorRunLogs, { operatorReasonLabel, operatorToolName } from './aiops-operator-run-logs'
import { ShortcutsEditor } from './aiops-shortcuts-editor'
import { LiquidGlassSurface } from './liquid-glass'
import { VersionActionsMenu } from './studio-entry-cards'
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
import { Input } from './ui/input'
import { StatusDot } from './ui/status-dot'
import { Textarea } from './ui/textarea'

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
      <LiquidGlassSurface variant="elevated" className="rounded-2xl p-6">
        <p role="status" className="system-sm-regular text-text-secondary">
          正在读取管家工作台配置…
        </p>
      </LiquidGlassSurface>
    )
  }

  if (loadError && !studio) {
    return (
      <LiquidGlassSurface variant="elevated" className="flex flex-col gap-3 rounded-2xl p-6">
        <p role="alert" className="system-sm-medium text-text-destructive">
          {loadError}
        </p>
        <div>
          <Button variant="secondary" size="small" onClick={() => void loadStudio()}>
            重试加载
          </Button>
        </div>
      </LiquidGlassSurface>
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

  const toggleTool = (toolName: string, checked: boolean) => {
    setDraftTools((prev) => {
      if (checked) return prev.includes(toolName) ? prev : [...prev, toolName]
      return prev.filter((item) => item !== toolName)
    })
  }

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

  return (
    <div className="flex flex-col gap-4">
      <LiquidGlassSurface
        as="section"
        variant="elevated"
        aria-label="管家端状态与发布栏"
        data-aiops-studio-entry="operator"
        data-aiops-app={studio.app_id}
        data-aiops-environment={studio.environment}
        className="flex flex-col gap-3 rounded-2xl p-5"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              {envBadge && (
                <span
                  data-aiops-env-badge="true"
                  className={
                    studio.remote_managed
                      ? 'inline-flex items-center rounded-full border border-state-warning-active/40 bg-components-badge-bg-orange-soft px-2.5 py-0.5 system-xs-medium text-text-warning'
                      : 'inline-flex items-center rounded-full border border-divider-subtle bg-background-section-burn px-2.5 py-0.5 system-xs-medium text-text-secondary'
                  }
                >
                  {studio.remote_managed ? `远端生产 · ${envBadge}` : envBadge}
                </span>
              )}
              <h2 className="system-lg-semibold text-text-primary">
                {app?.agent_name || `${studio.tenant_name || studio.tenant_id} · 管家`}
              </h2>
              {studio.native_managed && (
                <span className="rounded-full bg-components-badge-bg-blue-light-soft px-2 py-0.5 text-[11px] font-medium text-text-accent">
                  原生工作台托管
                </span>
              )}
              {dirty && (
                <span
                  role="status"
                  data-aiops-dirty="true"
                  className="inline-flex items-center gap-1 rounded-full border border-state-warning-active/50 bg-components-badge-bg-orange-soft px-2.5 py-0.5 system-xs-medium text-text-warning"
                >
                  <StatusDot status="warning" size="small" />
                  有未发布修改
                </span>
              )}
            </div>
            <p className="system-xs-regular text-text-tertiary">
              {studio.model || '平台默认模型'} ·{' '}
              {studio.model_options?.max_tokens
                ? `${studio.model_options.max_tokens} token`
                : '输出上限：模型默认'}{' '}
              · {studio.published && studio.version_no ? `正式 V${studio.version_no}` : '尚未发布'} ·
              修订 #{studio.route_revision}
              {studio.readiness_reason ? ` · ${studio.readiness_reason}` : ''}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {dirty && (
              <Button
                variant="ghost"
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
              variant="primary"
              size="small"
              className="rounded-full!"
              disabled={busy || promptEmpty || promptTooLong}
              onClick={requestPublish}
            >
              <span aria-hidden="true" className="i-ri-rocket-2-line size-3.5" />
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

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-divider-subtle pt-3">
          <div role="tablist" aria-label="管家工作台视图" className="flex items-center gap-1.5">
            {([['studio', '编排与预览'], ['logs', '运行日志与步骤追踪'], ['shortcuts', '快捷指令']] as const).map(([key, label]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={subTab === key}
                onClick={() => setSubTab(key)}
                className={`cursor-pointer rounded-full px-3.5 py-1.5 system-xs-semibold transition-colors ${
                  subTab === key
                    ? 'bg-state-accent-hover text-text-accent'
                    : 'text-text-secondary hover:bg-components-panel-on-panel-item-bg-hover hover:text-text-primary'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          {statusMessage && (
            <span role="status" className="system-xs-medium text-text-secondary">
              {statusMessage}
            </span>
          )}
        </div>
      </LiquidGlassSurface>

      {subTab === 'shortcuts' ? (
        <LiquidGlassSurface className="rounded-2xl p-5">
          <ShortcutsEditor key={studio.app_id} appId={studio.app_id} disabled={busy} />
        </LiquidGlassSurface>
      ) : subTab === 'logs' ? (
        <OperatorRunLogs
          appId={studio.app_id}
          embedded
          toolTitles={toolTitleMap}
          platformView={platformView}
          tenantId={studio.tenant_id || app?.tenant_id}
          tenantName={studio.tenant_name || app?.tenant_name}
          environmentName={studio.environment_name || app?.environment_name || studio.environment || app?.environment}
        />
      ) : (
        <div className="grid gap-4 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)] xl:items-start">
          <div className="flex flex-col gap-4">
            <LiquidGlassSurface variant="card" className="flex flex-col gap-3 rounded-2xl p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="system-md-semibold text-text-primary">管家 SOP 系统提示词</h3>
                  <p className="system-xs-regular text-text-tertiary">
                    编辑后可先在右侧使用当前草稿试运行预览，确认无误再一键发布冻结至生产节点清单。
                  </p>
                </div>
                <span
                  className={`font-mono text-xs tabular-nums ${
                    promptTooLong ? 'text-text-destructive' : 'text-text-tertiary'
                  }`}
                >
                  {draftPrompt.length} / {MAX_PROMPT_LENGTH}
                </span>
              </div>
              <Textarea
                aria-label="管家 SOP 系统提示词"
                value={draftPrompt}
                onChange={(e) => setDraftPrompt(e.target.value)}
                rows={12}
                placeholder="输入管家诊断 SOP 与回答边界规则…"
                className="font-mono text-[13px] leading-relaxed"
              />
              {promptEmpty && (
                <p role="alert" className="system-xs-medium text-text-warning">
                  系统提示词不能为空，请填写后再预览或发布。
                </p>
              )}
              {promptTooLong && (
                <p role="alert" className="system-xs-medium text-text-destructive">
                  系统提示词已超过 {MAX_PROMPT_LENGTH} 字符上限，请精简后再保存发布。
                </p>
              )}
            </LiquidGlassSurface>

            <LiquidGlassSurface variant="card" className="flex flex-col gap-3 rounded-2xl p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="system-md-semibold text-text-primary">受控只读诊断工具</h3>
                  <p className="system-xs-regular text-text-tertiary">
                    来源为服务端权威工具声明，所有工具均在受控只读权限边界内运行。
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <span className="system-xs-medium text-text-secondary tabular-nums">
                    已启用 {draftTools.length} / {studio.available_tools.length}
                  </span>
                  <Button
                    variant="ghost"
                    size="small"
                    disabled={busy || !studio.available_tools.length}
                    onClick={() => setDraftTools(studio.available_tools.map((t) => t.name))}
                  >
                    全选
                  </Button>
                </div>
              </div>

              {!studio.available_tools.length ? (
                <p className="system-sm-regular text-text-tertiary">暂无可用工具声明</p>
              ) : (
                <div className="grid gap-2.5 sm:grid-cols-2">
                  {studio.available_tools.map((tool) => {
                    const checked = draftTools.includes(tool.name)
                    const title = tool.title || operatorToolName(tool.name)
                    return (
                      <label
                        key={tool.name}
                        className={`flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 transition-colors ${
                          checked
                            ? 'border-divider-accent bg-state-accent-hover/40'
                            : 'border-divider-regular bg-components-panel-bg/80 hover:border-divider-deep'
                        }`}
                      >
                        <Checkbox
                          aria-label={`启用工具：${title}`}
                          checked={checked}
                          disabled={busy}
                          onCheckedChange={(val) => toggleTool(tool.name, val)}
                          className="mt-0.5"
                        />
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="system-sm-semibold text-text-primary">{title}</span>
                            {tool.category && (
                              <span className="rounded bg-background-section-burn px-1.5 py-0.5 text-[10px] font-medium text-text-tertiary">
                                {tool.category}
                              </span>
                            )}
                          </div>
                          <div className="truncate font-mono text-[11px] text-text-tertiary">
                            {tool.name}
                          </div>
                          {tool.description && (
                            <p className="line-clamp-2 text-[11px] leading-4 text-text-secondary">
                              {tool.description}
                            </p>
                          )}
                        </div>
                      </label>
                    )
                  })}
                </div>
              )}
            </LiquidGlassSurface>
          </div>

          <LiquidGlassSurface
            as="section"
            variant="elevated"
            aria-label="管家原生预览"
            className="flex flex-col gap-3 rounded-2xl p-5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span
                  aria-hidden="true"
                  className="aiops-glass-pill flex size-8 items-center justify-center rounded-xl text-text-accent"
                >
                  <span className="i-ri-play-circle-line size-4" />
                </span>
                <div>
                  <h3 className="system-md-semibold text-text-primary">原生管家预览</h3>
                  <p className="system-xs-regular text-text-tertiary">
                    直接使用当前草稿 SOP 与已选工具发起只读试运行
                  </p>
                </div>
              </div>
              {conversationId && (
                <Button
                  variant="ghost"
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
                  新对话
                </Button>
              )}
            </div>

            <div className="flex flex-col gap-1">
              <label htmlFor="operator-preview-question" className="system-xs-medium text-text-secondary">
                测试问题
              </label>
              <Textarea
                id="operator-preview-question"
                aria-label="管家预览问题"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                disabled={previewBusy || !!trialId}
                maxLength={4000}
                rows={4}
                placeholder="例如：帮我核对这笔充电订单的电费与服务费明细，看看有没有异常跳停"
              />
            </div>

            <div className="flex flex-col gap-1">
              <label htmlFor="operator-preview-order" className="system-xs-medium text-text-secondary">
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

            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant={trialId ? 'secondary' : 'primary'}
                tone={trialId ? 'destructive' : 'default'}
                size="medium"
                className="rounded-full!"
                disabled={
                  previewBusy || (!trialId && (!question.trim() || promptEmpty || promptTooLong))
                }
                onClick={() => void (trialId ? cancelPreview() : startPreview())}
              >
                <span
                  aria-hidden="true"
                  className={trialId ? 'i-ri-stop-circle-line size-4' : 'i-ri-send-plane-line size-4'}
                />
                {trialId ? '停止预览' : previewBusy ? '提交中…' : '开始预览'}
              </Button>
              {trialId && (
                <span role="status" className="inline-flex items-center gap-1.5 system-xs-medium text-text-accent">
                  <StatusDot status="normal" size="small" />
                  预览进行中（{operatorReasonLabel(previewStatus || 'running')}）…
                </span>
              )}
            </div>

            {previewError && (
              <div
                role="alert"
                className="rounded-xl border border-state-destructive-border bg-state-destructive-hover/85 p-3 system-sm-medium text-text-destructive"
              >
                {previewError}
              </div>
            )}

            <div
              role="status"
              aria-label="管家预览结果"
              className="flex min-h-36 flex-col gap-3 rounded-xl border border-divider-subtle bg-background-section-burn/55 p-3.5 system-sm-regular text-text-primary"
            >
              {previewSummary ? (
                <>
                  <div className="whitespace-pre-wrap leading-relaxed">{previewSummary}</div>
                  {previewTools.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 border-t border-divider-subtle pt-2.5">
                      <span className="system-xs-medium text-text-tertiary">证据工具：</span>
                      {previewTools.map((tool) => (
                        <span
                          key={tool}
                          className="rounded-md bg-components-badge-bg-blue-light-soft px-2 py-0.5 text-[11px] font-medium text-text-accent"
                        >
                          {operatorToolName(tool, toolTitleMap)}
                        </span>
                      ))}
                    </div>
                  )}
                  {previewLimitations && (
                    <p className="rounded-lg bg-components-panel-bg/80 p-2.5 system-xs-regular text-text-secondary">
                      限制说明：{previewLimitations}
                    </p>
                  )}
                </>
              ) : (
                <p className="system-xs-regular text-text-tertiary">
                  {trialId
                    ? '正在等待只读诊断节点返回预览结果…'
                    : '输入测试问题后点击「开始预览」，将展示本次草稿生成的诊断摘要与证据来源。'}
                </p>
              )}
            </div>

            <div className="flex items-center justify-between text-xs text-text-tertiary">
              <span>完整工具调用耗时与步骤明细可在运行日志中核对</span>
              <button
                type="button"
                onClick={() => setSubTab('logs')}
                className="cursor-pointer font-medium text-text-accent hover:underline"
              >
                查看运行日志 →
              </button>
            </div>
          </LiquidGlassSurface>
        </div>
      )}
    </div>
  )
}
