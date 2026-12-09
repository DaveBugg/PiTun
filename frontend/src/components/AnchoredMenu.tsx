import { useLayoutEffect, useRef, type ReactNode } from 'react'
import { clsx } from 'clsx'

/** Keep a toolbar menu inside the visible content area beside the sidebar. */
export function AnchoredMenu({ children, className }: { children: ReactNode; className: string }) {
  const ref = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const menu = ref.current
    const anchor = menu?.parentElement
    if (!menu || !anchor) return
    const main = anchor.closest('main')
    const viewport = window.visualViewport
    const place = () => {
      const button = anchor.getBoundingClientRect()
      const bounds = main?.getBoundingClientRect()
      const x = viewport?.offsetLeft ?? 0
      const y = viewport?.offsetTop ?? 0
      const left = Math.max(bounds?.left ?? 0, x) + 8
      const right = Math.min(bounds?.right ?? innerWidth, x + (viewport?.width ?? innerWidth)) - 8
      const top = Math.max(bounds?.top ?? 0, y) + 8
      const bottom = Math.min(bounds?.bottom ?? innerHeight, y + (viewport?.height ?? innerHeight)) - 8
      const width = Math.min(320, right - left)
      const above = button.top - top - 4
      const below = bottom - button.bottom - 4
      const up = below < 300 && above > below
      const compact = Math.max(above, below) < 160
      const available = compact ? bottom - top : Math.max(0, up ? above : below)
      const edge = up ? button.top - 4 : button.bottom + 4
      Object.assign(menu.style, {
        left: Math.max(left, Math.min(button.right - width, right - width)) + 'px',
        width: width + 'px',
        top: (compact ? top : Math.min(bottom, Math.max(top, edge))) + 'px',
        maxHeight: Math.min(bottom - top, available) + 'px',
        transform: up && !compact ? 'translateY(-100%)' : '',
      })
    }
    const observer = new ResizeObserver(place)
    observer.observe(anchor)
    if (main) observer.observe(main)
    place()
    window.addEventListener('resize', place)
    document.addEventListener('scroll', place, true)
    viewport?.addEventListener('resize', place)
    viewport?.addEventListener('scroll', place)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', place)
      document.removeEventListener('scroll', place, true)
      viewport?.removeEventListener('resize', place)
      viewport?.removeEventListener('scroll', place)
    }
  }, [])

  return <div ref={ref} className={clsx('fixed overflow-y-auto overscroll-contain shadow-xl', className)}>
    {children}
  </div>
}
