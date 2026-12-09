import { useEffect, useRef } from 'react'
import type { useServerTaskStream } from '@/hooks/useServerTasks'

export function LogPanel({
  frames,
  fallbackTail,
}: {
  frames: ReturnType<typeof useServerTaskStream>['frames']
  fallbackTail: string | null
}) {
  const ref = useRef<HTMLDivElement | null>(null)

  // Auto-scroll to bottom on new lines (the standard log-viewer UX).
  // Skip if user has scrolled up — implemented via a near-bottom check:
  // if they're within 60px of bottom, follow; otherwise stay put.
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 60
    if (nearBottom) el.scrollTop = el.scrollHeight
  }, [frames.length])

  const usingFallback = frames.length === 0 && fallbackTail
  const lines = usingFallback
    ? fallbackTail.split('\n').map((line, i) => ({
        kind: 'stdout' as const,
        line,
        idx: i,
      }))
    : frames.map((f, i) => ({
        kind: f.event === 'log' ? f.kind : 'stdout',
        line: f.event === 'log' ? f.line : '',
        idx: i,
      }))

  return (
    <div
      ref={ref}
      className="font-mono text-[11px] leading-snug max-h-72 overflow-y-auto p-3"
      // Keep the typical terminal vibe — soft scrollbar, monospace.
      style={{ scrollbarWidth: 'thin' }}
    >
      {lines.length === 0 ? (
        <div className="text-gray-600">…</div>
      ) : (
        lines.map((l) => (
          <div
            key={l.idx}
            className={l.kind === 'stderr' ? 'text-red-600 dark:text-red-400' : 'text-gray-300'}
          >
            {l.line || ' '}
          </div>
        ))
      )}
    </div>
  )
}
