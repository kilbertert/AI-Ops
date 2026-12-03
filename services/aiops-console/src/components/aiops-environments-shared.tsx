import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Button } from './ui/button'
import { StatusDot } from './ui/status-dot'
import {
  type BadgeTone,
  type Plan,
  type SiteTask,
  badgeToneStyles,
  confirmAction,
  isFullValidationReady,
  isPublishReadyOnboard,
} from './aiops-environments-types'

export function StatusPill({
  tone,
  children,
  dot = true,
  className = '',
}: {
  tone: BadgeTone
  children: ReactNode
  dot?: boolean
  className?: string
}) {
  const style = badgeToneStyles[tone]
  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-0.5 system-xs-medium whitespace-nowrap shadow-2xs ${style.wrap} ${className}`}
    >
      {dot && <StatusDot status={style.dot} size="small" />}
      <span>{children}</span>
    </span>
  )
}

export function CopyableChip({ label, value }: { label?: string; value: string }) {
  const [status, setStatus] = useState<'idle' | 'copied' | 'failed'>('idle')
  const timerRef = useRef<number | null>(null)
  const mountedRef = useRef(true)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      if (timerRef.current !== null) window.clearTimeout(timerRef.current)
    }
  }, [])

  const scheduleReset = () => {
    if (!mountedRef.current) return
    if (timerRef.current !== null) window.clearTimeout(timerRef.current)
    timerRef.current = window.setTimeout(() => {
      timerRef.current = null
      if (mountedRef.current) setStatus('idle')
    }, 1500)
  }

  const copyFallback = (text: string): boolean => {
    const previousFocus = document.activeElement
    try {
      const textarea = document.createElement('textarea')
      textarea.value = text
      textarea.setAttribute('readonly', '')
      textarea.style.position = 'fixed'
      textarea.style.opacity = '0'
      document.body.appendChild(textarea)
      textarea.select()
      const ok = document.execCommand('copy')
      document.body.removeChild(textarea)
      if (previousFocus instanceof HTMLElement) previousFocus.focus()
      return ok
    } catch {
      if (previousFocus instanceof HTMLElement) previousFocus.focus()
      return false
    }
  }

  const copy = () => {
    if (navigator.clipboard?.writeText) {
      void navigator.clipboard
        .writeText(value)
        .then(() => {
          if (!mountedRef.current) return
          setStatus('copied')
          scheduleReset()
        })
        .catch(() => {
          if (!mountedRef.current) return
          setStatus(copyFallback(value) ? 'copied' : 'failed')
          scheduleReset()
        })
      return
    }
    setStatus(copyFallback(value) ? 'copied' : 'failed')
    scheduleReset()
  }

  const text = status === 'copied' ? '已复制' : status === 'failed' ? '失败' : '复制'
  return (
    <span className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-divider-subtle bg-background-section-burn px-2.5 py-1 font-mono text-[11px] text-text-secondary">
      {label && <span className="font-sans text-text-tertiary">{label}</span>}
      <span className="break-all select-all">{value}</span>
      <button
        type="button"
        onClick={copy}
        aria-label={`复制 ${value}`}
        title={status === 'idle' ? `复制 ${value}` : text}
        className={`ml-0.5 inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-md px-1.5 py-0.5 font-sans text-[10px] font-medium transition-colors ${
          status === 'copied'
            ? 'bg-components-badge-bg-green-soft text-text-success'
            : status === 'failed'
              ? 'bg-components-badge-bg-red-soft text-text-destructive'
              : 'text-text-tertiary hover:bg-components-button-ghost-bg-hover hover:text-text-primary'
        }`}
      >
        <span
          aria-hidden="true"
          className={`size-3 ${status === 'copied' ? 'i-ri-check-line' : 'i-ri-file-copy-line'}`}
        />
        <span>{text}</span>
      </button>
    </span>
  )
}

export function CompactProgressSteps({
  draftReady,
  hasValidPlan,
  hasReadyOnboard,
  hasActivated,
}: {
  draftReady: boolean
  hasValidPlan: boolean
  hasReadyOnboard: boolean
  hasActivated: boolean
}) {
  const planDone = hasValidPlan || hasReadyOnboard || hasActivated
  const steps = [
    { num: '1', label: '配置草稿', done: draftReady, active: !draftReady },
    { num: '2', label: '预检计划', done: draftReady && planDone, active: draftReady && !planDone },
    {
      num: '3',
      label: '一键开通',
      done: draftReady && (hasReadyOnboard || hasActivated),
      active: draftReady && hasValidPlan && !hasReadyOnboard && !hasActivated,
    },
    {
      num: '4',
      label: '确认发布',
      done: draftReady && hasActivated,
      active: draftReady && hasReadyOnboard && !hasActivated,
    },
  ]
  return (
    <ol
      aria-label="开通流程指引"
      className="grid grid-cols-2 gap-3 sm:flex sm:items-center sm:gap-2"
    >
      {steps.map((step, index) => (
        <li
          key={step.num}
          className={`flex items-center gap-2 ${index < steps.length - 1 ? 'sm:flex-1' : 'sm:shrink-0'}`}
        >
          <div className="flex shrink-0 items-center gap-2">
            <span
              className={`flex size-6 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold transition-all ${
                step.done
                  ? 'border border-state-success-active/60 bg-components-badge-bg-green-soft text-text-success'
                  : step.active
                    ? 'bg-state-accent-solid text-text-primary-on-surface ring-4 ring-state-accent-hover'
                    : 'border border-divider-subtle bg-components-badge-bg-gray-soft text-text-tertiary'
              }`}
            >
              {step.done ? (
                <span aria-hidden="true" className="i-ri-check-line size-3.5" />
              ) : (
                step.num
              )}
            </span>
            <span
              className={`system-xs-medium whitespace-nowrap ${
                step.active
                  ? 'text-text-accent'
                  : step.done
                    ? 'text-text-primary'
                    : 'text-text-tertiary'
              }`}
            >
              {step.label}
            </span>
          </div>
          {index < steps.length - 1 && (
            <div
              aria-hidden="true"
              className={`mx-1 hidden h-0.5 flex-1 rounded-full sm:block ${
                step.done ? 'bg-state-success-solid/45' : 'bg-divider-subtle'
              }`}
            />
          )}
        </li>
      ))}
    </ol>
  )
}

export function PublishConfirmButton({
  item,
  tenantLabel,
  plan,
  expiredPlanIds,
  busy,
  dirty,
  registryChanged,
  onSubmitTask,
}: {
  item: SiteTask
  tenantLabel?: string
  plan: Plan | null
  expiredPlanIds: string[]
  busy: boolean
  dirty: boolean
  registryChanged: boolean
  onSubmitTask: (payload: Record<string, unknown>) => void
}) {
  const validationId = isFullValidationReady(item)
    ? item.id
    : isPublishReadyOnboard(item)
      ? item.result.validation_task_id
      : undefined
  if (!validationId) return null
  // 优先使用任务自身最新的续签计划 ID（防止旧页面态 plan 覆盖后台续签计划）；
  // 仅当任务原计划 ID 已被确认过期时，改用重新预检得到的有效新计划 ID。
  const itemPlanExpired = Boolean(item.plan_id) && expiredPlanIds.includes(item.plan_id)
  const publishPlanId =
    (item.plan_id && !itemPlanExpired ? item.plan_id : '') ||
    (plan && plan.state !== 'expired' ? plan.id : '')
  const publishExpired =
    (plan !== null && plan.id === publishPlanId && plan.state === 'expired') ||
    (Boolean(publishPlanId) && expiredPlanIds.includes(publishPlanId))
  return (
    <Button
      type="button"
      variant="primary"
      disabled={busy || dirty || registryChanged || !publishPlanId || publishExpired}
      onClick={() => {
        if (
          publishPlanId &&
          confirmAction(
            `确认${tenantLabel ? `为「${tenantLabel}」` : ''}开放正式入口，仅用于只读诊断，并授权本应用所选知识库对客使用？系统会重新核验三项业务、权限、网络和容量；缺项不会启用，业务准确性仍待人工确认。`,
          )
        )
          onSubmitTask({
            validation_task: validationId,
            publication_plan: publishPlanId,
            confirm_readonly: true,
            confirm_customer_knowledge: true,
            acceptance_ref: 'readonly-diagnosis',
          })
      }}
    >
      {tenantLabel ? '启用服务' : `确认发布并开通：${item.tenant_id}`}
    </Button>
  )
}
