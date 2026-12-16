import { useState, type ReactNode } from 'react'
import { ModalShell } from '@/components/ModalShell'
import { useT } from '@/hooks/useT'
import type { DomainFilter, DomainStatsConfig, DomainStatsPage } from '@/types'
import { link, panel, Summary } from './Traffic'

export function Switch({ label, checked, disabled, onChange }: {
  label: string
  checked: boolean
  disabled: boolean
  onChange: (value: boolean) => void
}) {
  return <label className="inline-flex cursor-pointer gap-2 items-center text-xs font-medium text-gray-200 min-h-8">
    <input type="checkbox" className="peer sr-only" checked={checked} disabled={disabled} onChange={e => onChange(e.target.checked)} />
    <span aria-hidden className="relative shrink-0 rounded-full bg-gray-600 w-8 h-[18px] peer-checked:bg-brand-600 peer-focus-visible:ring-2 peer-focus-visible:ring-brand-400 peer-disabled:opacity-50 after:absolute after:h-3 after:w-3 after:rounded-full after:bg-white after:left-[3px] after:top-[3px] after:transition-transform peer-checked:after:translate-x-3.5" />
    {label}
  </label>
}

export type ConfigUpdate = Partial<Omit<DomainStatsConfig, 'overrides'>>
type FilterProps = {
  data: DomainStatsPage
  busy: boolean
  save: (change: ConfigUpdate) => void
}

export function Collection({ data, busy, save }: FilterProps) {
  const t = useT()
  return <Switch label={t('Collect domain statistics', 'Собирать статистику доменов')} checked={data.config.enabled}
    disabled={busy} onChange={enabled => save({ enabled })} />
}

export function NodeSwitch({ data, busy, save }: FilterProps) {
  const t = useT()
  return <Switch label={t('Exclude all node addresses', 'Исключить адреса всех нод')} checked={data.config.exclude_nodes}
    disabled={busy} onChange={exclude_nodes => save({ exclude_nodes })} />
}

