import { useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Check, ChevronRight, RefreshCw, ShieldCheck } from 'lucide-react'
import { diagnosticsApi, type LeakPolicy, type LeakReport } from '@/api/client'
import { useT } from '@/hooks/useT'
import { useConfirm } from './ConfirmModal'
import { SettingsDisclosure } from './SettingsDisclosure'
import { HostDoh } from './HostDoh'
import { DnsSwitchStatus } from './DnsSwitch'

const key = ['diagnostics', 'leak-protection']
const secondary = 'inline-flex min-h-9 items-center gap-2 rounded-lg bg-gray-800 px-3 py-2 text-xs font-medium text-gray-200 hover:bg-gray-700 disabled:opacity-50'
const warning = 'rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs leading-relaxed text-amber-900 dark:border-amber-700/40 dark:bg-amber-900/20 dark:text-amber-300'
const settingsUrl = '/settings#leak-protection'

function useLeakReport() {
  return useQuery({
    queryKey: key, queryFn: diagnosticsApi.leakProtection, staleTime: 5000,
    refetchInterval: 30000, retry: false, refetchOnWindowFocus: true,
  })
}

function useIssues(r?: LeakReport) {
  const t = useT()
  if (!r) return []
  const issues: string[] = []
  if (r.applied === false || (r.policy.enabled && (r.applied === null || !r.available))) {
    issues.push(t('Cannot confirm the active firewall rules. Check the LAN port.', 'Не удалось подтвердить работу правил защиты. Проверьте порт LAN.'))
  }
  if (!r.policy.enabled) return issues
  if (r.risks.includes('dns')) issues.push(t('A router advertised another DNS server via IPv6 (RA) in the past 10 minutes.',
    'За последние 10 минут роутер объявлял другой DNS по IPv6 (RA).') + ' ' + (r.advertised_dns ?? []).join(', '))
  if (r.risks.some(x => x === 'gateway' || x === 'prefixes')) issues.push(t('An IPv6 gateway or public prefix was advertised on the LAN.', 'В LAN обнаружено объявление шлюза или глобального префикса IPv6.'))
  if (r.risks.includes('dhcpv6') && !r.risks.includes('dns')) issues.push(t('A router offers DHCPv6 on this LAN.', 'Роутер предлагает DHCPv6 в этой LAN.'))
  if (r.monitor === 'unavailable') issues.push(t('LAN monitoring is unavailable.', 'Не удалось проверить объявления в LAN.'))
  if (r.ipv6_disabled !== true) issues.push(t('Check IPv6 on the box itself.', 'Проверьте отключение IPv6 на самой коробке.'))
  return issues
}

export function LeakAlert() {
  const t = useT()
  const { data, isError } = useLeakReport()
  const issues = useIssues(data)
  if (isError && data?.policy.enabled) issues.unshift(t('Protection status is stale.', 'Не удалось обновить состояние защиты.'))
  if (!issues.length) return null
  return (
    <Link to="/diagnostics" className={'flex items-start gap-3 ' + warning}>
      <AlertTriangle size={18} className="shrink-0" />
      <span className="min-w-0 flex-1">
        <strong className="block text-sm">{t('Leak protection', 'Защита от утечек')}</strong>
        {issues.join(' ')}
      </span>
      <ChevronRight className="shrink-0" size={18} />
    </Link>
  )
}

function Status({ report }: { report: LeakReport }) {
  const t = useT()
  const issues = useIssues(report)
  const on = report.policy.enabled
  const label = !report.applied || (on && !report.available) ? t('Unconfirmed', 'Нет подтверждения')
    : on ? t('Rules active', 'Правила работают') : t('Off', 'Выключена')
  return <>
    <div className="flex flex-wrap items-center gap-2 text-xs">
      <span className={'rounded-md px-2 py-1 font-medium ' + (on && report.applied && report.available
        ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-300'
        : 'bg-gray-800 text-gray-300')}>{label}</span>
      <span className="font-mono">LAN · {report.interface || '—'}</span>
      {on && <span className="text-gray-400">{t('Router check every 2 min', 'Проверка роутеров каждые 2 мин')}</span>}
    </div>
    {!!issues.length && <div className={warning}>{issues.join(' ')}</div>}
  </>
}

