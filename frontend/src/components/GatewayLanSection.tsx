import { SearchableSelect } from '@/components/SearchableSelect'
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { networkApi, systemApi, type GatewayLanSettings, type HostInterface } from '@/api/client'
import { useConfirm } from '@/components/ConfirmModal'
import { useT } from '@/hooks/useT'
import { apiErrorText } from '@/lib/apiError'

function gatewayLanFor(port: HostInterface): GatewayLanSettings | null {
  const { ipv4, cidr, name } = port
  if (!/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}$/.test(name)) return null
  if (!ipv4 || cidr === null || !Number.isInteger(cidr) || cidr < 0 || cidr > 32) return null

  const parts = ipv4.split('.')
  if (parts.length !== 4 || parts.some(part => !/^(0|[1-9][0-9]{0,2})$/.test(part) || Number(part) > 255)) {
    return null
  }
  const octets = parts.map(Number)
  const first = octets[0]
  if (first === 0 || first === 127 || first >= 224 || (first === 169 && octets[1] === 254)) return null

  const subnet = octets.map((octet, index) => {
    const bits = Math.max(0, Math.min(8, cidr - index * 8))
    const blockSize = 2 ** (8 - bits)
    return Math.floor(octet / blockSize) * blockSize
  })

  return {
    interface: name,
    gateway_ip: ipv4,
    lan_cidr: `${subnet.join('.')}/${cidr}`,
    lan_interface: name,
  }
}

interface GatewayLanSectionProps {
  currentInterface: string
  onSaved: () => void
}

export function GatewayLanSection({ currentInterface, onSaved }: GatewayLanSectionProps) {
  const t = useT()
  const confirm = useConfirm()
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [interfaceName, setInterfaceName] = useState(currentInterface)
  const [confirming, setConfirming] = useState(false)
  const inventory = useQuery({
    queryKey: ['network-interfaces'],
    queryFn: networkApi.interfaces,
    enabled: open,
  })
  const save = useMutation({
    mutationFn: systemApi.updateGatewayLan,
    onSuccess: async () => {
      onSaved()
      await queryClient.invalidateQueries({ queryKey: ['settings'] })
      setOpen(false)
    },
  })
  const interfaces = (inventory.data?.items ?? []).flatMap(port => {
    const candidate = gatewayLanFor(port)
    return candidate ? [candidate] : []
  })
  const selected = inventory.isSuccess ? interfaces.find(port => port.interface === interfaceName) : undefined
  const busy = confirming || save.isPending

  const review = async () => {
    if (!selected || busy) return
    setConfirming(true)
    try {
      const accepted = await confirm({
        title: t('Save Gateway LAN settings?', 'Сохранить настройки LAN шлюза?'),
        body: (
          <dl className="grid grid-cols-2 gap-2">
            <dt>Interface</dt><dd className="font-mono">{selected.interface}</dd>
            <dt>PiTun IP</dt><dd className="font-mono">{selected.gateway_ip}</dd>
            <dt>LAN CIDR</dt><dd className="font-mono">{selected.lan_cidr}</dd>
            <dt>LAN Interface</dt><dd className="font-mono">{selected.lan_interface}</dd>
          </dl>
        ),
        confirmLabel: t('Save settings', 'Сохранить настройки'),
        cancelLabel: t('Cancel', 'Отмена'),
      })
      if (accepted) save.mutate(selected, { onError: () => { void inventory.refetch() } })
    } finally {
      setConfirming(false)
    }
  }

  if (!open) {
    return (
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" className="rounded-lg border border-gray-700 px-3 py-1.5 text-sm text-gray-200 hover:bg-gray-800"
          onClick={() => { save.reset(); setInterfaceName(currentInterface); setOpen(true) }}
        >
          {t('Configure Gateway LAN', 'Настроить LAN шлюза')}
        </button>
        {save.isSuccess && <span role="status" className="text-sm text-green-600 dark:text-green-400">{t('LAN settings saved', 'Настройки LAN сохранены')}</span>}
      </div>
    )
  }

  return (
    <form className="space-y-3 rounded-xl border border-gray-800 bg-gray-900 p-4"
      onSubmit={event => { event.preventDefault(); void review() }}
    >
      <p className="text-sm text-gray-400">
        {t('Choose the interface that serves LAN clients. PiTun uses its current IPv4 address and subnet.', 'Выберите интерфейс LAN-клиентов. PiTun возьмёт его текущий IPv4 и подсеть.')}
      </p>
      <label className="block space-y-1 text-sm text-gray-200">
        <span>Interface</span>
        <SearchableSelect className="block w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2"
          value={selected?.interface ?? ''} disabled={busy || inventory.isPending} required
          onChange={nextValue => { setInterfaceName(nextValue); save.reset() }}
        >
          <option value="">{t('Select an interface', 'Выберите интерфейс')}</option>
          {interfaces.map(port => <option key={port.interface} value={port.interface}>{port.interface} · {port.gateway_ip}</option>)}
        </SearchableSelect>
      </label>
      {selected && (
        <dl className="grid gap-3 text-sm sm:grid-cols-3">
          <div><dt className="text-gray-400">PiTun IP</dt><dd className="font-mono text-gray-100">{selected.gateway_ip}</dd></div>
          <div><dt className="text-gray-400">LAN CIDR</dt><dd className="font-mono text-gray-100">{selected.lan_cidr}</dd></div>
          <div><dt className="text-gray-400">LAN Interface</dt><dd className="font-mono text-gray-100">{selected.lan_interface}</dd></div>
        </dl>
      )}
      {inventory.isPending && <p role="status" className="text-sm text-gray-400">{t('Reading interfaces…', 'Читаем интерфейсы…')}</p>}
      {inventory.isSuccess && interfaces.length === 0 && (
        <p role="status" className="text-sm text-gray-400">{t('No interface has a usable IPv4 address.', 'У доступных интерфейсов нет подходящего IPv4-адреса.')}</p>
      )}
      {inventory.isError && <p role="alert" className="text-sm text-red-600 dark:text-red-400">{t('Could not read network interfaces.', 'Не удалось прочитать список интерфейсов.')}</p>}
      {save.isError && <p role="alert" className="text-sm text-red-600 dark:text-red-400">{apiErrorText(save.error, t('Could not save LAN settings.', 'Не удалось сохранить настройки LAN.'))}</p>}
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" disabled={busy || inventory.isFetching}
          className="rounded-lg px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800 disabled:opacity-50"
          onClick={() => { void inventory.refetch() }}
        >
          {t('Refresh interfaces', 'Обновить интерфейсы')}
        </button>
        <button type="button" disabled={busy} className="rounded-lg px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800 disabled:opacity-50"
          onClick={() => setOpen(false)}
        >
          {t('Cancel', 'Отмена')}
        </button>
        <button type="submit" disabled={!selected || busy || inventory.isFetching}
          className="rounded-lg bg-brand-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-brand-500 disabled:opacity-50"
        >
          {save.isPending ? t('Saving…', 'Сохраняем…') : t('Review changes', 'Проверить изменения')}
        </button>
      </div>
    </form>
  )
}
