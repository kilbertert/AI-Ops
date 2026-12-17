import type { ReactNode } from 'react'
import { createContext, useContext } from 'react'
import { Button } from './button'
import { Dialog, DialogDescription, DialogTitle } from './dialog'

type AlertDialogCtxValue = {
  open: boolean
  onOpenChange?: (open: boolean) => void
}

const AlertDialogCtx = createContext<AlertDialogCtxValue | null>(null)

export function AlertDialog({
  open,
  onOpenChange,
  closeOnOverlayClick = true,
  children,
}: {
  open: boolean
  onOpenChange?: (open: boolean) => void
  closeOnOverlayClick?: boolean
  children: ReactNode
}) {
  return (
    <AlertDialogCtx.Provider value={{ open, onOpenChange }}>
      <Dialog
        open={open}
        onOpenChange={onOpenChange}
        role="alertdialog"
        size="sm"
        closeOnOverlayClick={closeOnOverlayClick}
      >
        {children}
      </Dialog>
    </AlertDialogCtx.Provider>
  )
}

export function AlertDialogContent({
  className = '',
  children,
}: {
  className?: string
  children: ReactNode
}) {
  return (
    <div className={['flex flex-col gap-4 p-6', className].filter(Boolean).join(' ')}>
      {children}
    </div>
  )
}

export function AlertDialogTitle({ children }: { children: ReactNode }) {
  return <DialogTitle className="md-headline-small text-md-on-surface">{children}</DialogTitle>
}

export function AlertDialogDescription({ children }: { children: ReactNode }) {
  return (
    <DialogDescription className="md-body-medium text-md-on-surface-variant">
      {children}
    </DialogDescription>
  )
}

export function AlertDialogActions({ children }: { children: ReactNode }) {
  return <div className="flex items-center justify-end gap-2 pt-2">{children}</div>
}

export function AlertDialogCancelButton({ children }: { children: ReactNode }) {
  const ctx = useContext(AlertDialogCtx)
  return (
    <Button variant="text" onClick={() => ctx?.onOpenChange?.(false)}>
      {children}
    </Button>
  )
}

export function AlertDialogConfirmButton({
  onClick,
  tone = 'default',
  disabled = false,
  children,
}: {
  onClick?: () => void
  tone?: 'default' | 'destructive'
  disabled?: boolean
  children: ReactNode
}) {
  const ctx = useContext(AlertDialogCtx)
  return (
    <Button
      variant="primary"
      tone={tone}
      disabled={disabled}
      onClick={() => {
        onClick?.()
        ctx?.onOpenChange?.(false)
      }}
    >
      {children}
    </Button>
  )
}
