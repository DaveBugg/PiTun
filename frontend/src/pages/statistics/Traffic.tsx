import { useId, useState } from 'react'
import { ArrowDown, ArrowUp, ChevronRight, Globe, Network, Router, Server } from 'lucide-react'
import { useT } from '@/hooks/useT'
import { formatBytes, formatUptime } from '@/lib/trafficFormat'
import type { TrafficPeer, TrafficRoute, TrafficSnapshot } from '@/types'

type Metric = 'both' | 'downlink' | 'uplink'
const amount = (r: TrafficRoute, m: Metric) => m === 'both' ? r.downlink + r.uplink : r[m]
const address = (ip: string, port: number) => (ip.includes(':') ? '[' + ip + ']' : ip) + ':' + port
const colors = ['text-brand-600 dark:text-brand-400', 'text-violet-600 dark:text-violet-400',
  'text-emerald-600 dark:text-emerald-400', 'text-amber-600 dark:text-amber-400', 'text-pink-600 dark:text-pink-400']
export const panel = 'rounded-xl border border-gray-800 bg-gray-950/60 p-3 sm:p-4 min-w-0'
export const link = 'inline-flex items-center gap-1 text-xs font-medium text-brand-700 dark:text-brand-300 hover:underline'
export const pill = 'rounded-lg bg-gray-900 border border-gray-800 inline-flex p-0.5 text-xs'
export const segment = 'inline-flex items-center gap-1 px-2 sm:px-2.5 py-1.5 rounded-md text-gray-400 aria-pressed:bg-brand-600/15 aria-pressed:text-brand-700 dark:aria-pressed:text-brand-300 aria-pressed:font-semibold hover:text-gray-100'
const detail = 'grid gap-3 bg-gray-900/70 border border-gray-800 p-3 rounded-lg text-xs text-gray-400 sm:grid-cols-2 lg:grid-cols-4 [overflow-wrap:anywhere]'
const chevron = 'h-4 w-4 shrink-0 text-gray-500 transition-transform group-aria-expanded:rotate-90'

export function Summary({ cells, compact = false }: { cells: [string, string | number][]; compact?: boolean }) {
  return <dl className={compact ? 'grid gap-1.5 grid-cols-3' : 'grid gap-2 sm:grid-cols-3'}>
    {cells.map(([label, value]) => <div key={label} className={'rounded-lg bg-gray-900/70 py-2 ' + (compact
      ? 'px-1 text-center sm:px-3 sm:text-left [overflow-wrap:anywhere]' : 'flex items-center justify-between gap-2 sm:block px-3')}>
      <dt className="text-xs text-gray-400">{label}</dt>
      <dd className="text-lg tabular-nums text-gray-100 font-semibold">{value}</dd>
    </div>)}
  </dl>
}

// The two ends use the same order. A thin centre line keeps the smallest flows visible.
function Ribbons({ shares }: { shares: number[] }) {
  const id = useId()
  const height = shares.length * 52
  const spread = Math.min(136, height * .8)
  let y = (height - spread) / 2
  return <svg viewBox={`0 0 220 ${height}`} preserveAspectRatio="none" aria-hidden="true"
    className="absolute inset-0 w-full h-full overflow-visible">
    {shares.map((share, i) => {
      const start = y
      y += (spread - (shares.length - 1) * 2) * share
      const end = y
      y += 2
      const mid = 26 + 52 * i
      const size = 17 * Math.sqrt(share)
      const gradient = id + '-' + i
      return <g key={i} className={colors[i % colors.length]}>
        <defs><linearGradient id={gradient}>
          <stop stopColor="currentColor" stopOpacity=".09" />
          <stop offset="1" stopColor="currentColor" stopOpacity=".48" />
        </linearGradient></defs>
        <path d={`M0 ${start} C98 ${start} 116 ${mid-size} 220 ${mid-size} V${mid+size} C116 ${mid+size} 98 ${end} 0 ${end} Z`} fill={`url(#${gradient})`} />
        <path d={`M0 ${(start+end)/2} C98 ${(start+end)/2} 116 ${mid} 220 ${mid}`}
          stroke="currentColor" strokeWidth="1.5" vectorEffect="non-scaling-stroke" fill="none" />
      </g>
    })}
  </svg>
}

