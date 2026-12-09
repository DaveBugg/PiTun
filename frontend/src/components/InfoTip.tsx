import { useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useT } from '@/hooks/useT'
import { clsx } from 'clsx'

interface InfoTipProps {
  text: string
  className?: string
  /** 'top' (default) — tooltip appears above the icon. 'bottom' — appears below (use when the icon is near the top of the page). */
  position?: 'top' | 'bottom'
}

export function InfoTip({ text, className, position = 'top' }: InfoTipProps) {
  const t = useT()
  const id = useId()
  const trigger = useRef<HTMLSpanElement>(null)
  const tip = useRef<HTMLSpanElement>(null)
  const [open, setOpen] = useState(false)

  // Keep the bubble out of the scrollable page, even inside a narrow table or dialog.
  useLayoutEffect(() => {
    if (!open) return
    function positionTip() {
      if (!trigger.current || !tip.current) return
      const rect = trigger.current.getBoundingClientRect()
      const bubble = tip.current
      const center = rect.left + rect.width / 2
      const left = Math.max(8, Math.min(center - bubble.offsetWidth / 2, window.innerWidth - bubble.offsetWidth - 8))
      const above = rect.top - 8
      const below = window.innerHeight - rect.bottom - 8
      const belowIcon = position === 'bottom'
        ? below >= bubble.offsetHeight || below > above
        : above < bubble.offsetHeight && below > above
      const top = belowIcon ? rect.bottom + 6 : rect.top - bubble.offsetHeight - 6
      bubble.style.left = left + 'px'
      bubble.style.top = Math.max(6, Math.min(top, window.innerHeight - bubble.offsetHeight - 6)) + 'px'
    }
    positionTip()
    window.addEventListener('resize', positionTip)
    document.addEventListener('scroll', positionTip, true)
    return () => {
      window.removeEventListener('resize', positionTip)
      document.removeEventListener('scroll', positionTip, true)
    }
  }, [open, position, text])

  return (
    <span ref={trigger} tabIndex={0} role="note" aria-label={t('Help', 'Подсказка')}
      aria-describedby={open ? id : undefined}
      className={clsx('inline-flex cursor-help text-gray-600 hover:text-gray-400 text-xs select-none', className)}
      onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)}
      onFocus={() => setOpen(true)} onBlur={() => setOpen(false)}
      onClick={event => { event.preventDefault(); event.stopPropagation(); event.currentTarget.focus(); setOpen(true) }}
      onKeyDown={event => {
        if (open && event.key === 'Escape') { event.stopPropagation(); setOpen(false) }
      }}>
      ⓘ
      {open && createPortal(
        <span ref={tip} id={id} role="tooltip"
          className="pointer-events-none fixed z-[1150] w-72 max-w-[calc(100vw-1rem)] whitespace-pre-wrap break-words rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 text-xs leading-relaxed text-gray-300 shadow-xl">
          {text}
        </span>, document.body)}
    </span>
  )
}
