import { useState, type ReactNode } from 'react'
import { useT } from '@/hooks/useT'

/** Only filter the rows being rendered. Checked values belong to the parent. */
export function ChoiceFilter<T>({ items, text, label, children, autoFocus = false, onDismiss }: {
  items: readonly T[]
  text: (item: T) => string
  label: string
  children: (visible: readonly T[]) => ReactNode
  autoFocus?: boolean
  onDismiss?: () => void
}) {
  const t = useT()
  const [query, setQuery] = useState('')
  if (items.length < 2) return children(items)
  const term = query.trim().toLowerCase()
  const visible = term ? items.filter(item => text(item).toLowerCase().includes(term)) : items
  return <>
    <input type="search" autoComplete="off" autoFocus={autoFocus} aria-label={label} placeholder={label}
      className="mb-2 w-full min-w-0 rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-base text-gray-100 focus:border-brand-500 sm:text-sm"
      value={query} onChange={event => setQuery(event.target.value)}
      onKeyDown={event => {
        if (event.nativeEvent.isComposing) return
        if (event.key === 'Enter') event.preventDefault()
        if (event.key === 'Escape' && (query || onDismiss)) {
          event.preventDefault()
          event.stopPropagation()
          if (query) setQuery('')
          else onDismiss?.()
        }
      }} />
    {!visible.length && <p role="status" className="px-2 py-2 text-sm text-gray-400">
      {t('Nothing matches', 'Ничего не найдено')}
    </p>}
    {children(visible)}
  </>
}