function PolicyEditor({ report }: { report: LeakReport }) {
  const t = useT()
  const client = useQueryClient()
  const confirm = useConfirm()
  const [draft, setDraft] = useState<LeakPolicy | null>(null)
  const values = draft ?? report.policy
  const save = useMutation({
    mutationFn: diagnosticsApi.setLeakProtection,
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: key })
      setDraft(null)
    },
  })
  const changed = (Object.keys(values) as (keyof LeakPolicy)[]).some(k => values[k] !== report.policy[k])
  const option = (field: keyof LeakPolicy, label: string, help: string) => {
    const disabled = save.isPending || (field !== 'enabled' && !values.enabled)
    return <label className={'flex items-start gap-3 rounded-lg bg-gray-950 p-3 ' + (disabled ? 'opacity-55' : 'cursor-pointer')}>
      <span className="min-w-0 flex-1">
        <span className="block font-medium text-gray-200">{label}</span>
        <span className="mt-1 block text-xs leading-relaxed text-gray-400">{help}</span>
      </span>
      <input className="peer sr-only" type="checkbox" role="switch" aria-label={label} checked={values[field]} disabled={disabled}
        onChange={event => { setDraft({ ...values, [field]: event.target.checked }); save.reset() }} />
      <span aria-hidden className="relative mt-0.5 h-5 w-9 shrink-0 rounded-full bg-gray-600 transition-colors after:absolute after:left-0.5 after:top-0.5 after:size-4 after:rounded-full after:bg-white after:transition-transform peer-checked:bg-brand-600 peer-checked:after:translate-x-4 peer-focus-visible:ring-2 peer-focus-visible:ring-brand-400" />
    </label>
  }

  async function apply() {
    const ok = await confirm({
      title: values.enabled ? t('Apply LAN protection?', 'Применить защиту LAN?') : t('Turn off LAN protection?', 'Отключить защиту LAN?'),
      body: <div className="space-y-2">
        <p>LAN · {report.interface}</p>
        <p>{values.enabled
          ? t('All clients on this port are affected, including proxy exclusions. If Xray stops, redirected DNS requests will fail.', 'Правила действуют для всех клиентов этого порта, включая исключения прокси. При остановке Xray перенаправленные DNS-запросы перестанут работать.')
          : t('Clients will use the normal PiTun routing rules. The IPv6 switch on the box stays unchanged.', 'Останутся обычные правила маршрутизации PiTun. Переключатель IPv6 самой коробки не изменится.')}</p>
        {values.enabled && values.block_dot && <p>{t('Strict Private DNS can stop working.', 'Строгий частный DNS на устройствах может перестать работать.')}</p>}
      </div>,
      danger: !values.enabled, confirmLabel: t('Apply', 'Применить'), cancelLabel: t('Cancel', 'Отмена'),
    })
    if (ok) save.mutate(values)
  }

  return <div className="space-y-3 text-sm text-gray-300">
    <Status report={report} />
    {option('enabled', t('Protect LAN clients', 'Защищать клиентов LAN'), t(
      'Send IPv4 DNS on TCP/UDP 53 to PiTun and stop IPv6 forwarding from this LAN. Applies even in Bypass mode and to clients excluded from the proxy.',
      'Передавать обычный DNS по IPv4 (TCP/UDP 53) в PiTun и блокировать пересылку IPv6 из LAN. Действует и в режиме обхода, и для исключённых из прокси устройств.'))}
    {option('block_dot', t('Block DoT and DoQ', 'Блокировать DoT и DoQ'), t(
      'Block TCP and UDP port 853. Devices set to require encrypted DNS may lose name resolution.',
      'Закрывает TCP и UDP 853. Если устройство требует частный DNS, сайты на нём могут перестать открываться.'))}
    {option('block_doh', t('Block known DoH addresses', 'Блокировать известные адреса DoH'), t(
      'Blocks TCP/UDP 443 at the standard Google Public DNS and Cloudflare resolver IPs, including other HTTPS on those IPs. Other DoH services can still work.',
      'Закрывает TCP/UDP 443 на стандартных IP Google Public DNS и Cloudflare, включая другой HTTPS на этих адресах. Остальные сервисы DoH могут работать.'))}
    <p className="text-xs leading-relaxed text-gray-400">{t(
      'Only traffic through this box is covered. A phone can still contact another router directly on the same LAN. DNS forwarding for local zones is preserved.',
      'Защита действует на трафик через коробку. В общей LAN телефон всё ещё может обратиться к другому роутеру напрямую. Пересылка DNS для локальных зон сохраняется.')}</p>
    {!report.available && <p className={warning}>{t('Select a working LAN interface first.', 'Сначала выберите работающий порт LAN.')}</p>}
    <div className="flex flex-wrap items-center gap-3">
      <button type="button" className="inline-flex min-h-9 items-center gap-2 rounded-lg bg-brand-600 px-3 py-2 text-sm font-medium text-white hover:bg-brand-500 disabled:opacity-50"
        disabled={save.isPending || (!changed && report.applied === true) || (values.enabled && !report.available)} onClick={apply}>
        {save.isPending ? <RefreshCw size={15} className="animate-spin" /> : <Check size={15} />}
        {t('Apply protection settings', 'Применить настройки защиты')}
      </button>
      {changed && <button type="button" className={secondary} disabled={save.isPending} onClick={() => { setDraft(null); save.reset() }}>{t('Reset', 'Сбросить')}</button>}
      <Link to="/diagnostics" className="text-xs text-brand-400 hover:underline">{t('View counters and DNS', 'Счётчики и DNS')} →</Link>
    </div>
    {save.isError && <p role="alert" className={warning}>{t('Could not apply protection. Check the LAN port and firewall.', 'Не удалось применить защиту. Проверьте порт LAN и межсетевой экран.')}</p>}
    {save.isSuccess && !changed && <p role="status" className="text-xs text-emerald-700 dark:text-emerald-400">{t('Protection settings saved', 'Настройки защиты сохранены')}</p>}
  </div>
}

