import { createContext, memo, useContext, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Activity, ChevronDown } from 'lucide-react'
import { clsx } from 'clsx'

import { endpointsApi, systemApi } from '@/api/client'
import { useT } from '@/hooks/useT'
import type { CheckCause, ConnectionLive, ConnectionMarker, ConnectionPeriod, ConnectionSeries, ConnectionStream, ProxyEndpoint } from '@/types'

// One timer for the page, even with hundreds of subscription nodes.
const LiveContext = createContext<ConnectionLive | 'loading' | 'unavailable' | null>(null)

export function ConnectionProvider({ children }: { children: ReactNode }) {
  const { data, isError } = useQuery({
    queryKey: ['connections', 'live'],
    queryFn: () => systemApi.getConnectionLive(),
    refetchInterval: 2000,
    retry: false,
  })
  return (
    <LiveContext.Provider value={isError ? 'unavailable' : data ?? 'loading'}>
      {children}
    </LiveContext.Provider>
  )
}

const tones = {
  muted: 'text-gray-500 dark:text-gray-400',
  good: 'text-emerald-700 dark:text-emerald-400',
  warn: 'text-amber-700 dark:text-amber-300',
  bad: 'text-red-700 dark:text-red-400',
  action: 'text-brand-700 dark:text-brand-300',
}
const emptyBars = Array<number>(15).fill(0)

type MonitorTarget =
  | { nodeId: number; dashboard?: boolean; endpoint?: never }
  | { endpoint: ProxyEndpoint; nodeId?: never; dashboard?: never }

function endpointStream(live: ConnectionLive, endpoint: ProxyEndpoint): ConnectionStream | 'unavailable' {
  if (!endpoint.enabled || !endpoint.running) return { state: 'stopped', nodes: {} }
  const stream = live.endpoints?.[endpoint.id]
  // The endpoint list and counter snapshot have different poll intervals.
  if (!stream || stream.pid !== endpoint.pid) return 'unavailable'
  return stream
}

function aggregate(nodes: ConnectionStream['nodes']) {
  const errors = [...emptyBars]
  let attempts = 0
  for (const row of Object.values(nodes)) {
    attempts += row.attempts
    row.errors.forEach((value, i) => { errors[i] += value })
  }
  return { attempts, errors }
}

function liveStatus(t: ReturnType<typeof useT>, live: ConnectionStream | 'loading' | 'unavailable',
                    errors: number, attempts: number, phase: ConnectionLive['phase'],
                    switched: boolean): [keyof typeof tones, string] {
  if (live === 'loading') return ['muted', t('Reading traffic…', 'Загрузка…')]
  if (!live || live === 'unavailable') return ['muted', t('No data', 'Нет данных')]
  if (live.state === 'stopped') return ['muted', t('Xray stopped', 'Xray остановлен')]
  if (live.state === 'disabled') return ['muted', t('Monitor unavailable', 'Монитор недоступен')]
  if (phase) {
    switch (phase.state) {
      case 'checking': return ['warn', t('Checking connection', 'Проверяем связь')]
      case 'reserve': return ['action', t('Trying backups', 'Проверяем резерв')]
      case 'unchanged': return ['bad', t('No working backup', 'Резерв недоступен')]
    }
  }
  if (errors) return ['warn', t('TCP errors', 'Есть ошибки TCP')]
  if (switched) return ['action', t('Switched to backup', 'Перешли на резерв')]
  return attempts
    ? ['good', t('No TCP errors', 'Ошибок TCP нет')]
    : ['muted', t('No TCP traffic', 'Нет трафика TCP')]
}

function clock(ts: number, date = false) {
  const d = new Date(ts * 1000)
  return (date ? d.toLocaleDateString(undefined, { day: '2-digit', month: 'short' }) + ' ' : '') +
    d.toLocaleTimeString(undefined, { hour12: false })
}

function checkLabel(t: ReturnType<typeof useT>, cause: CheckCause) {
  return {
    internet: t('Internet check', 'Проверка интернета'),
    node: t('Node reachability', 'Доступность ноды'),
    burst: t('Web checks after TCP errors', 'Веб-проверки после ошибок TCP'),
  }[cause]
}

function markerText(t: ReturnType<typeof useT>, marker: ConnectionMarker) {
  const reasons = {
    manual: t('Manual switch', 'Ручная смена'),
    scheduled: t('Scheduled rotation', 'По расписанию'),
    rotation: t('Rotate now', 'Ротация вручную'),
    failover: t('Failover', 'При сбое'),
  }
  const parts = [clock(marker.ts, true), reasons[marker.reason], '#' + marker.previous_id + ' → #' + marker.next_id,
    t('TCP errors ', 'Ошибок TCP ') + marker.errors]
  if (marker.cause) parts.push(checkLabel(t, marker.cause))
  if (marker.failed_checks != null) {
    parts.push(t('Failed checks before switch ', 'Неудачных проверок перед сменой ') + marker.failed_checks +
      (marker.cause === 'burst' ? t(' of 4', ' из 4') : ''))
  }
  return parts.join(' · ')
}

