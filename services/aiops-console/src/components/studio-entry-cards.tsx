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
      className={`flex w-full cursor-pointer flex-col items-start gap-1.5 rounded-xl border p-2.5 text-left transition-all ${
        selected
          ? 'border-state-accent-solid bg-state-accent-hover/80 shadow-xs'
          : 'border-divider-regular bg-components-panel-bg/85 hover:border-state-accent-solid/50 hover:bg-components-panel-bg'
      }`}
    >
      <div className="flex w-full items-center justify-between gap-1">
        <span className="inline-flex items-center gap-1 system-xs-semibold text-text-primary">
          <span
            aria-hidden="true"
            className={
              isOperator
                ? 'i-ri-shield-star-line size-3.5 text-text-accent'
                : 'i-ri-customer-service-2-line size-3.5 text-text-success'
            }
          />
          {entryLabels[app.entry]}
        </span>
        <StatusDot status={statusDot} size="small" />
      </div>
      {showIdentity && (
        <span className="w-full truncate font-mono text-[10px] text-text-tertiary" title={app.app_id}>
          {app.agent_name || app.app_id}
        </span>
      )}
      <div className="flex flex-wrap items-center gap-1">
        <span
          className={`rounded-md px-1.5 py-0.5 text-[11px] font-medium tabular-nums ${
            app.published
              ? 'bg-components-badge-bg-green-soft text-text-success'
              : 'bg-components-badge-bg-orange-soft text-text-warning'
          }`}
        >
          {app.published && app.version_no ? `正式 V${app.version_no}` : '尚未发布'}
        </span>
        {app.native_managed && (
          <span className="rounded-md bg-components-badge-bg-blue-light-soft px-1.5 py-0.5 text-[10px] font-medium text-text-accent">
            原生
          </span>
        )}
      </div>
      {!isOperator && (
        <span
          className={`truncate text-[11px] ${
            app.channel === 'connected' ? 'text-text-success' : 'text-text-warning'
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
          className="inline-flex h-7 shrink-0 cursor-pointer items-center justify-center gap-1.5 rounded-full border border-divider-deep bg-components-button-secondary-bg px-3 text-[12px] font-medium text-components-button-secondary-text transition-colors hover:bg-components-button-secondary-bg-hover"
        >
          <span aria-hidden="true" className="i-ri-history-line size-3.5" />
          版本操作
        </PopoverTrigger>
        <PopoverContent className="right-0 left-auto w-60 p-3">
          <div className="flex flex-col gap-2">
            <Button
              variant="secondary"
              tone="destructive"
              size="small"
              disabled={busy || !published}
              onClick={() => requestChange()}
            >
              撤回当前正式版本
            </Button>
            <Button variant="secondary" size="small" disabled={busy} onClick={() => void loadHistory()}>
              查看历史
            </Button>
            {versionsLoaded && !versions.length ? (
              <p className="text-center system-xs-regular text-text-tertiary">暂无可恢复的历史版本</p>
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
                  variant="secondary-accent"
                  size="small"
                  disabled={busy || !selectedVersion}
                  onClick={() => requestChange(Number(selectedVersion))}
                >
                  恢复所选版本
                </Button>
              </>
            )}
          </div>
        </PopoverContent>
      </Popover>
    </div>
  )
}