export function DnsFilters({ data, busy, save, limits, onRemove, onReview }: FilterProps & {
  limits: ReactNode
  onRemove: (name: string) => void
  onReview: (hidden: boolean) => void
}) {
  const t = useT()
  const { config, filters, summary } = data
  const overrides = Object.entries(config.overrides)
  const fmt = (n: number) => n.toLocaleString(t('en', 'ru'))
  const share = (100 * filters.hidden_hits / (summary.total_hits || 1)).toLocaleString(t('en', 'ru'), { maximumFractionDigits: 1 })
  return <section className={panel + ' space-y-3'}>
    <h2 className="text-sm text-gray-100 font-semibold">{t('Which domains to count', 'Какие домены учитывать')}</h2>
    <Summary cells={[
      [t('Domains in report', 'Имён в отчёте'), fmt(summary.rows - filters.hidden_rows)],
      [t('Hidden DNS resolutions', 'Скрытых разрешений DNS'), fmt(filters.hidden_hits)],
      [t('Share hidden', 'Доля скрытых разрешений'), share + '%'],
    ]} />
    <div className="space-y-2 border-b border-gray-800 pb-4">
      <Collection {...{ data, busy, save }} />
      <p className="text-xs text-gray-400">{t(
        'Off by default. Names and DNS answers reveal network activity. Counts cover each saved record’s lifetime. Xray cache hits are omitted. No per-device history.',
        'По умолчанию сбор выключен. Имена и ответы DNS показывают активность в сети. Счётчик хранится за всё время жизни записи. Ответы из кэша Xray пропускаются. Истории по устройствам нет.',
      )}</p>
      {limits}
    </div>
    <div className="space-y-1 border-b border-gray-800 pb-4">
      <NodeSwitch {...{ data, busy, save }} />
      <p className="text-xs text-gray-400">{t(
        `In saved records · subscriptions: ${filters.subscription_rows}, manual: ${filters.manual_rows}. Total DNS resolutions: ${fmt(filters.node_hits)}.`,
        `Среди сохранённых имён из подписок — ${filters.subscription_rows}, добавлено вручную — ${filters.manual_rows}. Всего DNS-разрешений — ${fmt(filters.node_hits)}.`,
      )}</p>
      <p className="text-xs text-gray-400">{t(
        'Excludes exact node names from DNS and destinations, and exact node IPs from destinations. Other sites on the same IP or in the same zone stay visible. Node traffic stays on the chart.',
        'Исключает точные имена нод из DNS и назначений, а также IP нод из назначений. Другие домены на том же IP или в той же зоне остаются видны. Трафик нод остаётся на схеме.',
      )}</p>
    </div>
    <h3 className="text-sm text-gray-100 font-semibold">{t('Individual names', 'Отдельные имена')} · {overrides.length}</h3>
    {!overrides.length && <p className="text-xs text-gray-400">{t('Use the crossed-out eye beside a domain in the report.', 'В отчёте нажмите на перечёркнутый глаз у нужного имени.')}</p>}
    <div className="divide-y divide-gray-800 max-h-72 overflow-y-auto">
      {overrides.map(([name, mode]) => <div key={name} className="flex items-center justify-between gap-2 py-2">
        <div className="text-xs text-gray-400 min-w-0">
          <div className="text-gray-100 font-mono break-all">{name}</div>
          {mode === 'ignore' ? t('Hidden, counting stopped', 'Скрыт, подсчёт остановлен') : t('Hide only', 'Только скрыть')}
        </div>
        <button className={link} disabled={busy} onClick={() => onRemove(name)}>{t('Remove filter', 'Убрать фильтр')}</button>
      </div>)}
    </div>
    <p className="text-xs text-gray-400 rounded-lg bg-gray-900 p-3">{t(
      'Removing a filter restores saved counters until they expire. Filters do not change routing or the separate DNS log.',
      'При снятии фильтра сохранённые записи снова видны до обычной очистки. Фильтры не меняют маршруты и отдельный журнал DNS.',
    )}</p>
    <div className="flex justify-between gap-2 flex-wrap">
      <button className={link} onClick={() => onReview(true)}>{t('View hidden', 'Посмотреть скрытые')} · {filters.hidden_rows}</button>
      <button className="rounded-lg bg-brand-600 px-3 py-2 text-xs font-medium text-white hover:bg-brand-500" onClick={() => onReview(false)}>{t('Overview', 'К обзору')} →</button>
    </div>
  </section>
}

export function HideDomain({ name, busy, error, onClose, apply }: {
  name: string
  busy: boolean
  error?: string
  onClose: () => void
  apply: (filter: DomainFilter) => void
}) {
  const t = useT()
  const [ignore, setIgnore] = useState(false)
  return <ModalShell onClose={onClose} labelledBy="hide-domain-title">
    <div className="w-full max-w-md rounded-xl border border-gray-800 bg-gray-950 p-5 space-y-3">
      <h2 id="hide-domain-title" className="text-base font-semibold pr-8 text-gray-100">{t('Hide name from report', 'Скрыть имя из отчёта')}</h2>
      <p className="font-mono text-sm break-all text-gray-200">{name}</p>
      <Switch label={t('Also stop counting new DNS answers and attempts', 'Также не учитывать новые DNS-ответы и попытки соединения')} checked={ignore} onChange={setIgnore} disabled={busy} />
      <p className="text-xs text-gray-400">{t('Only this name will be hidden from DNS and Destinations. Saved counts and rules stay intact.', 'Скроется только это имя в DNS и «Назначениях». Сохранённые счётчики и правила останутся без изменений.')}</p>
      {error && <p role="alert" className="text-xs text-red-400">{error}</p>}
      <div className="flex justify-end gap-3 text-sm">
        <button className="text-gray-300" onClick={onClose}>{t('Cancel', 'Отмена')}</button>
        <button className="rounded-lg bg-brand-600 text-white px-3 py-2 disabled:opacity-50" disabled={busy} onClick={() => apply({domain: name, mode: ignore ? 'ignore' : 'hide'})}>{t('Hide', 'Скрыть')}</button>
      </div>
    </div>
  </ModalShell>
}
