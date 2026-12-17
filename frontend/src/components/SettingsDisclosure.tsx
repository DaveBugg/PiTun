import type { ReactNode } from 'react'
import { ChevronDown } from 'lucide-react'

interface SettingsDisclosureProps {
  title: string
  description?: string
  icon: ReactNode
  children: ReactNode
  id?: string
  expanded?: boolean
}

export function SettingsDisclosure({
  title, description, icon, children, id, expanded,
}: SettingsDisclosureProps) {
  return (
    <details id={id} open={expanded} className="group/settings rounded-xl border border-gray-800 bg-gray-900/50">
      <summary className="flex cursor-pointer list-none items-center gap-3 rounded-xl px-4 py-3 hover:bg-gray-800/60 focus-visible:outline-2 focus-visible:outline-brand-500 [&::-webkit-details-marker]:hidden">
        <span className="shrink-0 text-brand-400" aria-hidden="true">{icon}</span>
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-semibold text-gray-200">{title}</span>
          {description && <span className="mt-0.5 block text-xs text-gray-500">{description}</span>}
        </span>
        <ChevronDown aria-hidden="true" className="h-4 w-4 shrink-0 text-gray-400 transition-transform group-open/settings:rotate-180" />
      </summary>
      <div className="space-y-4 border-t border-gray-800 p-4">{children}</div>
    </details>
  )
}
