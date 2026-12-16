import { SearchableSelect } from '@/components/SearchableSelect'
import { Fragment, useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, AlertTriangle, ChartNoAxesCombined, ChevronRight, Clock3, Eye, EyeOff, ListFilter, Network, RefreshCw, SlidersHorizontal, ArrowDown, ArrowUp, Eraser, ListPlus, Loader2, Search, Trash2 } from 'lucide-react'
import { balancersApi, domainStatsApi, routingApi } from '@/api/client'
import { useNodes } from '@/hooks/useNodes'
import { useConfirm } from '@/components/ConfirmModal'
import { ModalShell } from '@/components/ModalShell'
import { useRoutingSets } from '@/hooks/useRoutingSets'
import { apiErrorText } from '@/lib/apiError'
import { useT } from '@/hooks/useT'
import { Collection, DnsFilters, HideDomain, NodeSwitch, type ConfigUpdate } from './statistics/Filters'
import { Connections, TrafficOverview, link, panel, pill, segment } from './statistics/Traffic'
import { Destinations } from './statistics/Destinations'
import type { DestinationRow, DomainFilter, DomainRuleBody, DomainStatsQuery, TrafficPeer } from '@/types'

type Tab = 'destinations' | 'overview' | 'connections' | 'filters'
const PAGE = 25
type SortKey = NonNullable<DomainStatsQuery['sort']>

