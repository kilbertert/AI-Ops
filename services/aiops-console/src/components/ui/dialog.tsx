import type { HTMLAttributes, MouseEvent, ReactNode } from 'react'
import { createContext, useCallback, useContext, useEffect, useId, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

export type DialogSize = 'sm' | 'md' | 'lg' | 'xl' | 'full'

export type DialogProps = {
  open: boolean
  onOpenChange?: (open: boolean) => void
  role?: 'dialog' | 'alertdialog'
  closeOnOverlayClick?: boolean
  closeOnEscape?: boolean
  size?: DialogSize
  'aria-label'?: string
  className?: string
  overlayClassName?: string
  children: ReactNode
}

type DialogCtxValue = {
  titleId: string
  descriptionId: string
  onOpenChange?: (open: boolean) => void
  registerTitle: () => () => void
  registerDescription: () => () => void
}

const DialogCtx = createContext<DialogCtxValue | null>(null)

const SIZE_CLASSES: Record<DialogSize, string> = {
  sm: 'max-w-md',
  md: 'max-w-lg',
  lg: 'max-w-2xl',
  xl: 'max-w-4xl',
  full: 'max-w-6xl',
}

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'area[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  'iframe',
  'object',
  'embed',
  '[contenteditable]:not([contenteditable="false"])',
  '[tabindex]:not([tabindex="-1"])',
].join(', ')

function getFocusableElements(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter((el) => {
    if (el.hidden || el.closest('[hidden], [inert]')) return false
    if (el.getAttribute('aria-hidden') === 'true') return false
    if (typeof window !== 'undefined') {
      const style = window.getComputedStyle(el)
      if (style.display === 'none' || style.visibility === 'hidden') return false
    }
    return true
  })
}

export function Dialog({
  open,
  onOpenChange,
  role = 'dialog',
  closeOnOverlayClick = true,
  closeOnEscape = true,
  size = 'md',
  'aria-label': ariaLabel,
  className = '',
  overlayClassName = '',
  children,
}: DialogProps) {
  const titleId = useId()
  const descriptionId = useId()
  const [titleCount, setTitleCount] = useState(0)
  const [descriptionCount, setDescriptionCount] = useState(0)
  const mouseDownInsideRef = useRef(false)
  const dialogRef = useRef<HTMLDivElement>(null)
  const onOpenChangeRef = useRef(onOpenChange)
  onOpenChangeRef.current = onOpenChange

  const registerTitle = useCallback(() => {
    setTitleCount((c) => c + 1)
    return () => setTitleCount((c) => Math.max(0, c - 1))
  }, [])

  const registerDescription = useCallback(() => {
    setDescriptionCount((c) => c + 1)
    return () => setDescriptionCount((c) => Math.max(0, c - 1))
  }, [])

  useEffect(() => {
    if (!open || typeof document === 'undefined') return
    const prevOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.body.style.overflow = prevOverflow
    }
  }, [open])

  useEffect(() => {
    if (!open || typeof document === 'undefined') return
    const previousActive =
      document.activeElement instanceof HTMLElement ? document.activeElement : null
    const dialogEl = dialogRef.current
    if (dialogEl) {
      const activeInside =
        document.activeElement instanceof Node && dialogEl.contains(document.activeElement)
      if (!activeInside) {
        const focusables = getFocusableElements(dialogEl)
        ;(focusables[0] ?? dialogEl).focus()
      }
    }

    const handleTabTrap = (event: KeyboardEvent) => {
      if (event.key !== 'Tab') return
      const currentDialog = dialogRef.current
      if (!currentDialog) return
      const focusables = getFocusableElements(currentDialog)
      if (focusables.length === 0) {
        event.preventDefault()
        currentDialog.focus()
        return
      }
      const first = focusables[0]!
      const last = focusables[focusables.length - 1]!
      const active = document.activeElement
      if (event.shiftKey) {
        if (active === first || active === currentDialog || !currentDialog.contains(active)) {
          event.preventDefault()
          last.focus()
        }
      } else if (active === last || !currentDialog.contains(active)) {
        event.preventDefault()
        first.focus()
      }
    }

    document.addEventListener('keydown', handleTabTrap)
    return () => {
      document.removeEventListener('keydown', handleTabTrap)
      if (previousActive && previousActive.isConnected) {
        previousActive.focus()
      }
    }
  }, [open])

  useEffect(() => {
    if (!open || !closeOnEscape || typeof window === 'undefined') return
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation()
        onOpenChangeRef.current?.(false)
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [open, closeOnEscape])

  const ctxValue = useMemo<DialogCtxValue>(
    () => ({
      titleId,
      descriptionId,
      onOpenChange,
      registerTitle,
      registerDescription,
    }),
    [titleId, descriptionId, onOpenChange, registerTitle, registerDescription],
  )

  if (!open) return null

  const handleOverlayMouseDown = (event: MouseEvent<HTMLDivElement>) => {
    mouseDownInsideRef.current = event.target !== event.currentTarget
  }

  const handleOverlayClick = (event: MouseEvent<HTMLDivElement>) => {
    const startedInside = mouseDownInsideRef.current
    mouseDownInsideRef.current = false
    if (!closeOnOverlayClick || startedInside) return
    if (event.target === event.currentTarget) {
      onOpenChange?.(false)
    }
  }

  const modalNode = (
    <div
      className={[
        'md-scrim-animate fixed inset-0 z-50 flex items-center justify-center bg-[var(--md-sys-color-scrim)] p-4',
        overlayClassName,
      ]
        .filter(Boolean)
        .join(' ')}
      onMouseDown={handleOverlayMouseDown}
      onClick={handleOverlayClick}
    >
      <div
        ref={dialogRef}
        tabIndex={-1}
        role={role}
        aria-modal="true"
        aria-label={ariaLabel}
        aria-labelledby={ariaLabel ? undefined : titleCount > 0 ? titleId : undefined}
        aria-describedby={descriptionCount > 0 ? descriptionId : undefined}
        className={[
          'md-dialog-animate flex max-h-[calc(100vh-2rem)] w-full flex-col overflow-hidden rounded-[28px] border border-md-outline-variant/40 bg-md-surface-container-high text-md-on-surface shadow-md-3 outline-none',
          SIZE_CLASSES[size],
          className,
        ]
          .filter(Boolean)
          .join(' ')}
      >
        {children}
      </div>
    </div>
  )

  return (
    <DialogCtx.Provider value={ctxValue}>
      {typeof document !== 'undefined' ? createPortal(modalNode, document.body) : modalNode}
    </DialogCtx.Provider>
  )
}

