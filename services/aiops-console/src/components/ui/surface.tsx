import type { CSSProperties, HTMLAttributes, ReactNode } from 'react'

export type SurfaceTag = 'div' | 'section' | 'header' | 'aside' | 'article' | 'nav'

export type SurfaceVariant =
  | 'surface'
  | 'lowest'
  | 'low'
  | 'container'
  | 'high'
  | 'highest'
  | 'elevated'
  | 'outlined'
  | 'tonal'

export type SurfaceRadius = 'none' | 'sm' | 'md' | 'lg' | 'xl' | '2xl' | 'full'

export type SurfaceProps = HTMLAttributes<HTMLElement> & {
  as?: SurfaceTag
  variant?: SurfaceVariant
  radius?: SurfaceRadius
  interactive?: boolean
  children?: ReactNode
  className?: string
  style?: CSSProperties
} & { [key: `data-${string}`]: string | number | boolean | undefined }

const VARIANT_CLASSES: Record<SurfaceVariant, string> = {
  surface: 'bg-md-surface text-md-on-surface',
  lowest: 'bg-md-surface-card text-md-on-surface',
  low: 'bg-md-surface-container-low text-md-on-surface',
  container: 'bg-md-surface-container text-md-on-surface',
  high: 'bg-md-surface-container-high text-md-on-surface',
  highest: 'bg-md-surface-container-highest text-md-on-surface',
  elevated:
    'bg-md-surface-card text-md-on-surface border border-md-outline-variant/60 shadow-md-1',
  outlined: 'bg-md-surface-card text-md-on-surface border border-md-outline-variant',
  tonal: 'bg-md-surface-container text-md-on-surface',
}

const RADIUS_CLASSES: Record<SurfaceRadius, string> = {
  none: 'rounded-none',
  sm: 'rounded-[8px]',
  md: 'rounded-[12px]',
  lg: 'rounded-[16px]',
  xl: 'rounded-[24px]',
  '2xl': 'rounded-[28px]',
  full: 'rounded-full',
}

export function Surface({
  as: Tag = 'div',
  variant = 'outlined',
  radius,
  interactive = false,
  className = '',
  style,
  children,
  ...rest
}: SurfaceProps) {
  const composedClassName = [
    'relative',
    VARIANT_CLASSES[variant],
    radius ? RADIUS_CLASSES[radius] : '',
    interactive
      ? 'transition-[background-color,border-color,box-shadow] duration-150 hover:border-md-outline hover:shadow-md-2'
      : '',
    className,
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <Tag className={composedClassName} style={style} {...rest}>
      {children}
    </Tag>
  )
}
