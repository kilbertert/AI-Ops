import type { ButtonHTMLAttributes, KeyboardEvent as ReactKeyboardEvent, ReactNode, RefObject } from 'react'
import { createContext, useCallback, useContext, useEffect, useId, useMemo, useRef, useState } from 'react'

type FocusTarget = 'first' | 'last' | 'selected' | null

type SelectCtxValue = {
  value: string | null
  open: boolean
  setOpen: (open: boolean, focusTarget?: FocusTarget) => void
  onValueChange?: (value: string) => void
  labels: Map<string, string>
  registerLabel: (val: string, label: string) => void
  listboxId: string
  triggerRef: RefObject<HTMLButtonElement | null>
  listboxRef: RefObject<HTMLDivElement | null>
}

const SelectCtx = createContext<SelectCtxValue | null>(null)

function extractText(node: ReactNode): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(extractText).join('')
  if (node && typeof node === 'object' && 'props' in node) {
    const props = (node as { props?: { children?: ReactNode } }).props
    return extractText(props?.children)
  }
  return ''
}

function getOptionElements(listbox: HTMLDivElement | null): HTMLButtonElement[] {
  if (!listbox) return []
  return Array.from(listbox.querySelectorAll<HTMLButtonElement>('button[role="option"]:not(:disabled)'))
}

export function Select({
  value,
  onValueChange,
  children,
}: {
  value: string | null
  onValueChange?: (value: string) => void
  children: ReactNode
}) {
  const [open, setOpenState] = useState(false)
  const [labels, setLabels] = useState<Map<string, string>>(() => new Map())
  const containerRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const listboxRef = useRef<HTMLDivElement>(null)
  const pendingFocusRef = useRef<FocusTarget>(null)
  const listboxId = useId()

  const setOpen = useCallback((next: boolean, focusTarget: FocusTarget = null) => {
    pendingFocusRef.current = next ? focusTarget : null
    setOpenState(next)
  }, [])

  useEffect(() => {
    if (!open) return
    const focusTarget = pendingFocusRef.current
    pendingFocusRef.current = null
    if (focusTarget) {
      const options = getOptionElements(listboxRef.current)
      if (options.length > 0) {
        if (focusTarget === 'last') {
          options[options.length - 1]?.focus()
        } else if (focusTarget === 'selected') {
          const current = options.find((el) => el.getAttribute('aria-selected') === 'true')
          ;(current ?? options[0])?.focus()
        } else {
          options[0]?.focus()
        }
      }
    }

    const onPointerDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpenState(false)
      }
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        e.stopImmediatePropagation()
        setOpenState(false)
        triggerRef.current?.focus()
      } else if (e.key === 'Tab') {
        setOpenState(false)
      }
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown, true)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown, true)
    }
  }, [open])

  const registerLabel = useCallback((val: string, label: string) => {
    if (!label) return
    setLabels((prev) => {
      if (prev.get(val) === label) return prev
      const next = new Map(prev)
      next.set(val, label)
      return next
    })
  }, [])

  const ctxValue = useMemo<SelectCtxValue>(
    () => ({
      value,
      open,
      setOpen,
      onValueChange,
      labels,
      registerLabel,
      listboxId,
      triggerRef,
      listboxRef,
    }),
    [value, open, setOpen, onValueChange, labels, registerLabel, listboxId],
  )

  return (
    <SelectCtx.Provider value={ctxValue}>
      <div ref={containerRef} className="relative">
        {children}
      </div>
    </SelectCtx.Provider>
  )
}

export type SelectTriggerProps = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'children'> & {
  size?: 'small' | 'medium' | 'large'
  className?: string
  'aria-label'?: string
  children: ReactNode
}

const TRIGGER_SIZE_CLASSES: Record<NonNullable<SelectTriggerProps['size']>, string> = {
  small: 'h-8 px-3 md-body-small',
  medium: 'h-10 px-3.5 md-body-medium',
  large: 'h-11 px-4 md-body-large',
}

