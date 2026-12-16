import { SearchableSelect } from '@/components/SearchableSelect'
import { useState, useEffect } from 'react'
import { Link } from 'react-router-dom'
import {
  Wifi, WifiOff, Radar, Search, RotateCcw, Pencil, Trash2,
  ShieldCheck, ShieldBan, ShieldMinus, Check, X,
  Activity, Clock, ListFilter, Tag, ChartNoAxesCombined,
} from 'lucide-react'
import { isAxiosError } from 'axios'
import { useConfirm, useNotice } from '@/components/ConfirmModal'
import { clsx } from 'clsx'
import { useDevices, useUpdateDevice, useDeleteDevice, useScanDevices, useBulkPolicy, useResetAllPolicies, useLastScanSummary } from '@/hooks/useDevices'
import { useRoutingSets, useBulkAssignDevices } from '@/hooks/useRoutingSets'
import { useSystemSettings, useUpdateSettings } from '@/hooks/useSystem'
import { useT } from '@/hooks/useT'
import { AskAssistant } from '@/components/AskAssistant'
import type { Device, DeviceRoutingPolicy } from '@/types'

/**
 * Filter value for the "Set" filter pill. Reused for the set-membership
 * column too:
 *   * 'any'    — show every device regardless of routing_set_id
 *   * 'none'   — only devices with routing_set_id === null
 *   * number   — only members of that set
 */
type SetFilterValue = 'any' | 'none' | number

const POLICY_META: Record<DeviceRoutingPolicy, { label: string; color: string; icon: typeof ShieldCheck }> = {
  default:  { label: 'Default',  color: 'bg-gray-700 text-gray-300',          icon: ShieldMinus },
  include:  { label: 'Include',  color: 'bg-green-100 text-green-700 dark:bg-green-900/60 dark:text-green-300',     icon: ShieldCheck },
  exclude:  { label: 'Exclude',  color: 'bg-red-50 dark:bg-red-900/60 text-red-700 dark:text-red-300',         icon: ShieldBan },
}