export function LeakSettings() {
  const t = useT()
  const { hash } = useLocation()
  const query = useLeakReport()
  return <SettingsDisclosure title={t('Leak protection', 'Защита от утечек')} id="leak-protection"
    expanded={hash === '#leak-protection' || undefined} icon={<ShieldCheck size={16} />}
    description={t('LAN DNS and IPv6 forwarding', 'DNS клиентов и пересылка IPv6')}>
    {query.isError ? <p className={warning}>{t('Could not load protection settings.', 'Не удалось загрузить параметры защиты.')}</p>
      : query.data ? <PolicyEditor report={query.data} /> : <p>{t('Loading…', 'Загрузка…')}</p>}
  </SettingsDisclosure>
}

export function LeakDiagnostics() {
  const t = useT()
  const roles: Record<string, string> = {
    dns_upstream: t('Primary', 'Основной'), dns_upstream_secondary: t('Secondary', 'Второй'),
    dns_fallback: t('Fallback', 'Резервный'), 'ru-dns': 'RU', 'cn-dns': 'CN',
    'pitun-dns-rule': t('Domain rule', 'Правило домена'),
  }
  const query = useLeakReport()
  const r = query.data
  const addresses = (values: string[] | null) => values === null ? t('Unknown', 'Нет данных') : values.join(', ') || t('No non-loopback entries', 'Нет внешних записей')
  return <section className="min-w-0 space-y-3 rounded-xl border border-gray-800 bg-gray-900 p-4 text-sm text-gray-300 sm:p-5">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="flex items-center gap-2 font-semibold text-gray-100"><ShieldCheck size={16} className="text-brand-400" />{t('Leak protection', 'Защита от утечек')}</h2>
      <button type="button" className={secondary} disabled={query.isFetching} onClick={() => void query.refetch()}>
        <RefreshCw size={14} className={query.isFetching ? 'animate-spin' : ''} />{t('Refresh counters', 'Обновить счётчики')}
      </button>
    </div>
    {query.isError ? <p className={warning}>{t('Status unavailable', 'Состояние недоступно')}</p> : r && <>
      <Status report={r} />
      {r.policy.enabled && r.applied && <>
        <dl className="grid grid-cols-2 gap-2 md:grid-cols-5">
          {([
            ['dns', t('DNS redirected', 'DNS направлено в PiTun')],
            ['dns_miss', t('DNS blocked', 'DNS заблокировано')],
            ['ipv6', t('IPv6 blocked', 'IPv6 заблокировано')],
            ['dot', 'DoT / DoQ'], ['doh', t('Known DoH IPs', 'Известные IP DoH')],
          ] as const).map(([field, label]) => <div key={field} className="min-w-0 rounded-lg bg-gray-950 p-3">
            <dt className="text-xs text-gray-400">{label}</dt>
            <dd className="mt-1 font-mono text-lg text-gray-100">{r.counts[field]?.toLocaleString() ?? '—'}</dd>
          </div>)}
        </dl>
        <p className="text-xs text-gray-400">{t('Counts since the rules were installed. DNS redirects count new flows, blocks count packets. Router warnings cover the last 10 minutes.',
          'С момента установки правил. Перенаправления DNS считаются по новым соединениям, блокировки — по пакетам. Предупреждения о роутерах охватывают последние 10 минут.')}</p>
      </>}
      <div className="space-y-1 rounded-lg bg-gray-950 p-3 text-xs [overflow-wrap:anywhere]">
        <p>{t('System DNS', 'Системный DNS')} · {addresses(r.resolvers.host)}</p>
        <p>{t('Backend DNS', 'DNS контейнера')} · {addresses(r.resolvers.container)}</p>
        <p className="text-gray-400">{t('System and backend resolvers are separate from Xray. Addresses alone do not indicate encryption.',
          'Система и контейнер используют свои настройки DNS. Сами адреса не подтверждают шифрование.')}</p>
        {r.ipv6_disabled && [...r.resolvers.host ?? [], ...r.resolvers.container ?? []].some(ip => ip.includes(':')) &&
          <p>{t('An IPv6 DNS entry remains, but IPv6 is disabled on this host.', 'Осталась запись DNS по IPv6, хотя на коробке IPv6 отключён.')}</p>}
      </div>
      <HostDoh compact />
      <DnsSwitchStatus />
      <div className="space-y-2 text-xs">
        <p className="font-medium">Xray · {t('Configured DNS paths', 'Настроенные маршруты DNS')}</p>
        {r.dns_paths?.map((path, i) => {
          const plain = path.transport === 'plain' || path.transport === 'tcp'
          return <div key={i} className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg bg-gray-950 px-3 py-2">
            <span className="text-gray-400">{roles[path.role] ?? path.role}</span>
            <span className="font-mono [overflow-wrap:anywhere]">{path.host}</span>
            <span className={plain && !path.local ? 'text-amber-700 dark:text-amber-300' : 'text-gray-300'}>
              {path.local && t('Local · ', 'Локальный · ')}
              {plain ? t('Unencrypted', 'Без шифрования') : path.transport.toUpperCase()}
            </span>
            <span className="ml-auto">{path.outbound === 'direct' ? t('Direct', 'Напрямую')
              : path.outbound || t('Routing rules', 'По правилам')}</span>
          </div>
        })}
        <Link to="/dns" className="inline-block text-brand-400 hover:underline">{t('DNS settings and live test', 'Настройки DNS и проверка маршрута')} →</Link>
      </div>
      {!r.dns_paths && (r.dns_mode === 'plain' || r.plain_exceptions) && <p className={warning}>
        {t('DNS to upstream servers may be unencrypted. Check the primary server, fallback and domain exceptions.',
          'Запросы к вышестоящим DNS могут идти без шифрования. Проверьте основной DNS, резерв и исключения для доменов.')}
        {' '}<Link to="/dns" className="underline">{t('DNS settings', 'Настройки DNS')}</Link>
      </p>}
    </>}
    <Link to={settingsUrl} className="inline-block text-xs text-brand-400 hover:underline">{t('Configure protection', 'Настроить защиту')} →</Link>
  </section>
}
