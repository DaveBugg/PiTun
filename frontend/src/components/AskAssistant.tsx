import { useQuery } from '@tanstack/react-query'
import { Sparkles } from 'lucide-react'
import { assistantApi } from '@/api/client'
import { useT } from '@/hooks/useT'

export const ASK_EVENT = 'pitun:assistant-draft'

// Observe the settings already loaded by AssistantPanel. Never request a model
// turn or create a conversation until the user actually sends the draft.
export function AskAssistant({ prompt, compact = false }: { prompt: string; compact?: boolean }) {
  const t = useT()
  const { data } = useQuery({
    queryKey: ['assistant', 'settings'], queryFn: () => assistantApi.settings(), enabled: false,
  })
  if (!data?.enabled) return null
  const label = t('Ask the assistant', 'Спросить помощника')
  return (
    <button type="button" title={label} aria-label={label}
      className={compact
        ? 'rounded-sm p-1.5 text-brand-400 hover:bg-gray-800'
        : 'inline-flex items-center gap-1.5 rounded-lg bg-gray-800 px-3 py-2 text-xs font-medium text-brand-400 hover:bg-gray-700'}
      onClick={() => window.dispatchEvent(new CustomEvent(ASK_EVENT, { detail: prompt }))}>
      <Sparkles className="h-3.5 w-3.5 shrink-0" />
      {!compact && label}
    </button>
  )
}
