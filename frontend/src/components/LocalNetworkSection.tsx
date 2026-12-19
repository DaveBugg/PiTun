import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, CheckCircle2, Loader2, RefreshCw, ShieldCheck } from 'lucide-react'
import { networkApi, type LanPreview } from '@/api/client'
import { useConfirm } from '@/components/ConfirmModal'
import { SearchableSelect } from '@/components/SearchableSelect'
import { useT } from '@/hooks/useT'

const secondary = 'inline-flex min-h-9 items-center justify-center gap-2 rounded-lg bg-gray-800 px-3 py-2 text-xs font-medium text-gray-200 hover:bg-gray-700 disabled:opacity-50'
const primary = 'inline-flex min-h-9 items-center justify-center gap-2 rounded-lg bg-brand-600 px-3 py-2 text-xs font-medium text-white hover:bg-brand-500 disabled:opacity-50'
const field = 'mt-1 w-full min-w-0 rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-100'
const masks = Array.from({ length: 23 }, (_, i) => {
  const bits = i + 8
  const octets = [0, 8, 16, 24].map(offset => 256 - 2 ** (8 - Math.min(8, Math.max(0, bits - offset))))
  return { value: String(bits), label: '/' + bits + ' · ' + octets.join('.') }
})

function issue(err: unknown, t: ReturnType<typeof useT>) {
  const detail = (err as { response?: { data?: { detail?: { code?: string; context?: string[] } } } })?.response?.data?.detail
  const info = detail?.context?.filter(Boolean).join(' · ')
  const messages: Record<string, string> = {
    invalid_address: t('Choose a private IPv4 address and a usable subnet. The network and broadcast addresses are reserved.', 'Укажите частный IPv4 и маску. Адрес сети и широковещательный адрес использовать нельзя.'),
    router_only: t('Enable and confirm router mode first.', 'Сначала включите и подтвердите режим роутера.'),
    unsafe_link: t('Check the LAN bridge, uplink and port addresses. A single active LAN IPv4 is required.', 'Проверьте мост LAN, аплинк и адреса портов. Нужен один действующий IPv4 локальной сети.'),
    profile: t('A single static Ethernet profile in NetworkManager with no LAN gateway is required.', 'Нужен один статический профиль Ethernet в NetworkManager без шлюза на LAN.'),
    watchdog: t('The host cannot start the rollback timer.', 'Хост не может запустить таймер отката.'),
    unchanged: t('Enter a different LAN address or prefix.', 'Измените адрес или маску LAN.'),
    pending: t('Finish the current network check in the banner first.', 'Завершите текущую проверку сети в верхней панели.'),
    scan_failed: t('Could not read all host addresses and routes.', 'Не удалось прочитать все адреса и маршруты коробки.'),
    stale: t('The network changed. Run the check again.', 'Сеть изменилась. Выполните проверку заново.'),
    overlap: t('The subnet overlaps another network', 'Подсеть пересекается с другой сетью'),
    occupied: t('Another device has used this IP on LAN', 'Этот IP уже встречается у другого устройства в LAN'),
    operation_failed: t('Could not complete the LAN change. Refresh the status and check the original address.', 'Не удалось завершить смену LAN. Обновите состояние и проверьте прежний адрес.'),
    reservation: t('Review the conflicting DHCP reservation in Devices', 'Проверьте закреплённый адрес DHCP в разделе «Устройства»'),
    small_network: t('The network is too small for automatic DHCP.', 'Для автоматического DHCP нужно больше адресов.'),
    certificate: t('Could not prepare the HTTPS certificate. The network was not changed.', 'Не удалось подготовить сертификат HTTPS. Сеть не менялась.'),
    dhcp_unavailable: t('Restore the DHCP service before changing LAN.', 'Перед сменой LAN восстановите работу DHCP.'),
  }
  return [messages[detail?.code ?? ''] || t('Could not verify the network. Refresh the status before retrying.', 'Не удалось проверить сеть. Обновите состояние перед повторной попыткой.'), info].filter(Boolean).join(' · ')
}

