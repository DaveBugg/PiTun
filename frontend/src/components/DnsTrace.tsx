import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Globe, RefreshCw, ShieldCheck } from 'lucide-react'
import { dnsApi } from '@/api/client'
import { useT } from '@/hooks/useT'

export function DnsTrace({ target }: { target?: string }) {
  const t = useT()
  const [name, setName] = useState(target ?? '')
  const probe = useMutation({ mutationFn: dnsApi.trace, retry: false })
  const r = probe.data
  const exit = (tag?: string | null) => tag === 'direct' ? t('Direct', 'Напрямую') : tag || t('Unconfirmed', 'Нет подтверждения')
  const encrypted = r?.transport === 'doh' || r?.transport === 'dohl' || r?.transport === 'doq'
  return <section className={target ? 'my-2 space-y-2' : 'rounded-xl border border-gray-800 bg-gray-900/30 p-5 space-y-3'}>
    {!target && <h2 className="flex items-center gap-2 text-sm font-semibold text-gray-200">
      <Globe className="size-4 text-brand-400" />{t('DNS and website routes', 'Маршрут DNS и сайта')}
    </h2>}
    <p className="text-xs text-gray-400">
      {t('An isolated copy of the active Xray configuration sends a real A query without cache. HTTPS shows the routing decision for a standard LAN client on port 443.',
        'Отдельный процесс Xray с текущим конфигом делает реальный DNS-запрос типа A без кэша. Для сайта показан выбор маршрута на порт 443 без индивидуальных правил устройства.')}
    </p>
    <div className="flex flex-wrap gap-2">
      {!target && <input className="min-w-0 flex-auto rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-200"
        placeholder="example.com" aria-label={t('Domain to check', 'Домен для проверки')} value={name}
        disabled={probe.isPending} onChange={e => { setName(e.target.value); probe.reset() }}
        onKeyDown={e => { if (e.key === 'Enter' && name.trim()) { e.preventDefault(); probe.mutate(name.trim()) } }} />}
      <button type="button" className="inline-flex items-center gap-2 rounded-lg bg-brand-600 px-3 py-2 text-xs font-medium text-white hover:bg-brand-500 disabled:opacity-50"
        disabled={!name.trim() || probe.isPending} onClick={() => probe.mutate(name.trim())}>
        {probe.isPending && <RefreshCw className="size-3 animate-spin" />}
        {t('Trace DNS route', 'Проверить маршрут DNS')}
      </button>
    </div>
    {probe.isError && <p role="alert" className="text-xs text-red-700 dark:text-red-300">
      {t('Could not verify the route. Check the domain, Xray and DNS server availability.',
        'Не удалось проверить маршрут. Проверьте домен, работу Xray и доступность DNS-сервера.')}
    </p>}
    {r && <div role="status" className="space-y-2 rounded-lg border border-gray-800 bg-gray-950 p-3 text-xs text-gray-300 [overflow-wrap:anywhere]">
      <p className="font-medium text-gray-100">{r.domain} · {r.latency_ms} {t('ms', 'мс')}</p>
      <dl className="grid gap-2 sm:grid-cols-3">
        {[[t('DNS server', 'DNS-сервер'), r.server ?? '—'], [t('DNS via', 'DNS через'), exit(r.outbound)],
          [t('Website via', 'Сайт через'), exit(r.site_outbound)]].map(([label, value]) =>
          <div key={label}><dt className="text-gray-400">{label}</dt><dd className="mt-1 font-mono">{value}</dd></div>)}
      </dl>
      {encrypted
        ? <p className="flex items-center gap-1 text-green-700 dark:text-green-400"><ShieldCheck className="size-4" />
          {r.transport === 'doq' ? 'DoQ' : 'DoH'} · {t('Encrypted DNS response', 'Получен зашифрованный ответ DNS')}</p>
        : <p className="text-amber-700 dark:text-amber-300">{r.transport
          ? t('DNS without encryption', 'DNS без шифрования')
          : t('No evidence of an upstream answer. This can be a local record.', 'Нет подтверждения ответа от внешнего DNS. Возможна локальная запись.')}</p>}
      {r.rcode === 3 ? <p className="text-amber-700 dark:text-amber-300">
        {t('NXDOMAIN · The DNS server reported that this name does not exist.',
          'NXDOMAIN · DNS-сервер сообщил, что такого имени нет.')}
      </p> : <p className="font-mono text-gray-400">
        {r.rcode ? 'DNS RCODE ' + r.rcode : r.resolved_ips.join(', ') || t('No IPv4 answer', 'Нет ответа с IPv4')}
      </p>}
    </div>}
  </section>
}