export function SelectTrigger({
  size = 'medium',
  className = '',
  children,
  onClick,
  onKeyDown,
  ...rest
}: SelectTriggerProps) {
  const ctx = useContext(SelectCtx)
  const isOpen = ctx?.open ?? false

  const handleKeyDown = (event: ReactKeyboardEvent<HTMLButtonElement>) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      if (!isOpen) {
        ctx?.setOpen(true, 'selected')
      } else {
        const options = getOptionElements(ctx?.listboxRef.current ?? null)
        options[0]?.focus()
      }
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      if (!isOpen) {
        ctx?.setOpen(true, 'last')
      } else {
        const options = getOptionElements(ctx?.listboxRef.current ?? null)
        options[options.length - 1]?.focus()
      }
    } else if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      if (!isOpen) {
        ctx?.setOpen(true, 'selected')
      } else {
        ctx?.setOpen(false)
      }
    } else if (event.key === 'Tab' && isOpen) {
      ctx?.setOpen(false)
    } else if (event.key === 'Escape' && isOpen) {
      event.preventDefault()
      event.stopPropagation()
      event.nativeEvent.stopImmediatePropagation()
      ctx?.setOpen(false)
    }
    onKeyDown?.(event)
  }

  return (
    <button
      ref={ctx?.triggerRef}
      type="button"
      role="combobox"
      aria-expanded={isOpen}
      aria-haspopup="listbox"
      aria-controls={ctx?.listboxId}
      onClick={(event) => {
        ctx?.setOpen(!isOpen)
        onClick?.(event)
      }}
      onKeyDown={handleKeyDown}
      className={[
        'flex w-full cursor-pointer items-center justify-between gap-2 rounded-[12px] border bg-md-surface-container-lowest text-md-on-surface outline-none transition-[border-color,box-shadow,background-color] duration-150 hover:border-md-on-surface focus-visible:border-md-primary focus-visible:ring-2 focus-visible:ring-md-primary/25 disabled:cursor-not-allowed disabled:border-md-outline-variant disabled:bg-md-surface-container disabled:opacity-60',
        isOpen ? 'border-md-primary ring-2 ring-md-primary/20' : 'border-md-outline',
        TRIGGER_SIZE_CLASSES[size],
        className,
      ]
        .filter(Boolean)
        .join(' ')}
      {...rest}
    >
      <span className="min-w-0 flex-1 truncate text-left">{children}</span>
      <span
        aria-hidden="true"
        className={[
          'i-ri-arrow-down-s-line size-4 shrink-0 text-md-on-surface-variant transition-transform duration-150',
          isOpen ? 'rotate-180 text-md-primary' : '',
        ]
          .filter(Boolean)
          .join(' ')}
      />
    </button>
  )
}

export function SelectValue({
  placeholder = '',
  children,
}: {
  placeholder?: string
  children?: ReactNode
}) {
  const ctx = useContext(SelectCtx)
  if (!ctx || !ctx.value) {
    return <span className="text-md-on-surface-variant/85">{placeholder}</span>
  }
  return <span>{children ?? ctx.labels.get(ctx.value) ?? ctx.value}</span>
}

export function SelectContent({
  className = '',
  children,
}: {
  className?: string
  children: ReactNode
}) {
  const ctx = useContext(SelectCtx)

  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const options = getOptionElements(ctx?.listboxRef.current ?? null)
    if (!options.length) return
    const currentIdx = options.indexOf(document.activeElement as HTMLButtonElement)

    if (event.key === 'ArrowDown') {
      event.preventDefault()
      const nextIdx = currentIdx < 0 ? 0 : (currentIdx + 1) % options.length
      options[nextIdx]?.focus()
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      const prevIdx = currentIdx <= 0 ? options.length - 1 : currentIdx - 1
      options[prevIdx]?.focus()
    } else if (event.key === 'Home') {
      event.preventDefault()
      options[0]?.focus()
    } else if (event.key === 'End') {
      event.preventDefault()
      options[options.length - 1]?.focus()
    } else if (event.key === 'Tab') {
      ctx?.setOpen(false)
    } else if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      event.nativeEvent.stopImmediatePropagation()
      ctx?.setOpen(false)
      ctx?.triggerRef.current?.focus()
    }
  }

  return (
    <div
      ref={ctx?.listboxRef}
      id={ctx?.listboxId}
      role="listbox"
      hidden={!ctx?.open}
      onKeyDown={handleKeyDown}
      className={[
        ctx?.open ? '' : 'hidden',
        'absolute left-0 top-full z-40 mt-1.5 max-h-64 min-w-full overflow-y-auto rounded-[12px] border border-md-outline-variant/50 bg-md-surface-container-high p-1.5 text-md-on-surface shadow-md-3',
        className,
      ]
        .filter(Boolean)
        .join(' ')}
    >
      {children}
    </div>
  )
}

export function SelectItem({ value, children }: { value: string; children: ReactNode }) {
  const ctx = useContext(SelectCtx)
  const selected = ctx?.value === value
  const textLabel = extractText(children).trim()
  const registerLabel = ctx?.registerLabel
  useEffect(() => {
    if (textLabel) registerLabel?.(value, textLabel)
  }, [registerLabel, value, textLabel])

  return (
    <button
      type="button"
      role="option"
      tabIndex={-1}
      aria-selected={selected}
      data-value={value}
      onClick={() => {
        ctx?.onValueChange?.(value)
        ctx?.setOpen(false)
        ctx?.triggerRef.current?.focus()
      }}
      className={[
        'md-state-layer flex w-full cursor-pointer items-center justify-between gap-2 rounded-[8px] px-3 py-2 text-left md-body-medium transition-colors focus-visible:bg-md-surface-container-highest focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-md-primary',
        selected
          ? 'bg-md-secondary-container font-medium text-md-on-secondary-container'
          : 'text-md-on-surface hover:bg-md-surface-container-highest/70',
      ].join(' ')}
    >
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {selected ? (
        <span aria-hidden="true" className="i-ri-check-line size-4 shrink-0 text-md-on-secondary-container" />
      ) : null}
    </button>
  )
}

export function SelectItemText({ children }: { children: ReactNode }) {
  return <span>{children}</span>
}

export function SelectItemIndicator() {
  return null
}