function Preview({ plan }: { plan: LanPreview }) {
  const t = useT()
  return <div className="space-y-2 break-words text-xs leading-relaxed">
    <div className="flex flex-wrap items-center gap-2 font-mono text-sm text-gray-100">
      <span>{plan.old}</span><ArrowRight className="h-4 w-4 text-brand-400" /><strong>{plan.new}</strong>
    </div>
    <p>{t('New network', 'Новая сеть')} · {plan.network}</p>
    <p>DHCP · {plan.dhcp ? plan.pool_start + ' – ' + plan.pool_end : t('off', 'выключен')}</p>
    <p>{t('The panel certificate will be updated. The trusted root stays the same.', 'Сертификат панели обновится. Доверенный корневой сертификат останется прежним.')}</p>
    <p>{plan.dhcp
      ? t('Renew the DHCP lease or reconnect to Wi-Fi.', 'Обновите аренду DHCP или переподключитесь к Wi-Fi.')
      : t('Set a client address in the new subnet manually.', 'Задайте на клиенте адрес из новой подсети вручную.')}
      {' '}{t('Open the new address, sign in and confirm within 180 seconds. Otherwise the old LAN returns automatically.',
        'Откройте новый адрес, войдите и подтвердите связь за 180 секунд. Без подтверждения вернётся прежняя сеть.')}</p>
    <div className="select-all font-mono text-brand-700 dark:text-brand-400">{'https://' + plan.new.split('/')[0] + '/router'}</div>
  </div>
}

