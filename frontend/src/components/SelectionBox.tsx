import { Check, Minus } from 'lucide-react'

interface Props {
  label: string
  checked: boolean
  mixed?: boolean
  onChange: () => void
}

export function SelectionBox({ label, checked, mixed = false, onChange }: Props) {
  return (
    <span className="relative flex h-10 w-9 shrink-0 items-center justify-center sm:h-9 sm:w-8">
      <input
        type="checkbox" aria-label={label} checked={checked} onChange={onChange}
        ref={input => { if (input) input.indeterminate = mixed }}
        className="peer absolute inset-0 size-full cursor-pointer opacity-0"
      />
      <span className="pointer-events-none grid size-[18px] place-items-center rounded-[5px] border border-gray-600 bg-gray-950 text-white transition-colors peer-hover:border-brand-500 peer-focus-visible:ring-2 peer-focus-visible:ring-brand-400 peer-focus-visible:ring-offset-2 peer-focus-visible:ring-offset-gray-950 peer-checked:border-brand-600 peer-checked:bg-brand-600 peer-indeterminate:border-brand-600 peer-indeterminate:bg-brand-600">
        {mixed ? <Minus className="size-3.5" strokeWidth={3} /> : checked && <Check className="size-3.5" strokeWidth={3} />}
      </span>
    </span>
  )
}
