import { SearchableSelect } from '@/components/SearchableSelect'
import { useState } from 'react'
import { Link, NavLink, useLocation, useOutlet } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { systemApi } from '@/api/client'
import { HostRecoverySettings } from '@/components/HostRecoverySettings'
import HostNetworkSection from '@/components/HostNetworkSection'
import { GatewayLanSection } from '@/components/GatewayLanSection'
import BackupSection from '@/components/BackupSection'
import { UpdateSection } from '@/components/UpdateSection'
import { SettingsDisclosure } from '@/components/SettingsDisclosure'
import { LeakSettings } from '@/components/LeakProtection'
import { ResourceLimitsForm } from '@/components/ResourceLimitsForm'
import {
  Settings as SettingsIcon,
  Cpu,
  Network,
  Cable,
  Shield,
  Activity,
  Save,
  RefreshCw,
  AlertTriangle,
  CheckCircle2,
  XCircle,
  Database,
  Clock,
  Lock,
  Eye,
  EyeOff,
} from 'lucide-react'
import { clsx } from 'clsx'
import { useT } from '@/hooks/useT'
import { AskAssistant } from '@/components/AskAssistant'
import { useConfirm } from '@/components/ConfirmModal'
import { apiErrorText } from '@/lib/apiError'
import type { SystemSettings } from '@/types'

// Dynamic key-value form that mirrors `SystemSettings` but preserves
// string-indexed access. The union gives autocomplete for known keys
// while keeping the escape hatch for ad-hoc settings (e.g. TUN or health
// knobs we haven't yet exposed in the canonical type). Using `unknown`
// instead of the old `any` so call sites that actually store a typed
// value have to narrow explicitly.
type SettingValue = string | number | boolean | undefined
type PartialSettings = Partial<Record<keyof SystemSettings, SettingValue>> & Record<string, SettingValue>

const INT_FIELDS = [
  'tproxy_port_tcp', 'tproxy_port_udp', 'socks_port', 'http_port', 'dns_port',
  'health_interval', 'health_timeout', 'health_full_check_interval',
  'geo_update_interval_days', 'geo_update_window_start', 'geo_update_window_end',
]

// Common IANA timezones — short list for the select. The user can edit
// `timezone` directly in the DB if they need something exotic; this
// covers the 99% case (RU/EU/US/Asia majors). Default UTC stays at the
// top of the list as the implicit "no preference" fallback.
const TIMEZONES = [
  'UTC',
  'Europe/Moscow', 'Europe/London', 'Europe/Berlin', 'Europe/Paris',
  'Europe/Kyiv', 'Europe/Istanbul',
  'America/New_York', 'America/Chicago', 'America/Denver', 'America/Los_Angeles',
  'Asia/Tbilisi', 'Asia/Almaty', 'Asia/Tashkent', 'Asia/Bangkok',
  'Asia/Shanghai', 'Asia/Tokyo', 'Asia/Seoul', 'Asia/Hong_Kong',
  'Asia/Dubai', 'Asia/Singapore',
  'Australia/Sydney', 'Pacific/Auckland',
]

