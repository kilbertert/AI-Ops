import type { ConfirmDialogState, StudioAppItem } from './studio-types'
import { useState } from 'react'
import { entryLabels, manage } from '../lib/manage'
import { Button } from './ui/button'
import { Popover, PopoverContent, PopoverTrigger } from './ui/popover'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectItemIndicator,
  SelectItemText,
  SelectTrigger,
  SelectValue,
} from './ui/select'
import { StatusDot } from './ui/status-dot'

export function AppEntryCard({
  app,
  selected,
  showIdentity = false,
  onSelect,
}: {
  app: StudioAppItem
  selected: boolean
  showIdentity?: boolean
  onSelect: () => void
}) {
  const isOperator = app.entry === 'operator'
  const statusDot = app.published ? 'success' : 'warning'
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onSelect}
      className={`md-state-layer md-focus-ring flex w-full cursor-pointer flex-col items-start gap-2 rounded-[14px] border p-3 text-left transition-colors ${
        selected
          ? 'border-md-primary bg-md-primary-container/70 text-md-on-primary-container ring-1 ring-md-primary/25'
          : 'border-md-outline-variant/60 bg-md-surface-container-low text-md-on-surface hover:bg-md-surface-container'
      }`}
    >
      <div className="flex w-full items-center justify-between gap-1.5">
        <span className="inline-flex min-w-0 items-center gap-1.5 md-label-medium">
          <span
            aria-hidden="true"
            className={`size-3.5 shrink-0 ${
              isOperator ? 'i-ri-shield-star-line' : 'i-ri-customer-service-2-line'
            } ${
              selected
                ? 'text-md-on-primary-container'
                : isOperator
                  ? 'text-md-primary'
                  : 'text-md-success'
            }`}
          />
          <span className="truncate">{entryLabels[app.entry]}</span>
        </span>
        <StatusDot status={statusDot} size="small" />
      </div>
      {showIdentity && (
        <span
          className={`w-full truncate font-mono md-label-small ${
            selected ? 'text-md-on-primary-container/80' : 'text-md-on-surface-variant'
          }`}
          title={app.app_id}
        >
          {app.agent_name || app.app_id}
        </span>
      )}
      <div className="flex flex-wrap items-center gap-1.5">
        <span
          className={`inline-flex items-center rounded-[6px] px-1.5 py-0.5 md-label-small tabular-nums ${
            app.published
              ? 'bg-md-success-container text-md-on-success-container'
              : 'bg-md-warning-container text-md-on-warning-container'
          }`}
        >
          {app.published && app.version_no ? `正式 V${app.version_no}` : '尚未发布'}
        </span>
        {app.native_managed && (
          <span className="inline-flex items-center rounded-[6px] bg-md-tertiary-container px-1.5 py-0.5 md-label-small text-md-on-tertiary-container">
            原生
          </span>
        )}
      </div>
      {!isOperator && (
        <span
          className={`w-full truncate md-label-small ${
            selected
              ? 'text-md-on-primary-container/90'
              : app.channel === 'connected'
                ? 'text-md-success'
                : 'text-md-warning'
          }`}
        >
          {app.channel === 'connected' ? '渠道已接入' : app.channel_note || '渠道待接入'}
        </span>
      )}
    </button>
  )
}

