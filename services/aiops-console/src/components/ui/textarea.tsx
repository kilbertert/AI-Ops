import type { TextareaHTMLAttributes } from 'react'

export type TextareaProps = TextareaHTMLAttributes<HTMLTextAreaElement>

export function Textarea({ className = '', ...rest }: TextareaProps) {
  return (
    <textarea
      className={[
        'w-full rounded-xl border border-divider-regular bg-components-panel-bg px-3 py-2 system-sm-regular text-text-primary outline-none transition-colors placeholder:text-text-quaternary hover:border-components-input-border-hover focus:border-state-accent-solid disabled:cursor-not-allowed disabled:bg-components-input-bg-normal disabled:opacity-60',
        className,
      ]
        .filter(Boolean)
        .join(' ')}
      {...rest}
    />
  )
}