export function TrafficOverview({ snapshot, onPeers }: {
  snapshot: TrafficSnapshot
  onPeers: (peer?: TrafficPeer) => void
}) {
  const t = useT()
  const locale = t('en', 'ru')
  const bytes = (n: number) => formatBytes(n, locale)
  const [metric, setMetric] = useState<Metric>('both')
  const [expanded, setExpanded] = useState('')
  const [all, setAll] = useState(false)
  const { routes, uptime, active_node_id: active } = snapshot
  const sorted = routes.filter(r => amount(r, metric) > 0).sort((a, b) => amount(b, metric) - amount(a, metric))
  const sum = (items: TrafficRoute[], key: Metric) => items.reduce((total, r) => total + amount(r, key), 0)
  const total = sum(routes, metric)
  const rest = sorted.slice(5)
  const groups = rest.length > 1
  const displayed = groups ? [...sorted.slice(0, 5), {
    tag: '', node: null, hour: null, downlink: sum(rest, 'downlink'), uplink: sum(rest, 'uplink'),
  }] : sorted
  const open = sorted.find(r => r.tag === expanded)
  const peer = open?.node && snapshot.peers?.find(p => p.matches.some(m => m.id === open.node?.id))
  const labels = { both: t('Total', 'Всего'), downlink: t('Received', 'Получено'), uplink: t('Sent', 'Отправлено') }
  function row(r: TrafficRoute, i: number) {
    const n = r.node
    const direct = r.tag === 'direct'
    const Icon = n ? Server : direct ? Globe : Network
    const name = n?.host ?? (!r.tag ? t(`Other routes (${rest.length})`, `Другие выходы (${rest.length})`)
      : direct ? t('Direct', 'Напрямую') : r.tag)
    const subtitle = n ? [n.protocol.toUpperCase(), n.country, '#' + n.id].filter(Boolean).join(' · ')
      : direct ? t('Without proxy', 'Без прокси') : r.tag ? t('Xray outbound', 'Выход Xray') : t('Show separately', 'По направлениям')
    const share = amount(r, metric) / total
    return <button key={r.tag} type="button" aria-expanded={r.tag ? r.tag === expanded : all}
      onClick={() => {
        if (r.tag) setExpanded(expanded === r.tag ? '' : r.tag)
        else { setAll(!all); setExpanded('') }
      }}
      className="group w-full text-left flex items-center gap-2 min-h-[52px] sm:h-[52px] py-1 sm:px-2 rounded-lg hover:bg-gray-800/60 aria-expanded:bg-gray-800/60">
      <span className={`relative grid place-items-center shrink-0 h-7 w-7 rounded-lg ${colors[i % colors.length]}`}>
        <span className="absolute inset-0 bg-current opacity-10 rounded-lg" /><Icon className="h-4 w-4" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-xs sm:text-sm font-semibold text-gray-100 [overflow-wrap:anywhere] sm:truncate" title={name}>{name}</span>
        <span className="block text-[11px] text-gray-400 sm:truncate" title={subtitle}>{subtitle}</span>
        <span className={`block sm:hidden h-1 min-w-0.5 rounded-full bg-current mt-1.5 ${colors[i % colors.length]}`} style={{ width: (100 * share) + '%' }} />
      </span>
      <span className="shrink-0 text-right text-xs tabular-nums text-gray-100 font-medium">
        {bytes(amount(r, metric))}
        <span className="block lg:inline-block lg:w-16 text-gray-400 font-normal">{(100 * share).toLocaleString(locale, { maximumFractionDigits: 1 })}%</span>
      </span>
      <ChevronRight className={chevron} />
    </button>
  }
  return <section className={panel + ' space-y-3'}>
    <div className="flex items-center justify-between flex-wrap gap-2">
      <div>
        <h2 className="text-sm font-semibold text-gray-100">{t('Traffic by route', 'Куда идёт трафик')}</h2>
        <p className="text-xs text-gray-400">{t('Main Xray', 'Основной Xray')} · {uptime == null
          ? t('Stopped', 'Остановлен') : t('Since start', 'С запуска') + ' · ' + formatUptime(uptime, locale === 'ru')}</p>
      </div>
      <div className={pill}>
        {(['both', 'downlink', 'uplink'] as const).map(m => <button key={m} className={segment} aria-pressed={metric === m}
          onClick={() => { setMetric(m); setExpanded(''); setAll(false) }}>
          {m === 'uplink' ? <ArrowUp size={13} /> : m === 'downlink' ? <ArrowDown size={13} /> : null}{labels[m]}
        </button>)}
      </div>
    </div>
    {total > 0 ? <div className="grid sm:grid-cols-[minmax(114px,1fr)_minmax(62px,1.45fr)_minmax(252px,3.2fr)] items-center gap-1">
      <div className="flex flex-wrap gap-1.5 sm:block items-center justify-between sm:space-y-1">
        <div className="inline-flex items-center gap-1 text-xs text-gray-400"><Router size={15} />{metric === 'both' ? t('All traffic', 'Весь трафик') : labels[metric]}</div>
        <div className="text-xl xl:text-2xl font-semibold text-gray-100 tabular-nums">{bytes(total)}</div>
        <div className="text-[11px] text-gray-400">↓ {bytes(sum(routes, 'downlink'))} · ↑ {bytes(sum(routes, 'uplink'))}</div>
      </div>
      <div className="hidden sm:block relative self-stretch">
        <Ribbons shares={displayed.map(r => amount(r, metric) / total)} />
      </div>
      <div className="min-w-0">{displayed.map(row)}</div>
    </div> : <p className="text-sm text-gray-400 py-4">{t('No traffic counters for this direction.', 'Нет счётчиков для этого направления.')}</p>}
    {all && groups && <div className="max-h-64 overflow-auto border-t border-gray-800">{rest.map(row)}</div>}
    {open && <div className={detail}>
      {open.node ? <>
        <div>{t('Configured server', 'Сервер ноды')}<div className="text-gray-100 font-mono">{address(open.node.host, open.node.port)}</div></div>
        <div>{t('Last checked exit IP', 'IP выхода при проверке')}<div className="text-gray-100">{open.node.exit_ip || '—'}</div></div>
      </> : <div>{open.tag}</div>}
      <div>{t('Received / sent', 'Получено / отправлено')}<div className="text-gray-100">{bytes(open.downlink)} / {bytes(open.uplink)}</div></div>
      {open.hour && <div>{t('Last hour · TCP attempts / errors', 'За час · попытки TCP / ошибки')}<div className="text-gray-100">{open.hour.attempts} / {open.hour.errors}</div></div>}
      {peer && <button className={link} onClick={() => onPeers(peer)}>{t('Related TCP', 'Связанные TCP')} →</button>}
    </div>}
    <div className="flex flex-wrap justify-between items-center gap-2 border-t border-gray-800 pt-3 text-xs text-gray-400">
      <span>{active ? t('Selected node', 'Выбрана нода') + ' #' + active : t('No node selected', 'Нода не выбрана')}</span>
      <button className={link} onClick={() => onPeers()}>{snapshot.sockets == null ? t('Connections', 'Соединения')
        : t(`${snapshot.sockets} TCP connections · ${snapshot.pairs} peers`, `${snapshot.sockets} TCP-соединений · ${snapshot.pairs} адресов`)} →</button>
    </div>
  </section>
}

