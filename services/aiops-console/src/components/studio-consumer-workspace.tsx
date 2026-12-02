import type {
  ConfirmDialogState,
  ConsumerStatus,
  KnowledgeLibrary,
  PreviewPayload,
  StudioAppItem,
} from './studio-types'
import { useCallback, useEffect, useRef, useState } from 'react'
import { entryLabels, manage } from '../lib/manage'
import { ShortcutsEditor } from './aiops-shortcuts-editor'
import { LiquidGlassSurface } from './liquid-glass'
import { VersionActionsMenu } from './studio-entry-cards'
import {
  extractPreviewSummary,
  formatEnvBadge,
  formatPreviewFailure,
  TERMINAL_PREVIEW_STATUSES,
} from './studio-types'
import { Button } from './ui/button'
import { Checkbox } from './ui/checkbox'
import { Input } from './ui/input'
import { Textarea } from './ui/textarea'

export function ConsumerStudioWorkspace({
  app,
  onRequestConfirm,
  onAppUpdated,
}: {
  app: StudioAppItem
  onRequestConfirm: (state: ConfirmDialogState) => void
  onAppUpdated: (patch: Partial<StudioAppItem> & { app_id: string }) => void
}) {
  const [status, setStatus] = useState<ConsumerStatus | null>(null)
  const [libraries, setLibraries] = useState<KnowledgeLibrary[]>([])
  const [loadingKb, setLoadingKb] = useState(true)
  const [kbBusy, setKbBusy] = useState(false)
  const [kbMessage, setKbMessage] = useState('')
  const [versionBusy, setVersionBusy] = useState(false)
  const [versionMessage, setVersionMessage] = useState('')

  const [canvasError, setCanvasError] = useState('')
  async function openWorkflowCanvas() {
    setCanvasError('')
    try {
      if (app.workspace_id) await manage('workspace', { workspace_id: app.workspace_id })
      window.location.assign('/app/' + encodeURIComponent(app.app_id) + '/workflow')
    } catch (error) {
      setCanvasError(error instanceof Error ? error.message : '切换画布工作区失败')
    }
  }

  // Consumer draft preview state (trial / trial-result / trial-cancel)
  const [question, setQuestion] = useState('')
  const [orderNo, setOrderNo] = useState('')
  const [trialId, setTrialId] = useState('')
  const [trialBusy, setTrialBusy] = useState(false)
  const [trialResultText, setTrialResultText] = useState('')
  const activeTrialRef = useRef('')

  useEffect(() => {
    activeTrialRef.current = trialId
  }, [trialId])

  useEffect(
    () => () => {
      if (activeTrialRef.current) {
        void manage('trial-cancel', {
          app_id: app.app_id,
          trial_id: activeTrialRef.current,
        }).catch(() => {})
      }
    },
    [app.app_id],
  )

  const loadConsumerState = useCallback(async () => {
    setLoadingKb(true)
    try {
      const [stRes, kbRes] = await Promise.all([
        manage('status', { app_id: app.app_id }).catch(() => null),
        manage('knowledge', { app_id: app.app_id }),
      ])
      if (stRes && typeof stRes === 'object') {
        const st = stRes as ConsumerStatus
        setStatus(st)
        const patch: Partial<StudioAppItem> & { app_id: string } = {
          app_id: app.app_id,
          published: Boolean(st.published),
          version_no: st.version_no ?? null,
        }
        if (typeof st.route_revision === 'number') patch.route_revision = st.route_revision
        if (st.channel !== undefined) patch.channel = st.channel
        if (st.channel_note !== undefined) patch.channel_note = st.channel_note
        if (st.model) patch.model = st.model
        onAppUpdated(patch)
      }
      const list = (kbRes as { libraries?: KnowledgeLibrary[] })?.libraries
      setLibraries(Array.isArray(list) ? list : [])
    } catch (e) {
      setKbMessage(e instanceof Error ? e.message : '读取客户端知识库列表失败')
    } finally {
      setLoadingKb(false)
    }
  }, [app.app_id, onAppUpdated])

  useEffect(() => {
    void loadConsumerState()
  }, [loadConsumerState])

  useEffect(() => {
    if (!trialId) return
    let active = true
    let timer: ReturnType<typeof setTimeout>
    const poll = async () => {
      try {
        const res = (await manage('trial-result', {
          app_id: app.app_id,
          trial_id: trialId,
        })) as PreviewPayload
        if (!active) return
        const st = String(res.status || '')
        if (TERMINAL_PREVIEW_STATUSES.has(st)) {
          setTrialResultText(
            extractPreviewSummary(res) ||
              (st === 'cancelled'
                ? '预览已停止'
                : formatPreviewFailure(res)),
          )
          setTrialId('')
        } else {
          timer = setTimeout(poll, 1000)
        }
      } catch (e) {
        if (!active) return
        setTrialResultText(e instanceof Error ? e.message : '预览结果暂时不可读')
        timer = setTimeout(poll, 3000)
      }
    }
    void poll()
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [trialId, app.app_id])

  const remoteManaged = status?.remote_managed ?? app.remote_managed
  const published = status?.published ?? app.published
  const versionNo = status?.version_no ?? app.version_no
  const routeRevision = status?.route_revision ?? app.route_revision
  const channel = status?.channel ?? app.channel
  const channelNote = status?.channel_note ?? app.channel_note
  const model = status?.model || app.model
  const envBadge = formatEnvBadge(
    status?.environment_name || app.environment_name,
    status?.environment || app.environment,
    status?.tenant_name || app.tenant_name,
  )
  const targetLabel = envBadge ? `${envBadge} · ${entryLabels.consumer}` : entryLabels.consumer

  const toggleKnowledgeAccess = async (kbId: string, allowed: boolean) => {
    setKbBusy(true)
    setKbMessage('')
    try {
      await manage('knowledge-access', {
        app_id: app.app_id,
        knowledge_base_id: kbId,
        allowed,
      })
      setLibraries((prev) => prev.map((row) => (row.id === kbId ? { ...row, allowed } : row)))
      setKbMessage(
        allowed ? '已允许客户端使用该知识库；如需选用请前往工作流画布保存并发布' : '已停止客户端使用该知识库',
      )
    } catch (e) {
      setKbMessage(e instanceof Error ? e.message : '知识授权未保存')
    } finally {
      setKbBusy(false)
    }
  }

  const startConsumerTrial = async () => {
    if (!question.trim()) return
    setTrialBusy(true)
    setTrialResultText('正在准备客户端客服预览…')
    try {
      const res = (await manage('trial', {
        app_id: app.app_id,
        question: question.trim(),
        order_no: orderNo.trim(),
      })) as PreviewPayload
      if (!res.trial_id) throw new Error('预览未能开始')
      setTrialId(res.trial_id)
      setTrialResultText('预览进行中…')
    } catch (e) {
      setTrialResultText(e instanceof Error ? e.message : '预览未能开始')
    } finally {
      setTrialBusy(false)
    }
  }

  const cancelConsumerTrial = async () => {
    if (!trialId) return
    setTrialBusy(true)
    try {
      await manage('trial-cancel', { app_id: app.app_id, trial_id: trialId })
      setTrialId('')
      setTrialResultText('预览已停止')
    } catch (e) {
      setTrialResultText(e instanceof Error ? e.message : '停止预览失败，请重试')
    } finally {
      setTrialBusy(false)
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <LiquidGlassSurface
        as="section"
        variant="elevated"
        aria-label="客户端客服状态与发布栏"
        data-aiops-studio-entry="consumer"
        data-aiops-app={app.app_id}
        data-aiops-environment={app.environment}
        className="flex flex-col gap-3 rounded-2xl p-5"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              {envBadge && (
                <span
                  data-aiops-env-badge="true"
                  className={
                    remoteManaged
                      ? 'inline-flex items-center rounded-full border border-state-warning-active/40 bg-components-badge-bg-orange-soft px-2.5 py-0.5 system-xs-medium text-text-warning'
                      : 'inline-flex items-center rounded-full border border-divider-subtle bg-background-section-burn px-2.5 py-0.5 system-xs-medium text-text-secondary'
                  }
                >
                  {remoteManaged ? `远端生产 · ${envBadge}` : envBadge}
                </span>
              )}
              <h2 className="system-lg-semibold text-text-primary">
                {app.agent_name || `${app.tenant_name || app.tenant_id} · 客户端客服`}
              </h2>
              <span
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                  channel === 'connected'
                    ? 'bg-components-badge-bg-green-soft text-text-success'
                    : 'bg-components-badge-bg-orange-soft text-text-warning'
                }`}
              >
                {channel === 'connected' ? '渠道已接入' : channelNote || 'AI 已准备，渠道待接入'}
              </span>
            </div>
            <p className="system-xs-regular text-text-tertiary">
              {model || '平台默认模型'} · {published && versionNo ? `正式 V${versionNo}` : '尚未发布'} ·
              修订 #{routeRevision}
            </p>
            {!published && status?.live_app_id && (
              <p className="system-xs-medium text-text-warning">
                当前客户端仍使用另一应用的正式 V{status.live_version_no}；发布成功后才切换到本应用。
              </p>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={openWorkflowCanvas}
              className="inline-flex h-7 shrink-0 items-center justify-center gap-1.5 rounded-full border border-divider-accent bg-state-accent-hover px-3 text-[12px] font-medium text-text-accent transition-opacity hover:opacity-90"
            >
              <span aria-hidden="true" className="i-ri-flow-chart size-3.5" />
              打开工作流画布
            </button>
            {canvasError && <span role="alert" className="system-xs-medium text-text-destructive">{canvasError}</span>}
            <VersionActionsMenu
              appId={app.app_id}
              revision={routeRevision}
              published={published}
              remoteManaged={remoteManaged}
              targetLabel={targetLabel}
              busy={versionBusy}
              onBusyChange={setVersionBusy}
              onMessage={setVersionMessage}
              onChanged={loadConsumerState}
              onRequestConfirm={onRequestConfirm}
            />
          </div>
        </div>

        {versionMessage && (
          <p role="status" className="border-t border-divider-subtle pt-2.5 system-xs-medium text-text-secondary">
            {versionMessage}
          </p>
        )}
      </LiquidGlassSurface>

      <div className="grid gap-4 xl:grid-cols-2 xl:items-start">
        <div className="grid min-w-0 gap-4">
          <LiquidGlassSurface variant="card" className="flex flex-col gap-3 rounded-2xl p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="system-md-semibold text-text-primary">租户知识库对客授权</h3>
                <p className="system-xs-regular text-text-tertiary">
                  关闭会立即停止客户端检索该库；如需调整客服提示词或应用选库，请点击上方「打开工作流画布」。
                </p>
              </div>
              <Button
                variant="secondary"
                size="small"
                disabled={loadingKb || kbBusy}
                onClick={() => void loadConsumerState()}
              >
                刷新列表
              </Button>
            </div>

            {loadingKb ? (
              <p role="status" className="system-sm-regular text-text-tertiary">
                正在读取知识库授权…
              </p>
            ) : !libraries.length ? (
              <p className="system-sm-regular text-text-tertiary">当前客户暂无知识库</p>
            ) : (
              <div className="flex flex-col gap-2">
                {libraries.map((row) => (
                  <label
                    key={row.id}
                    className="flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-divider-regular bg-components-panel-bg/80 px-3.5 py-2.5 transition-colors hover:border-divider-deep"
                  >
                    <span className="flex items-center gap-2.5">
                      <Checkbox
                        aria-label={`允许对客：${row.name}`}
                        checked={row.allowed}
                        disabled={kbBusy}
                        onCheckedChange={(checked) => void toggleKnowledgeAccess(row.id, checked)}
                      />
                      <span className="system-sm-medium text-text-primary">{row.name}</span>
                    </span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                        row.allowed
                          ? 'bg-components-badge-bg-green-soft text-text-success'
                          : 'bg-components-badge-bg-gray-soft text-text-tertiary'
                      }`}
                    >
                      {row.allowed ? '已允许对客' : '未授权'}
                    </span>
                  </label>
                ))}
              </div>
            )}

            {kbMessage && (
              <p role="status" aria-label="知识授权结果" className="system-xs-medium text-text-secondary">
                {kbMessage}
              </p>
            )}
          </LiquidGlassSurface>
          <LiquidGlassSurface className="rounded-2xl p-5">
            <ShortcutsEditor key={app.app_id} appId={app.app_id} />
          </LiquidGlassSurface>
        </div>

        <LiquidGlassSurface variant="elevated" className="flex flex-col gap-3 rounded-2xl p-5">
          <div>
            <h3 className="system-md-semibold text-text-primary">客户端客服预览</h3>
            <p className="system-xs-regular text-text-tertiary">
              使用当前草稿或正式版本验证客服问答与知识检索效果
            </p>
          </div>

          {remoteManaged ? (
            <div
              role="status"
              aria-label="客服预览结果"
              className="rounded-xl border border-divider-subtle bg-background-section-burn/55 p-3.5 system-sm-regular text-text-secondary"
            >
              跨环境管理模式：支持管理知识库授权及撤回/恢复至 {envBadge || app.environment}{' '}
              生产；带真实业务订单的预览验证请在该业务环境内或「环境与租户 → 验证」中执行。
            </div>
          ) : (
            <>
              <div className="flex flex-col gap-1">
                <label htmlFor="consumer-preview-question" className="system-xs-medium text-text-secondary">
                  问题
                </label>
                <Textarea
                  id="consumer-preview-question"
                  aria-label="客服预览问题"
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  disabled={trialBusy || !!trialId}
                  maxLength={4000}
                  rows={3}
                  placeholder="输入客户常见咨询问题…"
                />
              </div>
              <div className="flex flex-col gap-1">
                <label htmlFor="consumer-preview-order" className="system-xs-medium text-text-secondary">
                  订单号（查单时填写）
                </label>
                <Input
                  id="consumer-preview-order"
                  aria-label="客服预览订单号"
                  value={orderNo}
                  onChange={(e) => setOrderNo(e.target.value)}
                  disabled={trialBusy || !!trialId}
                  maxLength={64}
                />
              </div>
              <div>
                <Button
                  variant={trialId ? 'secondary' : 'primary'}
                  tone={trialId ? 'destructive' : 'default'}
                  size="small"
                  className="rounded-full!"
                  disabled={trialBusy || (!trialId && !question.trim())}
                  onClick={() => void (trialId ? cancelConsumerTrial() : startConsumerTrial())}
                >
                  {trialId ? '停止预览' : '开始预览'}
                </Button>
              </div>
              <div
                role="status"
                aria-label="客服预览结果"
                className="min-h-28 max-h-72 overflow-y-auto rounded-xl border border-divider-subtle bg-background-section-burn/55 p-3 system-sm-regular whitespace-pre-wrap text-text-secondary"
              >
                {trialResultText || '输入问题后点击「开始预览」查看客户端客服回复。'}
              </div>
            </>
          )}
        </LiquidGlassSurface>
      </div>
    </div>
  )
}
