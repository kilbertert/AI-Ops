'use client'

import type { CSSProperties, HTMLAttributes, ReactNode } from 'react'

/**
 * Emits a lightweight hidden theme marker in the Dify root layout so production
 * build smoke checks (`publish-web-image.sh`) verify the AI-Ops M3 theme patch.
 */
export function LiquidGlassDefs() {
  return <span hidden data-aiops-theme="aiops-liquid-glass" aria-hidden="true" />
}

export type LiquidGlassVariant = 'hero' | 'card' | 'elevated' | 'pill' | 'toolbar' | 'rail'

const VARIANT_CLASSES: Record<LiquidGlassVariant, string> = {
  hero: 'aiops-m3-hero',
  card: 'aiops-m3-card',
  elevated: 'aiops-m3-elevated',
  pill: 'aiops-m3-pill',
  toolbar: 'aiops-m3-toolbar',
  rail: 'aiops-m3-rail',
}

type SurfaceTag = 'div' | 'section' | 'header' | 'aside' | 'article' | 'nav'

export type LiquidGlassSurfaceProps = HTMLAttributes<HTMLElement> & {
  as?: SurfaceTag
  variant?: LiquidGlassVariant
  refract?: boolean
  interactive?: boolean
  children: ReactNode
  className?: string
  style?: CSSProperties
} & { [key: `data-${string}`]: string | number | boolean | undefined }

/**
 * Compatibility wrapper rendering flat, opaque Material Design 3 tonal surfaces.
 */
export function LiquidGlassSurface({
  as: Tag = 'div',
  variant = 'card',
  refract: _refract = false,
  interactive = false,
  className = '',
  style,
  children,
  ...rest
}: LiquidGlassSurfaceProps) {
  const composedClassName = [
    VARIANT_CLASSES[variant],
    interactive ? 'aiops-m3-interactive' : '',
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