export function Connections({ snapshot, selected, onLookup }: {
  snapshot: TrafficSnapshot
  selected?: TrafficPeer
  onLookup: (host: string, hidden: boolean) => void
}) {
  const t = useT()
  const [expanded, setExpanded] = useState(selected ? address(selected.ip, selected.port) : '')
  const { peers, pairs, sockets } = snapshot
  const rows = [...(peers ?? [])]
  if (selected) rows.sort((a, b) => Number(b.ip === selected.ip && b.port === selected.port) - Number(a.ip === selected.ip && a.port === selected.port))
  return <section className={panel + ' space-y-3'}>
    <h2 className="text-sm text-gray-100 font-semibold">{t('Open Xray connections', 'Открытые соединения Xray')}</h2>
    {peers == null ? <p className="text-sm text-gray-400">{t('TCP snapshot unavailable. Check that Xray is running.', 'Снимок TCP недоступен. Проверьте, запущен ли Xray.')}</p> : <>
      <Summary cells={[
        [t('Established TCP', 'Установленных TCP'), sockets ?? 0],
        [t('Public IP and port pairs', 'Публичных пар IP и порт'), pairs ?? 0],
        [t('Node matches in this list', 'Соединений с совпадениями в списке'), peers.reduce((n, p) => n + (p.matches.length ? p.count : 0), 0)],
      ]} />
      <p className="text-xs text-gray-400">{t('Main Xray only. These are public TCP peers, including intermediary proxies. A DNS match is an estimate. It cannot identify the final site or client.',
        'Только публичные TCP-соединения основного Xray. Адрес может принадлежать промежуточному прокси. Совпадение по DNS предположительное. По нему нельзя определить конечный сайт или клиента.')}</p>
      {(pairs ?? 0) > peers.length && <p className="text-xs text-gray-400">{t('Showing the 100 busiest addresses.', 'Показаны 100 адресов с наибольшим числом соединений.')}</p>}
      <div className="divide-y divide-gray-800">
        <div className="grid grid-cols-[1fr_34%_40px] gap-2 py-2 text-xs text-gray-400">
          <span>{t('Remote address', 'Внешний адрес')}</span><span>{t('Match', 'Совпадение')}</span><span className="text-right">TCP</span>
        </div>
        {rows.map(p => {
          const key = address(p.ip, p.port)
          const ids = p.matches.map(m => '#' + m.id).join(', ')
          const match = p.matches.some(m => m.source === 'ip') ? t('IP + port', 'IP и порт') : t('DNS + port', 'DNS и порт')
          return <div key={key}>
            <button type="button" onClick={() => setExpanded(expanded === key ? '' : key)}
              aria-expanded={expanded === key}
              className="group w-full grid grid-cols-[1fr_34%_40px] items-center gap-2 py-3 text-left hover:bg-gray-900/70 text-xs sm:text-sm">
              <span className="flex gap-1 items-center font-mono text-gray-100 min-w-0">
                <ChevronRight className={chevron} /><span className="[overflow-wrap:anywhere]">{p.ip.includes(':') ? '[' + p.ip + ']' : p.ip}<wbr />:{p.port}</span>
              </span>
              <span className="min-w-0 text-xs text-gray-400">{ids ? <><span className="text-brand-700 dark:text-brand-300">{match}</span><span className="block truncate">{ids}</span></> : '—'}</span>
              <span className="text-right tabular-nums text-gray-100">{p.count}</span>
            </button>
            {expanded === key && <div className="mb-2 rounded-lg bg-gray-900 p-3 text-xs text-gray-400 space-y-2">
              {!ids && t('No matches in node settings or saved DNS answers.', 'Совпадений в настройках нод и сохранённых ответах DNS нет.')}
              {p.matches.map(m => <div key={m.id} className="flex items-center gap-2 flex-wrap [overflow-wrap:anywhere]">
                <span>#{m.id} · {m.host} · {m.source === 'ip' ? t('IP + port', 'IP и порт') : t('DNS answer + port', 'Ответ DNS и порт')}</span>
                {m.source === 'dns' && <button className={link} onClick={() => onLookup(m.host, m.hidden)}>{t('View DNS record', 'Открыть запись DNS')} →</button>}
              </div>)}
            </div>}
          </div>
        })}
      </div>
    </>}
  </section>
}
