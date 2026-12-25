import { useEffect, useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, ChevronDown, ChevronRight, EyeOff, ListPlus, Loader2, MonitorSmartphone, Search, SlidersHorizontal, Trash2 } from 'lucide-react'
import { domainStatsApi } from '@/api/client'
import { useConfirm } from '@/components/ConfirmModal'
import { SearchableSelect } from '@/components/SearchableSelect'
import { useT } from '@/hooks/useT'
import { apiErrorText } from '@/lib/apiError'
import type { DestinationDevice, DestinationQuery, DestinationRow } from '@/types'
import { Switch } from './Filters'
import { link, panel, pill, segment, Summary } from './Traffic'

const field = 'w-full min-w-0 rounded-lg bg-gray-900 border border-gray-700 px-3 py-2 text-xs text-gray-100'
const columns = 'grid-cols-[minmax(0,1fr)_auto] md:grid-cols-[minmax(0,1.8fr)_minmax(0,1.1fr)_1fr_.7fr_1fr] items-center gap-x-3 gap-y-1 px-2'
const initial: DestinationQuery = { scope: 'main', device: '', route: '', hours: '24', q: '', sort: 'attempts', offset: 0, limit: 40 }

function distribution(row: DestinationRow, by: 'route' | 'device' = 'route') {
  const groups = new Map<string, { tag: string; attempts: number; errors: number; ports: Set<string>; routes: Set<string> }>()
  for (const path of row.paths) {
    const tag = path[by]
    const group = groups.get(tag) ?? { tag, attempts: 0, errors: 0, ports: new Set<string>(), routes: new Set<string>() }
    group.attempts += path.attempts
    group.errors += path.errors
    group.ports.add(path.network.toUpperCase() + ' ' + path.port)
    group.routes.add(path.route)
    groups.set(group.tag, group)
  }
  return [...groups.values()].sort((a, b) => b.attempts - a.attempts)
}

function deviceLabels(devices: Record<string, DestinationDevice>, t: ReturnType<typeof useT>) {
  const options = Object.entries(devices).map(([value, d]) => {
    let label = d.name || d.hostname || d.ip || d.mac || t('Former device', 'Прежнее устройство') + ' · ' + value.slice(-6)
    if (value === 'local') label = t('This box', 'Сама коробка')
    if (value === 'off') label = t('Recorded without a device', 'Без привязки к устройству')
    if (value === 'unknown') label = t('Unknown source', 'Не определено')
    if (d.ip && label !== d.ip) label += ' · ' + d.ip
    const hint = [d.hostname !== d.name && d.hostname, d.mac, d.attempts && t(`${d.attempts} attempts`, `Попытки — ${d.attempts}`)].filter(Boolean).join(' · ')
    return { label, hint, value }
  })
  options.sort((a, b) => (devices[b.value].attempts ?? 0) - (devices[a.value].attempts ?? 0) || a.label.localeCompare(b.label))
  return options
}

const color = (tag: string) => tag === 'direct' ? 'bg-emerald-500' : tag === 'block' ? 'bg-rose-500' : 'bg-brand-500'

function RouteName({ tag, labels }: { tag: string; labels: Map<string, string> }) {
  return <span className="inline-flex min-w-0 max-w-full items-center gap-1.5">
    <i className={'h-2 w-2 shrink-0 rounded-full ' + color(tag)} />
    <span className="truncate">{labels.get(tag) ?? tag}</span>
  </span>
}

