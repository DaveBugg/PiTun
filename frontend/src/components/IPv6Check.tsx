import { useMutation, useQuery } from '@tanstack/react-query'
import { AlertTriangle, Info, RefreshCw, ShieldCheck } from 'lucide-react'
import { diagnosticsApi, type IPv6Report } from '@/api/client'
import { useT } from '@/hooks/useT'

const button = 'inline-flex min-h-9 items-center justify-center gap-2 rounded-lg bg-gray-800 px-3 py-2 text-xs font-medium text-gray-200 transition-colors hover:bg-gray-700 disabled:opacity-60'

export function IPv6Check({ wizard = false }: { wizard?: boolean }) {
  const t = useT()
  const uplink = useMutation({ mutationFn: diagnosticsApi.ipv6Uplink, retry: false })
  const check = useQuery({
    queryKey: ['diagnostics', 'ipv6'],
    queryFn: diagnosticsApi.ipv6,
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: 5000,
  })
  return (
    <section className="min-w-0 space-y-3 rounded-xl border border-gray-800 bg-gray-900 p-4 text-sm sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 font-semibold text-gray-100">
          <ShieldCheck className="h-4 w-4 text-brand-400" />
          {t('IPv6 leak check', 'Проверка утечек IPv6')}
        </h2>
        <button type="button" className={button}
          disabled={check.isFetching || uplink.isPending} onClick={() => { uplink.reset(); void check.refetch() }}>
          <RefreshCw className={'h-3.5 w-3.5 ' + (check.isFetching ? 'animate-spin' : '')} />
          {check.isFetching ? t('Checking…', 'Проверяем…') : t('Check again', 'Проверить ещё раз')}
        </button>
      </div>
      {wizard && <p className="text-xs text-gray-400">
        {t('This checks the current LAN. Repeat in Diagnostics after changing ports or mode.', 'Проверяем действующую сеть. После смены портов или режима повторите проверку в «Диагностике».')}
      </p>}
      <div aria-live="polite">
        {check.isError
          ? <p className="text-amber-700 dark:text-amber-400">{t('Could not check IPv6. You can try again.', 'Не удалось проверить IPv6. Попробуйте ещё раз.')}</p>
          : check.data && <IPv6Result report={check.data} />}
      </div>
      {!wizard && !check.isError && check.data?.private_uplink && (
        <div className="space-y-2 border-t border-gray-800 pt-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="font-semibold text-gray-200">
              {t('Network before PiTun', 'Сеть перед PiTun')} · WAN · {check.data.private_uplink}
            </p>
            <button type="button" className={button} disabled={uplink.isPending || check.isFetching}
              onClick={() => uplink.mutate()}>
              {uplink.isPending ? t('Checking…', 'Проверяем…') : t('Check upstream router', 'Проверить основной роутер')}
            </button>
          </div>
          <p className="text-gray-400">{t('This affects devices connected to that router directly. Its announcements do not establish a leak on the PiTun LAN.', 'Результат относится к устройствам, подключённым прямо к этому роутеру. Его объявления сами по себе не означают утечку в LAN PiTun.')}</p>
          <div aria-live="polite">
            {uplink.isError || uplink.data?.status === 'unavailable'
              ? <p>{t('Could not inspect the upstream network.', 'Не удалось проверить сеть перед PiTun.')}</p>
              : uplink.data?.status === 'quiet' ? <p>{t('No router replied during the test.', 'За время проверки роутеры не ответили.')}</p>
                : uplink.data?.routers.map(item => (
                  <div className="space-y-1 rounded-lg bg-gray-950 p-3 [overflow-wrap:anywhere]" key={item.source}>
                    <p className="text-gray-200">{item.source} · {item.gateway ? t('Default gateway', 'Шлюз по умолчанию') : t('No default gateway advertised', 'Шлюз по умолчанию не объявлен')}</p>
                    {!!item.dns.length && <p className="text-amber-700 dark:text-amber-400">{t('DNS may bypass PiTun', 'DNS может идти в обход PiTun')} · {item.dns.join(', ')}</p>}
                    {item.dhcpv6 && <p>{t('DHCPv6 advertised', 'Роутер предлагает DHCPv6')}</p>}
                    {!!item.prefixes.length && <p>{t('Global prefixes', 'Глобальные префиксы')} · {item.prefixes.join(', ')}</p>}
                  </div>
                ))}
          </div>
        </div>
      )}
    </section>
  )
}