export function ConnectionMonitor(target: MonitorTarget) {
  const t = useT()
  const snapshot = useContext(LiveContext)
  const [open, setOpen] = useState(false)
  if (!snapshot) return null
  const { nodeId, endpoint } = target
  const live = endpoint && typeof snapshot === 'object' ? endpointStream(snapshot, endpoint) : snapshot
  const current = typeof live === 'object' && live.state === 'running' ? live : null
  const node = current && (endpoint ? aggregate(current.nodes) : current.nodes[nodeId])
  const bars = node?.errors ?? emptyBars
  const errors = bars.reduce((a, b) => a + b, 0)
  const main = !endpoint && current && typeof snapshot === 'object' ? snapshot : null
  const phase = main?.phase && main.phase.node_id === nodeId ? main.phase : null
  const last = main?.last_switch
  const recent = last && main.ts - last.ts < 90 && (last.next_id === nodeId || last.previous_id === nodeId)
  const switched = Boolean(recent && last.next_id === nodeId && last.reason === 'failover')
  const [tone, label] = liveStatus(t, live, errors, node?.attempts ?? 0, phase, switched)
  return (
    <div className="mt-3 border-t border-gray-800 pt-2 text-xs tabular-nums">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
        className="flex min-h-8 w-full items-center gap-2 rounded-md text-left hover:bg-gray-800/40">
        <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-1">
          <span className={clsx('mr-auto inline-flex items-center gap-1.5 font-medium', tones[tone])}>
            <Activity className="h-4 w-4 shrink-0" />{label}
          </span>
          {current && (
            <span className="inline-flex flex-wrap items-center gap-2 text-gray-400">
              <span className="flex h-5 items-end gap-0.5" aria-hidden="true">
                {bars.map((n, i) => <span key={i} style={{ height: n ? Math.min(20, 4 + 4 * n) : 3 }}
                  className={clsx('w-1 rounded-sm', n > 2 ? 'bg-red-500' : n ? 'bg-amber-500' : 'bg-gray-400/50')} />)}
              </span>
              {t('Errors ', 'Ошибок ')}{errors}{t(' in 15s', ' за 15 с')}
            </span>
          )}
        </span>
        <ChevronDown className={clsx('h-4 w-4 shrink-0 text-gray-400 transition-transform', open && 'rotate-180')} />
      </button>
      {recent && <p className={clsx('mt-1', tones.action)}>{markerText(t, last)}</p>}
      {open && (
        <div className="mt-2 space-y-3">
          {current && <p className="text-gray-400">
            {t('TCP connection attempts in 15s', 'Попыток подключения по TCP за 15 с')} · {endpoint ? ':' + endpoint.socks_port : '#' + nodeId} · {node?.attempts ?? 0}
          </p>}
          {endpoint && <p className="text-gray-400">
            {t('Only this port is counted. Its errors cannot switch the main node or restart other ports.',
              'Учитывается только этот порт. Его ошибки не переключают основную ноду и не перезапускают другие порты.')}
          </p>}
          {endpoint && current && Object.keys(current.nodes).length > 0 && (
            <ul className="max-h-24 space-y-1 overflow-y-auto text-gray-400">
              {Object.entries(current.nodes).map(([id, row]) => (
                <li key={id}>#{id} · {t('Attempts ', 'Попыток ')}{row.attempts} · {t('Errors ', 'Ошибок ')}{row.errors.reduce((a, b) => a + b, 0)}</li>
              ))}
            </ul>
          )}
          {typeof live === 'object' && live.state === 'disabled' && <p className="text-gray-400">
            {t('Check the Xray log level. Monitoring needs warning, info or debug.',
              'Проверьте уровень логов Xray. Для мониторинга нужен warning, info или debug.')}
            {endpoint && t(' If this port started with logging disabled, restart just this port after changing the level.',
              ' Если порт запускался при уровне error или none, после смены уровня перезапустите только этот порт.')}
          </p>}
          <History {...target} />
        </div>
      )}
    </div>
  )
}

