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
import { VersionActionsMenu } from './studio-entry-cards'
import {
  extractPreviewSummary,
  formatEnvBadge,
  formatPreviewFailure,
  TERMINAL_PREVIEW_STATUSES,
} from './studio-types'
import { Button } from './ui/button'
import { Checkbox } from './ui/checkbox'
import { Chip } from './ui/chip'
import { Input } from './ui/input'
import { Surface } from './ui/surface'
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

  const allowedLibraryCount = libraries.filter((row) => row.allowed).length

  return (
    <div className="flex flex-col gap-5">
      <Surface
        as="section"
        variant="lowest"
        radius="2xl"
        aria-label="客户端客服状态与发布栏"
        data-aiops-studio-entry="consumer"
        data-aiops-app={app.app_id}
        data-aiops-environment={app.environment}
        className="flex flex-col gap-3 border border-md-outline-variant/60 px-6 py-5 shadow-md-1"
      >
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 flex-1 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="md-title-large text-md-on-surface">
                {app.agent_name || `${app.tenant_name || app.tenant_id} · 客户端客服`}
              </h2>
              {envBadge && (
                <Chip
                  data-aiops-env-badge="true"
                  tone={remoteManaged ? 'warning' : 'neutral'}
                  variant="tonal"
                  size="sm"
                  dot={remoteManaged}
                >
                  {remoteManaged ? `远端生产 · ${envBadge}` : envBadge}
                </Chip>
              )}
              <Chip
                tone={channel === 'connected' ? 'success' : 'warning'}
                variant="tonal"
                size="sm"
                dot
              >
                {channel === 'connected' ? '渠道已接入' : channelNote || 'AI 已准备，渠道待接入'}
              </Chip>
              <Chip
                tone={published && versionNo ? 'success' : 'neutral'}
                variant="tonal"
                size="sm"
              >
                {published && versionNo ? `正式 V${versionNo}` : '尚未发布'}
              </Chip>
            </div>
            <p className="md-body-small text-md-on-surface-variant">
              {model || '平台默认模型'} · 修订 #{routeRevision}
            </p>
            {!published && status?.live_app_id && (
              <p className="rounded-[12px] bg-md-warning-container/70 px-3.5 py-2 md-body-small text-md-on-warning-container">
                当前客户端仍使用另一应用的正式 V{status.live_version_no}；发布成功后才切换到本应用。
              </p>
            )}
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <Button variant="tonal" size="small" onClick={openWorkflowCanvas}>
              <span aria-hidden="true" className="i-ri-flow-chart size-4" />
              打开工作流画布
            </Button>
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

        {canvasError && (
          <p
            role="alert"
            className="rounded-[12px] bg-md-error-container px-3.5 py-2 md-body-small font-medium text-md-on-error-container"
          >
            {canvasError}
          </p>
        )}

        {versionMessage && (
          <p
            role="status"
            className="rounded-[12px] bg-md-surface-container-low px-3.5 py-2 md-body-small text-md-on-surface-variant"
          >
            {versionMessage}
          </p>
        )}
      </Surface>

      <div className="grid gap-5 xl:grid-cols-2 xl:items-stretch">
        <Surface
          variant="lowest"
          radius="2xl"
          className="flex flex-col gap-4 border border-md-outline-variant/60 p-5 shadow-md-1"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 flex-1 space-y-0.5">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="md-title-medium text-md-on-surface">租户知识库对客授权</h3>
                {!loadingKb && libraries.length > 0 && (
                  <Chip tone="neutral" variant="tonal" size="sm" className="tabular-nums">
                    已授权 {allowedLibraryCount} / {libraries.length}
                  </Chip>
                )}
              </div>
              <p className="md-body-small text-md-on-surface-variant">
                关闭会立即停止客户端检索该库；如需调整客服提示词或应用选库，请点击上方「打开工作流画布」。
              </p>
            </div>
            <Button
              variant="outlined"
              size="small"
              className="shrink-0"
              disabled={loadingKb || kbBusy}
              onClick={() => void loadConsumerState()}
            >
              <span aria-hidden="true" className="i-ri-refresh-line size-4" />
              刷新列表
            </Button>
          </div>

          {loadingKb ? (
            <p role="status" className="md-body-medium text-md-on-surface-variant">
              正在读取知识库授权…
            </p>
          ) : !libraries.length ? (
            <div className="flex flex-1 items-center justify-center rounded-[16px] bg-md-surface-container-low p-6 text-center">
              <p className="md-body-medium text-md-on-surface-variant">当前客户暂无知识库</p>
            </div>
          ) : (
            <div className="flex flex-col gap-2.5">
              {libraries.map((row) => (
                <label
                  key={row.id}
                  className={[
                    'flex cursor-pointer items-center justify-between gap-3 rounded-[14px] border px-4 py-3 transition-colors',
                    row.allowed
                      ? 'border-md-success/40 bg-md-success-container/20'
                      : 'border-md-outline-variant/70 bg-md-surface-container-low/60 hover:border-md-outline',
                  ].join(' ')}
                >
                  <span className="flex min-w-0 items-center gap-3">
                    <Checkbox
                      aria-label={`允许对客：${row.name}`}
                      checked={row.allowed}
                      disabled={kbBusy}
                      onCheckedChange={(checked) => void toggleKnowledgeAccess(row.id, checked)}
                    />
                    <span className="truncate md-body-medium font-medium text-md-on-surface">
                      {row.name}
                    </span>
                  </span>
                  <Chip
                    tone={row.allowed ? 'success' : 'neutral'}
                    variant="tonal"
                    size="sm"
                    dot={row.allowed}
                  >
                    {row.allowed ? '已允许对客' : '未授权'}
                  </Chip>
                </label>
              ))}
            </div>
          )}

          {kbMessage && (
            <p
              role="status"
              aria-label="知识授权结果"
              className="rounded-[12px] bg-md-surface-container-low px-3.5 py-2 md-body-small text-md-on-surface-variant"
            >
              {kbMessage}
            </p>
          )}
        </Surface>

        <Surface
          as="section"
          variant="lowest"
          radius="2xl"
          aria-label="客户端客服预览"
          className="flex flex-col gap-4 border border-md-outline-variant/60 p-5 shadow-md-1"
        >
          <div className="flex items-center gap-3">
            <span
              aria-hidden="true"
              className="flex size-9 shrink-0 items-center justify-center rounded-[12px] bg-md-tertiary-container text-md-on-tertiary-container"
            >
              <span className="i-ri-customer-service-2-line size-5" />
            </span>
            <div className="min-w-0">
              <h3 className="md-title-medium text-md-on-surface">客户端客服预览</h3>
              <p className="md-body-small text-md-on-surface-variant">
                使用当前草稿或正式版本验证客服问答与知识检索效果
              </p>
            </div>
          </div>

          {remoteManaged ? (
            <div
              role="status"
              aria-label="客服预览结果"
              className="rounded-[16px] bg-md-surface-container-low p-4 md-body-medium text-md-on-surface-variant"
            >
              跨环境管理模式：支持管理知识库授权及撤回/恢复至 {envBadge || app.environment}{' '}
              生产；带真实业务订单的预览验证请在该业务环境内或「环境与租户 → 验证」中执行。
            </div>
          ) : (
            <>
              <div
                role="status"
                aria-label="客服预览结果"
                className="min-h-[168px] max-h-72 flex-1 overflow-y-auto rounded-[16px] bg-md-surface-container-low p-4 md-body-medium whitespace-pre-wrap text-md-on-surface"
              >
                {trialResultText || (
                  <span className="md-body-small text-md-on-surface-variant">
                    输入问题后点击「开始预览」查看客户端客服回复。
                  </span>
                )}
              </div>

              <div className="flex flex-col gap-3 border-t border-md-outline-variant/50 pt-4">
                <div className="flex flex-col gap-1.5">
                  <label
                    htmlFor="consumer-preview-order"
                    className="md-label-medium text-md-on-surface-variant"
                  >
                    订单号（查单时填写）
                  </label>
                  <Input
                    id="consumer-preview-order"
                    aria-label="客服预览订单号"
                    value={orderNo}
                    onChange={(e) => setOrderNo(e.target.value)}
                    disabled={trialBusy || !!trialId}
                    maxLength={64}
                    placeholder="可选，查单咨询时填写订单号"
                  />
                </div>
                <div className="flex flex-col gap-1.5">
                  <label
                    htmlFor="consumer-preview-question"
                    className="md-label-medium text-md-on-surface-variant"
                  >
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
                <div className="flex items-center gap-2">
                  <Button
                    variant="filled"
                    tone={trialId ? 'destructive' : 'default'}
                    size="medium"
                    disabled={trialBusy || (!trialId && !question.trim())}
                    onClick={() => void (trialId ? cancelConsumerTrial() : startConsumerTrial())}
                  >
                    <span
                      aria-hidden="true"
                      className={
                        trialId ? 'i-ri-stop-circle-line size-4' : 'i-ri-send-plane-line size-4'
                      }
                    />
                    {trialId ? '停止预览' : '开始预览'}
                  </Button>
                </div>
              </div>
            </>
          )}
        </Surface>
      </div>

      <Surface
        variant="lowest"
        radius="2xl"
        className="border border-md-outline-variant/60 p-5 shadow-md-1"
      >
        <ShortcutsEditor key={app.app_id} appId={app.app_id} />
      </Surface>
    </div>
  )
}
