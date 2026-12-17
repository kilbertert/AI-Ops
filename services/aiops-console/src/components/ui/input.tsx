import type { InputHTMLAttributes } from 'react'

export type InputProps = InputHTMLAttributes<HTMLInputElement>

export function Input({ className = '', ...rest }: InputProps) {
  return (
    <input
      className={[
        'h-10 w-full rounded-[12px] border border-md-outline bg-md-surface-container-lowest px-3.5 md-body-medium text-md-on-surface outline-none transition-[border-color,box-shadow,background-color] duration-150 placeholder:text-md-on-surface-variant/85 hover:border-md-on-surface focus:border-md-primary focus:ring-2 focus:ring-md-primary/25 aria-invalid:border-md-error aria-invalid:focus:border-md-error aria-invalid:focus:ring-md-error/25 disabled:cursor-not-allowed disabled:border-md-outline-variant disabled:bg-md-surface-container disabled:text-md-on-surface-variant disabled:opacity-60',
        className,
      ]
        .filter(Boolean)
        .join(' ')}
      {...rest}
    />
  )
}
