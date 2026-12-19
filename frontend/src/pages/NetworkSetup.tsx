import { useEffect, useState, type ReactNode } from 'react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { AlertTriangle, ArrowLeft, ArrowRight, Check, CheckCircle2, Copy, Loader2, Network, RefreshCw, Router, ShieldCheck } from 'lucide-react'
import { clsx } from 'clsx'

import { networkApi, systemApi, type HostInterface } from '@/api/client'
import { useConfirm } from '@/components/ConfirmModal'
import { SearchableSelect } from '@/components/SearchableSelect'
import WanSection from '@/components/WanSection'
import { NetworkPorts, linkLabel } from '@/components/NetworkPorts'
import { IPv6Check } from '@/components/IPv6Check'
import { useT } from '@/hooks/useT'
import { apiErrorText } from '@/lib/apiError'
import { copyToClipboard } from '@/lib/clipboard'
import { rememberLanPanel } from '@/lib/panelReachability'
import { reviewNetwork, type NetworkDraft, type NetworkSnapshot } from '@/lib/networkSetup'

const legacyMarker = 'pitun_network_setup'
const dismissedKey = ['network-setup-dismissed']

function previouslyDismissed() {
  try { return ['skipped', 'completed'].includes(localStorage.getItem(legacyMarker) ?? '') }
  catch { return false }
}

async function dismissSetup(client: QueryClient) {
  await systemApi.dismissNetworkSetup()
  await client.cancelQueries({ queryKey: dismissedKey })
  client.setQueryData(dismissedKey, true)
  try { localStorage.removeItem(legacyMarker) } catch { /* browser storage unavailable */ }
}
const primary = 'inline-flex min-h-10 items-center justify-center gap-2 rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-500 disabled:opacity-50'
const secondary = 'inline-flex min-h-10 items-center justify-center gap-2 rounded-lg bg-gray-800 px-3 py-2 text-sm font-medium text-gray-200 hover:bg-gray-700 disabled:opacity-50'
const input = 'mt-1 w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-100'
const card = 'rounded-xl border border-gray-800 bg-gray-900 p-4 sm:p-5 space-y-4'

export function SetupEntry({ children }: { children: ReactNode }) {
  const { state, hash, search } = useLocation()
  const qc = useQueryClient()
  const bypass = !!(state?.skipSetup || hash || search)
  const legacy = previouslyDismissed()
  const { data: dismissed, isFetching, isError } = useQuery({
    queryKey: dismissedKey, queryFn: systemApi.networkSetupDismissed,
    enabled: !bypass, retry: false, staleTime: 0,
  })
  useEffect(() => {
    if (!bypass && legacy && dismissed === false) {
      // Keep the local preference for a retry if the box is offline.
      void dismissSetup(qc).catch(() => {})
    }
  }, [bypass, legacy, dismissed, qc])
  if (bypass || legacy || dismissed || isError) return <>{children}</>
  if (isFetching) return <div role="status" className="mx-auto mt-8 size-6 rounded-full border-2 border-brand-500 border-t-transparent animate-spin" />
  return dismissed === false ? <Navigate to="/setup/network" replace /> : <>{children}</>
}

async function inspect(): Promise<NetworkSnapshot> {
  const [ports, host, settings, trial] = await Promise.all([
    networkApi.setupInterfaces(), networkApi.getState(), systemApi.getSettings(), networkApi.routerModePending(),
  ])
  const runtime = settings.operating_mode === 'router' ? await networkApi.routerMode() : undefined
  return { ports, host, settings, pending: trial.pending, runtime }
}

function portIdentity(items: HostInterface[]) {
  return JSON.stringify(items.map(p => [p.name, p.mac, p.ipv4, p.cidr, p.master, p.is_default_route, p.wireless]).sort())
}

// Compare only network inputs. Unrelated settings may legitimately change between steps.
function fingerprint({ ports, host, settings: s, pending, runtime }: NetworkSnapshot) {
  return JSON.stringify([
    pending, runtime?.lan_address, runtime?.lan_prefix, host.interface, host.ip, host.cidr, host.gateway, host.mode, host.dns,
    portIdentity(ports.items), ports.items.map(p => [p.name, p.up, p.carrier]).sort(),
    ports.setup,
    s.operating_mode, s.interface, s.gateway_ip, s.router_ip, s.lan_cidr, s.lan_interface, s.lan_extra_interfaces,
    s.wan_interface, s.wan_mode, s.wan_static_address, s.wan_static_gateway, s.wan_static_dns,
    s.wan_vlan_id, s.wan_mac_clone, s.wan_pppoe_user, s.dhcp_enabled, s.dhcp_pool_start, s.dhcp_pool_end, s.wifi_enabled,
  ])
}

