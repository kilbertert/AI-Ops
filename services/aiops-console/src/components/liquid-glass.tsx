import type { CSSProperties, HTMLAttributes, ReactNode } from 'react'
import type { SurfaceTag, SurfaceVariant } from './ui/surface'
import { Surface } from './ui/surface'

export function LiquidGlassDefs() {
  return null
}

export type LiquidGlassVariant = 'hero' | 'card' | 'elevated' | 'pill' | 'toolbar' | 'rail'

const VARIANT_TO_SURFACE: Record<LiquidGlassVariant, SurfaceVariant> = {
  hero: 'elevated',
  card: 'outlined',
  elevated: 'elevated',
  pill: 'tonal',
  toolbar: 'lowest',
  rail: 'low',
}

const VARIANT_EXTRA_CLASSES: Record<LiquidGlassVariant, string> = {
  hero: '',
  card: '',
  elevated: '',
  pill: 'border border-md-outline-variant/70',
  toolbar: 'border-b border-md-outline-variant',
  rail: 'border border-md-outline-variant/70',
}

export type LiquidGlassSurfaceProps = HTMLAttributes<HTMLElement> & {
  as?: Exclude<SurfaceTag, 'nav'> | 'nav'
  variant?: LiquidGlassVariant
  refract?: boolean
  interactive?: boolean
  children: ReactNode
  className?: string
  style?: CSSProperties
} & { [key: `data-${string}`]: string | number | boolean | undefined }

export function LiquidGlassSurface({
  as = 'div',
  variant = 'card',
  refract: _refract,
  interactive = false,
  className = '',
  style,
  children,
  ...rest
}: LiquidGlassSurfaceProps) {
  return (
    <Surface
      as={as}
      variant={VARIANT_TO_SURFACE[variant]}
      interactive={interactive}
      className={[VARIANT_EXTRA_CLASSES[variant], className].filter(Boolean).join(' ')}
      style={style}
      {...rest}
    >
      {children}
    </Surface>
  )
}
