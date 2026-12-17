import type { ButtonHTMLAttributes, HTMLAttributes, ReactNode } from 'react'
import type { StatusDotStatus } from './status-dot'
import { StatusDot } from './status-dot'

export type ChipTone =
  | 'neutral'
  | 'primary'
  | 'secondary'
  | 'tertiary'
  | 'success'
  | 'warning'
  | 'error'

export type ChipVariant = 'tonal' | 'outlined' | 'assist' | 'filter'

export type ChipSize = 'sm' | 'md'

export type ChipProps = Omit<HTMLAttributes<HTMLElement>, 'onClick'> & {
  as?: 'span' | 'button'
  tone?: ChipTone
  variant?: ChipVariant
  selected?: boolean
  dot?: boolean
  size?: ChipSize
  icon?: string | ReactNode
  disabled?: boolean
  type?: ButtonHTMLAttributes<HTMLButtonElement>['type']
  onClick?: ButtonHTMLAttributes<HTMLButtonElement>['onClick']
  children?: ReactNode
}

const TONAL_CLASSES: Record<ChipTone, string> = {
  neutral: 'bg-md-surface-container-high text-md-on-surface-variant border border-transparent',
  primary: 'bg-md-primary-container text-md-on-primary-container border border-transparent',
  secondary: 'bg-md-secondary-container text-md-on-secondary-container border border-transparent',
  tertiary: 'bg-md-tertiary-container text-md-on-tertiary-container border border-transparent',
  success: 'bg-md-success-container text-md-on-success-container border border-transparent',
  warning: 'bg-md-warning-container text-md-on-warning-container border border-transparent',
  error: 'bg-md-error-container text-md-on-error-container border border-transparent',
}

const OUTLINED_CLASSES: Record<ChipTone, string> = {
  neutral: 'bg-transparent text-md-on-surface-variant border border-md-outline-variant',
  primary: 'bg-transparent text-md-primary border border-md-primary/40',
  secondary: 'bg-transparent text-md-secondary border border-md-secondary/40',
  tertiary: 'bg-transparent text-md-tertiary border border-md-tertiary/40',
  success: 'bg-transparent text-md-success border border-md-success/40',
  warning: 'bg-transparent text-md-warning border border-md-warning/40',
  error: 'bg-transparent text-md-error border border-md-error/40',
}

const TONE_TO_DOT: Record<ChipTone, StatusDotStatus> = {
  neutral: 'default',
  primary: 'normal',
  secondary: 'normal',
  tertiary: 'success',
  success: 'success',
  warning: 'warning',
  error: 'error',
}

const SIZE_CLASSES: Record<ChipSize, string> = {
  sm: 'h-6 px-2 gap-1.5 md-label-medium',
  md: 'h-8 px-3 gap-1.5 md-label-large',
}

export function Chip({
  as,
  tone = 'neutral',
  variant = 'tonal',
  selected = false,
  dot = false,
  size = 'sm',
  icon,
  disabled = false,
  type = 'button',
  onClick,
  className = '',
  children,
  ...rest
}: ChipProps) {
  const isInteractive = as === 'button' || (as !== 'span' && Boolean(onClick))

  let visualClass = TONAL_CLASSES[tone]
  if (variant === 'outlined') {
    visualClass = OUTLINED_CLASSES[tone]
  } else if (variant === 'assist') {
    visualClass =
      'bg-md-surface-container-lowest text-md-on-surface border border-md-outline shadow-md-0'
  } else if (variant === 'filter') {
    visualClass = selected
      ? tone === 'neutral'
        ? TONAL_CLASSES.secondary
        : TONAL_CLASSES[tone]
      : 'bg-transparent text-md-on-surface-variant border border-md-outline'
  }

  const composedClassName = [
    'inline-flex shrink-0 items-center justify-center rounded-[8px] whitespace-nowrap transition-colors',
    SIZE_CLASSES[size],
    visualClass,
    isInteractive
      ? 'md-state-layer md-focus-ring cursor-pointer disabled:cursor-not-allowed disabled:opacity-40'
      : '',
    className,
  ]
    .filter(Boolean)
    .join(' ')

  const leading =
    variant === 'filter' && selected ? (
      <span aria-hidden="true" className="i-ri-check-line size-3.5 shrink-0" />
    ) : dot ? (
      <StatusDot status={TONE_TO_DOT[tone]} size="small" />
    ) : typeof icon === 'string' ? (
      <span aria-hidden="true" className={[icon, 'size-3.5 shrink-0'].join(' ')} />
    ) : (
      icon ?? null
    )

  if (isInteractive) {
    return (
      <button
        type={type}
        disabled={disabled}
        aria-pressed={variant === 'filter' ? selected : undefined}
        onClick={onClick}
        className={composedClassName}
        {...(rest as ButtonHTMLAttributes<HTMLButtonElement>)}
      >
        {leading}
        {children}
      </button>
    )
  }

  return (
    <span className={composedClassName} {...rest}>
      {leading}
      {children}
    </span>
  )
}