const History = memo(function History({ nodeId, dashboard = false, endpoint }: MonitorTarget) {
  const t = useT()
  const [period, setPeriod] = useState<ConnectionPeriod>('15m')
  const [all, setAll] = useState(dashboard)
  const id = all ? undefined : nodeId
  const { data, isError, refetch } = useQuery({
    queryKey: endpoint
      ? ['connections', 'endpoint', endpoint.id, endpoint.created_at, period]
      : ['connections', 'history', period, id],
    queryFn: () => endpoint
      ? endpointsApi.getConnectionHistory(endpoint.id, period)
      : systemApi.getConnectionHistory(period, id),
    refetchInterval: period === '15m' ? 5000 : 30000,
    retry: false,
  })
  const intervals = { '15m': t('15 min', '15 мин'), '1h': t('1 h', '1 ч'), '24h': t('24 h', '24 ч'), '7d': t('7 days', '7 дн') }
  return (
    <div className="space-y-2 rounded-lg border border-gray-800 bg-gray-900/30 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <strong className="font-medium text-gray-200">{t('TCP errors', 'Ошибки TCP')} · {endpoint ? ':' + endpoint.socks_port : all ? t('Main process', 'Основной процесс') : '#' + nodeId}</strong>
        <div className="inline-flex flex-wrap rounded-lg border border-gray-700 p-0.5">
          {(Object.keys(intervals) as ConnectionPeriod[]).map(key => (
            <button type="button" key={key} aria-pressed={period === key} onClick={() => setPeriod(key)}
              className={clsx('rounded-md px-2 py-1.5', period === key ? 'bg-brand-600 text-white' : 'text-gray-400 hover:text-gray-200')}>
              {intervals[key]}
            </button>
          ))}
        </div>
      </div>
      {dashboard && <label className="inline-flex cursor-pointer items-center gap-2 text-gray-400">
        <input type="checkbox" className="accent-brand-600" checked={!all} onChange={() => setAll(!all)} />
        {t('Only current node', 'Только текущая нода')} #{nodeId}
      </label>}
      {isError ? <button className={tones.action} type="button" onClick={() => refetch()}>
        {t('History unavailable. Retry', 'История недоступна. Повторить')}
      </button> : data ? (
        <Timeline key={period + ':' + id} series={data} showSwitches={!endpoint} />
      ) : <p className="text-gray-400">{t('Loading history…', 'Загружаем историю…')}</p>}
    </div>
  )
})