export function IPv6Result({ report: r }: { report: IPv6Report }) {
  const t = useT()
  const lan = r.lan
  const dns = [...new Set(lan.routers.flatMap(item => item.dns))]
  const gateways = lan.routers.filter(item => item.gateway).map(item => item.source)
  const dhcp = lan.routers.some(item => item.dhcpv6)
  const prefixes = lan.routers.flatMap(item => item.prefixes)
  const lanRisk = !!(dns.length || gateways.length || dhcp || prefixes.length)
  const mismatch = r.requested && r.disabled === false
  const hostRisk = !!(mismatch || r.default_routes?.length || r.public_links?.length || r.profile_errors.length)
  const partial = r.disabled === null || !r.default_routes || !r.public_links || lan.status === 'unavailable'
  const risk = lanRisk || hostRisk
  const Icon = risk ? AlertTriangle : Info
  const status = lanRisk ? t('Devices may bypass PiTun', 'Устройства могут обходить PiTun')
    : mismatch ? t('IPv6 is still enabled on PiTun', 'IPv6 на PiTun отключён не полностью')
      : hostRisk ? t('Check IPv6 on PiTun', 'Проверьте IPv6 на коробке')
        : partial ? t('Check incomplete', 'Проверка выполнена частично')
          : t('No bypass signs observed on the PiTun LAN', 'В LAN PiTun признаков обхода за время проверки не обнаружено')
  const missing = t('Unknown', 'Нет данных')
  const list = (items: string[] | null) => items ? items.join(', ') || t('None', 'Нет') : missing

  return (
    <div className="space-y-3 [overflow-wrap:anywhere]">
      <p className={'flex items-start gap-2 font-medium ' + (risk || partial ? 'text-amber-700 dark:text-amber-400' : 'text-gray-200')}>
        <Icon className="mt-0.5 h-4 w-4 shrink-0" />{status}
      </p>
      <div className="grid gap-2 text-xs text-gray-400 sm:grid-cols-2">
        <div className="min-w-0 space-y-1 rounded-lg bg-gray-950 p-3">
          <h3 className="mb-2 font-semibold text-gray-200">{t('On this box', 'На коробке')}</h3>
          <p>IPv6 · {r.disabled === null ? missing : r.disabled ? t('Disabled', 'Отключён') :
            r.enabled_links.length ? t('Enabled on ', 'Включён на ') + list(r.enabled_links) : t('Partially disabled', 'Отключён частично')}</p>
          {r.new_links_disabled === false && <p>{t('New interfaces allow IPv6', 'На новых интерфейсах IPv6 разрешён')}</p>}
          <p>{t('Default route', 'Маршрут по умолчанию')} · {list(r.default_routes)}</p>
          <p>{t('Global address', 'Глобальный адрес')} · {list(r.public_links)}</p>
          {!!r.profile_errors.length && <p className="text-amber-700 dark:text-amber-400">{t('Profile needs review', 'Проверьте профиль')} · {list(r.profile_errors)}</p>}
        </div>
        <div className="min-w-0 space-y-1 rounded-lg bg-gray-950 p-3">
          <h3 className="mb-2 font-semibold text-gray-200">{t('Router announcements', 'Объявления роутеров')} · {lan.interface || 'LAN'}</h3>
          {lan.status === 'unavailable' ? <p>{t('Could not inspect the LAN', 'Не удалось проверить LAN')}</p>
            : lan.status === 'quiet' ? <p>{t('No router replied during the test.', 'За время проверки роутеры не ответили.')}</p>
              : <>
                <p>{t('Gateway', 'Шлюз')} · {list(gateways)}</p>
                <p>DNS · {list(dns)}</p>
                {dhcp && <p>{t('DHCPv6 advertised', 'Роутер предлагает DHCPv6')}</p>}
                {!!prefixes.length && <p>{t('Global prefixes', 'Глобальные префиксы')} · {list(prefixes)}</p>}
              </>}
        </div>
      </div>
      {!!dns.length && <p>{t('Devices may send DNS queries directly to the advertised server even without an IPv6 internet route.', 'Даже без выхода в интернет по IPv6 устройства могут отправлять DNS-запросы напрямую указанному серверу.')}</p>}
      {lanRisk && <p>{t('For an IPv4-only LAN, disable router advertisements (RA) and DHCPv6 on the main router, then reconnect your devices.', 'Если LAN работает только по IPv4, отключите на основном роутере объявления IPv6 (RA) и DHCPv6, затем переподключите устройства.')}</p>}
      {hostRisk && <p>{t('Check the IPv6 switch in Settings and the network profiles on this box.', 'Проверьте переключатель IPv6 в настройках PiTun и сетевые профили коробки.')}</p>}
      <p className="text-xs text-gray-400">{t('Local check only. A silent router, saved settings or encrypted DNS on a device can go unnoticed.', 'Проверка локальная. Она может пропустить редкие объявления, сохранённые настройки и зашифрованный DNS на самих устройствах.')}</p>
      <a href="/kb#openwrt" target="_blank" rel="noopener noreferrer" className="inline-block text-xs text-brand-400 hover:underline">
        {t('How to disable IPv6 on the OpenWrt LAN', 'Как отключить IPv6 в локальной сети OpenWrt')} ↗
      </a>
    </div>
  )
}