function fmtBytes(n: number) {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

function ago(iso: string, t: (en: string, ru: string) => string) {
  const s = Math.max(0, (Date.now() - new Date(iso.endsWith('Z') || iso.includes('+') ? iso : iso + 'Z').getTime()) / 1000)
  if (s < 90) return t('just now', 'только что')
  if (s < 5400) return t(`${Math.round(s / 60)} min ago`, `${Math.round(s / 60)} мин назад`)
  if (s < 129600) return t(`${Math.round(s / 3600)} h ago`, `${Math.round(s / 3600)} ч назад`)
  return t(`${Math.round(s / 86400)} d ago`, `${Math.round(s / 86400)} дн назад`)
}

export function DomainStats() {
  const t = useT()
  const qc = useQueryClient()
  const confirm = useConfirm()

  const [tab, setTab] = useState<Tab>('destinations')
  const [target, setTarget] = useState<DestinationRow>()
  const showTraffic = tab === 'overview' || tab === 'connections'
  const showDns = tab === 'overview' || tab === 'filters'
  const [hidden, setHidden] = useState(false)
  const [exact, setExact] = useState(false)
  const [expanded, setExpanded] = useState('')
  const [selectedPeer, setSelectedPeer] = useState<TrafficPeer>()
  const [editing, setEditing] = useState('')
  const traffic = useQuery({
    queryKey: ['traffic-snapshot'],
    queryFn: domainStatsApi.traffic,
    enabled: showTraffic,
    refetchOnMount: 'always',
    refetchInterval: 30_000,
    gcTime: 0,
    retry: 1,
  })
  const [search, setSearch] = useState('')
  const [q, setQ] = useState('')
  const [sort, setSort] = useState<SortKey>('hits')
  const [order, setOrder] = useState<'asc' | 'desc'>('desc')
  const [minHits, setMinHits] = useState(1)
  const [sinceDays, setSinceDays] = useState(0)
  const [offset, setOffset] = useState(0)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [allMatching, setAllMatching] = useState(false)
  const [ruleOpen, setRuleOpen] = useState(false)
  const [cleanOpen, setCleanOpen] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)

  // Search is sent a moment after typing stops.
  useEffect(() => {
    const id = setTimeout(() => { setQ(search.trim()); setOffset(0) }, 300)
    return () => clearTimeout(id)
  }, [search])

  const params: DomainStatsQuery = {
    q: q || undefined, sort, order,
    min_hits: minHits > 1 ? minHits : undefined,
    since_days: sinceDays > 0 ? sinceDays : undefined,
    limit: PAGE, offset,
    hidden, exact,
  }
  const { data, isLoading, error } = useQuery({
    queryKey: ['domain-stats', params],
    queryFn: () => domainStatsApi.list(params),
    refetchInterval: 30_000,
    refetchOnMount: 'always',
    enabled: showDns,
  })
  const clearSelection = () => { setPicked(new Set()); setAllMatching(false) }
  const review = (showHidden: boolean, name = '') => {
    setTab('overview')
    setHidden(showHidden)
    setExact(!!name)
    setSearch(name)
    setQ(name)
    setOffset(0)
    setSinceDays(0)
    setMinHits(1)
    setExpanded(name)
    clearSelection()
  }
  const showPeers = (peer?: TrafficPeer) => { setSelectedPeer(peer); setTab('connections') }
  const refresh = () => qc.invalidateQueries({ queryKey: ['domain-stats'] })
  const cfg = data?.config
  const [draft, setDraft] = useState<{ retention: string; maxRows: string } | null>(null)
  const retention = draft?.retention ?? String(cfg?.retention_days ?? 90)
  const maxRows = draft?.maxRows ?? String(cfg?.max_rows ?? 20000)

  const reloadFilters = async () => {
    clearSelection()
    setOffset(0)
    setExpanded('')
    setEditing('')
    await Promise.all([refresh(), qc.invalidateQueries({ queryKey: ['traffic-snapshot'] })])
  }
  const saveCfg = useMutation({
    mutationFn: (change: ConfigUpdate) => domainStatsApi.updateConfig(change),
    onSuccess: async (_, change) => {
      if (change.max_rows != null) setDraft(null)
      if (change.exclude_nodes != null) setHidden(false)
      await reloadFilters()
    },
  })
  const saveFilter = useMutation({
    mutationFn: (change: DomainFilter) => domainStatsApi.filter(change),
    onSuccess: reloadFilters,
  })
  const busy = saveCfg.isPending || saveFilter.isPending
  const filterError = saveFilter.error ? apiErrorText(saveFilter.error, t('Could not save filter', 'Не удалось сохранить фильтр')) : undefined
  const fmt = (n: number) => n.toLocaleString(t('en', 'ru'))
  const rules = cfg?.overrides ?? {}
  const filters = data?.filters
  const hiddenRows = filters?.hidden_rows ?? 0
  const nFilters = cfg ? Number(cfg.exclude_nodes) + Object.keys(rules).length : undefined
  const items = data?.items ?? []
  const maxHits = Math.max(1, ...items.map(r => r.hits))
  useEffect(() => {
    if (data && offset > 0 && offset >= data.total) setOffset(Math.max(0, Math.ceil(data.total / PAGE) - 1) * PAGE)
  }, [data, offset])
  const pageSelected = items.length > 0 && items.every((r) => picked.has(r.domain))
  const toggleAll = () => {
    const next = new Set(picked)
    if (pageSelected) items.forEach((r) => next.delete(r.domain))
    else items.forEach((r) => next.add(r.domain))
    setPicked(next)
    setAllMatching(false)
  }
  const toggle = (d: string) => {
    const next = new Set(picked)
    if (next.has(d)) next.delete(d); else next.add(d)
    setPicked(next)
    setAllMatching(false)
  }
  const selectedCount = allMatching ? (data?.total ?? 0) : picked.size

  const removeSelected = async () => {
    const ok = await confirm({
      title: t(`Remove ${selectedCount} domain(s) from the statistics?`, `Удалить ${selectedCount} доменов из статистики?`),
      body: t('Only the counters are removed — routing rules are not touched.', 'Удаляются только счётчики — правила маршрутизации не затрагиваются.'),
      confirmLabel: t('Remove', 'Удалить'),
      danger: true,
    })
    if (!ok) return
    if (allMatching) {
      setNotice(t('Narrow the search to remove by selection, or use “Clean up”.', 'Сузьте поиск, чтобы удалить выбранное, или используйте «Очистка».'))
      return
    }
    try {
      const r = await domainStatsApi.prune({ domains: [...picked] })
      setPicked(new Set())
      setNotice(t(`Removed ${r.removed}.`, `Удалено: ${r.removed}.`))
      refresh()
    } catch (e) {
      setNotice(apiErrorText(e, t('Could not remove domains', 'Не удалось удалить домены')))
    }
  }

  const sortHeader = (key: SortKey, label: string, right = false, extra = '') => (
    <th className={`px-1.5 sm:px-2 py-2 font-medium ${extra} ${right ? 'text-right' : 'text-left'}`}>
      <button
        type="button"
        onClick={() => { if (sort === key) setOrder(order === 'desc' ? 'asc' : 'desc'); else { setSort(key); setOrder(key === 'domain' ? 'asc' : 'desc') } setOffset(0) }}
        className="inline-flex items-center gap-1 hover:text-gray-200"
      >
        {label}
        {sort === key && (order === 'desc' ? <ArrowDown className="h-3 w-3" /> : <ArrowUp className="h-3 w-3" />)}
      </button>
    </th>
  )

  const tabs = [
    { id: 'destinations', name: t('Destinations', 'Назначения'), icon: ChartNoAxesCombined },
    { id: 'overview', name: t('Overview', 'Обзор'), icon: Activity },
    { id: 'connections', name: t('Connections', 'Соединения'), icon: Network, count: traffic.data?.sockets },
    { id: 'filters', name: t('DNS filters', 'Фильтры DNS'), icon: ListFilter, count: nFilters },
  ] as const
  const snap = traffic.data
  const logWarning = (
    <div className="rounded-lg border border-orange-200 bg-orange-100 px-3 py-2 text-xs text-orange-900 dark:border-amber-700/40 dark:bg-amber-900/20 dark:text-amber-300 flex items-start gap-2">
      <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
      <span>
        {t(
          'xray writes DNS lookups to its log only at level “info” or “debug”. Raise the log level in Settings, otherwise nothing is collected.',
          'xray пишет DNS-запросы в лог только на уровне «info» или «debug». Поднимите уровень логов в Настройках, иначе ничего не соберётся.',
        )}
      </span>
    </div>
  )
  const limits = <>
    <div className="flex items-center gap-2 flex-wrap text-xs text-gray-400">
      <label className="inline-flex items-center gap-1.5">
        {t('Keep for', 'Хранить')}
        <input
          type="number" min={0} max={3650} value={retention}
          onChange={(e) => setDraft({ retention: e.target.value, maxRows })}
          className="w-16 rounded-sm bg-gray-800 border border-gray-700 px-2 py-1 text-gray-100"
        />
        {t('days (0 = forever)', 'дн. (0 = бессрочно)')}
      </label>
      <label className="inline-flex items-center gap-1.5">
        {t('Max rows', 'Макс. строк')}
        <input
          type="number" min={100} max={1000000} value={maxRows}
          onChange={(e) => setDraft({ retention, maxRows: e.target.value })}
          className="w-24 rounded-sm bg-gray-800 border border-gray-700 px-2 py-1 text-gray-100"
        />
      </label>
      <button
        type="button"
        disabled={!draft || saveCfg.isPending}
        onClick={() => saveCfg.mutate({ retention_days: Number(retention), max_rows: Number(maxRows) })}
        className="rounded-lg bg-gray-800 px-3 py-1 text-gray-200 hover:bg-gray-700 disabled:opacity-40"
      >
        {t('Save limits', 'Сохранить лимиты')}
      </button>
    </div>
    {data && (
      <p className="text-xs text-gray-500">
        {t(
          `${data.summary.rows} domains · ${data.summary.total_hits} resolutions · ≈ ${fmtBytes(data.summary.approx_bytes)} on disk`,
          `${data.summary.rows} доменов · ${data.summary.total_hits} разрешений · ≈ ${fmtBytes(data.summary.approx_bytes)} на диске`,
        )}
        {data.summary.dropped > 0 && ` · ${t(`${data.summary.dropped} resolutions skipped under load`, `${data.summary.dropped} разрешений пропущено под нагрузкой`)}`}
      </p>
    )}
  </>
  return (
    <div className="p-3 sm:p-6 space-y-4 min-w-0">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <h1 className="flex items-center gap-2 text-xl font-bold text-gray-100">
          <ChartNoAxesCombined size={20} className="text-brand-700 dark:text-brand-400" />{t('Statistics', 'Статистика')}
          <span className="text-xs font-medium text-brand-700 dark:text-brand-300 rounded-md bg-brand-600/10 px-2 py-1 hidden sm:inline [overflow-wrap:anywhere]">{window.location.hostname}</span>
        </h1>
        <button type="button" className={link} disabled={traffic.isFetching || isLoading}
          aria-label={t('Refresh statistics', 'Обновить статистику')}
          onClick={() => { refresh(); if (showTraffic) traffic.refetch() }}>
          {snap && showTraffic && <><Clock3 size={13} />{new Date(snap.at).toLocaleTimeString(t('en', 'ru'))}</>}
          <RefreshCw size={14} className={traffic.isFetching ? 'animate-spin' : ''} />
        </button>
      </div>
      <nav className="grid grid-cols-2 sm:flex gap-2 sm:gap-5 border-b border-gray-800">
        {tabs.map(item => <button key={item.id} type="button" aria-pressed={tab === item.id}
          className="flex items-center gap-1.5 pb-2.5 text-xs sm:text-sm text-gray-400 border-b-2 border-transparent aria-pressed:text-brand-700 dark:aria-pressed:text-brand-300 aria-pressed:border-brand-500 hover:text-gray-100"
          onClick={() => item.id === 'connections' ? showPeers() : setTab(item.id)}>
          <item.icon className="hidden sm:block h-4 w-4" />{item.name}
          {'count' in item && item.count != null && <span className="hidden sm:inline-block text-xs bg-gray-800 text-gray-300 rounded px-1.5">{item.count}</span>}
        </button>)}
      </nav>
      {tab === 'destinations' && <Destinations onRule={row => { setNotice(null); setTarget(row) }}
        onHide={host => { saveFilter.reset(); setEditing(host) }} onFilters={() => setTab('filters')} />}
      {tab === 'destinations' && notice && <p role="status" className="text-xs text-emerald-600 dark:text-emerald-400">{notice}</p>}
      {showTraffic && traffic.isLoading && <Loader2 className="w-5 h-5 animate-spin text-gray-400" />}
      {showTraffic && traffic.error && <p role="alert" className="text-xs text-red-400">{apiErrorText(traffic.error, t('Traffic unavailable', 'Нет данных о трафике'))}</p>}
      {tab === 'overview' && snap && <TrafficOverview snapshot={snap} onPeers={showPeers} />}
      {tab === 'connections' && snap && <Connections snapshot={snap} selected={selectedPeer} onLookup={(name, hide) => review(hide, name)} />}
      {showDns && data?.config.enabled && !data.log_level_ok && logWarning}
      {showDns && error && <p role="alert" className="text-xs text-red-400">{apiErrorText(error, t('DNS statistics unavailable', 'Нет статистики DNS'))}</p>}
      {saveCfg.isError && <p role="alert" className="text-xs text-red-400">{apiErrorText(saveCfg.error, t('Could not save', 'Не удалось сохранить'))}</p>}
      {filterError && !editing && <p role="alert" className="text-xs text-red-400">{filterError}</p>}
      {tab === 'filters' && data && <DnsFilters data={data} busy={busy} save={saveCfg.mutate} limits={limits}
        onReview={review} onRemove={domain => saveFilter.mutate({ domain, mode: 'show' })} />}
      {tab === 'overview' && <section className={panel + ' space-y-3'}>
        <div className="flex justify-between items-center flex-wrap gap-2">
          <div className="flex flex-wrap gap-2 items-center">
            <h2 className="text-sm font-semibold text-gray-100">{t('DNS domains', 'Домены DNS')}</h2>
            {data && filters && <span className="text-xs text-gray-400 tabular-nums" aria-live="polite">
              {fmt(data.summary.rows - hiddenRows)} {t('domains', 'доменов')} · {fmt(data.summary.total_hits - filters.hidden_hits)} {t('resolutions', 'разрешений')}
            </span>}
          </div>
          <button type="button" className={link} onClick={() => setTab('filters')}><SlidersHorizontal size={14} />{t('Configure', 'Настроить')}</button>
        </div>
        {data && filters && <>
          <div className="flex items-center gap-x-3 gap-y-1 flex-wrap">
            <NodeSwitch data={data} busy={busy} save={saveCfg.mutate} />
            {filters.node_hits > 0 && <span className="rounded bg-gray-800 text-gray-300 text-xs px-1" title={t('Node names in saved DNS records', 'Имена нод в сохранённых записях DNS')}>{filters.subscription_rows + filters.manual_rows}</span>}
            <span className="text-xs text-gray-400">{t('Other domains still count, including through proxies.', 'Домены сайтов учитываются и при работе через прокси.')}</span>
          </div>
          {!cfg?.enabled && <div className="flex items-center flex-wrap justify-between gap-2 rounded-lg bg-gray-900 px-3 py-1.5">
            <span className="text-xs text-gray-400">{t('Collection is off. Saved records remain visible.', 'Сбор выключен. Сохранённые записи остаются видны.')}</span>
            <Collection data={data} busy={busy} save={saveCfg.mutate} />
          </div>}
          {hiddenRows > 0 && <div className="rounded-lg bg-brand-600/10 text-xs px-3 py-2 text-brand-700 dark:text-brand-300">
            {t('Hidden names', 'Скрыто имён')} · {fmt(hiddenRows)} · {fmt(filters.hidden_hits)} {t('DNS resolutions', 'DNS-разрешений')} ({(100 * filters.hidden_hits / (data.summary.total_hits || 1)).toLocaleString(t('en', 'ru'), { maximumFractionDigits: 1 })}%)
          </div>}
        </>}
        <div className="flex items-center gap-2 flex-wrap">
          <div className="relative min-w-0 flex-1 basis-52">
            <Search className="h-4 w-4 absolute left-2.5 top-2 text-gray-500" />
            <input value={search} onChange={(e) => { setExact(false); setSearch(e.target.value); clearSelection() }}
              placeholder={t('Search a domain or an IP…', 'Поиск по домену или IP…')}
              className="w-full rounded-lg bg-gray-900 border border-gray-700 pl-8 pr-3 py-1.5 text-sm text-gray-100" />
          </div>
          <div className={pill}>
            <button type="button" className={segment} aria-pressed={!hidden} onClick={() => review(false)}>{t('In report', 'В отчёте')}</button>
            <button type="button" className={segment} aria-pressed={hidden} onClick={() => review(true)}>{t('Hidden', 'Скрытые')} · {hiddenRows}</button>
          </div>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <label className="text-xs text-gray-400 inline-flex items-center gap-1.5">
            {t('Min resolutions', 'Мин. разрешений')}
            <input
              type="number" min={1} value={minHits}
              onChange={(e) => { clearSelection(); setMinHits(Math.max(1, Number(e.target.value) || 1)); setOffset(0) }}
              className="w-16 rounded-sm bg-gray-800 border border-gray-700 px-2 py-1 text-gray-100"
            />
          </label>
          <SearchableSelect
            value={sinceDays}
            onChange={(nextValue) => { clearSelection(); setSinceDays(Number(nextValue)); setOffset(0) }}
            className="rounded-lg bg-gray-800 border border-gray-700 px-2 py-1.5 text-xs text-gray-200"
            aria-label={t('Seen within', 'Виден за период')}
          >
            <option value={0}>{t('Any time', 'За всё время')}</option>
            <option value={1}>{t('Last 24 h', 'Последние 24 ч')}</option>
            <option value={7}>{t('Last 7 days', 'Последние 7 дней')}</option>
            <option value={30}>{t('Last 30 days', 'Последние 30 дней')}</option>
          </SearchableSelect>
          <button
            type="button"
            onClick={() => setCleanOpen(true)}
            className="ml-auto inline-flex items-center gap-1.5 rounded-lg bg-gray-800 px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-700"
          >
            <Eraser className="h-4 w-4" /> {t('Clean up…', 'Очистка…')}
          </button>
        </div>
        {/* selection bar */}
        {selectedCount > 0 && (
          <div className="rounded-lg border border-brand-700/40 bg-brand-900/20 px-3 py-2 flex items-center gap-3 flex-wrap text-sm">
            <span className="text-gray-200">
              {t(`${selectedCount} selected`, `Выбрано: ${selectedCount}`)}
            </span>
            {!allMatching && pageSelected && (data?.total ?? 0) > items.length && (
              <button type="button" className="text-xs underline text-brand-300" onClick={() => setAllMatching(true)}>
                {t(`Select all ${data?.total} matching`, `Выбрать все найденные (${data?.total})`)}
              </button>
            )}
            <button
              type="button"
              onClick={() => setRuleOpen(true)}
              className="ml-auto inline-flex items-center gap-1.5 rounded-lg bg-brand-600 px-3 py-1 text-sm text-white hover:bg-brand-500"
            >
              <ListPlus className="h-4 w-4" /> {t('Create rule…', 'Создать правило…')}
            </button>
            <button
              type="button" onClick={removeSelected}
              className="inline-flex items-center gap-1.5 rounded-lg bg-gray-800 px-3 py-1 text-sm text-gray-300 hover:bg-gray-700"
            >
              <Trash2 className="h-4 w-4" /> {t('Remove', 'Удалить')}
            </button>
            <button type="button" className="text-xs text-gray-400 underline" onClick={() => { setPicked(new Set()); setAllMatching(false) }}>
              {t('Clear selection', 'Снять выбор')}
            </button>
          </div>
        )}
        {notice && <p className="text-xs text-emerald-400">{notice}</p>}
        <div className="rounded-xl border border-gray-800 overflow-hidden">
          <table className="w-full table-fixed text-xs sm:text-sm">
            <thead className="bg-gray-900/60 text-xs text-gray-400">
              <tr>
                <th className="w-7 sm:w-9 text-center">
                  <input type="checkbox" checked={pageSelected} onChange={toggleAll} aria-label={t('Select page', 'Выбрать страницу')} className="rounded-sm accent-brand-500" />
                </th>
                {sortHeader('domain', t('Domain', 'Домен'))}
                {sortHeader('hits', 'DNS', true, 'w-[26%] sm:w-[18%] lg:w-[14%]')}
                {sortHeader('last_seen', t('Last seen', 'Последний раз'), false, 'hidden sm:table-cell w-[21%] xl:w-[16%]')}
                {sortHeader('first_seen', t('First seen', 'Впервые'), false, 'hidden xl:table-cell w-[13%]')}
                <th className="hidden lg:table-cell w-[19%] px-2 py-2 text-left font-medium">{t('DNS answers', 'Ответ DNS')}</th>
                <th className="w-8 sm:w-10" aria-label={t('Filters', 'Фильтры')} />
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-800">
              {isLoading && <tr><td colSpan={7} className="py-6 text-center"><Loader2 className="h-4 w-4 animate-spin inline" /></td></tr>}
              {!isLoading && !error && !items.length && <tr><td colSpan={7} className="px-3 py-8 text-center text-gray-400">
                {q || minHits > 1 || sinceDays ? t('Nothing matches.', 'Ничего не найдено.') : hidden
                  ? t('No hidden names in storage.', 'Среди сохранённых имён нет скрытых.')
                  : t('No DNS records to show yet.', 'Пока нет записей DNS для отображения.')}
              </td></tr>}
              {items.map(r => {
                const open = expanded === r.domain
                const peer = snap?.peers?.find(p => p.matches.some(m => r.node_ids.includes(m.id)))
                const manual = Object.prototype.hasOwnProperty.call(rules, r.domain)
                const Icon = !hidden ? EyeOff : manual ? Eye : SlidersHorizontal
                const label = !hidden ? t('Hide', 'Скрыть') : manual ? t('Remove filter', 'Убрать фильтр') : t('Configure', 'Настроить')
                return <Fragment key={r.domain}>
                  <tr className="hover:bg-gray-900/40">
                    <td className="text-center">
                      <input type="checkbox" checked={picked.has(r.domain) || allMatching} onChange={() => toggle(r.domain)} aria-label={r.domain} className="rounded-sm accent-brand-500" />
                    </td>
                    <td className="p-1">
                      <button type="button" className="group py-2 flex w-full items-center gap-1 text-left font-mono text-gray-100"
                        aria-expanded={open} onClick={() => setExpanded(open ? '' : r.domain)}>
                        <ChevronRight className="h-3 w-3 shrink-0 text-gray-500 group-aria-expanded:rotate-90" />
                        <span className="min-w-0 [overflow-wrap:anywhere]">{r.domain}</span>
                      </button>
                    </td>
                    <td className="px-1.5 sm:px-2 text-right tabular-nums text-gray-200 [overflow-wrap:anywhere]">
                      {fmt(r.hits)}
                      <div className="h-1 rounded bg-gray-800 mt-1"><div className="h-full rounded bg-brand-500" style={{width: (r.hits / maxHits * 100) + '%'}} /></div>
                    </td>
                    <td className="hidden sm:table-cell px-2 text-xs text-gray-400">{ago(r.last_seen, t)}</td>
                    <td className="hidden xl:table-cell px-2 text-xs text-gray-400">{ago(r.first_seen, t)}</td>
                    <td className="hidden lg:table-cell px-2 font-mono text-xs text-gray-400 break-all">{r.ips[0] ?? '—'}{r.ips.length > 1 && ' +' + (r.ips.length - 1)}</td>
                    <td><button className="grid w-full place-items-center h-10 text-gray-400 hover:text-brand-400 disabled:opacity-40"
                      aria-label={label + ' ' + r.domain} disabled={busy} onClick={() => {
                        if (!hidden) { saveFilter.reset(); setEditing(r.domain) }
                        else if (manual) saveFilter.mutate({ domain: r.domain, mode: 'show' })
                        else setTab('filters')
                      }}><Icon size={15} /></button></td>
                  </tr>
                  {open && <tr><td colSpan={7} className="p-3 bg-gray-900/70">
                    <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3 text-xs text-gray-400 [overflow-wrap:anywhere]">
                      <div>{t('Node match', 'Совпадение с нодой')}<div className="text-gray-100">{r.node_ids.length
                        ? (r.subscribed ? t('Subscription', 'Подписка') : t('Manual', 'Вручную')) + ' · ' + r.node_ids.map(id => '#' + id).join(', ')
                        : t('None', 'Нет')}</div></div>
                      <div>{t('First / last seen', 'Впервые / последний раз')}<div className="text-gray-100">{ago(r.first_seen, t)} / {ago(r.last_seen, t)}</div></div>
                      <div>{t('DNS answers', 'Ответы DNS')}<div className="font-mono text-gray-100">{r.ips.join(', ') || '—'}</div></div>
                      {hidden && <div>{manual ? t('Individual filter', 'Фильтр по имени') : t('Node address', 'Адрес ноды')} · {r.ignored ? t('Counting paused', 'Подсчёт остановлен') : t('Hidden only', 'Только скрытие')}</div>}
                      {peer && <button className={link} onClick={() => showPeers(peer)}>{t('Related TCP', 'Связанные TCP')} →</button>}
                    </div>
                  </td></tr>}
                </Fragment>
              })}
            </tbody>
          </table>
        </div>
        {data && data.total > PAGE && (
          <div className="flex items-center gap-3 text-xs text-gray-400">
            <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))} className="rounded-lg bg-gray-800 px-3 py-1 disabled:opacity-40">{t('Previous', 'Назад')}</button>
          <span>{offset + 1}–{Math.min(offset + PAGE, data.total)} / {data.total}</span>
            <button type="button" disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)} className="rounded-lg bg-gray-800 px-3 py-1 disabled:opacity-40">{t('Next', 'Вперёд')}</button>
          </div>
        )}
        <p className="text-xs text-gray-400">{t('DNS counts cover the lifetime of each saved record. Cache hits are omitted. Select domains to create or extend a routing rule.',
          'Счётчик DNS охватывает всё время жизни записи. Ответы из кэша пропускаются. Выберите домены, чтобы создать или дополнить правило маршрутизации.')}</p>
      </section>}
      {editing && <HideDomain name={editing} busy={busy} error={filterError} onClose={() => setEditing('')} apply={saveFilter.mutate} />}

      {(ruleOpen || target) && (
        <RuleModal
          count={target ? 1 : selectedCount}
          target={target}
          body={target ? { destination: target.host } : allMatching
            ? { query: q, hidden, min_hits: minHits > 1 ? minHits : undefined, since_days: sinceDays > 0 ? sinceDays : undefined }
            : { domains: [...picked] }}
          onClose={() => { setTarget(undefined); setRuleOpen(false) }}
          onDone={(msg) => {
            qc.invalidateQueries({ queryKey: ['routing'] })
            setTarget(undefined)
            setRuleOpen(false); setNotice(msg); setPicked(new Set()); setAllMatching(false)
          }}
        />
      )}
      {cleanOpen && data && (
        <CleanModal
          rows={data.summary.rows}
          bytes={data.summary.approx_bytes}
          onClose={() => setCleanOpen(false)}
          onDone={(msg) => { setCleanOpen(false); setNotice(msg); clearSelection(); refresh() }}
        />
      )}
    </div>
  )
}

