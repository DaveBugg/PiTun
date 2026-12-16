import { ChoiceFilter } from '@/components/ChoiceFilter'
import { SearchableSelect } from '@/components/SearchableSelect'
import * as React from 'react'
import { useState } from 'react'
import { Plus, Pencil, Trash2, ToggleLeft, ToggleRight, RefreshCw, Circle, AlertTriangle } from 'lucide-react'
import { InfoTip } from '@/components/InfoTip'
import { clsx } from 'clsx'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { circleApi, subsApi } from '@/api/client'
import { useNodes } from '@/hooks/useNodes'
import { useSystemSettings, useUpdateSettings } from '@/hooks/useSystem'
import { useT } from '@/hooks/useT'
import { useSubscriptionNames } from '@/hooks/useSubscriptionNames'
import { useConfirm, useNotice } from '@/components/ConfirmModal'
import { ModalShell } from '@/components/ModalShell'
import { CountrySelect } from '@/components/CountrySelect'
import { countryFlag } from '@/lib/countries'
import type { NodeCircle, NodeCircleCreate } from '@/types'

const MODE_LABELS: Record<string, string> = {
  sequential: 'Sequential',
  random: 'Random',
  best: 'Best',
}

const MODE_COLORS: Record<string, string> = {
  sequential: 'bg-cyan-50 dark:bg-cyan-900/60 text-cyan-700 dark:text-cyan-300',
  random: 'bg-purple-50 dark:bg-purple-900/60 text-purple-700 dark:text-purple-300',
  best: 'bg-emerald-50 dark:bg-emerald-900/60 text-emerald-700 dark:text-emerald-300',
  speed: 'bg-sky-50 text-sky-700 dark:bg-sky-900/50 dark:text-sky-300',
}

function formatInterval(min: number, max: number): string {
  if (min === max) return `Every ${min} min`
  return `Every ${min}\u2013${max} min (random)`
}

function formatLastRotated(iso?: string): string {
  if (!iso) return 'Never'
  // Backend returns naive UTC datetime without Z suffix — add it
  const d = new Date(iso.endsWith('Z') ? iso : iso + 'Z')
  const now = new Date()
  const diffMs = now.getTime() - d.getTime()
  const diffMin = Math.floor(diffMs / 60000)
  if (diffMin < 1) return 'Just now'
  if (diffMin < 60) return `${diffMin}m ago`
  const diffHr = Math.floor(diffMin / 60)
  if (diffHr < 24) return `${diffHr}h ago`
  return d.toLocaleString()
}

function matchesNode(
  node: { id: number; name: string; subscription_id?: number }, terms: string[], subs: Map<number, string>,
) {
  const sub = node.subscription_id
  const tag = sub == null ? '' : (subs.get(sub) ?? `sub #${sub}`).toLowerCase()
  return terms.every(term => {
    if (term.startsWith('@')) return sub != null && tag.includes(term.slice(1))
    if (term.startsWith('#')) return term === `#${node.id}`
    return node.name.toLowerCase().includes(term) || tag.includes(term)
  })
}

function parseNameParts(raw: string): string[] {
  const parts = new Map<string, string>()
  for (const token of raw.normalize('NFKC').split(/[,;\r\n]/)) {
    const part = token.trim().replace(/^%+|%+$/g, '').trim()
    if (part && !parts.has(part.toLowerCase())) parts.set(part.toLowerCase(), part)
  }
  return [...parts.values()]
}

interface ModalProps {
  initial?: NodeCircle
  nodeOptions: { id: number; name: string; subscription_id?: number; country?: string | null }[]
  onSave: (data: NodeCircleCreate) => void
  onCancel: () => void
  loading?: boolean
}

