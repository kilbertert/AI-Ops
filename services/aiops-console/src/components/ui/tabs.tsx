import type { ButtonHTMLAttributes, HTMLAttributes, KeyboardEvent as ReactKeyboardEvent, ReactNode } from 'react'
import { StatusDot } from './status-dot'

export type TabsListVariant = 'primary' | 'secondary'

export type TabsListProps = HTMLAttributes<HTMLDivElement> & {
  variant?: TabsListVariant
  children: ReactNode
}

export function TabsList({
  variant = 'primary',
  role = 'tablist',
  className = '',
  onKeyDown,
  children,
  ...rest
}: TabsListProps) {
  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    onKeyDown?.(event)
    if (event.defaultPrevented) return
    if (
      event.key !== 'ArrowRight' &&
      event.key !== 'ArrowLeft' &&
      event.key !== 'Home' &&
      event.key !== 'End'
    ) {
      return
    }
    const tabs = Array.from(
      event.currentTarget.querySelectorAll<HTMLElement>(
        '[role="tab"]:not(:disabled):not([aria-disabled="true"])',
      ),
    )
    if (tabs.length === 0) return
    const currentIndex = tabs.indexOf(document.activeElement as HTMLElement)
    const targetTab =
      event.target instanceof HTMLElement ? event.target.closest<HTMLElement>('[role="tab"]') : null
    const targetIndex = targetTab ? tabs.indexOf(targetTab) : -1
    const fallbackIndex = Math.max(
      0,
      tabs.findIndex((tab) => tab.getAttribute('aria-selected') === 'true'),
    )
    const index = currentIndex >= 0 ? currentIndex : targetIndex >= 0 ? targetIndex : fallbackIndex

    let nextIndex = index
    if (event.key === 'ArrowRight') {
      nextIndex = (index + 1) % tabs.length
    } else if (event.key === 'ArrowLeft') {
      nextIndex = (index - 1 + tabs.length) % tabs.length
    } else if (event.key === 'Home') {
      nextIndex = 0
    } else if (event.key === 'End') {
      nextIndex = tabs.length - 1
    }

    event.preventDefault()
    tabs[nextIndex]?.focus()
  }

  return (
    <div
      role={role}
      data-tabs-variant={variant}
      onKeyDown={handleKeyDown}
      className={[
        'flex flex-wrap items-center gap-x-1 border-b border-md-outline-variant/70 sm:gap-x-2',
        className,
      ]
        .filter(Boolean)
        .join(' ')}
      {...rest}
    >
      {children}
    </div>
  )
}

export type TabButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  active?: boolean
  indicator?: boolean
  count?: string | number
  warnDot?: boolean
  icon?: string | ReactNode
  children?: ReactNode
}

export function TabButton({
  active = false,
  indicator = true,
  count,
  warnDot = false,
  icon,
  type = 'button',
  role = 'tab',
  tabIndex,
  'aria-selected': ariaSelected,
  className = '',
  children,
  ...rest
}: TabButtonProps) {
  const showCount = count !== undefined && count !== null && count !== ''

  return (
    <button
      type={type}
      role={role}
      tabIndex={tabIndex ?? (active ? 0 : -1)}
      aria-selected={ariaSelected ?? active}
      className={[
        'md-state-layer md-focus-ring relative inline-flex shrink-0 cursor-pointer items-center justify-center gap-2 rounded-t-[8px] px-3 py-3 md-label-large transition-colors disabled:cursor-not-allowed disabled:opacity-40',
        active ? 'text-md-primary' : 'text-md-on-surface-variant hover:text-md-on-surface',
        className,
      ]
        .filter(Boolean)
        .join(' ')}
      {...rest}
    >
      {typeof icon === 'string' ? (
        <span aria-hidden="true" className={[icon, 'size-4 shrink-0'].join(' ')} />
      ) : (
        icon ?? null
      )}
      {children}
      {showCount ? (
        <span
          className={[
            'rounded-full px-1.5 py-0.5 md-label-small tabular-nums',
            active
              ? 'bg-md-primary-container text-md-on-primary-container'
              : 'bg-md-surface-container-high text-md-on-surface-variant',
          ].join(' ')}
        >
          {count}
        </span>
      ) : null}
      {warnDot ? <StatusDot status="warning" size="small" /> : null}
      {active && indicator ? (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-3 bottom-0 h-[3px] rounded-t-full bg-md-primary"
        />
      ) : null}
    </button>
  )
}