export type DialogHeaderProps = HTMLAttributes<HTMLDivElement> & {
  onClose?: () => void
  closeLabel?: string
  children: ReactNode
}

export function DialogHeader({
  onClose,
  closeLabel = '关闭对话框',
  className = '',
  children,
  ...rest
}: DialogHeaderProps) {
  return (
    <div
      className={['flex shrink-0 items-start justify-between gap-4 px-6 pt-6 pb-3', className]
        .filter(Boolean)
        .join(' ')}
      {...rest}
    >
      <div className="min-w-0 flex-1 space-y-1">{children}</div>
      {onClose ? (
        <button
          type="button"
          aria-label={closeLabel}
          onClick={onClose}
          className="md-state-layer md-focus-ring -mt-1 -mr-2 inline-flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-full text-md-on-surface-variant transition-colors hover:text-md-on-surface"
        >
          <span aria-hidden="true" className="i-ri-close-line size-5" />
        </button>
      ) : null}
    </div>
  )
}

export type DialogTitleProps = HTMLAttributes<HTMLHeadingElement> & {
  children: ReactNode
}

export function DialogTitle({ className = '', children, ...rest }: DialogTitleProps) {
  const ctx = useContext(DialogCtx)
  const registerTitle = ctx?.registerTitle
  useEffect(() => registerTitle?.(), [registerTitle])

  return (
    <h2
      id={ctx?.titleId}
      className={['md-headline-small text-md-on-surface', className].filter(Boolean).join(' ')}
      {...rest}
    >
      {children}
    </h2>
  )
}

export type DialogDescriptionProps = HTMLAttributes<HTMLParagraphElement> & {
  children: ReactNode
}

export function DialogDescription({ className = '', children, ...rest }: DialogDescriptionProps) {
  const ctx = useContext(DialogCtx)
  const registerDescription = ctx?.registerDescription
  useEffect(() => registerDescription?.(), [registerDescription])

  return (
    <p
      id={ctx?.descriptionId}
      className={['md-body-medium text-md-on-surface-variant', className]
        .filter(Boolean)
        .join(' ')}
      {...rest}
    >
      {children}
    </p>
  )
}

export type DialogBodyProps = HTMLAttributes<HTMLDivElement> & {
  children: ReactNode
}

export function DialogBody({ className = '', children, ...rest }: DialogBodyProps) {
  return (
    <div
      className={['min-h-0 flex-1 overflow-y-auto px-6 py-2', className].filter(Boolean).join(' ')}
      {...rest}
    >
      {children}
    </div>
  )
}

export type DialogFooterProps = HTMLAttributes<HTMLDivElement> & {
  children: ReactNode
}

export function DialogFooter({ className = '', children, ...rest }: DialogFooterProps) {
  return (
    <div
      className={['flex shrink-0 items-center justify-end gap-2 px-6 pt-4 pb-6', className]
        .filter(Boolean)
        .join(' ')}
      {...rest}
    >
      {children}
    </div>
  )
}