function LanSuggestion({ port, cidr, alternative }: { port: string; cidr: string; alternative: boolean }) {
  const t = useT()
  const [copied, setCopied] = useState<boolean>()
  return (
    <div className="space-y-2 rounded-lg border border-brand-500/40 bg-brand-50 p-3 dark:bg-brand-500/10">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="text-xs text-gray-400">{t('Suggested LAN address', 'Предлагаемый адрес LAN')} · {port}</p>
          <code className="select-all text-base font-semibold text-gray-100">{cidr}</code>
        </div>
        <button type="button" className={secondary} onClick={async () => setCopied(await copyToClipboard(cidr))}>
          {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
          {copied ? t('Copied', 'Скопировано') : t('Copy address', 'Скопировать адрес')}
        </button>
      </div>
      {copied === false && <p role="status">{t('Select and copy the address manually.', 'Выделите и скопируйте адрес вручную.')}</p>}
      {alternative && <p>{t('The preferred subnet 192.168.42.0/24 overlaps another network.', 'Подсеть 192.168.42.0/24 уже пересекается с другой сетью.')}</p>}
      <p className="text-xs leading-relaxed">{t(
        'Set this static address on the LAN port in the host OS. Leave the LAN gateway blank, then click Recheck. The wizard does not assign the LAN address.',
        'Задайте этот постоянный адрес на LAN-порту в системе коробки. Оставьте шлюз LAN пустым и нажмите «Проверить заново». Мастер сам адрес LAN не назначает.',
      )}</p>
    </div>
  )
}

export function NetworkSetup() {
  const t = useT()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const confirm = useConfirm()
  const [step, setStep] = useState(0)
  const [draft, setDraft] = useState<NetworkDraft>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [dismissError, setDismissError] = useState('')
  const [local, setLocal] = useState(false)
  const [saved, setSaved] = useState<{ ip: string; router: boolean }>()
  const scan = useQuery({
    queryKey: ['network-setup'], queryFn: inspect, retry: false, gcTime: 0,
    refetchOnMount: 'always', refetchOnWindowFocus: false, refetchOnReconnect: false,
  })
  const links = useQuery({
    queryKey: ['network-interfaces'], queryFn: networkApi.interfaces,
    enabled: !!scan.data && step < 2 && !saved, refetchInterval: 4_000, retry: false,
  })
  // Live cable updates are cheap, but never mix a new IP with old routes or profiles.
  const live = links.dataUpdatedAt > scan.dataUpdatedAt ? links.data : undefined
  const portsChanged = !!(scan.data && live && portIdentity(live.items) !== portIdentity(scan.data.ports.items))
  const snapshot = scan.data && live && !portsChanged
    ? { ...scan.data, ports: { ...live, setup: scan.data.ports.setup } } : scan.data
  const report = snapshot && reviewNetwork(snapshot, draft, t)
  const router = !!report?.router
  const gateway = snapshot?.host.gateway
  const probe = useQuery({
    queryKey: ['setup-gateway', gateway, scan.dataUpdatedAt],
    queryFn: () => networkApi.probe(gateway!),
    enabled: !!gateway && !router && !scan.isFetching && !report?.errors.length && step > 0 && !saved,
    retry: false, gcTime: 0, refetchOnWindowFocus: false,
  })

  async function leave() {
    if (busy) return
    if (qc.getQueryData(dismissedKey) !== true) {
      setBusy(true)
      try {
        await dismissSetup(qc)
      } catch {
        setDismissError(t('Could not save your choice on the box. Retry or open the dashboard for this session.',
          'Не удалось сохранить выбор на коробке. Повторите попытку или откройте главную на этот сеанс.'))
        return
      } finally { setBusy(false) }
    }
    navigate('/', { replace: true, state: { skipSetup: true } })
  }

  function go(next: number) {
    setStep(next)
    setLocal(false)
    setError('')
    document.getElementById('setup-heading')?.scrollIntoView?.({ block: 'start' })
  }

  function change(key: string, value: string | number | boolean) {
    setDraft(old => ({ ...old, [key]: value }))
    setError('')
  }

  async function apply() {
    if (busy || portsChanged || !snapshot || !report || report.errors.length || !report.proposal || !report.lan || (router && !local)) return
    const { proposal, lan, wan } = report
    setBusy(true)
    setError('')
    try {
      const accepted = await confirm({
        title: router ? t('Apply router settings?', 'Применить настройки роутера?') : t('Save the detected LAN settings?', 'Сохранить найденные настройки LAN?'),
        body: <div className="space-y-2 break-words">
          <p>LAN · {lan.name} · {proposal.gateway_ip} · {proposal.lan_cidr}</p>
          <p>{router ? 'WAN · ' + wan?.name : 'Router IP · ' + gateway}</p>
          {router && report.cfg.wan_mode === 'dhcp' && <p>{t('DHCP can change the WAN address. Use the LAN address to reconnect.', 'При переходе на DHCP адрес WAN может измениться. Для повторного входа используйте адрес LAN.')}</p>}
          <p>{router
            ? t('The network changes immediately. Reconnect from LAN and confirm connectivity in the banner. Without confirmation PiTun reverts to Gateway.', 'Сеть изменится сразу. Зайдите из LAN и подтвердите связь в верхней панели. Без подтверждения PiTun вернётся в режим шлюза.')
            : t('Only PiTun settings will be saved. The host route, IP, DNS and external router will stay as they are.', 'Сохранятся только параметры PiTun. Адрес системы, маршрут, DNS и настройки домашнего роутера не изменятся.')}</p>
        </div>,
        confirmLabel: router ? t('Apply now', 'Применить сейчас') : t('Save settings', 'Сохранить настройки'),
        cancelLabel: t('Cancel', 'Отмена'), danger: router,
      })
      if (!accepted) return
      const fresh = await inspect()
      if (fingerprint(snapshot) !== fingerprint(fresh) || reviewNetwork(fresh, draft, t).errors.length) {
        qc.setQueryData(['network-setup'], fresh)
        go(1)
        setError(t('The network changed. Review the refreshed data before saving.', 'Сеть изменилась. Проверьте обновлённые данные перед сохранением.'))
        return
      }
      if (router) {
        const { wan_vlan_id, ...patch } = draft
        rememberLanPanel(proposal.gateway_ip)
        await systemApi.updateSettings({
          ...patch, operating_mode: 'router', lan_interface: lan.name, wan_interface: wan!.name,
          wan_mode: report.cfg.wan_mode || 'dhcp',
          ...(wan_vlan_id !== undefined && { wan_vlan_id: Number(wan_vlan_id) }),
        })
        void qc.invalidateQueries({ queryKey: ['router-mode-pending'] })
      } else {
        await systemApi.updateGatewayLan({ ...proposal, router_ip: gateway! })
      }
      for (const queryKey of [['system', 'settings'], ['network-interfaces'], ['network-state']]) {
        void qc.invalidateQueries({ queryKey })
      }
      setSaved({ ip: proposal.gateway_ip, router })
      setDismissError('')
      go(3)
      try {
        await dismissSetup(qc)
      } catch {
        // WAN may have changed. Retry only the preference when the user finishes.
        setDismissError(t('Settings saved. Reconnect and press Finish to dismiss the wizard on all devices.',
          'Настройки сохранены. Восстановите связь и нажмите «Готово», чтобы скрыть мастер на всех устройствах.'))
      }
    } catch (e) {
      setError(apiErrorText(e, t('Could not confirm the changes. Check the network again.', 'Не удалось подтвердить результат. Проверьте сеть ещё раз.')))
    } finally {
      setBusy(false)
    }
  }

  const steps = [t('Mode', 'Схема'), t('Network', 'Сеть'), t('Review', 'Проверка')]
  const modeName = router ? t('Router', 'Роутер') : t('Gateway', 'Шлюз')
  const cfg = report?.cfg
  const proposal = report?.proposal
  const activeWan = report?.wan && snapshot?.host.interface === report.wan.name ? snapshot.host : undefined
  const selectedMode = cfg?.wan_mode || 'dhcp'
  const suggestion = portsChanged ? null : report?.suggestion
  const issues = portsChanged
    ? [t('Port addresses changed. Click Recheck to refresh the networks.', 'Адреса портов изменились. Нажмите «Проверить заново», чтобы обновить данные.'), ...(report?.errors ?? [])]
    : report?.errors ?? []
  const testing = !router && !!gateway && !issues.length && probe.isFetching
  const blocked = busy || scan.isFetching || scan.isError || testing || !!issues.length
  const portChoice = (kind: 'lan' | 'wan', label: string) => (
    <div className="min-w-0">
      <label htmlFor={'setup-' + kind} className="text-sm font-medium text-gray-200">{label}</label>
      <SearchableSelect id={'setup-' + kind} aria-label={label} className={input}
        value={(kind === 'lan' ? report?.lan : report?.wan)?.name ?? ''}
        placeholder={t('Select a port', 'Выберите порт')}
        onChange={value => change(kind + '_interface', value)}
        options={snapshot?.ports.items.map(p => ({
          value: p.name, label: p.name + ' · ' + (p.ipv4 || p.master || t('no address', 'без адреса')),
          hint: p.mac + ' · ' + linkLabel(p, t),
        })) ?? []} />
    </div>
  )
  const fields = [
    ['PiTun IP', proposal?.gateway_ip, snapshot?.settings.gateway_ip],
    ['LAN CIDR', proposal?.lan_cidr, snapshot?.settings.lan_cidr],
    ...(router ? [['WAN', report?.wan?.name, snapshot?.settings.wan_interface]]
      : [['Router IP', gateway, snapshot?.settings.router_ip]]),
  ]

  return (
    <div className="mx-auto max-w-3xl space-y-5 p-4 sm:p-6 text-sm text-gray-300">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 id="setup-heading" className="flex items-center gap-2 text-xl font-bold text-gray-100">
          <Network className="h-5 w-5 shrink-0 text-brand-400" />{t('Network setup', 'Настройка сети')}
        </h1>
        {!saved && <button className={secondary} disabled={busy} onClick={leave}>{t('Skip setup', 'Пропустить мастер')}</button>}
      </div>
      {dismissError && <p role="alert" className="rounded-lg bg-orange-100 p-3 text-orange-900 dark:bg-amber-900/20 dark:text-amber-300">
        {dismissError}{' '}
        <Link className="underline" to="/" state={{ skipSetup: true }} replace>{t('Dashboard', 'Главная')}</Link>
      </p>}
      <ol className="flex items-start gap-1 sm:gap-3">
        {steps.map((label, index) => (
          <li key={label} aria-current={index === step ? 'step' : undefined}
            className={clsx('flex min-w-0 flex-1 items-center gap-1.5 border-b-2 pb-3 text-xs sm:text-sm', index <= step ? 'border-brand-500 text-brand-400' : 'border-gray-800 text-gray-500')}>
            <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-current text-xs">
              {index < step ? <Check className="h-3 w-3" /> : index + 1}
            </span>
            {label}
          </li>
        ))}
      </ol>
      {saved ? (
        <section className={card}>
          <h2 className="flex items-center gap-2 text-base font-semibold text-gray-100">
            <CheckCircle2 className="h-5 w-5 text-green-500" />
            {saved.router ? t('Check the connection', 'Проверьте подключение') : t('LAN settings saved', 'Настройки LAN сохранены')}
          </h2>
          {saved.router ? <p>{t('Reconnect a computer to LAN. Open the panel, check a website and confirm the change in the banner if shown. Without confirmation PiTun returns to Gateway after the countdown.', 'Переподключите компьютер к LAN. Откройте панель и проверьте сайт по имени. Если появился отсчёт, подтвердите работу в верхней панели. Без подтверждения PiTun вернётся в режим шлюза.')}</p> :
            <p>{t('Try one device first. Set its gateway and DNS to the PiTun address below. Check a website via Diagnostics before changing DHCP for other clients. Keep the box’s own gateway pointing to your router.', 'Начните с одного устройства. Укажите адрес PiTun ниже как шлюз и DNS, затем проверьте сайт в «Диагностике». Только после этого меняйте DHCP для других клиентов. У самой коробки должен остаться шлюз основного роутера.')}</p>}
          <div className="rounded-lg bg-gray-950 p-3 font-mono">PiTun IP · {saved.ip}</div>
          <div className="flex flex-wrap gap-2">
            <Link to="/diagnostics" className={primary}>{t('Diagnostics', 'Диагностика')}</Link>
            <Link to="/nodes" className={secondary}>{t('Nodes', 'Ноды')}</Link>
            <button disabled={busy} onClick={leave} className={secondary}>{t('Finish', 'Готово')}</button>
          </div>
        </section>
      ) : scan.isError || !snapshot || !report || !cfg ? (
        <div className={card} role="status">
          {scan.isError ? <><p>{t('Could not read the network. You can try again or skip setup.', 'Не удалось прочитать параметры сети. Повторите проверку или пропустите мастер.')}</p>
            <button onClick={() => void scan.refetch()} className={secondary}>{t('Try again', 'Повторить')}</button></> :
            <p className="flex gap-2"><Loader2 className="h-4 w-4 animate-spin" />{t('Reading network settings…', 'Читаем параметры сети…')}</p>}
        </div>
      ) : <>
        {step === 0 ? (
          <section className={card}>
            <h2 className="text-base font-semibold text-gray-100">{t('Who manages your home network?', 'Кто управляет домашней сетью?')}</h2>
            <p>{t('We detected your ports and current settings. Nothing is applied until you confirm.', 'Мы определили порты и текущие параметры. Изменения применятся только после подтверждения.')}</p>
            <div className="grid gap-3 sm:grid-cols-2">
              {(['gateway', 'router'] as const).map(mode => {
                const main = mode === 'router'
                const Icon = main ? Router : Network
                return <button key={mode} aria-pressed={main === router}
                  onClick={() => { if (main !== router) setDraft({ operating_mode: mode }) }}
                  className={clsx('space-y-2 rounded-xl border p-4 text-left', main === router ? 'border-brand-500 bg-brand-50 dark:bg-brand-500/10' : 'border-gray-700 hover:border-brand-500')}>
                  <span className="flex items-center justify-between text-brand-400"><Icon className="h-5 w-5" />{main === router && <CheckCircle2 className="h-4 w-4" />}</span>
                  <span className="block font-semibold text-gray-100">{main ? t('PiTun is the router', 'PiTun станет роутером') : t('Keep my router', 'Оставить мой роутер')}</span>
                  <span className="block text-xs leading-relaxed text-gray-400">{main
                    ? t('Use separate WAN and LAN ports. PiTun manages the uplink, NAT and client addresses.', 'Нужны отдельные порты WAN и LAN. PiTun управляет интернетом, NAT и выдачей адресов.')
                    : t('One port is enough. Select the devices that should use PiTun as their gateway.', 'Достаточно одного порта. Вы сами выбираете, какие устройства пойдут через PiTun.')}</span>
                </button>
              })}
            </div>
            <p className="text-xs text-gray-400">{t('Saved mode', 'Сохранённый режим')} · {snapshot.settings.operating_mode === 'router' ? t('Router', 'Роутер') : t('Gateway', 'Шлюз')} · {t('Ports detected', 'Найдено портов')} · {snapshot.ports.count}</p>
            {snapshot.runtime && <div className="space-y-2 rounded-lg bg-gray-950 p-3 text-xs leading-relaxed">
              <p>WAN · {snapshot.runtime.wan_interface || '—'} · LAN · {snapshot.runtime.lan_interface || '—'} · {snapshot.runtime.lan_address || t('no LAN IPv4', 'нет IPv4 в LAN')}</p>
              {snapshot.runtime.lan_address === null && <p className="text-amber-700 dark:text-amber-400">
                {t('Router mode needs an IPv4 address on the LAN port or bridge. Check the cable and assign a permanent address in the host OS.', 'Режим роутера не запустится без IPv4 на LAN-порту или мосту. Проверьте кабель и задайте постоянный адрес в системе коробки.')}
              </p>}
              {snapshot.settings.dhcp_enabled && !snapshot.runtime.dhcp.running && <p className="text-amber-700 dark:text-amber-400">{t('DHCP is enabled in settings but its service is not running.', 'В настройках включён DHCP, но служба не запущена.')}</p>}
              <Link className="inline-block text-brand-400 hover:underline" to="/router">{t('Router and Wi-Fi settings', 'Настройки роутера и Wi-Fi')} →</Link>
            </div>}
          </section>
        ) : <>
          {step === 1 && <section className={card}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold text-gray-100">{modeName} · {t('Ports and addresses', 'Порты и адреса')}</h2>
              <button onClick={() => { setError(''); void scan.refetch() }} disabled={scan.isFetching} className={secondary}>
                <RefreshCw className={clsx('h-4 w-4', scan.isFetching && 'animate-spin')} />{t('Recheck', 'Проверить заново')}
              </button>
            </div>
            <p>{router
              ? t('Connect WAN to your provider or upstream router and LAN to your devices. Choose both ports to check the networks.', 'WAN ведёт к провайдеру или основному роутеру, LAN — к вашим устройствам. Выберите оба порта для проверки сетей.')
              : t('Choose the port connected to your home router. Addresses come from the box itself.', 'Выберите порт, подключённый к домашнему роутеру. Адреса берутся с самой коробки.')}</p>
            <NetworkPorts ports={snapshot.ports.items} wan={report.wan?.name} lan={[report.lan?.name ?? '', ...(cfg.lan_extra_interfaces || '').split(',')]} />
            <div className={clsx('grid gap-3', router && 'sm:grid-cols-2')}>
              {portChoice('lan', t('LAN port', 'Порт LAN'))}
              {router && portChoice('wan', t('WAN port', 'Порт WAN'))}
            </div>
            {router && <>
              {suggestion && report.lan && <LanSuggestion key={suggestion.cidr} port={report.lan.name}
                cidr={suggestion.cidr} alternative={suggestion.alternative} />}
              <WanSection wan={report.wan?.name ?? ''} values={{
                mode: cfg.wan_mode || 'dhcp', vlanId: String(cfg.wan_vlan_id ?? 0),
                macClone: cfg.wan_mac_clone || '', address: cfg.wan_static_address || '',
                gateway: cfg.wan_static_gateway || '', dns: cfg.wan_static_dns || '',
                pppoeUser: cfg.wan_pppoe_user || '', pppoePassword: draft.wan_pppoe_password || '',
              }} onChange={change} />
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={cfg.dhcp_enabled !== false} onChange={e => change('dhcp_enabled', e.target.checked)} />
                {t('Let PiTun assign addresses (DHCP)', 'Раздавать адреса через PiTun (DHCP)')}
              </label>
              {cfg.dhcp_enabled !== false && <>
                <p className="text-xs text-gray-400">{t('Leave both fields empty for an automatic range. Check that no other DHCP server is active on this LAN.', 'Оставьте оба поля пустыми для автовыбора. Убедитесь, что в этой LAN нет другого DHCP-сервера.')}</p>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label>{t('First address', 'Начало диапазона')}<input className={input} value={cfg.dhcp_pool_start ?? ''} onChange={e => change('dhcp_pool_start', e.target.value)} /></label>
                  <label>{t('Last address', 'Конец диапазона')}<input className={input} value={cfg.dhcp_pool_end ?? ''} onChange={e => change('dhcp_pool_end', e.target.value)} /></label>
                </div>
              </>}
            </>}
          </section>}
          <section className={card}>
            <h2 className="flex items-center gap-2 text-base font-semibold text-gray-100">
              <ShieldCheck className="h-5 w-5 shrink-0 text-brand-400" />
              {step === 1 ? t('Automatic checks', 'Автоматическая проверка') : t('Review the settings', 'Проверьте настройки')}
            </h2>
            <dl className="grid gap-2 sm:grid-cols-3">
              {fields.map(([name, value, previous]) => (
                <div key={name} className="min-w-0 rounded-lg bg-gray-950 p-3">
                  <dt className="text-xs text-gray-400">{name}</dt>
                  <dd className="mt-1 break-words font-mono text-sm text-gray-100">{value || '—'}</dd>
                  {!router && previous && value && value !== previous && <dd className="mt-1 break-words text-xs text-amber-600 dark:text-amber-400">{t('Saved', 'Сохранено')} · {previous}</dd>}
                </div>
              ))}
            </dl>
            {!router && <p className="break-words text-xs text-gray-400">{t('Host DNS', 'DNS коробки')} · {snapshot.host.dns.join(', ') || '—'}</p>}
            {router && <p className="break-words">
              LAN · {report.lan?.master || report.lan?.name || '—'}<br />
              {activeWan && activeWan.mode !== selectedMode && <>{t('Current WAN', 'Сейчас на WAN')} · {activeWan.ip || '—'} · {activeWan.mode === 'static'
                ? t('Static address', 'Статический адрес') : activeWan.mode === 'dhcp' ? 'DHCP' : t('Unknown', 'Не определено')}<br /></>}
              {t('Selected WAN mode', 'Выбрано для WAN')} · {selectedMode.toUpperCase()} · VLAN {cfg.wan_vlan_id || 0}<br />
              {cfg.wan_mode === 'static' && <>{cfg.wan_static_address} · {cfg.wan_static_gateway} · DNS {cfg.wan_static_dns || '—'}<br /></>}
              DHCP · {cfg.dhcp_enabled === false ? t('off', 'выключен') : report.pool
                ? report.pool.join(' – ') + t(' (automatic)', ' (автоматически)')
                : cfg.dhcp_pool_start || cfg.dhcp_pool_end ? (cfg.dhcp_pool_start || '…') + ' – ' + (cfg.dhcp_pool_end || '…') : t('automatic range', 'автоматический диапазон')}
            </p>}
            <div className="space-y-2" aria-live="polite">
              {issues.map(msg => <p className="text-red-600 dark:text-red-400" key={msg}>{msg}</p>)}
              {!issues.length && !scan.isFetching && (
                <p className="flex items-start gap-2 text-green-700 dark:text-green-400"><CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                  {t('Port and address checks passed.', 'Порты и адреса прошли проверку.')}</p>
              )}
              {!router && !issues.length && <p>{testing ? t('Checking gateway…', 'Проверяем связь с роутером…')
                : probe.data?.reachable ? t('Gateway responded.', 'Роутер ответил на проверку.')
                : <span className="text-amber-700 dark:text-amber-400">{t('Gateway did not respond to the check. Verify the cable and router before moving clients.', 'Подтвердить доступность роутера не удалось. Проверьте кабель и роутер до переключения клиентов.')}</span>}</p>}
              {report.warnings.map(msg => <p className="flex items-start gap-2 text-amber-700 dark:text-amber-400" key={msg}><AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />{msg}</p>)}
            </div>
            {step === 2 && (router ?
              <label className="flex items-start gap-2 rounded-lg border border-amber-500/40 p-3">
                <input type="checkbox" className="mt-1" checked={local} onChange={e => setLocal(e.target.checked)} />
                {t('I have local access, the LAN address is stable and there is only one DHCP server on LAN. I will check the connection and confirm in the banner within 180 seconds.', 'У меня есть местный доступ. Адрес LAN постоянный, в LAN только один DHCP-сервер. Я проверю связь и подтвержу работу в верхней панели за 180 секунд.')}
              </label> :
              <p>{t('PiTun will save the interface, LAN address, subnet and reference router address. Host networking and the external router stay unchanged. Network settings may require an Xray restart.', 'PiTun сохранит интерфейс, адрес LAN, подсеть и справочный адрес роутера. Сеть системы и основной роутер останутся без изменений. Для новых параметров может потребоваться перезапуск Xray.')}</p>
            )}
            {issues.length > 0 && <Link className="inline-block text-brand-400 hover:underline" to={router || snapshot.settings.operating_mode === 'router' ? '/router' : '/settings'}>{t('Open advanced settings', 'Открыть расширенные настройки')} →</Link>}
          </section>
          <IPv6Check wizard />
        </>}
        {error && <p role="alert" className="break-words text-red-600 dark:text-red-400">{error}</p>}
        <div className="flex flex-wrap justify-between gap-2">
          {step > 0 && <button className={secondary} disabled={busy} onClick={() => go(step - 1)}><ArrowLeft className="h-4 w-4" />{t('Back', 'Назад')}</button>}
          <button className={clsx(primary, 'ml-auto')} disabled={step === 0 ? scan.isFetching : blocked || (step === 2 && router && !local)}
            onClick={() => step === 2 ? void apply() : go(step + 1)}>
            {busy && <Loader2 className="h-4 w-4 animate-spin" />}
            {step === 2 ? router ? t('Apply router settings', 'Применить настройки роутера') : t('Save LAN', 'Сохранить LAN') : t('Continue', 'Продолжить')}
            {step < 2 && <ArrowRight className="h-4 w-4" />}
          </button>
        </div>
        <p className="text-xs leading-relaxed text-gray-500">
          {t('Skipping hides this wizard on all devices for this box. Reopen it from Settings → General.', 'При пропуске мастер этой коробки скроется на всех устройствах. Открыть его снова можно в «Настройки» → «Основные».')}{' '}
          <Link className="text-brand-400 hover:underline" to={router ? '/kb#gateway-router' : '/kb#router-setup'} target="_blank" rel="noopener noreferrer">{t('Setup guide', 'Инструкция по настройке')} ↗</Link>
        </p>
      </>}
    </div>
  )
}
