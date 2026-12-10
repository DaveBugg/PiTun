import { useEffect, useRef, useState } from 'react'
import { Cable, Wifi } from 'lucide-react'
import { clsx } from 'clsx'
import type { HostInterface } from '@/api/client'
import { useT } from '@/hooks/useT'
import { useAppStore } from '@/store'
import { translateWifiDetail } from '@/lib/wifiDetail'

type Translate = ReturnType<typeof useT>

export function linkLabel(port: HostInterface, t: Translate) {
  if (port.wireless) return port.carrier ? t('Wi-Fi active', 'Wi-Fi активен') : t('Wi-Fi idle', 'Wi-Fi неактивен')
  return port.carrier ? t('Cable connected', 'Кабель подключён') : t('No link', 'Нет связи')
}

export function NetworkPorts({ ports, wan, lan = [] }: {
  ports: HostInterface[]
  wan?: string
  lan?: string[]
}) {
  const t = useT()
  const lang = useAppStore(s => s.lang)
  const previous = useRef(new Map<string, boolean>())
  const [changed, setChanged] = useState<string[]>([])
  useEffect(() => {
    const next = new Map(ports.filter(p => !p.wireless).map(p => [p.name, p.carrier]))
    const affected = [...next].filter(([name, up]) =>
      previous.current.has(name) && previous.current.get(name) !== up).map(([name]) => name)
    previous.current = next
    if (affected.length) setChanged(affected)
  }, [ports])
  useEffect(() => {
    if (!changed.length) return
    const timeout = setTimeout(() => setChanged([]), 12000)
    return () => clearTimeout(timeout)
  }, [changed])

  if (!ports.length) return null
  return <div className="space-y-2">
    <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3" aria-live="polite">
      {ports.map(port => {
        const Icon = port.wireless ? Wifi : Cable
        const role = port.name === wan ? 'WAN' : lan.includes(port.name) ? 'LAN' : ''
        const recent = changed.includes(port.name)
        return <div key={port.name} className={clsx('min-w-0 space-y-1.5 rounded-lg border p-3 text-xs',
          recent ? 'border-brand-500 bg-brand-50 dark:bg-brand-500/10 ring-1 ring-brand-500' : 'border-gray-800 bg-gray-950/60')}>
          <div className="flex flex-wrap items-center gap-2">
            <Icon className={clsx('h-4 w-4', port.carrier ? 'text-emerald-500' : 'text-gray-500')} />
            <strong className="font-mono text-sm text-gray-100">{port.name}</strong>
            {role && <span className="rounded bg-brand-50 px-1.5 py-0.5 font-medium text-brand-700 dark:bg-brand-500/15 dark:text-brand-300">{role}</span>}
            {port.is_default_route && <span className="text-gray-400">{t('Uplink', 'Выход в интернет')}</span>}
          </div>
          <div className={clsx('flex flex-wrap items-center gap-x-2', port.carrier ? 'text-emerald-700 dark:text-emerald-400' : 'text-gray-400')}>
            <span>{linkLabel(port, t)}</span>
            {!port.wireless && port.carrier && !!port.speed_mbps && <span>{port.speed_mbps} {t('Mbps', 'Мбит/с')}</span>}
            {recent && <span className="font-medium text-brand-400">{t('Just changed', 'Только что изменилось')}</span>}
          </div>
          {port.wireless && <div title={translateWifiDetail(port.wifi_detail, lang)} className="text-gray-400">
            {port.ap_capable === true ? t('Access point supported', 'Поддерживает точку доступа')
              : port.ap_capable === false ? t('Client only', 'Только клиент') : t('AP support unknown', 'Поддержка точки доступа неизвестна')}
          </div>}
          <div className="break-all font-mono text-[11px] text-gray-400">
            {port.ipv4 && <div>{port.ipv4}{port.cidr != null && '/' + port.cidr}</div>}
            {port.master && <div>{t('Bridge', 'Мост')} · {port.master}</div>}
            {port.mac}
          </div>
        </div>
      })}
    </div>
    {ports.filter(p => !p.wireless).length > 1 && <p className="text-xs leading-relaxed text-gray-500">
      {t('To identify a socket, connect a spare cable to a powered device. The port will light up here within a few seconds. Keep the management connection plugged in.',
        'Чтобы найти разъём на корпусе, подключите к нему включённое устройство. Через несколько секунд порт подсветится. Оставьте кабель управления подключённым.')}
    </p>}
  </div>
}