export function VersionActionsMenu({
  appId,
  revision,
  published,
  remoteManaged,
  targetLabel,
  busy,
  onBusyChange,
  onMessage,
  onChanged,
  onRequestConfirm,
}: {
  appId: string
  revision: number
  published: boolean
  remoteManaged: boolean
  targetLabel: string
  busy: boolean
  onBusyChange: (busy: boolean) => void
  onMessage: (msg: string) => void
  onChanged: () => Promise<void>
  onRequestConfirm: (state: ConfirmDialogState) => void
}) {
  const [versions, setVersions] = useState<number[]>([])
  const [versionsLoaded, setVersionsLoaded] = useState(false)
  const [selectedVersion, setSelectedVersion] = useState('')
  const [open, setOpen] = useState(false)

  const executeVersionChange = async (versionNo?: number) => {
    onBusyChange(true)
    onMessage('')
    try {
      await manage('version', {
        app_id: appId,
        revision,
        ...(versionNo ? { version_no: versionNo } : {}),
      })
      await onChanged()
      setOpen(false)
      onMessage(
        versionNo
          ? `历史版本 V${versionNo} 已恢复至 ${targetLabel}`
          : `正式版本已从 ${targetLabel} 撤回`,
      )
    } catch (e) {
      onMessage(e instanceof Error ? e.message : '版本操作未完成')
    } finally {
      onBusyChange(false)
    }
  }

  const requestChange = (versionNo?: number) => {
    if (remoteManaged) {
      setOpen(false)
      onRequestConfirm({
        title: versionNo ? '确认恢复远端生产版本' : '确认撤回远端生产版本',
        description: versionNo
          ? `确认将【${targetLabel}】生产版本恢复为 V${versionNo}？恢复后将立即生效。`
          : `确认撤回【${targetLabel}】当前正式版本？撤回后该端将停止线上服务，需通过恢复历史版本重新上线。`,
        confirmLabel: versionNo ? `确认恢复 V${versionNo}` : '确认撤回',
        action: () => executeVersionChange(versionNo),
      })
      return
    }
    void executeVersionChange(versionNo)
  }

  const loadHistory = async () => {
    try {
      const res = (await manage('versions', { app_id: appId })) as { versions?: number[] }
      const list = Array.isArray(res.versions) ? res.versions : []
      setVersions(list)
      setVersionsLoaded(true)
      if (list.length && !selectedVersion) setSelectedVersion(String(list[0]))
    } catch (e) {
      onMessage(e instanceof Error ? e.message : '读取历史版本失败')
    }
  }

  return (
    <div className="inline-flex shrink-0">
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger
          aria-label="版本操作"
          className="md-state-layer md-focus-ring inline-flex h-8 shrink-0 cursor-pointer items-center justify-center gap-1.5 rounded-full border border-md-outline bg-md-surface-container-lowest px-3.5 md-label-medium text-md-on-surface transition-colors hover:bg-md-surface-container"
        >
          <span aria-hidden="true" className="i-ri-history-line size-4 text-md-on-surface-variant" />
          版本操作
        </PopoverTrigger>
        <PopoverContent placement="bottom-end" className="w-72 p-4">
          <div className="flex flex-col gap-3">
            <div className="flex flex-col gap-2">
              <span className="md-label-medium text-md-on-surface-variant">当前线上版本</span>
              <Button
                variant="outlined"
                tone="destructive"
                size="small"
                className="w-full"
                disabled={busy || !published}
                onClick={() => requestChange()}
              >
                <span aria-hidden="true" className="i-ri-arrow-go-back-line size-3.5" />
                撤回当前正式版本
              </Button>
            </div>

            <div className="flex flex-col gap-2.5 border-t border-md-outline-variant/60 pt-3">
              <div className="flex items-center justify-between gap-2">
                <span className="md-label-medium text-md-on-surface-variant">历史版本恢复</span>
                <Button variant="tonal" size="small" disabled={busy} onClick={() => void loadHistory()}>
                  查看历史
                </Button>
              </div>
              {versionsLoaded && !versions.length ? (
                <p className="rounded-[12px] bg-md-surface-container px-3 py-2.5 text-center md-body-small text-md-on-surface-variant">
                  暂无可恢复的历史版本
                </p>
              ) : (
                <>
                  <Select value={selectedVersion} onValueChange={(v) => setSelectedVersion(v || '')}>
                    <SelectTrigger aria-label="历史版本" size="small">
                      <SelectValue placeholder="选择历史版本" />
                    </SelectTrigger>
                    <SelectContent>
                      {versions.map((v) => (
                        <SelectItem key={v} value={String(v)}>
                          <SelectItemText>V{v}</SelectItemText>
                          <SelectItemIndicator />
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <Button
                    variant="filled"
                    size="small"
                    className="w-full"
                    disabled={busy || !selectedVersion}
                    onClick={() => requestChange(Number(selectedVersion))}
                  >
                    恢复所选版本
                  </Button>
                </>
              )}
            </div>
          </div>
        </PopoverContent>
      </Popover>
    </div>
  )
}