// ── create / extend a routing rule from the selection ───────────────────────

function RuleModal({ count, body, target, onClose, onDone }: {
  count: number
  target?: DestinationRow
  body: Pick<DomainRuleBody, 'domains' | 'query' | 'hidden' | 'min_hits' | 'since_days' | 'destination'>
  onClose: () => void
  onDone: (message: string) => void
}) {
  const t = useT()
  const [use, setUse] = useState<'domains' | 'ips'>(target?.is_ip ? 'ips' : 'domains')
  const [useParent, setUseParent] = useState(false)
  const [mode, setMode] = useState<'new' | 'append'>('new')
  const [name, setName] = useState('')
  const [action, setAction] = useState('proxy')
  const [setId, setSetId] = useState('')
  const [ruleId, setRuleId] = useState('')

  const { data: rules = [] } = useQuery({ queryKey: ['routing', 'rules'], queryFn: () => routingApi.listRules() })
  const { data: nodes = [] } = useNodes()
  const { data: balancers = [] } = useQuery({ queryKey: ['balancers'], queryFn: () => balancersApi.list() })
  const { data: sets = [] } = useRoutingSets()

  const wantedType = use === 'domains' ? 'domain' : 'dst_ip'
  const candidates = useMemo(() => rules.filter((r) => r.rule_type === wantedType), [rules, wantedType])
  useEffect(() => { setRuleId('') }, [wantedType])

  const create = useMutation({
    mutationFn: () => domainStatsApi.createRules({
      ...body, use, use_parent: use === 'domains' ? useParent : undefined, mode,
      rule_id: mode === 'append' ? Number(ruleId) : undefined,
      name: name.trim() || undefined, action,
      routing_set_id: setId ? Number(setId) : null,
    }),
    onSuccess: (r) => onDone(
      r.mode === 'append'
        ? t(`Added ${r.added} to the rule (${r.already_present} were already there).`, `Добавлено в правило: ${r.added} (уже были: ${r.already_present}).`)
        : t(`Rule created with ${r.added} entries.`, `Правило создано, записей: ${r.added}.`),
    ),
  })

  const field = 'w-full rounded-sm bg-gray-800 border border-gray-700 px-3 py-1.5 text-sm text-gray-100'
  return (
    <ModalShell onClose={onClose} labelledBy="dom-rule-title">
      <div className="w-full max-w-lg rounded-2xl bg-gray-950/95 border border-gray-800 p-6 space-y-4">
        <h2 id="dom-rule-title" className="text-lg font-semibold text-gray-100 pr-8">
          {target ? t('Routing rule', 'Правило маршрутизации') : t(`Create a rule from ${count} domain(s)`, `Правило из доменов: ${count}`)}
        </h2>

        {target ? <div className="font-mono text-sm break-all text-gray-100">{target.host}</div> : <div className="grid grid-cols-2 gap-2 text-sm">
          {(['domains', 'ips'] as const).map((u) => (
            <button
              key={u} type="button" onClick={() => setUse(u)}
              className={`rounded-lg border px-3 py-2 ${use === u ? 'border-brand-500 bg-brand-900/30 text-gray-100' : 'border-gray-700 text-gray-400'}`}
            >
              {u === 'domains' ? t('Match the domains', 'По доменам') : t('Match the IP addresses', 'По IP-адресам')}
            </button>
          ))}
        </div>}
        {use === 'domains' ? (
          <label className="flex items-center gap-2 text-xs text-gray-300">
            <input type="checkbox" checked={useParent} onChange={(e) => setUseParent(e.target.checked)} className="rounded-sm border-gray-600 bg-gray-800" />
            {t('Use the parent domain (video.example.com → example.com, covers subdomains)', 'Брать родительский домен (video.example.com → example.com, охватывает поддомены)')}
          </label>
        ) : target ? null : (
          <p className="text-xs text-gray-500">{t('Uses the addresses recorded for these domains. Domains with no recorded address are skipped.', 'Берутся адреса, записанные для этих доменов. Домены без записанного адреса пропускаются.')}</p>
        )}

        <div className="grid grid-cols-2 gap-2 text-sm">
          {(['new', 'append'] as const).map((m) => (
            <button
              key={m} type="button" onClick={() => setMode(m)}
              className={`rounded-lg border px-3 py-2 ${mode === m ? 'border-brand-500 bg-brand-900/30 text-gray-100' : 'border-gray-700 text-gray-400'}`}
            >
              {m === 'new' ? t('New rule', 'Новое правило') : t('Add to an existing rule', 'В существующее правило')}
            </button>
          ))}
        </div>

        {mode === 'new' ? (
          <div className="space-y-3">
            <label className="block text-xs text-gray-400">{t('Name (optional)', 'Название (необязательно)')}
              <input className={field} value={name} onChange={(e) => setName(e.target.value)} />
            </label>
            <label className="block text-xs text-gray-400">{t('Send through', 'Направить')}
              <SearchableSelect className={field} value={action} onChange={(nextValue) => setAction(nextValue)}>
                <option value="proxy">{t('Proxy (active node)', 'Прокси (активная нода)')}</option>
                <option value="direct">{t('Direct', 'Напрямую')}</option>
                <option value="block">{t('Block', 'Блокировать')}</option>
                {nodes.length > 0 && (
                  <optgroup label={t('A specific node', 'Конкретная нода')}>
                    {nodes.map((n) => <option key={n.id} value={`node:${n.id}`}>{n.name}</option>)}
                  </optgroup>
                )}
                {balancers.length > 0 && (
                  <optgroup label={t('A balancer group', 'Группа балансировки')}>
                    {balancers.map((b) => <option key={b.id} value={`balancer:${b.id}`}>{b.name}</option>)}
                  </optgroup>
                )}
              </SearchableSelect>
            </label>
            {sets.length > 0 && (
              <label className="block text-xs text-gray-400">{t('Applies to', 'Действует для')}
                <SearchableSelect className={field} value={setId} onChange={(nextValue) => setSetId(nextValue)}>
                  <option value="">{t('Every device (global)', 'Всех устройств (глобально)')}</option>
                  {sets.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </SearchableSelect>
              </label>
            )}
          </div>
        ) : (
          <label className="block text-xs text-gray-400">{t('Rule', 'Правило')}
            <SearchableSelect className={field} value={ruleId} onChange={(nextValue) => setRuleId(nextValue)}>
              <option value="">{t('Pick a rule…', 'Выберите правило…')}</option>
              {candidates.map((r) => <option key={r.id} value={r.id}>{r.name} · {r.action}</option>)}
            </SearchableSelect>
            {candidates.length === 0 && (
              <span className="text-gray-500">{t(`No ${wantedType} rules yet — create a new one instead.`, `Правил типа ${wantedType} пока нет — создайте новое.`)}</span>
            )}
          </label>
        )}

        {create.isError && <p className="text-xs text-red-400">{apiErrorText(create.error, t('Could not create the rule', 'Не удалось создать правило'))}</p>}

        <div className="flex justify-end gap-2 pt-2 border-t border-gray-800">
          <button type="button" onClick={onClose} className="rounded-lg px-4 py-2 text-sm text-gray-400 hover:bg-gray-800">{t('Cancel', 'Отмена')}</button>
          <button
            type="button"
            disabled={create.isPending || (mode === 'append' && !ruleId)}
            onClick={() => create.mutate()}
            className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-500 disabled:opacity-50"
          >
            {create.isPending ? t('Saving…', 'Сохраняю…') : mode === 'new' ? t('Create rule', 'Создать правило') : t('Add', 'Добавить')}
          </button>
        </div>
      </div>
    </ModalShell>
  )
}

// ── cleaning ────────────────────────────────────────────────────────────────

function CleanModal({ rows, bytes, onClose, onDone }: {
  rows: number
  bytes: number
  onClose: () => void
  onDone: (message: string) => void
}) {
  const t = useT()
  const confirm = useConfirm()
  const [kind, setKind] = useState<'age' | 'top' | 'size' | 'all'>('age')
  const [days, setDays] = useState('30')
  const [top, setTop] = useState('1000')
  const [kb, setKb] = useState(String(Math.max(64, Math.round(bytes / 2048))))

  const run = useMutation({
    mutationFn: () => {
      if (kind === 'age') return domainStatsApi.prune({ older_than_days: Number(days) })
      if (kind === 'top') return domainStatsApi.prune({ keep_top: Number(top) })
      if (kind === 'size') return domainStatsApi.prune({ max_bytes: Number(kb) * 1024 })
      return domainStatsApi.prune({ everything: true })
    },
    onSuccess: (r) => onDone(t(`Removed ${r.removed} domain(s).`, `Удалено доменов: ${r.removed}.`)),
  })

  const go = async () => {
    if (kind === 'all') {
      const ok = await confirm({
        title: t('Clear all domain statistics?', 'Очистить всю статистику доменов?'),
        body: t(`${rows} domains and their counters will be removed.`, `Будут удалены домены (${rows}) и их счётчики.`),
        confirmLabel: t('Clear everything', 'Очистить всё'),
        danger: true,
      })
      if (!ok) return
    }
    run.mutate()
  }

  const opt = (k: typeof kind, label: string, control?: React.ReactNode) => (
    <label className={`flex items-center gap-3 rounded-lg border px-3 py-2 text-sm cursor-pointer ${kind === k ? 'border-brand-500 bg-brand-900/20' : 'border-gray-700'}`}>
      <input type="radio" name="clean" checked={kind === k} onChange={() => setKind(k)} />
      <span className="text-gray-200 flex-1">{label}</span>
      {control}
    </label>
  )
  const num = 'w-24 rounded-sm bg-gray-800 border border-gray-700 px-2 py-1 text-sm text-gray-100'

  return (
    <ModalShell onClose={onClose} labelledBy="dom-clean-title">
      <div className="w-full max-w-md rounded-2xl bg-gray-950/95 border border-gray-800 p-6 space-y-4">
        <h2 id="dom-clean-title" className="text-lg font-semibold text-gray-100 pr-8">{t('Clean up', 'Очистка')}</h2>
        <p className="text-xs text-gray-500">{t(`Now ${rows} domains, ≈ ${fmtBytes(bytes)}. Routing rules are never touched.`, `Сейчас ${rows} доменов, ≈ ${fmtBytes(bytes)}. Правила маршрутизации не затрагиваются.`)}</p>
        <div className="space-y-2">
          {opt('age', t('Remove domains not seen for more than (days)', 'Удалить домены, не встречавшиеся дольше (дней)'),
            <input className={num} type="number" min={1} value={days} onChange={(e) => setDays(e.target.value)} onFocus={() => setKind('age')} />)}
          {opt('top', t('Keep only the busiest (domains)', 'Оставить только самые частые (доменов)'),
            <input className={num} type="number" min={0} value={top} onChange={(e) => setTop(e.target.value)} onFocus={() => setKind('top')} />)}
          {opt('size', t('Shrink to about (KB)', 'Сжать примерно до (КБ)'),
            <input className={num} type="number" min={1} value={kb} onChange={(e) => setKb(e.target.value)} onFocus={() => setKind('size')} />)}
          {opt('all', t('Clear everything', 'Очистить всё'))}
        </div>
        {run.isError && <p className="text-xs text-red-400">{apiErrorText(run.error, t('Could not clean up', 'Не удалось очистить'))}</p>}
        <div className="flex justify-end gap-2 pt-2 border-t border-gray-800">
          <button type="button" onClick={onClose} className="rounded-lg px-4 py-2 text-sm text-gray-400 hover:bg-gray-800">{t('Cancel', 'Отмена')}</button>
          <button type="button" disabled={run.isPending} onClick={go} className="rounded-lg bg-red-700 px-4 py-2 text-sm font-medium text-white hover:bg-red-600 disabled:opacity-50">
            {run.isPending ? t('Working…', 'Работаю…') : t('Remove', 'Удалить')}
          </button>
        </div>
      </div>
    </ModalShell>
  )
}
