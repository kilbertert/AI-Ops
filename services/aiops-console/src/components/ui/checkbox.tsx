export type CheckboxProps = {
  checked?: boolean
  onCheckedChange?: (checked: boolean) => void
  disabled?: boolean
  'aria-label'?: string
  id?: string
  className?: string
}

export function Checkbox({
  checked = false,
  onCheckedChange,
  disabled = false,
  className = '',
  ...rest
}: CheckboxProps) {
  return (
    <span
      className={[
        'relative inline-flex size-[18px] shrink-0 items-center justify-center align-middle',
        className,
      ]
        .filter(Boolean)
        .join(' ')}
    >
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onCheckedChange?.(e.target.checked)}
        className={[
          'peer size-[18px] appearance-none rounded-[4px] border-2 bg-transparent transition-[background-color,border-color] duration-150',
          'cursor-pointer disabled:cursor-not-allowed disabled:opacity-45',
          'border-md-on-surface-variant hover:border-md-on-surface',
          'checked:border-md-primary checked:bg-md-primary checked:hover:border-md-primary',
          'focus-visible:outline-none',
        ].join(' ')}
        {...rest}
      />
      <span
        aria-hidden="true"
        className={[
          'pointer-events-none absolute -inset-1.5 rounded-full bg-md-primary/0 transition-[background-color,box-shadow] duration-150',
          disabled
            ? ''
            : 'peer-hover:bg-md-primary/[0.08] peer-focus-visible:bg-md-primary/[0.14] peer-focus-visible:ring-2 peer-focus-visible:ring-md-primary',
        ]
          .filter(Boolean)
          .join(' ')}
      />
      <span
        aria-hidden="true"
        className={[
          'i-ri-check-line pointer-events-none absolute size-3.5 text-md-on-primary transition-opacity duration-150',
          checked ? 'opacity-100' : 'opacity-0',
        ].join(' ')}
      />
    </span>
  )
}