function Share({ group, total, bar, children: [label, detail] }: {
  group: { attempts: number; errors: number }; total: number; bar: string; children: [ReactNode, ReactNode]
}) {
  const t = useT()
  const lang = t('en', 'ru')
  const percent = group.attempts / total * 100
  return <div className="grid gap-1.5 sm:grid-cols-[minmax(0,1.3fr)_2fr_minmax(9rem,1fr)] items-center text-xs">
    {label}
    <div className="flex items-center gap-2 tabular-nums text-gray-200">
      <div className="flex-1 rounded-full bg-gray-800 h-2 overflow-hidden">
        <div className={'h-full min-w-px rounded-full ' + bar} style={{ width: percent + '%' }} />
      </div>
      <span className="text-right w-12">{percent.toLocaleString(lang, { maximumFractionDigits: 1 })}%</span>
    </div>
    <span className="text-gray-300 tabular-nums sm:text-right">{t('Attempts', 'Попытки')} {group.attempts.toLocaleString(lang)}
      <span className={group.errors ? 'text-rose-600 dark:text-rose-400' : 'text-gray-400'}> · {t('Errors', 'Ошибки')} {group.errors}</span></span>
    {detail}
  </div>
}

type Actions = {
  onRule: (row: DestinationRow) => void
  onHide: (host: string) => void
  onFilters: () => void
}