function timeAgo(dateStr: string): string {
  const diff = Date.now() - new Date(dateStr).getTime()
  const mins = Math.floor(diff / 60_000)
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins}m ago`
  const hours = Math.floor(mins / 60)
  if (hours < 24) return `${hours}h ago`
  const days = Math.floor(hours / 24)
  return `${days}d ago`
}

export function Devices() {
  const notice = useNotice()
  const t = useT()
  const confirm = useConfirm()
  const [search, setSearch] = useState('')
  const [filterPolicy, setFilterPolicy] = useState<'' | DeviceRoutingPolicy>('')
  const [filterOnline, setFilterOnline] = useState<'' | 'online' | 'offline'>('')
  const [filterSet, setFilterSet] = useState<SetFilterValue>('any')
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [editId, setEditId] = useState<number | null>(null)
  const [editName, setEditName] = useState('')
  // DHCP reservation editing (router mode). Deliberately separate from the
  // observed `ip`: pinning what ARP happened to see would fix an address the
  // device merely held once.
  const [reserveId, setReserveId] = useState<number | null>(null)
  const [reserveValue, setReserveValue] = useState('')
  const [reserveError, setReserveError] = useState('')

  const MODE_OPTIONS = [
    { value: 'all',          label: 'All devices',   desc: t('Route traffic for all LAN devices', 'Маршрутизировать трафик всех устройств LAN') },
    { value: 'include_only', label: 'Include only',  desc: t('Route only devices with "include" policy', 'Только устройства с политикой "include"') },
    { value: 'exclude_list', label: 'Exclude list',  desc: t('Route all except devices with "exclude" policy', 'Все устройства кроме помеченных "exclude"') },
  ] as const

  const { data: devices = [], isLoading } = useDevices()
  const { data: settings } = useSystemSettings()
  const { data: routingSets = [] } = useRoutingSets()
  const updateDevice = useUpdateDevice()
  const deleteDevice = useDeleteDevice()
  const scanDevices = useScanDevices()
  const { data: lastScan } = useLastScanSummary()
  const bulkPolicy = useBulkPolicy()
  const bulkAssignSet = useBulkAssignDevices()
  const resetAll = useResetAllPolicies()
  const updateSettings = useUpdateSettings()

  // Clear selection when filters change
  useEffect(() => {
    setSelected(new Set())
  }, [search, filterPolicy, filterOnline, filterSet])

  const filtered = devices.filter((d) => {
    const q = search.toLowerCase()
    const matchSearch = !q ||
      d.mac.toLowerCase().includes(q) ||
      (d.ip ?? '').toLowerCase().includes(q) ||
      (d.name ?? '').toLowerCase().includes(q) ||
      (d.hostname ?? '').toLowerCase().includes(q) ||
      (d.vendor ?? '').toLowerCase().includes(q)
    const matchPolicy = !filterPolicy || d.routing_policy === filterPolicy
    const matchOnline = !filterOnline ||
      (filterOnline === 'online' ? d.is_online : !d.is_online)
    const matchSet =
      filterSet === 'any'
        ? true
        : filterSet === 'none'
          ? d.routing_set_id === null
          : d.routing_set_id === filterSet
    return matchSearch && matchPolicy && matchOnline && matchSet
  })

  const onlineCount = devices.filter(d => d.is_online).length
  const offlineCount = devices.length - onlineCount

  // Counts per policy (default / include / exclude) for the status plate
  const policyCount = devices.reduce<Record<DeviceRoutingPolicy, number>>(
    (acc, d) => { acc[d.routing_policy] = (acc[d.routing_policy] || 0) + 1; return acc },
    { default: 0, include: 0, exclude: 0 } as Record<DeviceRoutingPolicy, number>,
  )

  // Last-seen timestamp across all devices — proxy for "last successful
  // LAN scan" since the scanner refreshes every visible device.
  const lastSeenIso = devices.reduce<string | null>((acc, d) => {
    if (!d.last_seen) return acc
    return !acc || d.last_seen > acc ? d.last_seen : acc
  }, null)

  const toggleSelect = (id: number) => {
    setSelected(prev => {
      const next = new Set(prev)
      next.has(id) ? next.delete(id) : next.add(id)
      return next
    })
  }

  const toggleSelectAll = () => {
    if (selected.size === filtered.length) {
      setSelected(new Set())
    } else {
      setSelected(new Set(filtered.map(d => d.id)))
    }
  }

  const applyBulkPolicy = (policy: DeviceRoutingPolicy) => {
    if (selected.size === 0) return
    bulkPolicy.mutate({ device_ids: [...selected], routing_policy: policy }, {
      onSuccess: () => setSelected(new Set()),
    })
  }

  // v1.4: reassign N selected devices to a RoutingSet (or null = global).
  // Backend rejects unknown set ids and rolls back the whole batch on
  // any missing device id — error surface is friendly enough that we
  // just surface the detail string.
  const applyBulkSet = (routing_set_id: number | null) => {
    if (selected.size === 0) return
    bulkAssignSet.mutate(
      { device_ids: [...selected], routing_set_id },
      {
        onSuccess: () => setSelected(new Set()),
        onError: (err) => {
          let msg = t('Failed to update set assignment', 'Не удалось переместить устройства')
          if (isAxiosError(err)) {
            const d = err.response?.data?.detail
            if (typeof d === 'string') msg = d
          }
          void notice(msg)
        },
      },
    )
  }

  // Single-device set assignment via the inline dropdown in the table.
  // Reuses useUpdateDevice's PATCH flow — the backend treats
  // `routing_set_id: null` in the patch body as "unassign".
  const assignSingleDeviceToSet = (
    deviceId: number,
    routing_set_id: number | null,
  ) => {
    updateDevice.mutate({ id: deviceId, data: { routing_set_id } })
  }

  const startEdit = (d: Device) => {
    setEditId(d.id)
    setEditName(d.name ?? '')
  }

  const saveEdit = (d: Device) => {
    updateDevice.mutate({ id: d.id, data: { name: editName } }, {
      onSuccess: () => setEditId(null),
    })
  }

  const saveReservation = (d: Device) => {
    setReserveError('')
    updateDevice.mutate(
      { id: d.id, data: { dhcp_reserved_ip: reserveValue.trim() } },
      {
        onSuccess: () => setReserveId(null),
        onError: (e: any) =>
          setReserveError(e?.response?.data?.detail || 'Could not save'),
      },
    )
  }

  const cyclePolicy = (d: Device) => {
    const order: DeviceRoutingPolicy[] = ['default', 'include', 'exclude']
    const next = order[(order.indexOf(d.routing_policy) + 1) % order.length]
    updateDevice.mutate({ id: d.id, data: { routing_policy: next } })
  }

  const deviceMode = settings?.device_routing_mode ?? 'all'

  return (
    <div className="p-4 sm:p-6 space-y-5">
      {/* Header */}
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-xl font-bold text-gray-100">Devices</h1>
          <p className="text-sm text-gray-500 mt-0.5">
            {devices.length} total &middot; {onlineCount} online
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={async () => {
              const ok = await confirm({
                title: t('Reset all device policies?', 'Сбросить политики всех устройств?'),
                body: t(
                  'Every device returns to "default" routing — include/exclude lists are wiped. Cannot be undone.',
                  'Все устройства вернутся к политике "default" — списки include/exclude обнуляются. Это необратимо.',
                ),
                confirmLabel: t('Reset All', 'Сбросить все'),
                danger: true,
              })
              if (ok) resetAll.mutate()
            }}
            disabled={resetAll.isPending}
            className="flex items-center gap-1.5 rounded-lg bg-gray-800 px-3 py-2 text-sm text-gray-300 hover:bg-gray-700 transition-colors disabled:opacity-50"
          >
            <RotateCcw className={clsx('h-4 w-4', resetAll.isPending && 'animate-spin')} />
            Reset All
          </button>
          <button
            onClick={() => scanDevices.mutate()}
            disabled={scanDevices.isPending}
            className="flex items-center gap-1.5 rounded-lg bg-brand-600 px-3 py-2 text-sm font-medium text-white hover:bg-brand-500 transition-colors disabled:opacity-50"
          >
            <Radar className={clsx('h-4 w-4', scanDevices.isPending && 'animate-pulse')} />
            {scanDevices.isPending ? 'Scanning…' : 'Scan LAN'}
          </button>
        </div>
      </div>

      {/* Scan result toast — read from the cache, so a scan started
          before navigating away still reports its summary on return. */}
      {lastScan && (
        <div className="rounded-lg bg-brand-900/30 border border-brand-700/50 px-4 py-2 text-sm text-brand-300">
          Scan complete: {lastScan.discovered} discovered, {lastScan.updated} updated, {lastScan.total} total
        </div>
      )}

      {/* Status plates — at-a-glance health row, mirrors the Service
          Status grid on Dashboard. Display-only (not clickable). */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {/* Online */}
        <div className="rounded-xl border border-gray-800 bg-gray-900/30 p-3">
          <div className="flex items-center gap-2 text-xs text-gray-500">
            <Wifi className="h-3.5 w-3.5 shrink-0" />
            <span className="uppercase tracking-wide font-medium truncate">{t('Online', 'Онлайн')}</span>
          </div>
          <div className="mt-2 flex items-center gap-2">
            <span className={clsx(
              'h-2 w-2 rounded-full shrink-0',
              onlineCount > 0 ? 'bg-green-500 animate-pulse' : 'bg-gray-600',
            )} />
            <span className={clsx('text-sm font-semibold truncate', onlineCount > 0 ? 'text-green-600 dark:text-green-400' : 'text-gray-500')}>
              {onlineCount} {t('of', 'из')} {devices.length}
            </span>
          </div>
          <div className="mt-0.5 text-xs text-gray-600 truncate">{t('proxied via PiTun', 'трафик через PiTun')}</div>
        </div>

        {/* Offline */}
        <div className="rounded-xl border border-gray-800 bg-gray-900/30 p-3">
          <div className="flex items-center gap-2 text-xs text-gray-500">
            <WifiOff className="h-3.5 w-3.5 shrink-0" />
            <span className="uppercase tracking-wide font-medium truncate">{t('Offline', 'Оффлайн')}</span>
          </div>
          <div className="mt-2 flex items-center gap-2">
            <span className={clsx(
              'h-2 w-2 rounded-full shrink-0',
              offlineCount === 0 ? 'bg-green-500 animate-pulse' : 'bg-gray-500',
            )} />
            <span className="text-sm font-semibold truncate text-gray-300">{offlineCount}</span>
          </div>
          <div className="mt-0.5 text-xs text-gray-600 truncate">{t('not seen on LAN', 'не видны в LAN')}</div>
        </div>

        {/* Last scan */}
        <div className="rounded-xl border border-gray-800 bg-gray-900/30 p-3">
          <div className="flex items-center gap-2 text-xs text-gray-500">
            <Clock className="h-3.5 w-3.5 shrink-0" />
            <span className="uppercase tracking-wide font-medium truncate">{t('Last scan', 'Последний скан')}</span>
          </div>
          <div className="mt-2 flex items-center gap-2">
            <span className={clsx(
              'h-2 w-2 rounded-full shrink-0',
              lastSeenIso ? 'bg-green-500 animate-pulse' : 'bg-gray-600',
            )} />
            <span className="text-sm font-semibold truncate text-gray-300">
              {lastSeenIso ? timeAgo(lastSeenIso) : t('never', 'никогда')}
            </span>
          </div>
          <div className="mt-0.5 text-xs text-gray-600 truncate">{t('background ARP', 'фоновый ARP')}</div>
        </div>

        {/* Policies breakdown */}
        <div className="rounded-xl border border-gray-800 bg-gray-900/30 p-3">
          <div className="flex items-center gap-2 text-xs text-gray-500">
            <ListFilter className="h-3.5 w-3.5 shrink-0" />
            <span className="uppercase tracking-wide font-medium truncate">{t('Policies', 'Политики')}</span>
          </div>
          <div className="mt-2 flex items-center gap-3 text-xs font-mono">
            <span className="text-gray-300" title={t('default policy', 'по умолчанию')}>{policyCount.default}</span>
            <span className="text-green-600 dark:text-green-400" title={t('include policy', 'include')}>{policyCount.include}</span>
            <span className="text-red-600 dark:text-red-400" title={t('exclude policy', 'exclude')}>{policyCount.exclude}</span>
          </div>
          <div className="mt-0.5 text-xs text-gray-600 truncate">def / incl / excl</div>
        </div>
      </div>

      {/* Device routing mode — Proxy-Mode-style tile selector (matches the
          Dashboard's Proxy Mode visual: rounded-xl tile, brand border on
          active, icon + label + description). */}
      <div>
        <h2 className="text-sm font-medium text-gray-400 mb-3">{t('Device routing mode', 'Режим маршрутизации устройств')}</h2>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          {MODE_OPTIONS.map(opt => {
            const active = deviceMode === opt.value
            const Icon = opt.value === 'all'
              ? Activity
              : opt.value === 'include_only'
                ? ShieldCheck
                : ShieldBan
            return (
              <button
                key={opt.value}
                onClick={() => updateSettings.mutate({ device_routing_mode: opt.value })}
                className={clsx(
                  'rounded-xl border p-4 text-left transition-all',
                  active
                    ? 'border-brand-400 bg-brand-50 text-brand-700 dark:bg-brand-500/12 dark:text-brand-200'
                    : 'border-gray-800 bg-gray-900/30 text-gray-400 hover:border-gray-700 hover:text-gray-200',
                )}
              >
                <Icon className="h-5 w-5 mb-2" />
                <div className="text-sm font-medium">{opt.label}</div>
                <div className="text-xs opacity-70 mt-0.5">{opt.desc}</div>
              </button>
            )
          })}
        </div>
      </div>

      {/* Filters */}
      <div className="flex items-center gap-3 flex-wrap">
        <div className="relative flex-1 min-w-48">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-gray-500" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search by MAC, IP, name, hostname, vendor…"
            className="w-full rounded-lg bg-gray-900 border border-gray-800 pl-9 pr-3 py-2 text-sm text-gray-100 focus:border-brand-500 focus:outline-hidden"
          />
        </div>

        <div className="flex items-center gap-1">
          {(['', 'online', 'offline'] as const).map(v => (
            <button
              key={v || 'any'}
              onClick={() => setFilterOnline(v)}
              className={clsx(
                'rounded-sm px-2 py-1 text-xs font-medium transition-colors',
                filterOnline === v
                  ? 'bg-brand-600 text-white'
                  : 'bg-gray-800 text-gray-400 hover:bg-gray-700',
              )}
            >
              {v || 'Any'}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-1">
          {(['', 'default', 'include', 'exclude'] as const).map(p => (
            <button
              key={p || 'all'}
              onClick={() => setFilterPolicy(p)}
              className={clsx(
                'rounded-sm px-2 py-1 text-xs font-medium transition-colors',
                filterPolicy === p
                  ? 'bg-brand-600 text-white'
                  : 'bg-gray-800 text-gray-400 hover:bg-gray-700',
              )}
            >
              {p || 'All policies'}
            </button>
          ))}
        </div>

        {/* Set filter (v1.4) — only rendered when at least one set
            exists, so the page stays exactly v1.3.x for users who
            never created a routing set. */}
        {routingSets.length > 0 && (
          <div className="flex items-center gap-1">
            <SearchableSelect
              value={
                filterSet === 'any' ? 'any'
                : filterSet === 'none' ? 'none'
                : String(filterSet)
              }
              onChange={v => {
                if (v === 'any') setFilterSet('any')
                else if (v === 'none') setFilterSet('none')
                else setFilterSet(Number(v))
              }}
              className="rounded-sm bg-gray-800 border border-gray-700 px-2 py-1 text-xs font-medium text-gray-200 focus:border-purple-500 focus:outline-hidden"
              title={t('Filter by routing set', 'Фильтр по набору')}
            >
              <option value="any">{t('Any set', 'Любой набор')}</option>
              <option value="none">{t('Unassigned (global)', 'Без набора (глобал)')}</option>
              {routingSets.map((rs) => (
                <option key={rs.id} value={rs.id}>{rs.name}</option>
              ))}
            </SearchableSelect>
          </div>
        )}
      </div>

      {/* Bulk actions */}
      {selected.size > 0 && (
        <div className="flex items-center gap-2 rounded-lg bg-gray-900 border border-gray-800 px-4 py-2 flex-wrap">
          <span className="text-sm text-gray-400">{selected.size} selected</span>
          <span className="text-gray-700">|</span>
          <button
            onClick={() => applyBulkPolicy('include')}
            className="flex items-center gap-1 text-xs font-medium text-green-600 dark:text-green-400 hover:text-green-700 dark:hover:text-green-300 transition-colors"
          >
            <ShieldCheck className="h-3.5 w-3.5" /> Include
          </button>
          <button
            onClick={() => applyBulkPolicy('exclude')}
            className="flex items-center gap-1 text-xs font-medium text-red-600 dark:text-red-400 hover:text-red-700 dark:hover:text-red-300 transition-colors"
          >
            <ShieldBan className="h-3.5 w-3.5" /> Exclude
          </button>
          <button
            onClick={() => applyBulkPolicy('default')}
            className="flex items-center gap-1 text-xs font-medium text-gray-400 hover:text-gray-300 transition-colors"
          >
            <ShieldMinus className="h-3.5 w-3.5" /> Default
          </button>
          {/* Move-to-set bulk action (v1.4). Rendered only when sets
              exist — keeps the bar minimal for users who don't use
              the feature. */}
          {routingSets.length > 0 && (
            <>
              <span className="text-gray-700">|</span>
              <Tag className="h-3.5 w-3.5 text-purple-600 dark:text-purple-400" />
              <SearchableSelect
                value=""
                onChange={v => {
                  if (!v) return  // ignore the "Move to set…" placeholder
                  if (v === 'null') applyBulkSet(null)
                  else applyBulkSet(Number(v))
                }}
                disabled={bulkAssignSet.isPending}
                className="rounded-sm bg-gray-800 border border-gray-700 px-2 py-1 text-xs font-medium text-gray-200 focus:border-purple-500 focus:outline-hidden disabled:opacity-50"
              >
                <option value="">
                  {t('Move to set…', 'Переместить в набор…')}
                </option>
                <option value="null">
                  {t('Unassign (global)', 'Снять (в глобал)')}
                </option>
                {routingSets.map((rs) => (
                  <option key={rs.id} value={rs.id}>{rs.name}</option>
                ))}
              </SearchableSelect>
            </>
          )}
          <button
            onClick={() => setSelected(new Set())}
            className="ml-auto text-xs text-gray-500 hover:text-gray-300 transition-colors"
          >
            Clear selection
          </button>
        </div>
      )}

      {/* Table */}
      {isLoading ? (
        <div className="text-center py-12 text-gray-500">Loading…</div>
      ) : devices.length === 0 ? (
        <div className="text-center py-12 text-gray-500">
          No devices discovered yet. Click "Scan LAN" to find devices on your network.
        </div>
      ) : filtered.length === 0 ? (
        <div className="text-center py-12 text-gray-500">
          No devices match the current filter.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-gray-800">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-gray-800 bg-gray-900/60">
                <th className="px-3 py-2.5 text-left w-10">
                  <input
                    type="checkbox"
                    checked={selected.size === filtered.length && filtered.length > 0}
                    onChange={toggleSelectAll}
                    className="rounded-sm border-gray-700 bg-gray-950 text-brand-500 focus:ring-0 focus:ring-offset-0"
                  />
                </th>
                <th className="px-3 py-2.5 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Status</th>
                <th className="px-3 py-2.5 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Name / Hostname</th>
                <th className="px-3 py-2.5 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">IP</th>
                <th className="px-3 py-2.5 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">MAC</th>
                <th className="px-3 py-2.5 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Vendor</th>
                <th className="px-3 py-2.5 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Policy</th>
                {routingSets.length > 0 && (
                  <th
                    className="px-3 py-2.5 text-left text-xs font-medium text-gray-500 uppercase tracking-wider"
                    title={t(
                      'RoutingSet — per-device-group rules (v1.4)',
                      'RoutingSet — правила по группам устройств (v1.4)',
                    )}
                  >
                    {t('Set', 'Набор')}
                  </th>
                )}
                <th className="px-3 py-2.5 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Last Seen</th>
                <th className="px-3 py-2.5 text-right text-xs font-medium text-gray-500 uppercase tracking-wider w-24">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-800/60">
              {filtered.map(d => {
                const pm = POLICY_META[d.routing_policy]
                const PolicyIcon = pm.icon
                const isEditing = editId === d.id

                return (
                  <tr
                    key={d.id}
                    className={clsx(
                      'hover:bg-gray-900/40 transition-colors',
                      selected.has(d.id) && 'bg-brand-50 dark:bg-brand-600/5',
                    )}
                  >
                    <td className="px-3 py-2.5">
                      <input
                        type="checkbox"
                        checked={selected.has(d.id)}
                        onChange={() => toggleSelect(d.id)}
                        className="rounded-sm border-gray-700 bg-gray-950 text-brand-500 focus:ring-0 focus:ring-offset-0"
                      />
                    </td>
                    <td className="px-3 py-2.5">
                      {d.is_online ? (
                        <span className="inline-flex items-center gap-1 text-xs text-green-600 dark:text-green-400">
                          <Wifi className="h-3.5 w-3.5" /> Online
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-xs text-gray-500">
                          <WifiOff className="h-3.5 w-3.5" /> Offline
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2.5">
                      {isEditing ? (
                        <div className="flex items-center gap-1">
                          <input
                            autoFocus
                            value={editName}
                            onChange={(e) => setEditName(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') saveEdit(d)
                              if (e.key === 'Escape') setEditId(null)
                            }}
                            className="rounded-sm bg-gray-950 border border-gray-700 px-2 py-1 text-sm text-gray-100 focus:border-brand-500 focus:outline-hidden w-36"
                          />
                          <button onClick={() => saveEdit(d)} className="text-green-600 dark:text-green-400 hover:text-green-700 dark:hover:text-green-300">
                            <Check className="h-3.5 w-3.5" />
                          </button>
                          <button onClick={() => setEditId(null)} className="text-gray-500 hover:text-gray-300">
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      ) : (
                        <div>
                          <div className="text-gray-100 font-medium">
                            {d.name || d.hostname || '—'}
                          </div>
                          {d.name && d.hostname && (
                            <div className="text-xs text-gray-500">{d.hostname}</div>
                          )}
                          <Link to={`/statistics?device=${d.id}`}
                            className="inline-flex items-center gap-1 mt-1 text-xs font-medium text-brand-700 dark:text-brand-300 hover:underline"
                            aria-label={t(`Destinations for ${d.name || d.hostname || d.ip || d.mac}`,
                              `Назначения для ${d.name || d.hostname || d.ip || d.mac}`)}>
                            <ChartNoAxesCombined size={13} />{t('Destinations', 'Назначения')}
                          </Link>
                        </div>
                      )}
                    </td>
                    <td className="px-3 py-2.5 font-mono text-gray-300">
                      {reserveId === d.id ? (
                        <div className="space-y-1">
                          <input
                            autoFocus
                            value={reserveValue}
                            onChange={(e) => setReserveValue(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') saveReservation(d)
                              if (e.key === 'Escape') setReserveId(null)
                            }}
                            placeholder={t('reserved IP', 'закреплённый IP')}
                            className="w-32 rounded-sm bg-gray-800 border border-gray-700 px-2 py-1 text-xs"
                          />
                          <div className="flex gap-1">
                            <button
                              type="button"
                              onClick={() => saveReservation(d)}
                              className="rounded-sm bg-brand-600 hover:bg-brand-500 px-2 py-0.5 text-[10px] text-white"
                            >
                              {t('Save', 'Сохранить')}
                            </button>
                            <button
                              type="button"
                              onClick={() => { setReserveId(null); setReserveError('') }}
                              className="rounded-sm border border-gray-700 px-2 py-0.5 text-[10px] text-gray-400"
                            >
                              {t('Cancel', 'Отмена')}
                            </button>
                          </div>
                          {reserveError && (
                            <div className="text-[10px] text-red-600 dark:text-red-400 max-w-40">
                              {reserveError}
                            </div>
                          )}
                        </div>
                      ) : (
                        <div className="flex items-center gap-1.5">
                          <span>{d.ip || '—'}</span>
                          <button
                            type="button"
                            onClick={() => {
                              setReserveId(d.id)
                              setReserveValue(d.dhcp_reserved_ip || d.ip || '')
                              setReserveError('')
                            }}
                            title={d.dhcp_reserved_ip
                              ? t(`Reserved ${d.dhcp_reserved_ip} — click to change or clear`,
                                  `Закреплён ${d.dhcp_reserved_ip} — изменить или снять`)
                              : t('Reserve a fixed address for this device (router mode DHCP)',
                                  'Закрепить постоянный адрес за устройством (DHCP в режиме роутера)')}
                            className={clsx(
                              'rounded-sm border px-1 py-0.5 text-[10px] leading-none',
                              d.dhcp_reserved_ip
                                ? 'border-brand-200 bg-brand-50 text-brand-700 dark:border-brand-800/50 dark:bg-brand-900/30 dark:text-brand-300'
                                : 'border-gray-800 text-gray-600 hover:text-gray-300',
                            )}
                          >
                            {d.dhcp_reserved_ip ? d.dhcp_reserved_ip : t('pin', 'закрепить')}
                          </button>
                        </div>
                      )}
                    </td>
                    <td className="px-3 py-2.5 font-mono text-gray-400 text-xs">{d.mac}</td>
                    <td className="px-3 py-2.5 text-gray-500 text-xs max-w-32 truncate" title={d.vendor ?? ''}>
                      {d.vendor || '—'}
                    </td>
                    <td className="px-3 py-2.5">
                      <button
                        onClick={() => cyclePolicy(d)}
                        className={clsx(
                          'inline-flex items-center gap-1 rounded-sm px-2 py-0.5 text-xs font-medium transition-colors',
                          pm.color,
                        )}
                        title="Click to cycle policy"
                      >
                        <PolicyIcon className="h-3 w-3" />
                        {pm.label}
                      </button>
                    </td>
                    {/* Set column (v1.4) — inline dropdown to reassign
                        without leaving the row. Grey out for excluded
                        devices since their set membership is moot (they
                        bypass TPROXY entirely at the nftables layer). */}
                    {routingSets.length > 0 && (
                      <td className="px-3 py-2.5">
                        <SearchableSelect
                          value={d.routing_set_id === null ? 'null' : String(d.routing_set_id)}
                          onChange={v => {
                            assignSingleDeviceToSet(
                              d.id,
                              v === 'null' ? null : Number(v),
                            )
                          }}
                          disabled={d.routing_policy === 'exclude'}
                          title={
                            d.routing_policy === 'exclude'
                              ? t(
                                  'Excluded devices bypass TPROXY — set membership has no effect',
                                  'Исключённые устройства минуют TPROXY — набор на них не влияет',
                                )
                              : t('Assign to routing set', 'Назначить в набор')
                          }
                          className={clsx(
                            'rounded-sm bg-gray-800 border border-gray-700 px-2 py-0.5 text-xs font-medium focus:border-purple-500 focus:outline-hidden',
                            d.routing_policy === 'exclude'
                              ? 'text-gray-600 cursor-not-allowed'
                              : d.routing_set_id === null
                                ? 'text-gray-400'
                                : 'text-purple-700 dark:text-purple-300',
                          )}
                        >
                          <option value="null">— {t('Global', 'Глобал')}</option>
                          {routingSets.map((rs) => (
                            <option key={rs.id} value={rs.id}>{rs.name}</option>
                          ))}
                        </SearchableSelect>
                      </td>
                    )}
                    <td className="px-3 py-2.5 text-xs text-gray-500" title={d.last_seen}>
                      {timeAgo(d.last_seen)}
                    </td>
                    <td className="px-3 py-2.5 text-right">
                      <div className="flex items-center justify-end gap-1">
                        <AskAssistant compact prompt={t(
                          `Diagnose connectivity and routing for device ${d.ip || d.mac}. Explain likely causes before suggesting changes.`,
                          `Проверь связь и маршрутизацию устройства ${d.ip || d.mac}. Объясни возможные причины сбоя до предложения изменений.`,
                        )} />
                        <button
                          onClick={() => startEdit(d)}
                          className="rounded-sm p-1.5 text-gray-500 hover:bg-gray-800 hover:text-gray-300 transition-colors"
                          title="Rename"
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </button>
                        <button
                          onClick={async () => {
                            const ok = await confirm({
                              title: t(`Delete device ${d.name || d.mac}?`, `Удалить устройство ${d.name || d.mac}?`),
                              body: t('Removed from the database. Re-discovered on the next LAN scan.', 'Удалится из БД. При следующем скане LAN снова найдётся.'),
                              confirmLabel: t('Delete', 'Удалить'),
                              danger: true,
                            })
                            if (ok) deleteDevice.mutate(d.id)
                          }}
                          className="rounded-sm p-1.5 text-gray-500 hover:bg-gray-800 hover:text-red-400 transition-colors"
                          title="Delete"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
