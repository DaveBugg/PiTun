import {
  Children, Fragment, isValidElement, useId, useLayoutEffect, useMemo, useRef, useState,
  type KeyboardEvent, type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'
import { Check, ChevronDown, Search } from 'lucide-react'
import { clsx } from 'clsx'
import { useT } from '@/hooks/useT'

export interface SearchableSelectOption {
  value: string
  label: string
  hint?: string
  disabled?: boolean
  group?: string
}

type Props = {
  value: string | number
  onChange: (value: string) => void
  placeholder?: string
  searchPlaceholder?: string
  footer?: ReactNode
  disabled?: boolean
  required?: boolean
  className?: string
  title?: string
  id?: string
  'aria-label'?: string
} & ({ options: SearchableSelectOption[]; children?: never } | { children: ReactNode; options?: never })

interface ChoiceProps {
  children?: ReactNode
  value?: string | number
  label?: string
  disabled?: boolean
  'data-hint'?: string
}

// Keep numeric values and compound JSX labels consistent with HTML option text.
function readChoices(children: ReactNode) {
  const options: SearchableSelectOption[] = []
  function collect(nodes: ReactNode, group?: string, disabled = false) {
    Children.forEach(nodes, child => {
      if (!isValidElement<ChoiceProps>(child)) return
      const props = child.props
      if (child.type === Fragment) collect(props.children, group, disabled)
      if (child.type === 'optgroup') collect(props.children, props.label, disabled || props.disabled)
      if (child.type !== 'option') return
      const label = props.label ?? Children.toArray(props.children).join('').trim()
      options.push({
        label, value: String(props.value ?? label), group, hint: props['data-hint'],
        disabled: disabled || props.disabled,
      })
    })
  }
  collect(children)
  return options
}

function nextEnabled(items: SearchableSelectOption[], from: number, step: 1 | -1) {
  for (let i = from + step; i >= 0 && i < items.length; i += step) {
    if (!items[i].disabled) return i
  }
  return from
}

export function SearchableSelect({
  options, children, value, onChange, placeholder, searchPlaceholder, footer, disabled,
  required, className, title, id, 'aria-label': label,
}: Props) {
  const t = useT()
  const uid = useId()
  const trigger = useRef<HTMLButtonElement>(null)
  const popup = useRef<HTMLDivElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [cursor, setCursor] = useState<number | null>(null)
  const choices = useMemo(() => options ?? readChoices(children), [options, children])
  const selected = choices.find(item => item.value === String(value))
  const caption = selected?.label ?? placeholder ?? t('Select…', 'Выберите…')
  const filtered = useMemo(() => {
    const term = query.trim().toLowerCase()
    return term ? choices.filter(item =>
      [item.label, item.hint, item.group, item.value].some(text => text?.toLowerCase().includes(term))
    ) : choices
  }, [choices, query])
  const active = cursor ?? (!query && selected ? filtered.indexOf(selected) : -1)
  const highlighted = filtered[active] && !filtered[active].disabled
    ? active : nextEnabled(filtered, -1, 1)
  const findLabel = searchPlaceholder ?? t('Search…', 'Поиск…')

  function show(initial = '') {
    if (trigger.current?.matches(':disabled')) return
    setQuery(initial)
    setCursor(null)
    setOpen(true)
  }

  function close() {
    setOpen(false)
    trigger.current?.focus({ preventScroll: true })
  }

  function pick(item: SearchableSelectOption) {
    if (item.disabled || trigger.current?.matches(':disabled')) return
    close()
    if (item.value !== String(value)) onChange(item.value)
  }

  // The dialog, a scrollable table or the filter popover may clip an inline list.
  // Position against the visible viewport, including the mobile keyboard.
  useLayoutEffect(() => {
    if (!open) return
    const button = trigger.current
    const panel = popup.current
    if (!button || !panel) return
    const viewport = window.visualViewport
    function position() {
      if (!button || !panel) return
      const rect = button.getBoundingClientRect()
      const left = viewport?.offsetLeft ?? 0
      const top = viewport?.offsetTop ?? 0
      const right = left + (viewport?.width ?? window.innerWidth)
      const bottom = top + (viewport?.height ?? window.innerHeight)
      const width = Math.min(Math.max(rect.width, 240), right - left - 16)
      const above = rect.top - top - 12
      const below = bottom - rect.bottom - 12
      const up = below < 280 && above > below
      const cramped = Math.max(above, below) < 150 || rect.bottom < top || rect.top > bottom
      const height = cramped ? bottom - top - 16 : up ? above : below
      Object.assign(panel.style, {
        left: Math.max(left + 8, Math.min(rect.left, right - width - 8)) + 'px',
        width: width + 'px', maxHeight: Math.min(height, 352) + 'px',
        top: (cramped ? top + 8 : up ? rect.top - 4 : rect.bottom + 4) + 'px',
        transform: up && !cramped ? 'translateY(-100%)' : '',
      })
    }
    function outside(event: Event) {
      const node = event.target as Node
      if (!button?.contains(node) && !panel?.contains(node)) setOpen(false)
    }
    function onScroll(event: Event) {
      if (!panel?.contains(event.target as Node)) position()
    }
    position()
    panel.querySelector('input')?.focus({ preventScroll: true })
    document.addEventListener('mousedown', outside)
    document.addEventListener('focusin', outside)
    document.addEventListener('scroll', onScroll, true)
    window.addEventListener('resize', position)
    viewport?.addEventListener('resize', position)
    viewport?.addEventListener('scroll', position)
    return () => {
      document.removeEventListener('mousedown', outside)
      document.removeEventListener('focusin', outside)
      document.removeEventListener('scroll', onScroll, true)
      window.removeEventListener('resize', position)
      viewport?.removeEventListener('resize', position)
      viewport?.removeEventListener('scroll', position)
    }
  }, [open])

  // A disabled ancestor fieldset also disables the button, but not the portalled list.
  useLayoutEffect(() => {
    if (open && trigger.current?.matches(':disabled')) setOpen(false)
  })
  useLayoutEffect(() => {
    if (open) list.current?.querySelector('[data-highlighted]')?.scrollIntoView?.({ block: 'nearest' })
  }, [highlighted, open, query])

  function navigate(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing) return
    if (event.key === 'Enter') {
      event.preventDefault()
      if (highlighted >= 0) pick(filtered[highlighted])
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      setCursor(nextEnabled(filtered, highlighted, event.key === 'ArrowDown' ? 1 : -1))
    } else if (event.key === 'Tab' && (!footer || event.shiftKey)) {
      close()
    }
  }

  return <>
    <button ref={trigger} id={id} type="button" role="combobox" value={value}
      aria-label={label} aria-haspopup="listbox" aria-expanded={open} aria-required={required}
      aria-controls={open ? uid : undefined} disabled={disabled} title={title ?? caption}
      className={clsx('search-select min-w-0 max-w-full text-left disabled:opacity-50',
        className ?? 'w-full rounded-lg bg-gray-800 border border-gray-700 px-3 py-2 text-sm text-gray-100')}
      onClick={() => open ? close() : show()}
      onKeyDown={event => {
        if (event.nativeEvent.isComposing || event.ctrlKey || event.altKey || event.metaKey) return
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
          event.preventDefault()
          show()
          if (event.key === 'ArrowUp') setCursor(nextEnabled(choices, choices.length, -1))
        } else if (event.key.length === 1 && event.key !== ' ') {
          event.preventDefault()
          show(event.key)
        }
      }}>
      <span className="flex min-w-0 items-center justify-between gap-2">
        <span className={clsx('truncate', !selected && 'text-gray-500')}>{caption}</span>
        <ChevronDown className={clsx('h-4 w-4 shrink-0 text-gray-400 transition-transform', open && 'rotate-180')} />
      </span>
    </button>
    {open && createPortal(
      <div ref={popup} className="fixed z-[1100] flex flex-col overflow-hidden rounded-lg border border-gray-700 bg-gray-900 text-sm text-gray-100 shadow-xl"
        onMouseDown={event => event.stopPropagation()} onClick={event => event.stopPropagation()}
        onKeyDown={event => {
          event.stopPropagation()
          if (event.key === 'Escape' && !event.nativeEvent.isComposing) { event.preventDefault(); close() }
        }}>
        <div className="flex shrink-0 items-center gap-2 border-b border-gray-800 px-3">
          <Search size={15} className="shrink-0 text-gray-400" />
          <input type="search" autoComplete="off" spellCheck={false} aria-label={findLabel} placeholder={findLabel}
            aria-controls={uid} aria-activedescendant={highlighted >= 0 ? uid + '-' + highlighted : undefined}
            className="min-w-0 flex-1 bg-transparent py-2.5 text-base text-gray-100 outline-none sm:text-sm"
            value={query} onChange={event => { setQuery(event.target.value); setCursor(null) }} onKeyDown={navigate} />
        </div>
        <div ref={list} id={uid} role="listbox" aria-label={label ?? caption} className="min-h-0 overflow-y-auto overscroll-contain py-1">
          {!filtered.length && <div role="status" className="px-3 py-3 text-center text-gray-400">{t('Nothing matches', 'Ничего не найдено')}</div>}
          {filtered.map((item, index) => (
            <Fragment key={item.value + ':' + index}>
              {item.group && item.group !== filtered[index - 1]?.group &&
                <div role="presentation" className="px-3 pb-1 pt-2 text-xs font-medium text-gray-400">{item.group}</div>}
              <button type="button" role="option" tabIndex={-1} id={uid + '-' + index} value={item.value}
                aria-selected={item === selected} disabled={item.disabled} data-highlighted={index === highlighted || undefined}
                onMouseDown={event => event.preventDefault()} onClick={() => pick(item)}
                onMouseMove={() => { if (!item.disabled) setCursor(index) }}
                className={clsx('flex w-full items-center gap-2 px-3 py-2 text-left disabled:cursor-not-allowed disabled:opacity-40',
                  index === highlighted && 'bg-gray-800', item === selected ? 'text-brand-600 dark:text-brand-300' : 'text-gray-200')}>
                <span className="min-w-0 flex-1 break-words">
                  {item.label}{item.hint && <span className="block text-xs text-gray-400">{item.hint}</span>}
                </span>
                {item === selected && <Check size={15} className="shrink-0" />}
              </button>
            </Fragment>
          ))}
        </div>
        {footer && <div className="shrink-0 border-t border-gray-800 px-3 py-2">{footer}</div>}
      </div>, document.body)}
  </>
}
