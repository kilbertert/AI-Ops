import type { ButtonHTMLAttributes, ReactNode } from 'react'

export type ButtonVariant =
  | 'primary'
  | 'secondary'
  | 'secondary-accent'
  | 'ghost'
  | 'filled'
  | 'tonal'
  | 'outlined'
  | 'text'
  | 'elevated'

export type ButtonSize = 'xs' | 'small' | 'medium' | 'large'

export type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant
  size?: ButtonSize
  tone?: 'default' | 'destructive'
  children?: ReactNode
}

const SIZE_CLASSES: Record<ButtonSize, string> = {
  xs: 'h-7 px-3 md-label-medium',
  small: 'h-8 px-3.5 md-label-medium',
  medium: 'h-9 px-4 md-label-large',
  large: 'h-10 px-6 md-label-large',
}

export function Button({
  variant = 'secondary',
  size = 'medium',
  tone = 'default',
  type = 'button',
  className = '',
  children,
  ...rest
}: ButtonProps) {
  let styleClass =
    'bg-md-surface-container-lowest text-md-on-surface border border-md-outline'

  if (variant === 'primary' || variant === 'filled') {
    styleClass =
      tone === 'destructive'
        ? 'bg-md-error text-md-on-error border border-transparent'
        : 'bg-md-primary text-md-on-primary border border-transparent'
  } else if (variant === 'secondary-accent' || variant === 'tonal') {
    styleClass =
      tone === 'destructive'
        ? 'bg-md-error-container text-md-on-error-container border border-transparent'
        : 'bg-md-secondary-container text-md-on-secondary-container border border-transparent'
  } else if (variant === 'elevated') {
    styleClass =
      tone === 'destructive'
        ? 'bg-md-surface-container-low text-md-error border border-md-error/30 shadow-md-1 hover:shadow-md-2'
        : 'bg-md-surface-container-low text-md-primary border border-md-outline-variant/50 shadow-md-1 hover:shadow-md-2'
  } else if (variant === 'text') {
    styleClass =
      tone === 'destructive'
        ? 'bg-transparent text-md-error border border-transparent'
        : 'bg-transparent text-md-primary border border-transparent'
  } else if (variant === 'ghost') {
    styleClass =
      tone === 'destructive'
        ? 'bg-transparent text-md-error border border-transparent'
        : 'bg-transparent text-md-on-surface-variant hover:text-md-on-surface border border-transparent'
  } else if (variant === 'outlined') {
    styleClass =
      tone === 'destructive'
        ? 'bg-transparent text-md-error border border-md-error/50'
        : 'bg-transparent text-md-primary border border-md-outline'
  } else if (tone === 'destructive') {
    styleClass = 'bg-md-error-container/60 text-md-error border border-md-error/45'
  }

  return (
    <button
      type={type}
      className={[
        'md-state-layer inline-flex shrink-0 cursor-pointer items-center justify-center gap-1.5 rounded-full font-medium transition-[background-color,border-color,color,box-shadow,opacity] duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-md-primary disabled:cursor-not-allowed disabled:opacity-40',
        SIZE_CLASSES[size],
        styleClass,
        className,
      ]
        .filter(Boolean)
        .join(' ')}
      {...rest}
    >
      {children}
    </button>
  )
}
