export type StatusDotStatus =
  | 'success'
  | 'warning'
  | 'error'
  | 'default'
  | 'normal'
  | 'disabled'
  | 'green'
  | 'yellow'
  | 'red'
  | 'gray'

export type StatusDotProps = {
  status?: StatusDotStatus
  size?: 'small' | 'medium'
  className?: string
}

const DOT_COLOR: Record<StatusDotStatus, string> = {
  success: 'bg-md-success',
  green: 'bg-md-success',
  warning: 'bg-md-warning',
  yellow: 'bg-md-warning',
  error: 'bg-md-error',
  red: 'bg-md-error',
  normal: 'bg-md-primary',
  disabled: 'bg-md-outline',
  default: 'bg-md-outline',
  gray: 'bg-md-outline',
}

export function StatusDot({ status = 'default', size = 'medium', className = '' }: StatusDotProps) {
  const dim = size === 'small' ? 'size-1.5' : 'size-2'
  const color = DOT_COLOR[status] ?? DOT_COLOR.default
  return (
    <span
      aria-hidden="true"
      className={['inline-block shrink-0 rounded-full', dim, color, className]
        .filter(Boolean)
        .join(' ')}
    />
  )
}
