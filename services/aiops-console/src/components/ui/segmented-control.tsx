import type { ButtonHTMLAttributes, HTMLAttributes, ReactNode } from 'react'
import { createContext, useContext } from 'react'

export type SegmentedControlSize = 'sm' | 'md'

const SegmentedControlCtx = createContext<{ size: SegmentedControlSize }>({ size: 'md' })

export type SegmentedControlProps = HTMLAttributes<HTMLDivElement> & {
  size?: SegmentedControlSize
  children: ReactNode
}

export function SegmentedControl({
  size = 'md',
  role = 'group',
  className = '',
  children,
  ...rest
}: SegmentedControlProps) {
  return (
    <SegmentedControlCtx.Provider value={{ size }}>
      <div
        role={role}
        className={[
          'inline-flex items-stretch overflow-hidden rounded-full border border-md-outline bg-md-surface-container-lowest divide-x divide-md-outline',
          className,
        ]
          .filter(Boolean)
          .join(' ')}
        {...rest}
      >
        {children}
      </div>
    </SegmentedControlCtx.Provider>
  )
}

export type SegmentedOptionProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  selected?: boolean
  showCheck?: boolean
  icon?: string | ReactNode
  size?: SegmentedControlSize
  children: ReactNode
}

const OPTION_SIZE_CLASSES: Record<SegmentedControlSize, string> = {
  sm: 'h-8 px-3 md-label-medium',
  md: 'h-10 px-4 md-label-large',
}

export function SegmentedOption({
  selected = false,
  showCheck = true,
  icon,
  size,
  type = 'button',
  'aria-pressed': ariaPressed,
  className = '',
  children,
  ...rest
}: SegmentedOptionProps) {
  const ctx = useContext(SegmentedControlCtx)
  const resolvedSize = size ?? ctx.size

  return (
    <button
      type={type}
      aria-pressed={ariaPressed ?? selected}
      className={[
        'md-state-layer inline-flex shrink-0 cursor-pointer items-center justify-center gap-1.5 transition-colors focus-visible:z-10 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-md-primary disabled:cursor-not-allowed disabled:opacity-40',
        OPTION_SIZE_CLASSES[resolvedSize],
        selected
          ? 'bg-md-secondary-container text-md-on-secondary-container'
          : 'bg-transparent text-md-on-surface hover:bg-md-surface-container',
        className,
      ]
        .filter(Boolean)
        .join(' ')}
      {...rest}
    >
      {selected && showCheck ? (
        <span aria-hidden="true" className="i-ri-check-line size-4 shrink-0" />
      ) : typeof icon === 'string' ? (
        <span aria-hidden="true" className={[icon, 'size-4 shrink-0'].join(' ')} />
      ) : (
        icon ?? null
      )}
      {children}
    </button>
  )
}
