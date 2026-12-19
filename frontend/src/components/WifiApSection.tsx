import { SearchableSelect } from '@/components/SearchableSelect'
import { useQuery } from '@tanstack/react-query'
import { Wifi, AlertTriangle } from 'lucide-react'

import { networkApi } from '@/api/client'
import { useT } from '@/hooks/useT'
import { CountrySelect } from '@/components/CountrySelect'
import { useAppStore } from '@/store'
import { translateWifiDetail } from '@/lib/wifiDetail'
import { WifiAnalyzer } from './WifiAnalyzer'

/**
 * WiFi access point settings (router mode, phase 1b).
 *
 * Check every LAN member for a radio that can actually run an AP —
 * hostapd cannot turn a client-only adapter into an access point, and finding
 * that out at start time means the working setup is already dismantled.
 *
 * The passphrase is write-only on the backend: it is never returned, so this
 * field starts empty and only sends a value when the operator types one.
 */
export default function WifiApSection({
  lan: primary, extras = '', wan = '', wifi, onChange,
}: {
  lan: string
  extras?: string
  wan?: string
  wifi: {
    enabled: boolean
    ssid: string
    passphrase: string
    country: string
    band: string
    channel: string
    channel5?: string
    security: string
    hidden: boolean
  }
  onChange: (key: string, value: string | boolean | number) => void
}) {
  const t = useT()
  const lang = useAppStore((s) => s.lang)
  const { data } = useQuery({
    queryKey: ['network-interfaces'],
    queryFn: () => networkApi.interfaces(),
  })

  const radios = [...new Set([primary, ...extras.split(/[,\s]+/)])]
    .filter(name => name && name !== wan && data?.items.some(i => i.name === name && i.wireless))
  const lan = radios[0]
  const port = data?.items.find((i) => i.name === lan)
  const { data: capabilities } = useQuery({
    queryKey: ['wifi-capabilities', radios, wan],
    queryFn: () => networkApi.wifiSurvey(radios, wan),
    enabled: !!port?.ap_capable, staleTime: 30000, retry: false,
  })
  if (!lan || !port?.wireless) return <p className="text-xs text-gray-500">{t(
    'Add a wireless adapter to the LAN ports above to set up Wi-Fi.',
    'Чтобы настроить Wi-Fi, добавьте беспроводной адаптер в порты LAN выше.')}</p>

  if (port.ap_capable !== true) {
    return (
      <div className="mt-3 flex items-start gap-2 rounded-md border border-amber-200 dark:border-amber-800/50 bg-amber-50 dark:bg-amber-950/30 p-2 text-[11px] text-amber-800 dark:text-amber-300">
        <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
        <div>
          {port.ap_capable === false
            ? t(
                `${lan} is a client-only adapter — it can join networks but cannot create one. Use a wired LAN port, or a WiFi adapter that supports AP mode.`,
                `${lan} — адаптер только для подключения: он умеет входить в сети, но не создавать их. Используйте проводной LAN-порт или Wi-Fi-адаптер с поддержкой режима точки доступа.`,
              )
            : t(
                `Can't tell whether ${lan} supports access-point mode: ${translateWifiDetail(port.wifi_detail, lang)}`,
                `Не удалось определить, поддерживает ли ${lan} режим точки доступа: ${translateWifiDetail(port.wifi_detail, lang)}`,
              )}
        </div>
      </div>
    )
  }

  const dual = wifi.band === 'dual'
  const band = wifi.band === '5' ? '5' : '2.4'
  const first = capabilities?.radios.find(r => r.name === lan)
  const known = !!first && !!(first.channels['2.4'].length || first.channels['5'].length)
  const options = (b: '2.4' | '5', saved: string) => {
    const name = dual ? capabilities?.dual?.[b === '5' ? 1 : 0] : lan
    const allowed = capabilities?.radios.find(r => r.name === name)?.channels[b]
    return [...new Set([0, ...(allowed?.length ? allowed :
      b === '5' ? [36, 40, 44, 48, 149, 153, 157, 161] : [1, 6, 11]), Number(saved)])]
  }

  return (
    <div className="mt-3 space-y-2">
      <label className="flex items-center gap-2 text-[12px] text-gray-300">
        <input
          type="checkbox"
          checked={wifi.enabled}
          onChange={(e) => onChange('wifi_enabled', e.target.checked)}
          className="rounded-sm border-gray-600 bg-gray-800 text-brand-500"
        />
        <Wifi className="h-3.5 w-3.5 text-brand-400" />
        {t('Serve WiFi from this box', 'Раздавать Wi-Fi с этой машины')}
      </label>

      <WifiAnalyzer key={radios.join(',') + '/' + wan} ports={radios} wan={wan}
        capabilities={capabilities} band={wifi.band} enabled={wifi.enabled}
        onChoose={(chosenBand, channel) => {
          if (!dual) onChange('wifi_band', chosenBand)
          onChange(dual && chosenBand === '5' ? 'wifi_channel_5' : 'wifi_channel', channel)
        }} />

      {wifi.enabled && (
        <>
          <div className="grid sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-[11px] font-medium text-gray-400 mb-1">
                {t('Network name (SSID)', 'Имя сети (SSID)')}
              </label>
              <input
                type="text"
                value={wifi.ssid}
                onChange={(e) => onChange('wifi_ssid', e.target.value)}
                maxLength={32}
                className="w-full rounded-lg bg-gray-950 border border-gray-800 px-3 py-2 text-sm text-gray-100 focus:outline-hidden focus:border-gray-600"
              />
            </div>
            <div>
              <label className="block text-[11px] font-medium text-gray-400 mb-1">
                {t('Password', 'Пароль')}
              </label>
              <input
                type="password"
                value={wifi.passphrase}
                onChange={(e) => onChange('wifi_passphrase', e.target.value)}
                placeholder={t('unchanged', 'без изменений')}
                autoComplete="new-password"
                className="w-full rounded-lg bg-gray-950 border border-gray-800 px-3 py-2 text-sm text-gray-100 focus:outline-hidden focus:border-gray-600"
              />
              <p className="mt-1 text-[10px] text-gray-600">
                {t(
                  '8-63 characters — that is the WPA standard, not our rule. Leave empty to keep the current password.',
                  '8–63 символа — это требование стандарта WPA, а не наше. Оставьте пустым, чтобы не менять текущий пароль.',
                )}
              </p>
            </div>
          </div>

          <div className={'grid gap-3 sm:grid-cols-2 ' + (dual ? 'xl:grid-cols-5' : 'lg:grid-cols-4')}>
            <div>
              <label className="block text-[11px] font-medium text-gray-400 mb-1">
                {t('Country', 'Страна')}
              </label>
              <CountrySelect
                value={wifi.country}
                onChange={(code) => onChange('wifi_country', code)}
              />
            </div>
            <div>
              <label className="block text-[11px] font-medium text-gray-400 mb-1">
                {t('Band', 'Диапазон')}
              </label>
              <SearchableSelect
                aria-label={t('Band', 'Диапазон')}
                value={wifi.band}
                onChange={(nextValue) => {
                  if (nextValue === wifi.band) return
                  onChange('wifi_band', nextValue)
                  onChange('wifi_channel', 0)
                  if (nextValue === 'dual') onChange('wifi_channel_5', 0)
                }}
                className="w-full rounded-lg bg-gray-950 border border-gray-800 px-3 py-2 text-sm text-gray-100 focus:outline-hidden focus:border-gray-600"
              >
                <option value="2.4" disabled={known && !first?.channels['2.4'].length}>2.4 GHz</option>
                <option value="5" disabled={known && !first?.channels['5'].length}>5 GHz</option>
                {(capabilities?.dual || dual) && <option value="dual">2.4 + 5 GHz</option>}
              </SearchableSelect>
            </div>
            <div>
              <label className="block text-[11px] font-medium text-gray-400 mb-1">
                {t('Channel', 'Канал')} {dual && '2.4 GHz'}
              </label>
              <SearchableSelect
                aria-label={t('Channel', 'Канал') + ' ' + band + ' GHz'}
                value={wifi.channel}
                onChange={(nextValue) => onChange('wifi_channel', Number(nextValue))}
                className="w-full rounded-lg bg-gray-950 border border-gray-800 px-3 py-2 text-sm text-gray-100 focus:outline-hidden focus:border-gray-600"
              >
                {options(band, wifi.channel).map((c) => (
                  <option key={c} value={c}>{c === 0 ? t('Default', 'По умолчанию') : c}</option>
                ))}
              </SearchableSelect>
            </div>
            {dual && <div>
              <label className="block text-[11px] font-medium text-gray-400 mb-1">{t('Channel', 'Канал')} 5 GHz</label>
              <SearchableSelect aria-label={t('Channel', 'Канал') + ' 5 GHz'} value={wifi.channel5 || '0'} onChange={v => onChange('wifi_channel_5', Number(v))}
                className="w-full rounded-lg bg-gray-950 border border-gray-800 px-3 py-2 text-sm text-gray-100">
                {options('5', wifi.channel5 || '0').map(c =>
                  <option key={c} value={c}>{c === 0 ? t('Default', 'По умолчанию') : c}</option>)}
              </SearchableSelect>
            </div>}
            <div>
              <label className="block text-[11px] font-medium text-gray-400 mb-1">
                {t('Security', 'Защита')}
              </label>
              <SearchableSelect
                value={wifi.security}
                onChange={(nextValue) => onChange('wifi_security', nextValue)}
                className="w-full rounded-lg bg-gray-950 border border-gray-800 px-3 py-2 text-sm text-gray-100 focus:outline-hidden focus:border-gray-600"
              >
                <option value="wpa2">WPA2</option>
                <option value="wpa2wpa3">WPA2 + WPA3</option>
              </SearchableSelect>
            </div>
          </div>

          <p className="text-[10px] text-gray-600">
            {t(
              'The country code decides which channels and power levels are legal — the radio will not come up correctly without a correct one.',
              'Код страны определяет, какие каналы и мощности разрешены — без правильного значения радио не поднимется как надо.',
            )}
          </p>

          <label className="flex items-center gap-2 text-[12px] text-gray-300">
            <input
              type="checkbox"
              checked={wifi.hidden}
              onChange={(e) => onChange('wifi_hidden', e.target.checked)}
              className="rounded-sm border-gray-600 bg-gray-800 text-brand-500"
            />
            {t('Hide the network name', 'Скрыть имя сети')}
          </label>

          <div className="flex items-start gap-2 rounded-md border border-gray-800 bg-gray-950/40 p-2 text-[11px] text-gray-500">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
            {t(
              'Changing the band or channel briefly interrupts Wi-Fi. Reconnect and confirm the change in the banner to keep it.',
              'При смене диапазона или канала Wi-Fi ненадолго прервётся. Подключитесь снова и подтвердите изменение в верхней части страницы.',
            )}
          </div>
        </>
      )}
    </div>
  )
}