export function Settings() {
  const t = useT()
  const qc = useQueryClient()
  const confirm = useConfirm()
  const assistant = useOutlet()
  const { hash, key } = useLocation()
  const { data: settings, isLoading } = useQuery({
    queryKey: ['system', 'settings'],
    queryFn: systemApi.getSettings,
    staleTime: 60_000,
  })

  const [draft, setDraft] = useState<PartialSettings>({})
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState('')

  const mutation = useMutation({
    // `updateSettings` accepts Partial<SystemSettings>, but our form state
    // holds ad-hoc string keys (with string input values) — they're
    // coerced in handleSave. Cast at the boundary.
    mutationFn: (patch: PartialSettings) =>
      systemApi.updateSettings(patch as Partial<SystemSettings>),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['system', 'settings'] })
      setSaved(true)
      setError('')
      setDraft({})
      setTimeout(() => setSaved(false), 2000)
    },
    onError: (err: any) => {
      const detail = err?.response?.data?.detail
      if (detail === 'Settings saved, but IPv6 policy is incomplete. Check Diagnostics.') {
        qc.invalidateQueries({ queryKey: ['system', 'settings'] })
        setError(t(detail, 'Настройки сохранены. Не удалось полностью применить режим IPv6. Проверьте раздел «Диагностика».'))
      } else {
        setError(detail || err?.message || 'Failed to save settings')
      }
    },
  })

  const val = (key: string) => {
    if (draft[key] !== undefined) return draft[key]
    const v = (settings as any)?.[key]
    return v ?? ''
  }

  const isChecked = (key: string): boolean => {
    const v = val(key)
    if (typeof v === 'boolean') return v
    if (typeof v === 'string') return v.toLowerCase() === 'true'
    return Boolean(v)
  }

  const set = (key: string, value: any) =>
    setDraft((d) => ({ ...d, [key]: value }))

  const hasChanges = Object.keys(draft).length > 0

  const handleSave = () => {
    if (!hasChanges) return
    setError('')
    const patch: PartialSettings = {}
    for (const [k, v] of Object.entries(draft)) {
      if (INT_FIELDS.includes(k)) {
        const n = parseInt(String(v ?? ''))
        if (isNaN(n) || n < 1) {
          setError(`Invalid value for ${k}: ${v}`)
          return
        }
        patch[k] = n
      } else {
        patch[k] = v
      }
    }
    mutation.mutate(patch)
  }

  // ── Input helpers ──────────────────────────────────────────────────────
  const textInput = (key: string, placeholder?: string, hint?: string) => (
    <div>
      <input
        type="text"
        value={val(key)}
        onChange={(e) => set(key, e.target.value)}
        placeholder={placeholder}
        className={clsx(
          'w-full rounded-lg bg-gray-950 border px-3 py-2 text-sm text-gray-100 focus:outline-hidden transition-colors',
          draft[key] !== undefined ? 'border-brand-500' : 'border-gray-800 focus:border-gray-600',
        )}
      />
      {hint && <p className="text-[11px] text-gray-600 mt-1">{hint}</p>}
    </div>
  )

  const numInput = (key: string, min?: number, max?: number, hint?: string) => (
    <div>
      <input
        type="number"
        value={val(key)}
        onChange={(e) => set(key, e.target.value)}
        min={min}
        max={max}
        className={clsx(
          'w-full rounded-lg bg-gray-950 border px-3 py-2 text-sm text-gray-100 focus:outline-hidden transition-colors',
          draft[key] !== undefined ? 'border-brand-500' : 'border-gray-800 focus:border-gray-600',
        )}
      />
      {hint && <p className="text-[11px] text-gray-600 mt-1">{hint}</p>}
    </div>
  )

  const toggle = (key: string, label: string, hint?: string, confirmOff?: string) => {
    const on = isChecked(key)
    return (
      <label className="flex items-center justify-between rounded-lg bg-gray-800/50 px-4 py-3 cursor-pointer hover:bg-gray-800 transition-colors">
        <div>
          <div className="text-sm text-gray-200">{label}</div>
          {hint && <div className="text-[11px] text-gray-500 mt-0.5">{hint}</div>}
        </div>
        <div className="relative">
          <input
            type="checkbox"
            className="sr-only"
            checked={on}
            onChange={async (e) => {
              const newValue = e.target.checked
              // Async confirm path. The input is `checked={on}` (controlled),
              // so if we don't call set() the React render keeps the old
              // value — no visual flicker. The await holds the function
              // open until the user picks Cancel/Confirm.
              if (confirmOff && on && !newValue) {
                const ok = await confirm({
                  title: t('Are you sure?', 'Точно?'),
                  body: confirmOff,
                  confirmLabel: t('Disable', 'Отключить'),
                  danger: true,
                })
                if (!ok) return
              }
              set(key, newValue)
            }}
          />
          <div className={clsx('w-10 h-5 rounded-full transition-colors', on ? 'bg-brand-600' : 'bg-gray-700')} />
          <div className={clsx('absolute top-0.5 left-0.5 w-4 h-4 rounded-full bg-white transition-transform', on && 'translate-x-5')} />
        </div>
      </label>
    )
  }

  const field = (label: string, children: React.ReactNode) => (
    <div>
      <label className="block text-xs text-gray-500 mb-1.5">{label}</label>
      {children}
    </div>
  )

  const section = (Icon: typeof Network, title: string, desc: string, children: React.ReactNode) => (
    <SettingsDisclosure title={title} description={desc} icon={<Icon className="h-4 w-4" />}>
      {children}
    </SettingsDisclosure>
  )

  const general = (
    <div className="space-y-3">
      <UpdateSection revealKey={hash === '#update' ? key : undefined} />
      <HostRecoverySettings />
      <LeakSettings />
      <Link to="/setup/network" className="flex items-center gap-3 rounded-xl border border-gray-800 bg-gray-900/50 px-4 py-3 hover:border-brand-500">
        <Network className="h-4 w-4 shrink-0 text-brand-400" />
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-semibold text-gray-200">{t('Network setup wizard', 'Мастер настройки сети')}</span>
          <span className="block text-xs text-gray-500">{t('Check ports, addresses and possible conflicts.', 'Проверить порты, адреса и возможные конфликты.')}</span>
        </span>
        <span className="text-xs text-brand-400">{t('Open', 'Открыть')} →</span>
      </Link>

      {/* Restart warning */}
      {hasChanges && (
        <div className="flex items-center gap-2 rounded-lg bg-yellow-50 dark:bg-yellow-950/30 border border-yellow-200 dark:border-yellow-900/50 px-4 py-2.5 text-xs text-yellow-700 dark:text-yellow-300">
          <AlertTriangle className="h-4 w-4 text-yellow-600 dark:text-yellow-400 shrink-0" />
          Changes to network and ports require xray restart to take effect.
        </div>
      )}

      {/* Network */}
      {section(Network, t('Network', 'Сеть'), t('Interface, gateway and LAN configuration', 'Интерфейс, шлюз и настройки LAN'), (
        <div className="space-y-5">
          {/* Operating mode, WAN and WiFi moved to their own Router page.
              They are the only settings that can take the network down, and
              they are read as a set — leaving a copy here would be a second
              place to change them from, with its own unsaved draft. */}
          <Link
            to="/router"
            className="flex items-center justify-between gap-3 rounded-lg border border-gray-800 bg-gray-950/40 px-3 py-2.5 hover:border-gray-700 transition-colors"
          >
            <span className="text-xs text-gray-400">
              {t(
                'Operating mode, uplink (WAN) and the wireless network are on the Router page.',
                'Режим работы, аплинк (WAN) и беспроводная сеть — на странице «Роутер».',
              )}
            </span>
            <span className="text-xs text-brand-400 shrink-0">
              {t('Open', 'Открыть')} →
            </span>
          </Link>
          <div className="border-t border-gray-800" />
          {/* xray-config knobs (DB-backed settings consumed by config_gen) */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
            {field('Interface', textInput('interface', 'eth0', t('Network interface for transparent proxy', 'Сетевой интерфейс для прозрачного прокси')))}
            {field('PiTun IP', (
              <div>
                <input
                  type="text"
                  value={val('gateway_ip')}
                  readOnly
                  className="w-full rounded-lg bg-gray-950/60 border border-gray-800 px-3 py-2 text-sm text-gray-400 cursor-not-allowed"
                />
                <p className="text-[11px] text-gray-600 mt-1">{t('Auto-detected from interface — used as gateway by clients', 'Определяется автоматически — используется клиентами как шлюз')}</p>
              </div>
            ))}
            {field('LAN CIDR', textInput('lan_cidr', '192.168.1.0/24', t('Local network subnet', 'Подсеть локальной сети')))}
            {field('Router IP', textInput('router_ip', '192.168.1.1', t('For reference only. Check the actual route under Default gateway below.', 'Адрес роутера для справки. Фактический шлюз коробки указан ниже в Default gateway.')))}
          </div>

          {settings && settings.operating_mode !== 'router' && (
            <GatewayLanSection
              currentInterface={settings.interface ?? ''}
              onSaved={() => setDraft(current => {
                const next = { ...current }
                delete next.interface
                delete next.lan_cidr
                return next
              })}
            />
          )}

          {/* Visual divider then the live host-network block (since
             v1.3.3). Same logical "Network" topic, different layer:
             the fields above feed xray, the block below mutates
             /etc/network/interfaces + ip route on the host itself. */}
          <div className="border-t border-gray-800 pt-4">
            <HostNetworkSection />
          </div>
        </div>
      ))}

      {/* HTTPS / trust certificate */}
      {section(Lock, t('HTTPS', 'HTTPS'), t('Serve the panel over TLS and trust its certificate', 'Панель по TLS и доверие сертификату'), (
        <div className="space-y-3">
          <p className="text-[12px] text-gray-400">
            {t(
              'The panel is also served over HTTPS (443) with a per-install certificate signed by a local PiTun CA. Install the root CA in your OS/browser trust store to drop the "not secure" warning. Plain HTTP on port 80 keeps working, so a cert issue can never lock you out.',
              'Панель также отдаётся по HTTPS (443) с сертификатом этой установки, подписанным локальным PiTun CA. Добавь root-CA в доверенные в ОС/браузере, чтобы убрать предупреждение «не защищено». Обычный HTTP на порту 80 продолжает работать, так что проблема с сертификатом не заблокирует доступ.',
            )}
          </p>
          <a
            href="/pitun-ca.crt"
            download="pitun-ca.crt"
            className="inline-flex items-center gap-2 rounded-lg bg-brand-600 hover:bg-brand-500 px-3 py-2 text-[12px] text-white font-medium"
          >
            <Lock className="h-3.5 w-3.5" />
            {t('Download PiTun root CA', 'Скачать root-CA PiTun')}
          </a>
          <HttpsReissueButton />
          {window.location.protocol === 'https:' ? (
            <p className="text-[12px] text-green-400">
              {t('This page is open over HTTPS now.', 'Эта страница сейчас открыта по HTTPS.')}
            </p>
          ) : (
            <p className="text-[12px] text-yellow-400">
              {t('This page is open over plain HTTP: the certificate does not apply here. Open ',
                'Эта страница открыта по обычному HTTP — сертификат здесь не действует. Откройте ')}
              <a href={`https://${window.location.hostname}/`} className="underline hover:text-yellow-300">
                https://{window.location.hostname}/
              </a>
              {t(' (bookmark that address).', ' (и сохраните в закладки этот адрес).')}
            </p>
          )}
          <p className="text-[11px] text-gray-600">
            {t(
              'Trusting the CA: Windows — open the file, "Install certificate" → Current user → "Place all certificates in the following store" → "Trusted Root Certification Authorities" (the automatic choice puts it in the wrong store), then restart the browser. macOS: Keychain → System, "Always Trust". Firefox has its own store: Settings → Privacy → Certificates → Import (trust for websites). Android/iOS: install as a CA certificate in security settings.',
              'Доверие CA: Windows — открыть файл, «Установить сертификат» → Текущий пользователь → «Поместить все сертификаты в следующее хранилище» → «Доверенные корневые центры сертификации» (автовыбор кладёт его не туда), затем перезапустить браузер. macOS: Keychain → System, «Always Trust». У Firefox своё хранилище: Настройки → Приватность → Сертификаты → Импорт (доверять сайтам). Android/iOS: установить как сертификат ЦС в настройках безопасности.',
            )}
          </p>
        </div>
      ))}

      {/* Backup / restore */}
      {section(Database, t('Backup & Restore', 'Бэкап и восстановление'), t('Export the whole configuration to a file, or restore from one', 'Экспорт всей конфигурации в файл или восстановление из него'), (
        <BackupSection />
      ))}

      {/* Ports */}
      {section(Cable, t('Service Ports', 'Порты служб'), t('Proxy and DNS listening ports', 'Порты прослушивания прокси и DNS'), (
        <div className="grid grid-cols-2 sm:grid-cols-3 gap-4">
          {field('TPROXY TCP', numInput('tproxy_port_tcp', 1024, 65535))}
          {field('TPROXY UDP', numInput('tproxy_port_udp', 1024, 65535))}
          {field('SOCKS5', numInput('socks_port', 1024, 65535))}
          {field('HTTP Proxy', numInput('http_port', 1024, 65535))}
          {field('DNS', numInput('dns_port', 1024, 65535))}
        </div>
      ))}

      {/* LAN proxy auth — same controls as the inline Dashboard widget,
          duplicated here so power users who live in Settings don't have
          to bounce back to the dashboard for one toggle. Backend
          enforces non-empty creds when enabled and auto-reloads xray
          on apply, so flipping this here behaves identically. */}
      {section(Lock, t('LAN proxy authentication', 'Авторизация LAN-прокси'),
        t(
          'Optional Basic auth on the explicit SOCKS5 + HTTP inbounds. TPROXY (transparent) stays passwordless — it\'s nftables-gated and only reachable from devices using this RPi as their gateway.',
          'Опциональная Basic-авторизация на SOCKS5 + HTTP. TPROXY (прозрачный) всегда без пароля — он защищён nftables и доступен только с устройств, использующих этот RPi как gateway.',
        ), (
        <div className="space-y-3">
          {toggle(
            'lan_proxy_auth_enabled',
            t('Require auth on SOCKS5 + HTTP', 'Требовать авторизацию на SOCKS5 + HTTP'),
            t(
              'When enabled, both inbounds reject connections without valid Basic credentials.',
              'При включении оба inbound\'а отклоняют подключения без валидных Basic-credentials.',
            ),
          )}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {field(
              t('Username', 'Имя пользователя'),
              textInput(
                'lan_proxy_auth_user',
                'pitun',
                t('Required when auth is enabled', 'Обязательно при включённой авторизации'),
              ),
            )}
            {field(
              t('Password', 'Пароль'),
              <PasswordField
                value={val('lan_proxy_auth_pass')}
                onChange={(v) => set('lan_proxy_auth_pass', v)}
                draft={draft['lan_proxy_auth_pass'] !== undefined}
                hint={t(
                  'Stored plaintext (LAN-intruder threat model). Reveal with the eye button.',
                  'Хранится открытым текстом (модель угрозы — локальный сканер). Кнопка-глаз раскрывает значение.',
                )}
              />,
            )}
          </div>
        </div>
      ))}

      {/* Resource limits */}
      {section(Cpu, t('Resource limits', 'Ограничения ресурсов'), t('What PiTun may use of this box — off by default', 'Сколько этой системы может использовать PiTun — по умолчанию выключено'), <ResourceLimitsForm />)}

      {/* Safety */}
      {section(Shield, t('Safety', 'Защита'), t('Traffic protection and auto-recovery', 'Защита трафика и автовосстановление'), (
        <div className="space-y-2">
          {toggle('kill_switch', 'Kill Switch', t('Block all traffic if proxy goes down', 'Блокировать весь трафик при падении прокси'))}
          {toggle('auto_restart_xray', 'Auto Restart', t('Automatically restart xray on crash', 'Автоматически перезапускать xray при падении'))}
          {toggle('block_quic', 'Block QUIC', t('Block UDP/443 for better TPROXY compatibility', 'Блокировать UDP/443 для совместимости с TPROXY'))}
          {toggle('bypass_private', 'Bypass Private IPs', t('Skip proxying for 10.x, 192.168.x, etc.', 'Не проксировать трафик 10.x, 192.168.x и т.д.'), t('LAN traffic (including access to this device) will go through VPN.\nYou may lose access to the web panel!\n\nDisable?', 'LAN-трафик (включая доступ к панели) пойдёт через VPN.\nВы можете потерять доступ к веб-панели!\n\nОтключить?'))}
          {toggle('disable_ipv6', t('Disable IPv6 on PiTun', 'Отключить IPv6 на PiTun'), t('Applies to this box and its automatic NetworkManager profiles. Other routers can still give devices an IPv6 gateway or DNS. Run the IPv6 check in Diagnostics.', 'Действует на коробке и в её автоматических профилях NetworkManager. Другой роутер всё ещё может выдать устройствам шлюз или DNS по IPv6. Проверьте сеть в разделе «Диагностика».'))}
          {toggle('circle_http_probe', 'Circle: check internet through the node', t('Before a circle switches to a node, fetch a small page through it, not just open its port, so a node whose port answers but whose upstream is dead is skipped. Falls back to the port check if every node fails it. Adds a few seconds to a rotation; on by default.', 'Перед переключением круга на ноду загружать через неё небольшую страницу, а не только открывать порт, чтобы пропускать ноды, у которых порт отвечает, а апстрим мёртв. Если её не проходит ни одна нода, используется проверка порта. Добавляет несколько секунд к ротации; по умолчанию включено.'))}
          {toggle('chain_drift_check', 'Hourly chain check', t('Re-run the chain healthcheck every hour and flag a chain as degraded when a panel inbound or the relay route disappears (e.g. after an x-ui reinstall). Read-only; on by default.', 'Раз в час повторять проверку цепочек и помечать цепочку как degraded, если inbound на панели или маршрут релея пропали (например, после переустановки x-ui). Только чтение; по умолчанию включено.'))}
          {toggle('xui_panel_bypass', 'Bypass x-ui panels', t('Send PiTun\'s own calls to your x-ui panels straight to the VPS, not through the active node, so panels stay manageable while the node is down. Applies to every registered panel; off by default.', 'Направлять собственные запросы бэкенда к вашим x-ui панелям напрямую на VPS, а не через активную ноду, чтобы панели оставались управляемыми, пока нода лежит. Действует на все добавленные панели; по умолчанию выключено.'))}
          {toggle('dns_over_tcp', 'DNS over TCP', t('Use TCP for DNS queries (fixes networks where UDP:53 is blocked)', 'Использовать TCP для DNS (исправляет сети где UDP:53 заблокирован)'))}
          {toggle('xray_fragment_enabled', 'TLS Fragment (anti-DPI)', t('Split the TLS ClientHello into fragments so DPI can\'t match the SNI in one packet. Client-side — the server is unaware and reassembles normally. Routes proxy nodes through a fragmenting outbound; may slightly reduce throughput. Needs xray 26.x.', 'Разбивать TLS ClientHello на фрагменты, чтобы DPI не мог сматчить SNI в одном пакете. Клиентская фича — сервер не в курсе и собирает поток как обычно. Прокси-ноды идут через фрагментирующий outbound; может немного снизить скорость. Требует xray 26.x.'))}
        </div>
      ))}

      {/* Health Check */}
      {section(Activity, t('Health Check', 'Проверка доступности'),
        t('Active node is checked every "Check Interval"; the full sweep below probes every other enabled node periodically so non-active nodes don\'t drift to a stale "online" state.',
          'Активная нода проверяется каждый "Check Interval"; "Full check interval" определяет как часто проверяются все остальные включённые ноды — чтобы они не висели в "online" если упали.'), (
        <div className="grid grid-cols-3 gap-4">
          {field('Check Interval (sec)', numInput('health_interval', 10, 600, t('Active-node probe cadence', 'Частота проверки активной ноды')))}
          {field('Timeout (sec)', numInput('health_timeout', 1, 30, t('Per-probe TCP timeout', 'Таймаут TCP-проверки')))}
          {field('Full check interval (sec)', numInput('health_full_check_interval', 0, 3600, t('Probe ALL enabled nodes every N seconds (default 300 = 5 min). Set 0 to disable — use Test All on Nodes page for manual checks.', 'Проверять ВСЕ включённые ноды каждые N секунд (по умолчанию 300 = 5 мин). 0 — отключить, ручная проверка через кнопку Test All на странице Nodes.')))}
        </div>
      ))}

      {/* GeoData auto-update */}
      {section(Database, t('GeoData Auto-Update', 'Обновление GeoData'),
        t('Daily refresh of geoip.dat / geosite.dat / GeoLite2.mmdb. Runs in the off-peak window below (timezone-aware). Reloads xray after a successful download so new ranges take effect immediately.',
          'Ежедневное обновление geoip.dat / geosite.dat / GeoLite2.mmdb. Запускается в окне ниже (с учётом часового пояса). После успешной загрузки xray перезагружается чтобы новые диапазоны сразу применились.'), (
        <div className="space-y-3">
          {toggle('geo_auto_update', 'Auto-update enabled',
            t('Turn off to manage geo data manually via the GeoData page',
              'Выключи если хочешь обновлять вручную на странице GeoData'))}
          {/* `<fieldset disabled>` cascades the disabled state to every
              <input> inside, so when the toggle is off the user can't
              edit interval/window — they wouldn't take effect anyway.
              opacity-50 + cursor-not-allowed give the visual cue. */}
          <fieldset
            disabled={!isChecked('geo_auto_update')}
            className={clsx(
              'grid grid-cols-3 gap-4 transition-opacity',
              !isChecked('geo_auto_update') && 'opacity-50 cursor-not-allowed',
            )}
          >
            {field('Interval (days)', numInput('geo_update_interval_days', 1, 30,
              t('Update only if local file is older than N days', 'Обновлять только если файл старше N дней')))}
            {field('Window start (hour)', numInput('geo_update_window_start', 0, 23,
              t('Earliest local hour to fire (default 4 = 04:00)', 'Самый ранний час по локальному времени (по умолчанию 4 = 04:00)')))}
            {field('Window end (hour)', numInput('geo_update_window_end', 1, 24,
              t('Latest local hour to fire (default 6 = 06:00)', 'Самый поздний час по локальному времени (по умолчанию 6 = 06:00)')))}
          </fieldset>
        </div>
      ))}

      {/* Timezone */}
      {section(Clock, t('Timezone', 'Часовой пояс'),
        t('Used by the GeoData auto-update window and any future "do X at HH:MM" feature. Independent of the container TZ env var — change here, no docker edits needed.',
          'Используется окном автообновления GeoData и любыми будущими планировщиками "сделать X в HH:MM". Не зависит от TZ env var контейнера — меняешь здесь, docker трогать не надо.'), (
        <div className="grid grid-cols-2 gap-4">
          {field(t('IANA timezone', 'Часовой пояс IANA'), (
            <SearchableSelect
              value={val('timezone') || 'UTC'}
              onChange={(nextValue) => set('timezone', nextValue)}
              className={clsx(
                'w-full rounded-lg bg-gray-950 border px-3 py-2 text-sm text-gray-100 focus:outline-hidden',
                draft['timezone'] !== undefined ? 'border-brand-500' : 'border-gray-800',
              )}
            >
              {TIMEZONES.map((tz) => <option key={tz} value={tz}>{tz}</option>)}
            </SearchableSelect>
          ))}
        </div>
      ))}

      {/* Log Level */}
      {section(SettingsIcon, t('Logging', 'Журналирование'), t('Xray and system log verbosity', 'Уровень детализации логов xray'), (
        <div className="grid grid-cols-2 gap-4">
          {field(t('Xray Log Level', 'Уровень логов Xray'), (
            <SearchableSelect
              value={val('log_level')}
              onChange={(nextValue) => set('log_level', nextValue)}
              className={clsx(
                'w-full rounded-lg bg-gray-950 border px-3 py-2 text-sm text-gray-100 focus:outline-hidden',
                draft['log_level'] !== undefined ? 'border-brand-500' : 'border-gray-800',
              )}
            >
              <option value="none">none</option>
              <option value="debug">debug</option>
              <option value="info">info</option>
              <option value="warning">warning</option>
              <option value="error">error</option>
            </SearchableSelect>
          ))}
          {toggle('dns_query_log_enabled', t('DNS Query Logging', 'Журнал DNS-запросов'), t('Log all DNS queries (performance impact)', 'Логировать все DNS-запросы (влияет на производительность)'))}
        </div>
      ))}
    </div>
  )

  const tabClass = ({ isActive }: { isActive: boolean }) => clsx(
    'inline-flex min-h-9 items-center gap-1.5 rounded-md px-2 py-1.5 text-xs font-medium whitespace-nowrap sm:px-3 sm:text-sm',
    isActive ? 'bg-gray-800 text-gray-100' : 'text-gray-400 hover:bg-gray-800/60 hover:text-gray-200',
  )

  return (
    <div className="w-full space-y-4 p-4 sm:p-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-bold text-gray-100">{t('Settings', 'Настройки')}</h1>
        <div className="flex flex-wrap items-center gap-2">
          <AskAssistant prompt={assistant ? t(
            'Explain how to set up a model, privacy and approval in the PiTun manual (/kb#assistant).',
            'Объясни выбор модели, приватность и подтверждение действий по базе знаний PiTun (/kb#assistant).',
          ) : t(
            'Review the saved gateway and DNS settings for possible issues. Explain what to verify locally without applying changes.',
            'Проверь сохранённые настройки шлюза и DNS. Объясни, что стоит проверить локально, без применения изменений.',
          )} />
          <nav aria-label={t('Settings sections', 'Подразделы настроек')}
            className="flex items-center gap-1 rounded-lg border border-gray-800 bg-gray-950/50 p-1"
          >
            <NavLink to="/settings" end className={tabClass}>{t('General', 'Основные')}</NavLink>
            <NavLink to="/settings/assistant" end className={tabClass}>
              {t('AI Assistant', 'AI Помощник')}
              <span className="rounded-sm bg-yellow-900/30 px-1 py-0.5 text-[10px] font-medium text-yellow-700 dark:text-yellow-400">
                {t('beta', 'бета')}
              </span>
            </NavLink>
          </nav>
          <button type="button" onClick={handleSave} disabled={!hasChanges || mutation.isPending}
            title={t('Save general settings', 'Сохранить основные настройки')}
            className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-brand-600 px-2.5 py-2 text-sm font-medium text-white transition-colors hover:bg-brand-500 disabled:cursor-not-allowed disabled:bg-gray-800 disabled:text-gray-500 sm:px-4"
          >
            {mutation.isPending ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
            {t('Save', 'Сохранить')}
          </button>
        </div>
      </header>
      {saved && (
        <span role="status" className="flex items-center gap-1 text-xs text-green-600 dark:text-green-400">
          <CheckCircle2 className="h-3.5 w-3.5" /> {t('Saved', 'Сохранено')}
        </span>
      )}
      {error && (
        <div role="alert" className="flex items-center gap-2 rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-xs text-red-700 dark:border-red-900/50 dark:bg-red-950/30 dark:text-red-300">
          <XCircle className="h-4 w-4 shrink-0 text-red-600 dark:text-red-400" />
          {error}
        </div>
      )}
      {assistant ?? (isLoading ? (
        <div className="space-y-3">
          {[1, 2, 3].map(i => <div key={i} className="h-16 animate-pulse rounded-xl bg-gray-800/50" />)}
        </div>
      ) : general)}
    </div>
  )
}


/**
 * Password input with a reveal-eye button. Used for the LAN proxy
 * auth password field on Settings (storage is plaintext on the
 * backend by design — see SystemSettings docstring). `draft=true`
 * highlights the border to match the rest of the form's "unsaved
 * change" affordance.
 */
function PasswordField({
  value, onChange, draft, hint,
}: {
  value: string
  onChange: (v: string) => void
  draft: boolean
  hint?: string
}) {
  const [reveal, setReveal] = useState(false)
  return (
    <div>
      <div className="relative">
        <input
          type={reveal ? 'text' : 'password'}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className={clsx(
            'w-full rounded-lg bg-gray-950 border pr-9 px-3 py-2 text-sm text-gray-100 focus:outline-hidden transition-colors',
            draft ? 'border-brand-500' : 'border-gray-800 focus:border-gray-600',
          )}
          autoComplete="off"
        />
        <button
          type="button"
          onClick={() => setReveal((v) => !v)}
          className="absolute right-1 top-1/2 -translate-y-1/2 rounded-sm p-1.5 text-gray-500 hover:text-brand-400 hover:bg-gray-800 transition-colors"
          title={reveal ? 'Hide' : 'Reveal'}
        >
          {reveal ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
        </button>
      </div>
      {hint && <p className="text-[11px] text-gray-600 mt-1">{hint}</p>}
    </div>
  )
}


// Force re-issue of the HTTPS leaf certificate (same host-side
// gen-cert.sh that install.sh runs). HTTP on :80 is untouched, so a
// failed re-issue can't lock anyone out.
function HttpsReissueButton() {
  const t = useT()
  const [state, setState] = useState<'idle' | 'busy' | 'ok' | 'err'>('idle')
  const [detail, setDetail] = useState('')
  const reissue = useMutation({
    mutationFn: () => systemApi.reissueHttpsCert(),
    onSuccess: (r) => {
      setState('ok')
      setDetail(
        r.nginx_reloaded
          ? t('Certificate re-issued; nginx reloaded.', 'Сертификат перевыпущен; nginx перезагружен.')
          : t('Certificate re-issued, but the nginx reload failed — restart pitun-nginx on the box.', 'Сертификат перевыпущен, но перезагрузка nginx не удалась — перезапустите pitun-nginx на боксе.'),
      )
    },
    onError: (e) => {
      setState('err')
      setDetail(apiErrorText(e, 're-issue failed'))
    },
  })
  return (
    <div className="space-y-1.5">
      <button
        type="button"
        onClick={() => { setState('busy'); setDetail(''); reissue.mutate() }}
        disabled={state === 'busy'}
        className="inline-flex items-center gap-2 rounded-lg bg-gray-800 hover:bg-gray-700 px-3 py-2 text-[12px] text-gray-200 font-medium disabled:opacity-50 transition-colors"
        title={t(
          'Re-issue the panel certificate (e.g. after the LAN IP changed). Plain HTTP keeps working either way.',
          'Перевыпустить сертификат панели (например, после смены LAN IP). Обычный HTTP продолжит работать в любом случае.',
        )}
      >
        <RefreshCw className={clsx('h-3.5 w-3.5', state === 'busy' && 'animate-spin')} />
        {state === 'busy' ? t('Re-issuing…', 'Перевыпускаю…') : t('Re-issue certificate', 'Перевыпустить сертификат')}
      </button>
      {detail && (
        <p className={clsx('text-[11px]', state === 'err' ? 'text-red-400' : 'text-green-400')}>
          {detail}
        </p>
      )}
    </div>
  )
}