export default function LocalNetworkSection({ configured, dirty, pending }: {
  configured: boolean; dirty: boolean; pending: boolean
}) {
  const t = useT()
  const confirm = useConfirm()
  const qc = useQueryClient()
  const [ip, setIp] = useState<string>()
  const [prefix, setPrefix] = useState<string>()
  const status = useQuery({
    queryKey: ['router-lan'], queryFn: networkApi.lanStatus,
    enabled: configured && !pending, retry: false, refetchOnWindowFocus: false, gcTime: 0,
  })
  const check = useMutation({ mutationFn: networkApi.previewLan, meta: { inlineError: true } })
  const apply = useMutation({
    mutationFn: networkApi.applyLan,
    meta: { inlineError: true },
    onSuccess: trial => {
      qc.setQueryData(['router-mode-pending'], { pending: true, seconds_left: trial.seconds_left, lan: trial })
      setIp(undefined)
      setPrefix(undefined)
      check.reset()
    },
    onSettled: () => { void qc.invalidateQueries({ queryKey: ['router-mode-pending'] }) },
  })
  const [current, bits] = status.data?.address.split('/') ?? ['', '24']
  const address = (ip ?? current).trim() + '/' + (prefix ?? bits)
  const plan = check.data?.new === address && check.data.old === status.data?.address ? check.data : undefined
  const busy = check.isPending || apply.isPending || status.isFetching
  const clear = () => { check.reset(); apply.reset() }

  async function submit(preview: LanPreview) {
    if (busy || pending || dirty) return
    const accepted = await confirm({
      title: t('Try the new LAN for 180 seconds?', 'Проверить новую сеть LAN за 180 секунд?'),
      body: <Preview plan={preview} />,
      confirmLabel: t('Apply temporarily', 'Применить временно'), cancelLabel: t('Cancel', 'Отмена'), danger: true,
    })
    if (accepted) apply.mutate(preview)
  }

  if (!configured || pending || dirty) return <p className="text-sm text-gray-400">
    {!configured ? t('Enable and confirm router mode first.', 'Сначала включите и подтвердите режим роутера.')
      : pending ? t('Finish the network check in the banner above.', 'Завершите проверку сети в верхней панели.')
        : t('Save or discard the other router edits before changing LAN.', 'Сохраните или отмените другие изменения роутера перед сменой LAN.')}
  </p>
  if (status.isError) return <div className="space-y-2">
    <p role="alert" className="text-xs text-amber-700 dark:text-amber-400">{issue(status.error, t)}</p>
    <button className={secondary} onClick={() => void status.refetch()}>{t('Recheck', 'Проверить заново')}</button>
  </div>
  if (!status.data) return <Loader2 className="h-4 w-4 animate-spin" />
  const reconnect = apply.variables && (apply.isPending || (apply.error && !('response' in apply.error && apply.error.response)))
  return <div className="min-w-0 space-y-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex flex-wrap items-center gap-2 text-xs text-gray-400">
        <span>{t('Current LAN', 'Текущая LAN')} · {status.data.link}</span>
        <span className="rounded-md bg-gray-800 px-2 py-1 font-mono text-gray-100">{status.data.address}</span>
      </div>
      <button type="button" className={secondary} disabled={busy} onClick={() => { clear(); setIp(undefined); setPrefix(undefined); void status.refetch() }}>
        <RefreshCw className="h-3.5 w-3.5" />{t('Refresh', 'Обновить')}
      </button>
    </div>
    <div className="grid min-w-0 gap-3 sm:grid-cols-2">
      <label className="min-w-0 text-xs text-gray-400">{t('Router IP on LAN', 'Адрес роутера в LAN')}
        <input className={field + ' font-mono'} inputMode="decimal" value={ip ?? current} disabled={busy}
          onChange={event => { clear(); setIp(event.target.value) }} />
      </label>
      <div className="min-w-0 text-xs text-gray-400">
        <label htmlFor="lan-mask">{t('Subnet mask', 'Маска подсети')}</label>
        <SearchableSelect className={field} id="lan-mask" aria-label={t('Subnet mask', 'Маска подсети')}
          options={masks} value={prefix ?? bits} disabled={busy} onChange={value => { clear(); setPrefix(value) }} />
      </div>
    </div>
    <div className="flex flex-wrap items-center gap-2">
      <button className={secondary} type="button" disabled={busy || address === status.data.address || !(ip ?? current).trim()}
        onClick={() => { clear(); check.mutate(address) }}>
        {check.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <ShieldCheck className="h-4 w-4" />}
        {t('Check subnet', 'Проверить подсеть')}
      </button>
      {status.data.address !== '192.168.42.1/24' && <button className="min-h-9 px-1 text-xs text-brand-700 dark:text-brand-400 hover:underline"
        type="button" disabled={busy} onClick={() => { clear(); setIp('192.168.42.1'); setPrefix('24') }}>
        {t('Fill in', 'Подставить')} 192.168.42.1/24
      </button>}
    </div>
    {check.isError && <p role="alert" className="text-sm text-red-600 dark:text-red-400">{issue(check.error, t)}</p>}
    {plan && !apply.isError && !apply.isPending && <div className="space-y-3 rounded-xl border border-brand-500/40 bg-brand-50 p-3 dark:bg-brand-500/10">
      <div className="flex items-center gap-2 text-xs font-semibold text-green-700 dark:text-green-400"><CheckCircle2 className="h-4 w-4" />
        {t('No conflicts found. Changes have not been applied.', 'Конфликтов не найдено. Изменения ещё не применены.')}</div>
      <Preview plan={plan} />
      <button type="button" className={primary} disabled={busy} onClick={() => void submit(plan)}>{t('Change LAN', 'Изменить LAN')}</button>
    </div>}
    {reconnect && <p role="status" className="break-words text-xs text-amber-700 dark:text-amber-400">
      {t('If disconnected, reconnect to LAN and open the new panel address. Without confirmation the original address returns after 180 seconds.',
        'Если связь прервалась, переподключитесь к LAN и откройте новый адрес. Без подтверждения прежний адрес вернётся через 180 секунд.')}
      {' '}<a className="underline" href={'https://' + apply.variables!.new.split('/')[0] + '/router'}>{apply.variables!.new.split('/')[0]}</a>
    </p>}
    {apply.isError && !reconnect && <p role="alert" className="text-sm text-red-600 dark:text-red-400">{issue(apply.error, t)}</p>}
  </div>
}