export function Destinations({ onRule, onHide, onFilters }: Actions) {
  const t = useT()
  const confirm = useConfirm()
  const qc = useQueryClient()
  const [url, setUrl] = useSearchParams()
  const [params, setParams] = useState(() => ({ ...initial, device: url.get('device')?.match(/^\d+$/)?.[0] ?? '' }))
  const [search, setSearch] = useState('')
  const [open, setOpen] = useState('')
  const change = (patch: Partial<DestinationQuery>) => {
    setOpen('')
    if (patch.device !== undefined) {
      const next = new URLSearchParams(url)
      if (/^\d+$/.test(patch.device)) next.set('device', patch.device)
      else next.delete('device')
      setUrl(next, { replace: true })
    }
    setParams(prev => ({ ...prev, offset: 0, ...patch }))
  }
  useEffect(() => {
    if (search.trim() === params.q) return
    const id = setTimeout(() => change({ q: search.trim() }), 300)
    return () => clearTimeout(id)
  }, [search, params.q])

  const key = ['domain-stats', 'destinations']
  const result = useQuery({
    queryKey: [...key, params],
    queryFn: () => domainStatsApi.destinations(params),
    refetchOnMount: 'always', refetchInterval: 10_000, gcTime: 0, retry: 1,
  })
  const data = result.data
  useEffect(() => {
    if (data && params.offset && params.offset >= data.total) change({ offset: 0 })
  }, [data, params.offset])
  const action = useMutation({
    mutationFn: (command: boolean | 'clear' | { byDevice: boolean }) => {
      if (command === 'clear') return domainStatsApi.clearDestinations()
      if (typeof command === 'boolean') return domainStatsApi.collectDestinations(command)
      return domainStatsApi.collectDestinations(true, command.byDevice)
    },
    onSuccess: async (_, command) => {
      if (command === 'clear') {
        setSearch('')
        change(initial)
      }
      await qc.invalidateQueries({ queryKey: key })
    },
  })
  const clear = async () => {
    if (await confirm({
      title: t('Clear destination history?', 'Очистить историю назначений?'),
      body: t('All destinations for the main process and every Proxy Endpoint will be removed. DNS history and rules stay in place.',
        'Удалится вся история назначений основного процесса и всех Proxy Endpoints. История DNS и правила сохранятся.'),
      confirmLabel: t('Clear history', 'Очистить историю'), danger: true,
    })) action.mutate('clear')
  }
  const lang = t('en', 'ru')
  const fmt = (n: number) => n.toLocaleString(lang)
  const err = result.error ?? action.error
  const error = err && <p role="alert" className="text-sm text-red-600 dark:text-red-400">
    {apiErrorText(err, t('Destinations unavailable', 'Не удалось получить назначения'))}
  </p>
  if (!data) return error ?? <Loader2 className="w-5 h-5 animate-spin text-gray-400" />
  const labels = new Map(data.routes.map(r => [r.tag, r.name ? r.name + ' · #' + r.tag.slice(5) : r.tag.toUpperCase()]))
  const devices = deviceLabels(data.devices, t)
  const clients = new Map(devices.map(d => [d.value, d.label]))
  const filtered = !!params.route || !!params.q || !!params.device
  const selectDevice = (device: string) => change({ device, route: '' })
  const selectRoute = (tag: string) => change({ route: tag === params.route ? '' : tag })
  const scopes = Object.entries(data.scopes)
  const warning = 'rounded-lg px-3 py-2 text-xs bg-orange-100 text-orange-900 dark:bg-amber-900/20 dark:text-amber-300'
  const scopeName = (id: string, name: string) => id === 'main'
    ? t('Main Xray', 'Основной Xray') : name || t('Archived', 'Архив') + ' · ' + id
  return <>
    {error}
    <section className={panel + ' space-y-3'}>
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <div className="flex items-center flex-wrap gap-x-5 gap-y-1">
          <Switch label={t('Collect destinations', 'Собирать назначения')} checked={data.enabled}
            disabled={action.isPending} onChange={value => action.mutate(value)} />
          <Switch label={t('By device', 'По устройствам')} checked={data.by_device}
            disabled={action.isPending || !data.enabled} onChange={byDevice => action.mutate({ byDevice })} />
        </div>
        <div className="flex items-center gap-3">
          <button className={link} onClick={onFilters}><SlidersHorizontal size={14} />{t('Exclusions', 'Исключения')}</button>
          <button className="flex items-center gap-1 text-xs text-gray-400 hover:text-red-500" disabled={action.isPending} onClick={clear}>
            <Trash2 size={14} />{t('Clear history', 'Очистить историю')}
          </button>
        </div>
      </div>
      {!data.by_device && <p className="text-xs leading-relaxed text-gray-400">{data.enabled
        ? t('Turn on “By device” to see which device connected. Earlier entries stay unchanged.', 'Включите «По устройствам», чтобы видеть, кто подключался. Старые записи останутся без изменений.')
        : t('Turn on collection, then “By device” for a separate history for each device.', 'Чтобы видеть историю каждого устройства, включите «Собирать назначения», затем «По устройствам».')}</p>}
      <details className="text-xs text-gray-400">
        <summary className="cursor-pointer text-brand-700 dark:text-brand-300">{t('How to read the report and what is stored', 'Как читать отчёт и что хранится на коробке')}</summary>
        <p className="mt-2 leading-relaxed">{t(
          'Expand a domain or IP to compare routes. Select a route to see where it led. One connection may carry several requests. Selecting a route does not guarantee a response.',
          'Раскройте домен или IP, чтобы сравнить маршруты. Нажмите на ноду, чтобы увидеть её назначения. Одно соединение может обслуживать несколько запросов. Выбор маршрута не гарантирует ответ сайта.',
        )}</p>
        <p className="mt-2 leading-relaxed">{t(
          `Up to 7 days and ${fmt(data.max_rows)} hourly records. Xray reports destinations, ports and routes, without page URLs. Device tracking adds a device identifier or source IP. If clients share a router using NAT, only the router may be visible. DNS exclusions apply. Turning off collection keeps history.`,
          `До 7 дней и ${fmt(data.max_rows)} почасовых записей. Сохраняются назначения, порты и маршруты без ссылок на страницы. В режиме «По устройствам» добавляется идентификатор устройства или IP источника. За роутером с NAT может быть виден только роутер. Действуют исключения DNS. Остановка сбора сохраняет историю.`,
        )}</p>
      </details>
      {!data.log_level_ok && <p className={warning}>{t('Set Xray logging to warning, info or debug to see new attempts.',
        'Чтобы видеть новые попытки, установите уровень логирования Xray warning, info или debug.')}</p>}
      {(data.degraded || data.dropped > 0) && <p role="alert" className={warning}>{t(
        `Statistics may be incomplete. Skipped under load: ${fmt(data.dropped)}.`,
        `Статистика может быть неполной. Пропущено под нагрузкой — ${fmt(data.dropped)}.`,
      )}</p>}
    </section>
    <section className={panel + ' space-y-4'}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="grid gap-2 sm:grid-cols-2 w-full min-w-0 lg:flex-1 lg:max-w-2xl">
          <SearchableSelect className={field} aria-label={t('Traffic source', 'Источник трафика')} value={params.scope}
            onChange={scope => change({ scope, route: '' })}>
            {scopes.map(([id, name]) => <option value={id} key={id}>{scopeName(id, name)}</option>)}
          </SearchableSelect>
          <SearchableSelect className={field} aria-label={t('Device', 'Устройство')} value={params.device}
            placeholder={t('Device unavailable', 'Устройство недоступно')}
            searchPlaceholder={t('Name, IP or MAC', 'Имя, IP или MAC')} onChange={selectDevice}
            options={[{ value: '', label: t('All devices', 'Все устройства') }, ...devices]} />
        </div>
        <div className="flex items-center gap-3 flex-wrap">
          <span className="text-xs text-gray-400">{data.enabled
            ? t('Updated', 'Обновлено') + ' ' + new Date(data.at * 1000).toLocaleTimeString(lang)
            : t('Collection off', 'Сбор выключен')}</span>
          <div className={pill}>{(['24', '168'] as const).map(hours =>
            <button key={hours} className={segment} aria-pressed={params.hours === hours} onClick={() => change({ hours })}>
              {hours === '24' ? t('24 hours', '24 часа') : t('7 days', '7 дней')}
            </button>)}</div>
        </div>
      </div>
      <Summary compact cells={[
        [t('Destinations', 'Назначения'), fmt(data.total)], [t('Attempts', 'Попытки'), fmt(data.attempts)],
        [t('Errors', 'Ошибки'), fmt(data.errors)],
      ]} />
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-[1.4fr_1fr_1fr]">
        <label className="relative min-w-0 col-span-2 sm:col-span-1">
          <Search size={15} className="absolute left-3 top-2.5 text-gray-500" />
          <input type="search" maxLength={253} value={search} onChange={e => setSearch(e.target.value)}
            aria-label={t('Destination search', 'Поиск назначения')} placeholder={t('Domain or IP', 'Домен или IP')}
            className={field + ' pl-9'} />
        </label>
        <SearchableSelect className={field} aria-label={t('Selected route', 'Выбранный маршрут')} value={params.route}
          onChange={route => change({ route })}>
          <option value="">{t('All routes', 'Все маршруты')}</option>
          {params.route && !labels.has(params.route) && <option value={params.route}>{params.route}</option>}
          {data.routes.map(r => <option key={r.tag} value={r.tag}>{labels.get(r.tag)} · {fmt(r.attempts)}</option>)}
        </SearchableSelect>
        <SearchableSelect className={field} aria-label={t('Sort by', 'Сортировка')} value={params.sort}
          onChange={sort => change({ sort: sort as DestinationQuery['sort'] })}>
          <option value="attempts">{t('Most attempts', 'Больше попыток')}</option>
          <option value="errors">{t('Most errors', 'Больше ошибок')}</option>
          <option value="last_seen">{t('Latest first', 'Сначала новые')}</option>
        </SearchableSelect>
      </div>
      {filtered && <button className={link} onClick={() => { setSearch(''); change({ device: '', route: '', q: '' }) }}>
        {t('Reset filters', 'Сбросить фильтры')}
      </button>}
      {data.total === 0
        ? <p className="text-center rounded-lg border border-dashed border-gray-700 text-sm text-gray-400 py-8 px-3">
          {filtered ? t('No matching destinations', 'По этим фильтрам назначений нет')
            : data.enabled ? t(`Waiting for connections. New counts are saved every ${data.interval} seconds.`,
              `Ожидаем соединения. Новые счётчики сохраняются каждые ${data.interval} секунд.`)
              : t('Turn on collection above to see the routes your traffic takes.', 'Включите «Собирать назначения» выше, чтобы увидеть маршруты трафика.')}
        </p>
        : <div>
          <div className={columns + ' hidden md:grid text-xs text-gray-400 pb-2'}>
            <span>{t('Domain or IP', 'Домен или IP')}</span>
            <span>{params.sort === 'last_seen' ? t('Last route', 'Последний маршрут') : t('Route', 'Маршрут')}</span>
            <span className="text-right">{t('Attempts', 'Попытки')}</span><span className="text-right">{t('Errors', 'Ошибки')}</span>
            <span className="text-right">{t('Last seen', 'Последний раз')}</span>
          </div>
          <p className="md:hidden text-right px-2 pb-2 text-xs text-gray-400">{t('Attempts / Errors', 'Попытки / Ошибки')}</p>
          <div className="divide-y divide-gray-800 border-t border-gray-800">
            {data.items.map(row => <DestinationItem key={row.host} row={row} labels={labels} at={data.at}
              devices={clients} selectedDevice={params.device} onDevice={selectDevice} latest={params.sort === 'last_seen'}
              selected={params.route} onPick={selectRoute} expanded={open === row.host}
              onToggle={() => setOpen(open === row.host ? '' : row.host)} onHide={onHide} onRule={onRule} />)}
          </div>
        </div>}
      {data.total > params.limit && <div className="flex items-center justify-between text-xs text-gray-400">
        <button className={link + ' disabled:opacity-40'} disabled={!params.offset} onClick={() => change({ offset: params.offset - params.limit })}>← {t('Back', 'Назад')}</button>
        {params.offset + 1}–{params.offset + data.items.length} / {fmt(data.total)}
        <button className={link + ' disabled:opacity-40'} disabled={params.offset + params.limit >= data.total}
          onClick={() => change({ offset: params.offset + params.limit })}>{t('Next', 'Далее')} →</button>
      </div>}
    </section>
  </>
}

