import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ShieldCheck } from 'lucide-react'
import { dnsApi } from '@/api/client'
import { useT } from '@/hooks/useT'
import { useConfirm } from './ConfirmModal'

const hostKey = ['dns', 'host-doh']

export function HostDoh({ compact = false }: { compact?: boolean }) {
  const t = useT()
  const confirm = useConfirm()
  const client = useQueryClient()
  const status = useQuery({ queryKey: hostKey, queryFn: dnsApi.hostDoh, retry: false, refetchInterval: 30000 })
  const apply = useMutation({
    mutationFn: dnsApi.setHostDoh,
    onSuccess: data => { client.setQueryData(hostKey, data) },
    onError: () => { void status.refetch() },
  })
  const s = status.data
  const enable = !s?.enabled
  const title = enable ? t('Enable host DoH', 'Включить DoH системы') : t('Disable host DoH', 'Отключить DoH системы')
  const change = async () => {
    const ok = await confirm({
      title,
      body: enable
        ? t('This installs a separate host service and tests HTTPS before redirecting local DNS. Private resolvers stay unchanged. If all supported servers are unreachable, the box may lose DNS until you disable this mode.',
          'PiTun установит отдельную службу и проверит HTTPS перед перенаправлением системных запросов. Локальные серверы сохранятся. Если все выбранные серверы станут недоступны, может потребоваться отключить этот режим через панель по IP.')
        : t('The box will resume using its original DNS settings.', 'Система снова будет обращаться к своим DNS-серверам обычным способом.'),
      confirmLabel: title,
    })
    if (ok) apply.mutate(enable)
  }
  return <section className={compact ? 'space-y-1 text-xs' : 'space-y-3 rounded-xl border border-gray-800 bg-gray-900/30 p-5 text-xs'}>
    <h3 className="flex items-center gap-2 font-semibold text-gray-200">
      <ShieldCheck className="size-4 text-brand-400" />{t('Host DNS over HTTPS', 'Системный DNS через HTTPS')}
    </h3>
    {!compact && <p className="text-gray-400">
      {t('An independent Linux service protects local queries to the listed public DNS addresses, even when Xray is stopped. It connects directly without a proxy. LAN rules are separate.',
        'Отдельная служба Linux шифрует запросы системы и контейнера к указанным публичным DNS даже при остановке Xray. Подключение прямое, без ноды. Правила DNS для клиентов LAN работают отдельно.')}
    </p>}
    {status.isError || apply.isError ? <p role="alert" className="text-amber-700 dark:text-amber-300">
      {t('Could not verify the service. Check systemd, nftables and HTTPS access to the resolvers.',
        'Не удалось подтвердить работу службы. Проверьте systemd, nftables и доступ по HTTPS к DNS-серверам.')}
    </p> : null}
    {s && <>
      {s.protected.length > 0 && <p className="text-green-700 dark:text-green-400">DoH · {s.protected.join(', ')}</p>}
      {!s.enabled && <p className="text-gray-400">{t('Off', 'Выключено')} · {s.eligible.join(', ') || t('No supported public resolvers', 'Нет поддерживаемых публичных DNS')}</p>}
      {s.enabled && (!s.protected.length || s.protected.length < s.eligible.length) &&
        <p className="text-amber-700 dark:text-amber-300">{t('Coverage incomplete. Check your DNS addresses and re-enable the service.', 'Защита неполная. Проверьте адреса DNS и включите службу заново.')}</p>}
      {s.other.length > 0 && <p className="text-gray-400">{t('Outside this service', 'Вне этой службы')} · {s.other.join(', ')}</p>}
      {!compact && <button className="rounded-lg bg-gray-800 px-3 py-2 font-medium text-gray-200 hover:bg-gray-700 disabled:opacity-50"
        disabled={apply.isPending || (enable && !s.eligible.length)} type="button" onClick={change}>
        {apply.isPending ? t('Checking…', 'Проверяем…') : title}
      </button>}
    </>}
  </section>
}