function Timeline({ series, showSwitches }: { series: ConnectionSeries; showSwitches: boolean }) {
  const t = useT()
  const { points, start, step, until } = series
  const switches = showSwitches ? series.switches : []
  const checks = showSwitches ? series.checks ?? [] : []
  const [cursor, setCursor] = useState<number | null>(null)
  const total = points.reduce((r, p) => ({ errors: r.errors + p.errors, attempts: r.attempts + p.attempts }), { errors: 0, attempts: 0 })
  if (!total.attempts && !total.errors && !switches.length && !checks.length)
    return <p className="text-gray-400">{t('No observations during this period', 'За этот период данных нет')}</p>
  const peak = Math.max(1, ...points.map(p => p.errors))
  const width = 1000 / points.length
  const bin = (ts: number) => Math.floor((ts - start) / step)
  const index = cursor !== null && cursor >= start ? Math.min(bin(cursor), points.length - 1) : points.length - 1
  const stamp = start + step * index
  const selected = points[index]
  const events = switches.filter(m => bin(m.ts) === index)
  const failed = checks.filter(c => bin(c.ts) === index)
  const checkBins = new Set(checks.map(c => bin(c.ts)))
  const switchKinds = {
    scheduled: { color: 'bg-brand-500', label: t('Scheduled', 'По расписанию') },
    failover: { color: 'bg-red-500', label: t('Failover', 'При сбое') },
    manual: { color: 'bg-violet-400', label: t('Manual', 'Вручную') },
  }
  // Keep different reasons visible even in the same hourly bin.
  const marks = Object.entries(switchKinds).flatMap(([kind, style]) => {
    const bins = new Set(switches.filter(m => (m.reason === 'rotation' ? 'manual' : m.reason) === kind)
      .map(m => bin(m.ts)))
    return [...bins].map(i => ({ ...style, kind, i }))
  })
  const details = [
    ...events.map(m => markerText(t, m)),
    ...failed.map(c => '#' + c.node_id + ' · ' + checkLabel(t, c.cause) +
      t(' · Failures in interval ', ' · Сбоев за интервал ') + c.failures),
  ]
  const counts = (p: typeof selected) => t('Errors ', 'Ошибок ') + p.errors + t(' · Attempts ', ' · Попыток ') + p.attempts
  const readout = clock(stamp, step >= 300) + ' – ' + clock(Math.min(until, stamp + step - 1)) + ' · ' + counts(selected)
  return (
    <div className="space-y-2 text-gray-400">
      <div className="flex flex-wrap justify-between gap-x-3">
        <span>{counts(total)}</span>
        {checks.length > 0 && <span className="text-yellow-800 dark:text-yellow-400">
          {t('Failed checks', 'Неудачные проверки')} · {checks.reduce((n, c) => n + c.failures, 0)}
        </span>}
        {showSwitches && <span className={tones.action}>{t('Switches', 'Переключения')} · {switches.length}{switches.length >= 500 ? '+' : ''}</span>}
      </div>
      <div role="slider" aria-label={t('TCP error history', 'История ошибок TCP')} tabIndex={0}
        aria-valuemin={0} aria-valuemax={points.length - 1} aria-valuenow={index}
        aria-valuetext={[readout, ...details].join(' · ')}
        className="relative cursor-crosshair touch-pan-y rounded-md bg-gray-800/40 focus-visible:outline-brand-500"
        onKeyDown={e => {
          const next = { ArrowLeft: index - 1, ArrowRight: index + 1, ArrowUp: index + 1, ArrowDown: index - 1,
            Home: 0, End: points.length - 1 }[e.key]
          if (next === undefined) return
          e.preventDefault()
          setCursor(start + Math.max(0, Math.min(points.length - 1, next)) * step)
        }}
        onPointerMove={pick} onPointerDown={pick}>
        <svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true" className="h-24 w-full">
          <rect x={index * width} width={width} height={100} className="fill-brand-500/25" />
          {points.map((p, i) => {
            const h = p.errors ? Math.max(6, p.errors / peak * 90) : p.attempts ? 3 : 0
            return h ? <rect key={i} x={i * width + 0.5} width={width - 1} y={100 - h} height={h}
              className={p.errors ? 'fill-orange-500' : 'fill-emerald-500/60'} /> : null
          })}
        </svg>
        {marks.map(({ kind, color, i }) => (
          <span aria-hidden="true" key={kind + i} style={{ left: (i + 0.5) * 100 / points.length + '%' }}
            className={clsx('absolute bottom-1 w-0.5 -translate-x-1/2', color,
              kind === 'scheduled' ? 'top-1' : kind === 'failover' ? 'top-3' : 'top-5')}>
            <span className={clsx('absolute left-1/2 h-2 w-2 -translate-x-1/2 -translate-y-1/2',
              kind === 'failover' ? 'rounded-sm' : 'rounded-full', color)} />
          </span>
        ))}
        {[...checkBins].map(i => (
          <span aria-hidden="true" key={i} style={{ left: (i + 0.5) * 100 / points.length + '%' }}
            className="absolute top-7 h-2 w-2 -translate-x-1/2 rotate-45 bg-yellow-400 ring-1 ring-gray-900" />
        ))}
      </div>
      <div className="flex justify-between gap-2 text-[10px]">
        <span>{clock(start, step >= 300)}</span><span>{clock(until, step >= 300)}</span>
      </div>
      <p className="flex flex-wrap gap-x-3 gap-y-1 text-[11px]">
        <span><span className="mr-1 inline-block h-2 w-2 rounded-sm bg-orange-500" />{t('TCP errors', 'Ошибки TCP')}</span>
        <span><span className="mr-1 inline-block h-2 w-2 rounded-sm bg-emerald-500" />{t('Traffic without TCP errors', 'Трафик без ошибок TCP')}</span>
        {checks.length > 0 && <span><span className="mr-1 inline-block h-2 w-2 rotate-45 bg-yellow-400" />
          {t('Failed check', 'Сбой проверки')}</span>}
        {Object.entries(switchKinds).map(([kind, { color, label }]) => marks.some(m => m.kind === kind) &&
          <span key={kind}><span className={clsx('mr-1 inline-block h-2 w-2', color,
            kind === 'failover' ? 'rounded-sm' : 'rounded-full')} />{label}</span>)}
      </p>
      <p className="text-gray-300">{readout}</p>
      {details.length > 0 && <div className="max-h-28 overflow-y-auto">
        {details.map((line, i) => <p key={i} className={i >= events.length ? 'text-yellow-800 dark:text-yellow-400' :
          events[i].reason === 'failover' ? 'text-red-700 dark:text-red-400' : tones.action}>{line}</p>)}
      </div>}
      {switches.length > 0 && <details>
        <summary className={clsx('cursor-pointer', tones.action)}>{t('Switch log', 'Журнал переключений')}</summary>
        <ul className="mt-1 max-h-32 space-y-1 overflow-y-auto">
          {switches.map((m, i) => <li key={i}><button type="button" className="text-left hover:underline"
            onClick={() => setCursor(m.ts)}>{markerText(t, m)}</button></li>)}
        </ul>
      </details>}
    </div>
  )

  function pick(e: React.PointerEvent<HTMLDivElement>) {
    const rect = e.currentTarget.getBoundingClientRect()
    if (!rect.width) return
    const x = (e.clientX - rect.left) / rect.width * points.length
    let nearest = Math.min(points.length - 1, Math.max(0, Math.floor(x)))
    let distance = 5 * points.length / rect.width
    for (const i of [...checkBins, ...marks.map(m => m.i)]) {
      const d = Math.abs(i + 0.5 - x)
      if (d < distance) {
        nearest = i
        distance = d
      }
    }
    setCursor(start + nearest * step)
  }
}