function CircleModal({ initial, nodeOptions, onSave, onCancel, loading }: ModalProps) {
  const notice = useNotice()
  const t = useT()
  const [name, setName] = useState(initial?.name ?? '')
  const [mode, setMode] = useState<NodeCircle['mode']>(initial?.mode ?? 'sequential')
  const qualityMode = mode === 'best' || mode === 'speed'
  const [enabled, setEnabled] = useState(initial?.enabled ?? false)
  // Candidate filters — string-backed like the intervals so the field can
  // be transiently empty. "0" / empty = disabled.
  const [maxLatency, setMaxLatency] = useState(String(initial?.max_latency_ms ?? 0))
  const [minSpeed, setMinSpeed] = useState(String(initial?.min_speed_mbps ?? 50))
  const [rotateWhenHealthy, setRotateWhenHealthy] = useState(initial?.rotate_when_healthy ?? false)
  // Interval inputs are kept as strings so the user can transiently clear
  // the field while typing (`Number('')` = 0, which would lock them into
  // a leading-zero state like "035"). We parse on submit; empty/invalid
  // \u2192 1 (the underlying minimum the rotation scheduler accepts).
  const [intervalMin, setIntervalMin] = useState(String(initial?.interval_min ?? 5))
  const [intervalMax, setIntervalMax] = useState(String(initial?.interval_max ?? 15))
  const [selectedIds, setSelectedIds] = useState<Set<number>>(
    new Set(initial?.node_ids ?? [])
  )
  // Client-side filter over the membership list — with a linked 1k-node
  // subscription the checkbox list is unusable without it.
  const [nodeQuery, setNodeQuery] = useState('')
  // Optional subscription link — '' means "managed by hand" (sent as null).
  const [subscriptionIds, setSubscriptionIds] = useState<number[]>(
    initial?.subscription_ids?.length
      ? initial.subscription_ids
      : initial?.subscription_id != null ? [initial.subscription_id] : []
  )
  const linked = subscriptionIds.length > 0
  const subNames = useSubscriptionNames()
  const terms = nodeQuery.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const toggleSub = (id: number) =>
    setSubscriptionIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  // What a linked circle refuses even though the subscription serves it.
  const [excludedCountries, setExcludedCountries] = useState<string[]>(initial?.excluded_countries ?? [])
  const [nameFilter, setNameFilter] = useState(() => initial?.excluded_name_parts?.join(', ') ?? '')
  const nameParts = parseNameParts(nameFilter)
  const invalidParts = linked && (nameParts.length > 32 || nameParts.some(p => [...p].length > 80))
  const needles = nameParts.map(p => p.toLowerCase())
  // Keep the draft selections intact so editing a rule never becomes a manual exclusion.
  const blocked = new Set<number>()
  const matchedNames: string[] = []
  for (const node of nodeOptions) {
    if (node.subscription_id == null || !subscriptionIds.includes(node.subscription_id)) continue
    const name = node.name.normalize('NFKC').toLowerCase()
    if (needles.some(part => name.includes(part))) {
      matchedNames.push(node.name)
      blocked.add(node.id)
    }
    const code = node.country?.trim().toUpperCase()
    if (code?.length === 2 ? excludedCountries.includes(code)
      : excludedCountries.some(c => node.name.startsWith(countryFlag(c)))) blocked.add(node.id)
  }
  const memberIds = [...selectedIds].filter(id => !blocked.has(id))
  const visibleNodeOptions = nodeOptions.filter(n => !blocked.has(n.id) && matchesNode(n, terms, subNames))
  const [excludedIds, setExcludedIds] = useState<number[]>(initial?.excluded_node_ids ?? [])
  const addCountry = (code: string) => {
    if (code && !excludedCountries.includes(code)) {
      setExcludedCountries([...excludedCountries, code])
    }
  }
  const { data: subs = [] } = useQuery({
    queryKey: ['subscriptions'],
    queryFn: () => subsApi.list(),
  })

  const toggleNode = (id: number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const allSelected = visibleNodeOptions.every(node => selectedIds.has(node.id))
  const toggleAll = () => {
    setSelectedIds(prev => {
      const next = new Set(prev)
      for (const { id } of visibleNodeOptions) {
        if (allSelected) next.delete(id)
        else next.add(id)
      }
      return next
    })
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    // Parse the string inputs late \u2014 empty/invalid coerces to 1, the
    // backend's rotation scheduler treats anything <1 as 1 anyway.
    const minN = Math.max(5, parseInt(intervalMin, 10) || 5)
    const maxN = Math.max(5, parseInt(intervalMax, 10) || 5)
    if (minN > maxN) {
      void notice(t('Minimum interval must not exceed the maximum.', 'Минимальный интервал не может превышать максимальный.'))
      return
    }
    if (invalidParts || (mode === 'speed' && !linked)) return
    const previousMembers = new Set(initial?.node_ids)
    onSave({
      name,
      enabled,
      mode,
      interval_min: minN,
      interval_max: maxN,
      max_latency_ms: qualityMode ? Math.max(0, parseInt(maxLatency, 10) || 0) : 0,
      min_speed_mbps: qualityMode ? Math.max(0, parseFloat(minSpeed) || 0) : 0,
      rotate_when_healthy: rotateWhenHealthy,
      node_ids: memberIds,
      // null (not undefined) so clearing the link actually reaches the PATCH
      // body — the backend patches with exclude_unset.
      subscription_ids: subscriptionIds,
      subscription_id: subscriptionIds[0] ?? null,
      excluded_countries: excludedCountries,
      excluded_name_parts: nameParts,
      excluded_node_ids: Array.from(new Set([
        ...excludedIds,
        ...nodeOptions.filter(n => n.subscription_id != null && subscriptionIds.includes(n.subscription_id)
          && previousMembers.has(n.id)).map(n => n.id),
      ])).filter(id => !selectedIds.has(id)),
    })
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      <div>
        <label className="block text-xs font-medium text-gray-400 mb-1">{t('Name', 'Название')}</label>
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          required
          autoFocus
          className="w-full rounded-sm bg-gray-800 border border-gray-700 px-3 py-1.5 text-sm text-gray-100 focus:border-brand-500 focus:outline-hidden"
          placeholder="My Node Circle"
        />
      </div>

      <div>
        <label className="flex items-center gap-1 text-xs font-medium text-gray-400 mb-1">
          Mode
          <InfoTip position="bottom" className="ml-0.5" text={t(
            'Sequential rotates through nodes in order (1 -> 2 -> 3 -> 1). Random picks a different node each time. Best prefers the lowest-latency healthy node.',
            'Sequential ротирует ноды по порядку (1 → 2 → 3 → 1). Random каждый раз выбирает другую ноду. Best предпочитает живую ноду с наименьшим пингом.',
          )} />
        </label>
        <SearchableSelect
          value={mode}
          onChange={(nextValue) => setMode(nextValue as NodeCircle['mode'])}
          className="w-full rounded-sm bg-gray-800 border border-gray-700 px-3 py-1.5 text-sm text-gray-100 focus:border-brand-500 focus:outline-hidden"
        >
          <option value="sequential">Sequential</option>
          <option value="random">Random</option>
          <option value="best">{t('Best (lowest latency + min speed)', 'Лучшая (мин. пинг + мин. скорость)')}</option>
          <option value="speed">{t('Top by speed', 'Топ по скорости')}</option>
        </SearchableSelect>
        {mode === 'speed' && (
          <div className="mt-2 space-y-1 text-xs leading-relaxed text-gray-400">
            <p>{t(
              'PiTun checks up to five members of linked subscriptions, fastest first. It switches only after a web request succeeds. WireGuard and manually added nodes outside those subscriptions are skipped.',
              'PiTun проверит до пяти нод привязанных подписок, начиная с самой быстрой. Переключится только после успешного веб-запроса. WireGuard и ноды вне этих подписок в резерв не попадут.',
            )}</p>
            <p>{t(
              'Run speed checks under Nodes. Enable automatic failover above the circles to recover between scheduled rotations.',
              'Замеры скорости включаются на странице Nodes. Чтобы восстанавливать связь между плановыми ротациями, включите автопереключение над списком кругов.',
            )}</p>
            {!linked && <p role="status" className="font-medium text-amber-700 dark:text-amber-300">
              {t('Select a subscription below to use this mode.', 'Для этого режима выберите подписку ниже.')}
            </p>}
          </div>
        )}
      </div>

      <div className="grid grid-cols-2 gap-3">
        <div>
          <label className="flex items-center gap-1 text-xs font-medium text-gray-400 mb-1">
            Interval Min (minutes)
          </label>
          <input
            // String-backed value lets the user transiently empty the
            // field without `Number('')` collapsing the state to 0
            // (which would force an annoying "035" leading-zero shape).
            // Submission parses to int with a 5-minute floor.
            type="number"
            inputMode="numeric"
            min={5}
            value={intervalMin}
            onChange={(e) => setIntervalMin(e.target.value)}
            className="w-full rounded-sm bg-gray-800 border border-gray-700 px-3 py-1.5 text-sm text-gray-100 focus:border-brand-500 focus:outline-hidden"
          />
        </div>
        <div>
          <label className="flex items-center gap-1 text-xs font-medium text-gray-400 mb-1">
            Interval Max (minutes)
          </label>
          <input
            type="number"
            inputMode="numeric"
            min={5}
            value={intervalMax}
            onChange={(e) => setIntervalMax(e.target.value)}
            className="w-full rounded-sm bg-gray-800 border border-gray-700 px-3 py-1.5 text-sm text-gray-100 focus:border-brand-500 focus:outline-hidden"
          />
        </div>
      </div>

      {qualityMode && (
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="flex items-center gap-1 text-xs font-medium text-gray-400 mb-1">
              {t('Max latency (ms)', 'Макс. пинг (мс)')}
              <InfoTip position="bottom" className="ml-0.5" text={t(
                'Skip rotation candidates whose last ping exceeds this. 0 = no limit.',
                'Пропускать кандидатов, чей последний пинг выше этого. 0 = без ограничения.',
              )} />
            </label>
            <input
              type="number"
              inputMode="numeric"
              min={0}
              value={maxLatency}
              onChange={(e) => setMaxLatency(e.target.value)}
              placeholder="50"
              className="w-full rounded-sm bg-gray-800 border border-gray-700 px-3 py-1.5 text-sm text-gray-100 focus:border-brand-500 focus:outline-hidden"
            />
          </div>
          <div>
            <label className="flex items-center gap-1 text-xs font-medium text-gray-400 mb-1">
              {t('Min speed (Mbps)', 'Мин. скорость (Мбит/с)')}
              <InfoTip position="bottom" className="ml-0.5" text={mode === 'speed' ? t(
                'Skip measurements below this speed. Use the average from the last 24 hours. Nodes without a recent result are tried last. Set 0 for no minimum.',
                'Берём среднюю скорость за последний замер не старше суток. Пропускаем ноды с результатом ниже порога. Без свежего замера проверяем в конце. 0 отключает порог.',
              ) : t(
                'Speed target. Before switching, the circle speed-tests the nodes with the best ping (at most a few per rotation, reusing recent results) and takes the first that reaches this; if none does, it takes the fastest measured. 0 = do not check speed.',
                'Целевая скорость. Перед переключением круг проверяет скорость нод с лучшим пингом (несколько за ротацию, свежие замеры берёт готовыми) и берёт первую, что дотягивает до неё; если не дотянул никто, берёт самую быструю из измеренных. 0 = скорость не проверять.',
              )} />
            </label>
            <input
              type="number"
              inputMode="decimal"
              min={0}
              value={minSpeed}
              onChange={(e) => setMinSpeed(e.target.value)}
              placeholder="0"
              className="w-full rounded-sm bg-gray-800 border border-gray-700 px-3 py-1.5 text-sm text-gray-100 focus:border-brand-500 focus:outline-hidden"
            />
          </div>
          <label className="col-span-2 flex items-center gap-2 text-xs text-gray-300 cursor-pointer">
            <input
              type="checkbox"
              checked={rotateWhenHealthy}
              onChange={(e) => setRotateWhenHealthy(e.target.checked)}
              className="rounded-sm border-gray-600 bg-gray-800"
            />
            {t('Rotate on schedule even when the current node is fine', 'Ротировать по расписанию, даже если текущая нода в порядке')}
            <InfoTip position="bottom" className="ml-0.5" text={t(
              'Off: with a max latency set, a scheduled tick keeps an active node that is online and within it (manual "rotate" and failover always switch). On: every tick picks the best node again.',
              'Выкл.: если задан лимит задержки, плановая проверка оставляет активную ноду, пока она онлайн и в лимите (ручная ротация и failover переключают всегда). Вкл.: каждая проверка заново выбирает лучшую ноду.',
            )} />
          </label>
        </div>
      )}

      <div>
        <label className="flex items-center gap-1 text-xs font-medium text-gray-400 mb-1">
          {t('Sync from subscription', 'Синхронизация с подпиской')}
          <InfoTip position="bottom" className="ml-0.5" text={t(
            "Link the circle to a subscription and every refresh keeps its membership current: nodes the panel still serves are added (including one that returned under a new address), dropped ones leave. Nodes you picked by hand — or from another subscription — are always kept. Leave unlinked to manage the list yourself.",
            'Свяжи круг с подпиской — и каждое её обновление поддерживает состав в актуальном виде: ноды, которые панель ещё отдаёт, добавляются (в т.ч. вернувшаяся под новым адресом), исчезнувшие убираются. Ноды, выбранные вручную (или из другой подписки), всегда сохраняются. Без связи состав ведёшь сам.',
          )} />
        </label>
        <ChoiceFilter items={subs} text={sub => `${sub.name} @${sub.name} #${sub.id}`} label={t('Find a subscription', 'Поиск по подпискам')}>
          {visible => (
            <div className="rounded-sm bg-gray-800 border border-gray-700 max-h-32 overflow-y-auto divide-y divide-gray-700/50">
              {subs.length === 0 ? (
                <div className="px-3 py-3 text-sm text-gray-500 text-center">
                  {t('No subscriptions yet', 'Подписок пока нет')}
                </div>
              ) : (
                visible.map((s) => (
                  <label key={s.id} className="flex items-center gap-3 px-3 py-1.5 cursor-pointer hover:bg-gray-700/50 select-none">
                    <input
                      type="checkbox"
                      checked={subscriptionIds.includes(s.id)}
                      onChange={() => toggleSub(s.id)}
                      className="rounded-sm border-gray-600 bg-gray-700 text-brand-500"
                    />
                    <span className="text-sm text-gray-200">{s.name}</span>
                    <span className="ml-auto text-xs text-gray-600">{s.node_count} {t('nodes', 'нод')}</span>
                  </label>
                ))
              )}
            </div>
          )}
        </ChoiceFilter>
        {linked && (
          <p className="mt-1 text-[11px] text-gray-500">
            {t(
              'Membership updates automatically on each refresh of these subscriptions.',
              'Состав обновляется автоматически при каждом обновлении этих подписок.',
            )}
          </p>
        )}
      </div>

      {linked && (
        <div>
          <label className="flex items-center gap-1 text-xs font-medium text-gray-400 mb-1">
            {t('Never include countries', 'Никогда не включать страны')}
            <InfoTip position="bottom" className="ml-0.5" text={t(
              'Nodes from these countries never join this circle, even though the subscription serves them. The country is where the node exits (set by a speed test), or the flag in its name. Nodes you add by hand are not affected.',
              'Ноды этих стран никогда не попадают в этот круг, даже если подписка их отдаёт. Страна — это выход ноды (определяется проверкой скорости) или флаг в её названии. Ноды, добавленные вручную, не затрагиваются.',
            )} />
          </label>
          <div className="flex flex-wrap items-center gap-1.5">
            {excludedCountries.map((code) => (
              <button
                key={code}
                type="button"
                onClick={() => setExcludedCountries(excludedCountries.filter((c) => c !== code))}
                className="rounded-full bg-gray-800 border border-gray-700 px-2 py-0.5 text-xs text-gray-200 hover:border-red-500/60"
                title={t('Remove', 'Убрать')}
              >
                {countryFlag(code)} {code} ✕
              </button>
            ))}
            <div className="w-44">
              <CountrySelect value="" onChange={addCountry} />
            </div>
          </div>
          <div className="mt-4">
            <label htmlFor="circle-excluded-names" className="block text-xs font-medium text-gray-400 mb-1">
              {t('Exclude by name', 'Исключить по имени')}
            </label>
            <input
              id="circle-excluded-names"
              type="text"
              value={nameFilter}
              placeholder="MOBILE, VIDEO-CDN, BRIDGE"
              aria-describedby="circle-name-hint"
              aria-invalid={invalidParts}
              onChange={e => setNameFilter(e.target.value)}
              onKeyDown={e => { if (e.key === 'Enter') e.preventDefault() }}
              className="w-full rounded-lg bg-gray-800 border border-gray-700 px-3 py-2 text-sm text-gray-100 focus:border-brand-500 focus:outline-hidden"
            />
            <p id="circle-name-hint" className="mt-1 text-xs text-gray-400">
              {t(
                'Separate parts of a name with commas. MOBILE also matches mobile-2. The rule stays in effect when a subscription changes node IDs.',
                'Введите части названий через запятую. MOBILE исключит и mobile-2. Правило сохранится, даже если подписка сменит ID нод.',
              )}
            </p>
            {invalidParts && (
              <p role="alert" className="mt-1 text-xs text-red-700 dark:text-red-400">
                {t('Use up to 32 entries of 80 characters each.', 'Можно указать до 32 фрагментов по 80 символов.')}
              </p>
            )}
            {nameParts.length > 0 && (
              <details className="mt-2 text-xs text-gray-400">
                <summary className="cursor-pointer text-brand-700 dark:text-brand-300">
                  {t(`Excluded by name: ${matchedNames.length}`, `Исключено по имени: ${matchedNames.length}`)}
                </summary>
                <ul className="mt-1 max-h-28 overflow-y-auto space-y-0.5">
                  {matchedNames.map((name, i) => <li className="break-words" key={i}>{name}</li>)}
                </ul>
              </details>
            )}
          </div>
          {excludedIds.length > 0 && (
            <p className="mt-1.5 text-[11px] text-gray-500">
              {t(
                `${excludedIds.length} node(s) you unticked are remembered and stay out after refreshes.`,
                `Запомнено нод, которые вы сняли: ${excludedIds.length} — они не вернутся после обновлений.`,
              )}{' '}
              <button type="button" className="underline" onClick={() => setExcludedIds([])}>
                {t('Forget', 'Забыть')}
              </button>
            </p>
          )}
        </div>
      )}

      <div>
        <div className="flex items-center justify-between mb-1">
          <label className="flex items-center gap-1 text-xs font-medium text-gray-400">
            {t('Nodes', 'Ноды')} <span className="text-gray-500 font-normal">({t(`${memberIds.length} selected`, `выбрано: ${memberIds.length}`)})</span>
            <InfoTip position="bottom" className="ml-0.5" text={t(
              'Select at least 2 nodes for rotation. The circle will rotate through these nodes in the order they appear (sequential mode) or randomly.',
              'Выберите минимум 2 ноды для ротации. Круг будет проходить по нодам в указанном порядке (sequential) или случайно (random).',
            )} />
          </label>
          {/* Select-all toggle button. Shown only when there's something
              to select; switches label between "Select all" / "Clear" so
              one button drives both directions. */}
          {visibleNodeOptions.length > 0 && (
            <button
              type="button"
              onClick={toggleAll}
              className="text-xs text-brand-400 hover:text-brand-700 dark:hover:text-brand-300 transition-colors"
            >
              {terms.length ? (allSelected ? t('Clear shown', 'Снять видимые') : t('Select shown', 'Выбрать видимые')) : allSelected
                ? t('Clear', 'Снять все')
                : t('Select all', 'Выбрать все')}
            </button>
          )}
        </div>
        <div className="rounded-sm bg-gray-800 border border-gray-700">
          <input
            type="search"
            value={nodeQuery}
            onChange={(e) => setNodeQuery(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter') e.preventDefault()
              if (e.key === 'Escape' && nodeQuery) {
                e.preventDefault()
                e.stopPropagation()
                setNodeQuery('')
              }
            }}
            aria-label={t('Search nodes and subscriptions', 'Поиск по нодам и подпискам')}
            placeholder={t('Node, subscription, @tag or #ID', 'Нода, подписка, @тег или #ID')}
            className="w-full bg-transparent border-b border-gray-700 px-3 py-1.5 text-sm text-gray-100 focus:outline-hidden"
          />
          <div className="max-h-48 overflow-y-auto divide-y divide-gray-700/50">
          {visibleNodeOptions.length === 0 ? (
            <div className="px-3 py-4 text-sm text-gray-500 text-center">{t('No nodes match', 'Ноды не найдены')}</div>
          ) : (
            visibleNodeOptions.map((node) => (
              <label
                key={node.id}
                // `touch-manipulation` removes iOS Safari's 300ms double-tap-
                // zoom delay (otherwise rapid tap-tap-tap on this list races
                // the toggle and looks like checkmarks fall off behind a
                // network round-trip). `select-none` stops a long-press
                // from selecting the label text mid-scroll, which would
                // also swallow the click.
                className="flex items-center gap-3 px-3 py-2 cursor-pointer hover:bg-gray-700/50 transition-colors touch-manipulation select-none"
              >
                <input
                  type="checkbox"
                  checked={selectedIds.has(node.id)}
                  onChange={() => toggleNode(node.id)}
                  className="rounded-sm border-gray-600 bg-gray-700 text-brand-500"
                />
                <span className="min-w-0 break-words text-sm text-gray-200">{node.name}</span>
                {node.subscription_id != null && (
                  <span title={subNames.get(node.subscription_id)} className="ml-auto shrink-0 rounded-sm border border-brand-200 bg-brand-50 text-brand-700 dark:border-brand-800/50 dark:bg-brand-900/30 dark:text-brand-300 px-1.5 py-0.5 text-[10px] truncate max-w-[40%]">
                    {subNames.get(node.subscription_id) ?? `sub #${node.subscription_id}`}
                  </span>
                )}
                <span className={clsx('text-xs text-gray-600 font-mono', node.subscription_id == null && 'ml-auto')}>#{node.id}</span>
              </label>
            ))
          )}
          </div>
        </div>
      </div>

      <div className="flex items-center gap-2">
        <input
          type="checkbox"
          id="circle-enabled"
          checked={enabled}
          onChange={(e) => setEnabled(e.target.checked)}
          className="rounded-sm border-gray-600 bg-gray-800 text-brand-500"
        />
        <label htmlFor="circle-enabled" className="text-sm text-gray-300">{t('Enabled', 'Включено')}</label>
      </div>

      <div className="flex justify-end gap-3 pt-2 border-t border-gray-800">
        <button
          type="button"
          onClick={onCancel}
          className="rounded-lg px-4 py-2 text-sm text-gray-400 hover:text-gray-100 hover:bg-gray-800 transition-colors"
        >
          {t('Cancel', 'Отмена')}
        </button>
        <button
          type="submit"
          disabled={loading || invalidParts || (mode === 'speed' && !linked)}
          className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-500 disabled:opacity-50 transition-colors"
        >
          {loading ? t('Saving…', 'Сохранение…') : t('Save Circle', 'Сохранить круг')}
        </button>
      </div>
    </form>
  )
}

export function NodeCircles() {
  const t = useT()
  const [modal, setModal] = useState<'none' | 'add' | 'edit'>('none')
  const [editCircle, setEditCircle] = useState<NodeCircle | null>(null)
  const [rotatingId, setRotatingId] = useState<number | null>(null)
  const qc = useQueryClient()
  const confirm = useConfirm()

  const { data: circles = [] } = useQuery({
    queryKey: ['nodecircles'],
    queryFn: () => circleApi.list(),
    refetchInterval: 15_000,
  })
  const { data: nodes = [] } = useNodes()
  // Names for the "synced from <subscription>" badge on each circle card.
  const { data: settings } = useSystemSettings()
  const { data: subsForBadge = [] } = useQuery({
    queryKey: ['subscriptions'],
    queryFn: () => subsApi.list(),
  })
  const subNameById = React.useMemo(
    () => new Map(subsForBadge.map((s) => [s.id, s.name])),
    [subsForBadge],
  )

  const createCircle = useMutation({
    mutationFn: (data: NodeCircleCreate) => circleApi.create(data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['nodecircles'] }); setModal('none') },
  })
  const updateCircle = useMutation({
    mutationFn: ({ id, data }: { id: number; data: Partial<NodeCircleCreate> }) =>
      circleApi.update(id, data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['nodecircles'] }); setModal('none') },
  })
  const toggleEnabled = useMutation({
    mutationFn: ({ id, enabled }: { id: number; enabled: boolean }) =>
      circleApi.update(id, { enabled }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['nodecircles'] }),
  })
  const deleteCircle = useMutation({
    mutationFn: (id: number) => circleApi.delete(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['nodecircles'] }),
  })
  const rotateCircle = useMutation({
    mutationFn: (id: number) => circleApi.rotate(id),
    onMutate: (id) => setRotatingId(id),
    onSettled: () => {
      setRotatingId(null)
      qc.invalidateQueries({ queryKey: ['nodecircles'] })
    },
  })

  const nodeOptions = nodes.map(({ id, name, subscription_id, country }) => ({ id, name, subscription_id, country }))
  // Ids that still resolve to a real node — used to flag circles that a
  // subscription refresh may have shrunk (dead ids pruned, or a moved node
  // that came back as a new id and wasn't auto-re-added).
  const nodeIdSet = new Set(nodes.map((n) => n.id))

  const handleSave = (data: NodeCircleCreate) => {
    if (editCircle) {
      updateCircle.mutate({ id: editCircle.id, data })
    } else {
      createCircle.mutate(data)
    }
  }

  return (
    <div className="p-4 sm:p-6 space-y-5">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div className="flex items-center gap-2">
          <Circle className="h-5 w-5 text-brand-400" />
          <h1 className="text-xl font-bold text-gray-100">NodeCircle</h1>
          <InfoTip position="bottom" text={t(
            'NodeCircle automatically rotates the active proxy node on a timer. This makes traffic analysis harder for DPI systems by changing the exit point regularly. Existing connections finish normally, new connections use the new node.',
            'NodeCircle автоматически ротирует активную прокси-ноду по таймеру. Это затрудняет анализ трафика DPI-системами за счёт смены точки выхода. Существующие соединения завершаются нормально, новые используют новую ноду.',
          )} />
        </div>
        <button
          onClick={() => { setEditCircle(null); setModal('add') }}
          className="flex items-center gap-1.5 rounded-lg bg-brand-600 px-3 py-2 text-sm font-medium text-white hover:bg-brand-500 transition-colors"
        >
          <Plus className="h-4 w-4" />
          {t('Add Circle', 'Добавить круг')}
        </button>
      </div>

      <p className="text-sm text-gray-500">
        {t(
          'Automatic node rotation for anti-DPI / anti-detection. Xray is reloaded seamlessly (existing connections finish, new ones use the new node).',
          'Автоматическая ротация нод против DPI / антидетект. Xray перезагружается без разрыва соединений (текущие завершаются штатно, новые используют новую ноду).',
        )}
      </p>

      <FailoverToggle />

      {circles.length === 0 ? (
        <div className="text-center py-12 text-gray-500">
          {t('No node circles yet. Create a circle with at least 2 nodes to enable automatic rotation.', 'Кругов пока нет. Для автоматической смены нод создайте круг минимум из двух нод.')}
        </div>
      ) : (
        <div className="space-y-3">
          {circles.map((circle) => (
            <div
              key={circle.id}
              className={clsx(
                'rounded-xl border p-4 transition-colors',
                circle.enabled
                  ? 'border-gray-800 bg-gray-900'
                  : 'border-gray-800 bg-gray-800/40 opacity-90',
              )}
            >
              <div className="flex items-center gap-3 flex-wrap">
                <span
                  className={clsx(
                    'rounded-sm px-2 py-0.5 text-xs font-mono font-medium',
                    MODE_COLORS[circle.mode] ?? 'bg-gray-700 text-gray-300',
                  )}
                >
                  {circle.mode === 'speed' ? t('Top by speed', 'Топ по скорости') : MODE_LABELS[circle.mode] ?? circle.mode}
                </span>

                <span className="min-w-0 flex-1 break-words text-sm text-gray-200 font-medium">{circle.name}</span>

                <span className="text-xs text-gray-500 font-mono">
                  {circle.node_ids.length} node{circle.node_ids.length !== 1 ? 's' : ''}
                </span>

                {(circle.subscription_ids?.length ? circle.subscription_ids : circle.subscription_id != null ? [circle.subscription_id] : []).map((sid) => (
                  <span
                    key={sid}
                    className="inline-flex items-center gap-1 rounded-sm border border-brand-200 bg-brand-50 text-brand-700 dark:border-brand-800/50 dark:bg-brand-900/30 dark:text-brand-300 px-1.5 py-0.5 text-[11px]"
                    title={t(
                      'Membership is kept in sync with this subscription on every refresh. Manually added nodes are preserved.',
                      'Состав синхронизируется с этой подпиской при каждом обновлении. Ноды, добавленные вручную, сохраняются.',
                    )}
                  >
                    <RefreshCw className="h-3 w-3" />
                    {subNameById.get(sid) ?? t('synced', 'синхронизирован')}
                  </span>
                ))}

                {(circle.excluded_countries?.length ?? 0) > 0 && (
                  <span
                    className="inline-flex items-center gap-1 rounded-sm border border-red-200 bg-red-50 text-red-700 dark:border-red-900/50 dark:bg-red-950/30 dark:text-red-300 px-1.5 py-0.5 text-[11px]"
                    title={t(
                      'Nodes from these countries never join this circle, whatever the subscription serves.',
                      'Ноды этих стран никогда не попадают в этот круг, что бы ни отдавала подписка.',
                    )}
                  >
                    {t('without', 'без')}{' '}
                    {circle.excluded_countries!.map((c) => `${countryFlag(c)} ${c}`).join(', ')}
                  </span>
                )}

                {!!circle.excluded_name_parts?.length && (
                  <span className="max-w-full truncate rounded-sm border border-gray-700 bg-gray-800/60 text-gray-300 px-1.5 py-0.5 text-[11px]"
                    title={circle.excluded_name_parts.join(', ')}>
                    {t('Exclude by name', 'Исключить по имени')} · {circle.excluded_name_parts.join(', ')}
                  </span>
                )}
                {(circle.excluded_node_ids?.length ?? 0) > 0 && (
                  <span
                    className="inline-flex items-center gap-1 rounded-sm border border-gray-700 bg-gray-800/60 text-gray-300 px-1.5 py-0.5 text-[11px]"
                    title={t(
                      'Nodes you unticked in this circle; a subscription refresh does not put them back.',
                      'Ноды, которые вы сняли в этом круге: обновление подписки их не возвращает.',
                    )}
                  >
                    {t(`${circle.excluded_node_ids!.length} left out by hand`, `убрано вручную: ${circle.excluded_node_ids!.length}`)}
                  </span>
                )}

                {/* A linked circle is repaired automatically on the next
                   refresh, so only nag about a genuinely unmanaged one. */}
                {!(circle.subscription_ids?.length || circle.subscription_id != null) &&
                  (circle.node_ids.some((id) => !nodeIdSet.has(id)) || circle.node_ids.length < 2) && (
                  <span
                    className="inline-flex items-center gap-1 rounded-sm border border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-800/50 dark:bg-amber-950/30 dark:text-amber-300 px-1.5 py-0.5 text-[11px]"
                    title={t(
                      'This circle may have lost members in a subscription refresh — a node removed from the panel (or moved to a new address, which returns as a new id) is not auto-re-added. Check the membership; a circle needs at least 2 nodes to rotate.',
                      'Круг мог потерять участников при обновлении подписки — нода, убранная из панели (или переехавшая на новый адрес, что возвращается новым id), не добавляется автоматически. Проверь состав; для ротации нужно минимум 2 ноды.',
                    )}
                  >
                    <AlertTriangle className="h-3 w-3" />
                    {t('check members', 'проверь состав')}
                  </span>
                )}

                <span className="text-xs text-gray-500">
                  {formatInterval(circle.interval_min, circle.interval_max)}
                </span>

                <div className="flex items-center gap-1 ml-auto">
                  <button
                    onClick={() => rotateCircle.mutate(circle.id)}
                    disabled={rotatingId === circle.id || circle.node_ids.length < 2}
                    title="Rotate Now"
                    className="rounded-sm p-1.5 text-gray-500 hover:text-brand-400 hover:bg-gray-800 transition-colors disabled:opacity-40"
                  >
                    <RefreshCw className={clsx(
                      'h-4 w-4',
                      rotatingId === circle.id && 'animate-spin',
                    )} />
                  </button>
                  <button
                    onClick={() =>
                      toggleEnabled.mutate({ id: circle.id, enabled: !circle.enabled })
                    }
                    title={circle.enabled ? 'Disable' : 'Enable'}
                    className="rounded-sm p-1.5 text-gray-500 hover:text-gray-200 hover:bg-gray-800 transition-colors"
                  >
                    {circle.enabled
                      ? <ToggleRight className="h-4 w-4 text-brand-400" />
                      : <ToggleLeft className="h-4 w-4" />}
                  </button>
                  <button
                    onClick={() => { setEditCircle(circle); setModal('edit') }}
                    aria-label={t(`Edit ${circle.name}`, `Изменить ${circle.name}`)}
                    className="rounded-sm p-1.5 text-gray-500 hover:text-gray-200 hover:bg-gray-800 transition-colors"
                  >
                    <Pencil className="h-4 w-4" />
                  </button>
                  <button
                    onClick={async () => {
                      const ok = await confirm({
                        title: `Delete circle "${circle.name}"?`,
                        body: 'Rotation stops; member nodes are kept untouched.',
                        confirmLabel: 'Delete',
                        danger: true,
                      })
                      if (ok) deleteCircle.mutate(circle.id)
                    }}
                    className="rounded-sm p-1.5 text-gray-500 hover:text-red-400 hover:bg-gray-800 transition-colors"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
              </div>

              {/* Current node + last rotated */}
              <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-gray-500">
                {circle.current_node_name && (
                  <span>
                    Active: <span className="text-brand-400 font-medium">{circle.current_node_name}</span>
                  </span>
                )}
                <span>
                  Last rotated: {formatLastRotated(circle.last_rotated)}
                </span>
                {circle.last_checked && (
                  <span title={circle.last_check_result ?? undefined} className="min-w-0 truncate">
                    {t('Checked', 'Проверка')}: {formatLastRotated(circle.last_checked)}
                    {circle.last_check_result && (
                      <span className="text-gray-600"> — {circle.last_check_result}</span>
                    )}
                  </span>
                )}
              </div>

              {circle.mode === 'speed' && (
                <section aria-label={t('Standby order', 'Порядок резерва')} className="mt-3 rounded-lg border border-gray-700/70 bg-gray-950/40 p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-medium text-gray-200">{t('Standby order', 'Порядок резерва')}</h3>
                    <span className="text-xs text-gray-400">{t('Average speed · last 24 h', 'Средняя скорость · за сутки')}</span>
                  </div>
                  {!!circle.speed_top?.length ? (
                    <ol className="mt-2 space-y-1">
                      {circle.speed_top.map(([id, speed], i) => (
                        <li key={id} className="flex items-center gap-2 text-xs">
                          <span className="grid h-5 w-5 shrink-0 place-items-center rounded bg-brand-50 font-mono text-brand-700 dark:bg-brand-900/40 dark:text-brand-300">{i + 1}</span>
                          <span className="min-w-0 flex-1 truncate text-gray-300">{nodes.find(n => n.id === id)?.name ?? `#${id}`}</span>
                          <span className="shrink-0 tabular-nums text-gray-400">{speed == null ? t('No recent test', 'Нет замера') : `${speed} ${t('Mbps', 'Мбит/с')}`}</span>
                        </li>
                      ))}
                    </ol>
                  ) : <p className="mt-2 text-xs text-gray-400">{t('No eligible standby nodes right now.', 'Сейчас нет подходящих резервных нод.')}</p>}
                  {circle.enabled && settings && (
                    <p className={clsx('mt-2 text-xs leading-relaxed', !settings.failover_enabled || settings.circle_http_probe === false
                      ? 'text-amber-700 dark:text-amber-300' : 'text-gray-400')}>
                      {settings.circle_http_probe === false
                        ? t('Switching paused. Enable the circle internet check in Settings.', 'Переключение приостановлено. Включите проверку интернета для кругов в Настройках.')
                        : settings.failover_enabled
                          ? t('After repeated failures, PiTun tries these nodes in order. Failed nodes rest for 5 minutes.', 'При повторных сбоях PiTun проверит ноды по очереди. Ноды, которые не прошли проверку, пропускаются на 5 минут.')
                          : t('Automatic failover is off. Only scheduled and manual rotations are active.', 'Автопереключение при сбое выключено. Работает только плановая и ручная смена ноды.')}
                    </p>
                  )}
                  {circle.enabled && settings?.failover_enabled && settings.circle_http_probe !== false && (
                    <details className="mt-2 text-xs leading-relaxed text-gray-400">
                      <summary className="w-fit cursor-pointer text-brand-400">
                        {t('How does PiTun detect a failing connection?', 'Как PiTun замечает сбои связи?')}
                      </summary>
                      <p className="mt-1">{t(
                        'By default, three failed checks in a row trigger a search for a working backup. PiTun does not wait for the next scheduled rotation.',
                        'По умолчанию после трёх неудачных проверок подряд PiTun начинает искать рабочую замену, не дожидаясь плановой ротации.',
                      )}</p>
                      <p className="mt-1">{['none', 'error'].includes(settings.log_level)
                        ? t('For faster detection, set the Xray log level to warning, info or debug in Settings. Regular checks still run.',
                          'Сейчас работают обычные проверки. Для ускоренной проверки выберите в Настройках уровень логов Xray warning, info или debug.')
                        : t('If 6 TCP connections through the active node fail across at least 3 destinations in 15 seconds, PiTun checks two sites. It looks for a backup if at least 3 of 4 requests fail.',
                          'Если за 15 секунд через активную ноду не удастся установить 6 TCP-соединений хотя бы с 3 разными адресами, PiTun проверит два сайта. Поиск резерва начнётся, если не пройдут хотя бы 3 из 4 запросов.')}</p>
                    </details>
                  )}
                </section>
              )}

              {/* Node chips */}
              {circle.node_ids.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {circle.node_ids.map((nid, idx) => {
                    const node = nodes.find((n) => n.id === nid)
                    const isActive = idx === circle.current_index
                    return (
                      <span
                        key={nid}
                        className={clsx(
                          'rounded-full px-2.5 py-0.5 text-xs font-mono',
                          isActive
                            ? 'bg-brand-50 text-brand-700 dark:bg-brand-600/30 dark:text-brand-300 ring-1 ring-brand-500/50'
                            : 'bg-gray-800 text-gray-400',
                        )}
                      >
                        {node ? node.name : `node-${nid}`}
                      </span>
                    )
                  })}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {(modal === 'add' || modal === 'edit') && (
        <ModalShell onClose={() => setModal('none')} labelledBy="circle-modal-title">
          <div className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-2xl bg-gray-950 border border-gray-800 p-6">
            <h2 id="circle-modal-title" className="text-base font-semibold text-gray-100 mb-5 pr-8">
              {modal === 'add' ? t('Add Node Circle', 'Добавить круг нод') : t('Edit Node Circle', 'Изменить круг нод')}
            </h2>
            <CircleModal
              key={editCircle?.id ?? 'add'}
              initial={editCircle ?? undefined}
              nodeOptions={nodeOptions}
              onSave={handleSave}
              onCancel={() => setModal('none')}
              loading={createCircle.isPending || updateCircle.isPending}
            />
          </div>
        </ModalShell>
      )}
    </div>
  )
}

// ── Failover toggle ─────────────────────────────────────────────────────────
//
// Single global setting (`failover_enabled`) that controls whether the
// HealthChecker tries to recover when an active node fails its probes.
// Since 1.2.3, recovery is two-tier:
//   1. If the failed node is in an enabled NodeCircle, ROTATE within the
//      circle (uses the same pre-ping + retry as scheduled rotation).
//   2. Otherwise (or if all circle siblings dead), fall through to the
//      legacy `failover_node_ids` list.
//
// This component lives on the NodeCircles page because Tier 1 is the
// reason most users will want to enable failover today — circle nodes
// double as failover candidates without any extra config.

function FailoverToggle() {
  const t = useT()
  const { data: settings } = useSystemSettings()
  const update = useUpdateSettings()
  const { data: nodes = [] } = useNodes()
  const [fallbackQuery, setFallbackQuery] = useState('')
  const fallbackList = React.useRef<HTMLDivElement>(null)
  const subNames = useSubscriptionNames()
  const fallbackTerms = fallbackQuery.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const fallbackNodes = fallbackTerms.length ? nodes.filter(n => matchesNode(n, fallbackTerms, subNames)) : nodes
  const enabled = !!settings?.failover_enabled
  // failover_node_ids may come back as `number[]`, an empty list, or
  // (when the setting was never set) undefined. Normalise to `Set<number>`
  // for cheap toggling.
  const fallbackIds = React.useMemo(
    () => new Set<number>(settings?.failover_node_ids ?? []),
    [settings?.failover_node_ids],
  )

  const toggle = () => {
    update.mutate({ failover_enabled: !enabled })
  }

  const toggleNode = (id: number) => {
    const next = new Set(fallbackIds)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    update.mutate({ failover_node_ids: Array.from(next).sort((a, b) => a - b) })
  }

  return (
    <div className="rounded-xl border border-gray-800 bg-gray-900/30 p-4 space-y-3">
      <div className="flex items-start gap-3">
        <button
          onClick={toggle}
          disabled={update.isPending}
          className={clsx(
            'mt-0.5 shrink-0 rounded-lg p-1 transition-colors',
            enabled
              ? 'text-brand-400 hover:text-brand-700 dark:hover:text-brand-300'
              : 'text-gray-600 hover:text-gray-400',
          )}
          aria-label={t('Toggle failover', 'Переключить failover')}
        >
          {enabled
            ? <ToggleRight className="h-6 w-6" />
            : <ToggleLeft className="h-6 w-6" />}
        </button>
        <div className="flex-1">
          <div className="flex items-center gap-1.5">
            <span className="text-sm font-medium text-gray-200">
              {t('Automatic failover', 'Автопереключение при сбое')}
            </span>
            <InfoTip position="bottom" text={t(
              'Applies to the whole device. Top by speed requires successful web traffic and stays in the circle. Other modes can use the manual list.',
              'Действует на всю коробку. «Топ по скорости» проверяет доступ в интернет и остаётся внутри круга. В других режимах доступен ручной список резерва.',
            )} />
          </div>
          <p className="mt-1 text-xs text-gray-500 leading-relaxed">
            {enabled ? (
              t(
                'For Top by speed, leave the fallback list empty. PiTun checks the backups shown on the circle card and stays within the linked subscriptions.',
                'Для «Топа по скорости» оставьте список Fallback пустым. PiTun сам проверит ноды из «Порядка резерва» в карточке круга и останется в рамках его подписок.',
              )
            ) : (
              t(
                'A failed node stays active until a manual or scheduled switch.',
                'При обрыве связи нода останется активной до ручного или планового переключения.',
              )
            )}
          </p>
        </div>
      </div>

      {/* Fallback nodes list — only relevant when failover is on AND the
          user wants the Tier-2 (no-circle) path to find candidates.
          Hidden when toggle is off to reduce visual noise. */}
      {enabled && (
        <div className="border-t border-gray-800 pt-3">
          <div className="flex flex-wrap items-center gap-1.5 mb-2">
            <span className="text-xs font-medium text-gray-400 uppercase tracking-wider">
              {t('Fallback nodes (optional)', 'Fallback-ноды (необязательно)')}
            </span>
            <InfoTip position="bottom" text={t(
              'PiTun tries these nodes if the active node has no enabled circle or its circle runs out of candidates. Top by speed never uses this list.',
              'PiTun проверит эти ноды по очереди, если активная нода вне включённого круга или в круге не осталось рабочих нод. Режим «Топ по скорости» этот список не использует.',
            )} />
            <span className="ml-auto text-[11px] text-gray-600">
              {fallbackIds.size} {t('selected', 'выбрано')}
            </span>
          </div>
          {nodes.length === 0 ? (
            <p className="text-xs text-gray-500">
              {t('No nodes available. Add nodes to use as fallback.', 'Нет нод. Добавьте на странице Nodes.')}
            </p>
          ) : (
            <div>
              <input
                type="search"
                aria-label={t('Search fallback nodes', 'Поиск резервных нод')}
                value={fallbackQuery}
                onChange={e => {
                  setFallbackQuery(e.target.value)
                  if (fallbackList.current) fallbackList.current.scrollTop = 0
                }}
                placeholder={t('Node, subscription, @tag or #ID', 'Нода, подписка, @тег или #ID')}
                className="w-full mb-2 rounded-lg bg-gray-900 border border-gray-800 px-3 py-1.5 text-sm text-gray-100 focus:border-brand-500 focus:outline-hidden"
              />
              {/* Three rows of h-7 buttons with two gap-y-2 gaps. Search stays above the scroll area. */}
              <div
                ref={fallbackList}
                role="group"
                aria-label={t('Fallback nodes', 'Резервные ноды')}
                className="flex flex-wrap content-start gap-x-1.5 gap-y-2 max-h-25 overflow-y-auto overscroll-contain pr-1"
              >
                {fallbackNodes.length === 0 && (
                  <p className="text-xs text-gray-500">{t('No nodes match', 'Ноды не найдены')}</p>
                )}
                {fallbackNodes.map(n => {
                  const selected = fallbackIds.has(n.id)
                  return (
                    <button
                      type="button"
                      key={n.id}
                      aria-pressed={selected}
                      onClick={() => toggleNode(n.id)}
                      disabled={update.isPending}
                      className={clsx(
                        'h-7 max-w-full truncate rounded-full px-2.5 text-xs font-medium transition-colors disabled:opacity-50 focus-visible:outline-offset-[-2px]',
                        selected
                          ? 'bg-brand-50 dark:bg-brand-600/30 border border-brand-400/60 text-brand-700 dark:text-brand-200'
                          : 'bg-gray-800 border border-gray-700 text-gray-400 hover:bg-gray-700 hover:text-gray-300',
                      )}
                      title={`${n.name} · ${n.protocol} · ${n.address}:${n.port}`}
                    >
                      {n.name}
                    </button>
                  )
                })}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
