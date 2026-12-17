import type { ButtonHTMLAttributes, CSSProperties, ReactNode, RefObject } from 'react'
import { createContext, useCallback, useContext, useEffect, useId, useMemo, useRef, useState } from 'react'

export type PopoverPlacement = 'bottom-start' | 'bottom-end' | 'top-start' | 'top-end'

type PopoverCtxValue = {
  open: boolean
  setOpen: (open: boolean) => void
  contentId: string
  triggerRef: RefObject<HTMLButtonElement | null>
}

const PopoverCtx = createContext<PopoverCtxValue | null>(null)

export function Popover({
  open: controlledOpen,
  onOpenChange,
  children,
}: {
  open?: boolean
  onOpenChange?: (open: boolean) => void
  children: ReactNode
}) {
  const [uncontrolledOpen, setUncontrolledOpen] = useState(false)
  const open = controlledOpen !== undefined ? controlledOpen : uncontrolledOpen
  const ref = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const contentId = useId()
  const onOpenChangeRef = useRef(onOpenChange)
  onOpenChangeRef.current = onOpenChange

  const setOpen = useCallback(
    (next: boolean) => {
      if (controlledOpen === undefined) setUncontrolledOpen(next)
      onOpenChangeRef.current?.(next)
    },
    [controlledOpen],
  )

  useEffect(() => {
    if (!open) return
    const handleMouseDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        setOpen(false)
        triggerRef.current?.focus()
      }
    }
    document.addEventListener('mousedown', handleMouseDown)
    document.addEventListener('keydown', handleKey)
    return () => {
      document.removeEventListener('mousedown', handleMouseDown)
      document.removeEventListener('keydown', handleKey)
    }
  }, [open, setOpen])

  const ctxValue = useMemo(
    () => ({ open, setOpen, contentId, triggerRef }),
    [open, setOpen, contentId],
  )

  return (
    <PopoverCtx.Provider value={ctxValue}>
      <div ref={ref} className="relative inline-block w-full">
        {children}
      </div>
    </PopoverCtx.Provider>
  )
}

export function PopoverTrigger({
  children,
  onClick,
  className = '',
  'aria-haspopup': ariaHaspopup = 'dialog',
  'aria-controls': ariaControls,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { children: ReactNode }) {
  const ctx = useContext(PopoverCtx)
  const resolvedClassName = className.includes('md-focus-ring')
    ? className
    : ['md-focus-ring', className].filter(Boolean).join(' ')

  return (
    <button
      ref={ctx?.triggerRef}
      type="button"
      aria-expanded={ctx?.open ?? false}
      aria-haspopup={ariaHaspopup}
      aria-controls={ariaControls ?? (ctx?.open ? ctx.contentId : undefined)}
      onClick={(e) => {
        ctx?.setOpen(!ctx.open)
        onClick?.(e)
      }}
      className={resolvedClassName}
      {...rest}
    >
      {children}
    </button>
  )
}

const PLACEMENT_CLASSES: Record<PopoverPlacement, string> = {
  'bottom-start': 'left-0 top-full',
  'bottom-end': 'right-0 top-full',
  'top-start': 'left-0 bottom-full',
  'top-end': 'right-0 bottom-full',
}

export function PopoverContent({
  id,
  placement = 'bottom-start',
  sideOffset = 6,
  className = '',
  style,
  children,
}: {
  id?: string
  placement?: PopoverPlacement | string
  sideOffset?: number
  className?: string
  style?: CSSProperties
  children: ReactNode
}) {
  const ctx = useContext(PopoverCtx)
  if (!ctx?.open) return null

  const normalizedPlacement: PopoverPlacement =
    placement === 'bottom-end' || placement === 'top-start' || placement === 'top-end'
      ? placement
      : 'bottom-start'

  const isTop = normalizedPlacement.startsWith('top')
  const offsetStyle: CSSProperties = isTop
    ? { marginBottom: `${sideOffset}px`, ...style }
    : { marginTop: `${sideOffset}px`, ...style }

  return (
    <div
      id={id ?? ctx.contentId}
      style={offsetStyle}
      className={[
        'absolute z-40 min-w-full rounded-[16px] border border-md-outline-variant/50 bg-md-surface-container-high text-md-on-surface shadow-md-3',
        PLACEMENT_CLASSES[normalizedPlacement],
        className,
      ]
        .filter(Boolean)
        .join(' ')}
    >
      {children}
    </div>
  )
}