function DestinationItem({ row, labels, at, selected, expanded, onPick, onToggle, onRule, onHide, devices, selectedDevice, onDevice, latest }: Omit<Actions, 'onFilters'> & {
  latest: boolean
  row: DestinationRow; labels: Map<string, string>; at: number; selected: string; expanded: boolean
  devices: Map<string, string>; selectedDevice: string; onDevice: (device: string) => void
  onPick: (tag: string) => void; onToggle: () => void
}) {
  const t = useT()
  const lang = t('en', 'ru')
  const groups = distribution(row)
  const clients = distribution(row, 'device')
  // Keep the summary device and route on the same observation. Shares stay ranked by attempts.
  const recent = latest ? row.paths.find(path => path.last_seen === row.last_seen) : undefined
  const showDevices = !selectedDevice && clients.some(c => c.tag !== 'off')
  const elapsed = Math.max(0, at - row.last_seen)
  const last = elapsed < 60 ? t('just now', 'только что') : elapsed < 3600
    ? t(`${Math.floor(elapsed / 60)} min ago`, `${Math.floor(elapsed / 60)} мин назад`)
    : elapsed < 86400 ? t(`${Math.floor(elapsed / 3600)} h ago`, `${Math.floor(elapsed / 3600)} ч назад`)
      : t(`${Math.floor(elapsed / 86400)} d ago`, `${Math.floor(elapsed / 86400)} дн назад`)
  return <div>
    <button className={columns + ' grid w-full text-left text-xs py-3 hover:bg-gray-800/50 rounded-lg tabular-nums'}
      aria-expanded={expanded} onClick={onToggle}>
      <span className="flex items-center gap-1 min-w-0">
        {expanded ? <ChevronDown size={15} className="text-brand-500 shrink-0" /> : <ChevronRight size={15} className="text-gray-500 shrink-0" />}
        <span className="min-w-0">
          <span className="text-gray-100 font-mono break-all">{row.host}</span>
          {showDevices && <span className="flex gap-1 items-center text-gray-400 mt-1">
            <MonitorSmartphone size={13} className="shrink-0" />
            <span className="truncate">{devices.get(recent?.device ?? clients[0].tag)}</span>
            {clients.length > 1 && <span>+{clients.length - 1}</span>}
          </span>}
        </span>
      </span>
      <span className="flex gap-1 min-w-0 text-gray-300 items-center row-start-2 col-start-1 md:row-auto md:col-auto pl-5 md:pl-0">
        {groups.length > 0 && <RouteName tag={recent?.route ?? groups[0].tag} labels={labels} />}
        {groups.length > 1 && <span className="text-brand-700 dark:text-brand-300">+{groups.length - 1}</span>}
      </span>
      <span className="text-right font-medium text-gray-100">{row.attempts.toLocaleString(lang)}
        <span className="md:hidden text-gray-400"> / <span className={row.errors ? 'text-rose-600 dark:text-rose-400' : ''}>{row.errors}</span></span>
      </span>
      <span className={'hidden md:block text-right ' + (row.errors ? 'text-rose-600 dark:text-rose-400' : 'text-gray-400')}>{row.errors.toLocaleString(lang)}</span>
      <span className="text-right text-gray-400" title={new Date(row.last_seen * 1000).toLocaleString(lang)}>{last}</span>
    </button>
    {expanded && <div className="rounded-lg bg-gray-900/80 border border-gray-800 px-3 py-3 mb-2 space-y-3">
      <div className="flex flex-wrap justify-between gap-2 text-xs">
        <h3 className="text-gray-200 font-semibold">{t('Attempts by route', 'Попытки по маршрутам')}</h3>
        <span className="text-gray-400">{new Date(row.last_seen * 1000).toLocaleString(lang)}</span>
      </div>
      {groups.map(g => <Share key={g.tag} group={g} total={row.attempts} bar={color(g.tag)}>
        <button className={link + ' min-w-0 justify-self-start max-w-full'} title={selected ? t('Show all routes', 'Показать все маршруты') : t('Filter by this route', 'Показать этот маршрут')}
          onClick={() => onPick(g.tag)}><RouteName tag={g.tag} labels={labels} /><ArrowUpRight size={14} className="shrink-0" /></button>
        <span className="text-gray-400 sm:col-span-3 break-words max-h-16 overflow-y-auto">{[...g.ports].join(' · ')}</span>
      </Share>)}
      {showDevices && <div className="space-y-2 border-t border-gray-800 pt-3">
        <h3 className="text-gray-200 font-semibold text-xs">{t('Attempts by device', 'Попытки по устройствам')}</h3>
        <div className="max-h-60 overflow-y-auto space-y-3">
          {clients.map(c => <Share key={c.tag} group={c} total={row.attempts} bar="bg-violet-500">
            <button onClick={() => onDevice(c.tag)} className={link + ' min-w-0 justify-self-start max-w-full'}>
              <MonitorSmartphone size={14} className="shrink-0" /><span className="truncate">{devices.get(c.tag)}</span>
              <ArrowUpRight size={14} className="shrink-0" />
            </button>
            <div className="flex flex-wrap gap-2 sm:col-span-3 text-gray-400">
              {[...c.routes].map(tag => <RouteName key={tag} tag={tag} labels={labels} />)}
            </div>
          </Share>)}
        </div>
      </div>}
      <div className="flex items-center gap-3 flex-wrap border-t border-gray-800 pt-3">
        <button className={link} onClick={() => onRule(row)}><ListPlus size={15} />{t('Create or extend rule', 'Создать или дополнить правило')}</button>
        {!row.is_ip && <button className={link} onClick={() => onHide(row.host)}><EyeOff size={14} />{t('Hide domain', 'Скрыть домен')}</button>}
      </div>
    </div>}
  </div>
}
