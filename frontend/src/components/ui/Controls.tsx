import { useId, type ReactNode, type SelectHTMLAttributes } from 'react'
import { ChevronDown } from 'lucide-react'
import { cn } from '@/lib/utils'

interface SegmentedOption<T extends string> {
  value: T
  label: ReactNode
  title?: string
}

interface SegmentedControlProps<T extends string> {
  value: T
  onChange: (value: T) => void
  options: SegmentedOption<T>[]
  label: string
  size?: 'sm' | 'md'
  className?: string
}

export function SegmentedControl<T extends string>({
  value,
  onChange,
  options,
  label,
  size = 'md',
  className,
}: SegmentedControlProps<T>) {
  const name = useId()
  return (
    <div
      role="radiogroup"
      aria-label={label}
      className={cn('inline-flex items-center rounded-lg border border-border bg-surface-muted p-0.5', className)}
    >
      {options.map((opt) => {
        const active = opt.value === value
        return (
          <label
            key={opt.value}
            title={opt.title}
            className={cn(
              'relative inline-flex min-h-8 cursor-pointer items-center rounded-md font-medium focus-within:outline-2 focus-within:outline-accent',
              size === 'sm' ? 'px-2 text-[11px]' : 'px-2.5 text-xs',
              active ? 'bg-surface text-navy shadow-card ring-1 ring-border' : 'text-muted hover:text-navy',
            )}
          >
            <input className="sr-only" type="radio" name={name} value={opt.value}
              checked={active} onChange={() => onChange(opt.value)} />
            {opt.label}
          </label>
        )
      })}
    </div>
  )
}

interface SelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  label: string
  options: { value: string; label: string }[]
  placeholder?: string
}

export function Select({ label, options, placeholder, className, id, ...props }: SelectProps) {
  const generatedId = useId()
  const selectId = id ?? generatedId
  return (
    <div className={cn('flex min-w-0 flex-col gap-1', className)}>
      <label htmlFor={selectId} className="text-[11px] font-medium uppercase tracking-wide text-subtle">
        {label}
      </label>
      <div className="relative">
        <select
          id={selectId}
          className="ui-field w-full appearance-none pr-8"
          {...props}
        >
          {placeholder && <option value="">{placeholder}</option>}
          {options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        <ChevronDown
          className="pointer-events-none absolute right-2.5 top-1/2 size-4 -translate-y-1/2 text-subtle"
          aria-hidden="true"
        />
      </div>
    </div>
  )
}

export function DemoBadge({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-md border border-warn/20 bg-warn-soft px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-warn',
        className,
      )}
    >
      Demo veri
    </span>
  )
}
