import { SearchableSelect } from '@/components/SearchableSelect'
import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useT } from '@/hooks/useT'
import { http, serverTasksApi } from '@/api/client'
import { ServerForm } from '@/components/ServerForm'
import { useConfirm } from '@/components/ConfirmModal'
import { LogPanel } from '@/components/LogPanel'
import { useServerTaskStream } from '@/hooks/useServerTasks'
import { useCreateServer, useServers } from '@/hooks/useServers'
import type { Server, ServerCreate } from '@/types'

type HostKey = { host: string; port: number; algorithm: string; fingerprint: string; status: 'new' | 'trusted' | 'changed' }

function suggestedZone(zones: string[]) {
  for (let i = 1; i <= zones.length + 1; i++) {
    const zone = i === 1 ? 'panels.home.arpa' : 'panels' + i + '.home.arpa'
    if (!zones.some(other => other === zone || other.endsWith('.' + zone) || zone.endsWith('.' + other))) return zone
  }
  return ''
}

export function RelayPreparation({ onDeployed, onBusy, usedZones = [] }: {
  onDeployed?: (origin: string, name?: string) => void; onBusy?: (busy: boolean) => void; usedZones?: string[]
} = {}) {
  const t = useT()
  const confirm = useConfirm()
  const servers = useServers()
  const createServer = useCreateServer()
  const cache = useQueryClient()
  const [adding, setAdding] = useState(false)
  const [server, setServer] = useState('')
  const selected = servers.data?.find(item => String(item.id) === server)
  const hostKey = useQuery({ queryKey: ['fleet', 'host-key', server, selected?.host, selected?.port], enabled: Boolean(selected),
    queryFn: async () => (await http.get<HostKey>(`/fleet/relays/${server}/host-key`)).data, retry: false,
    staleTime: 0, refetchOnMount: 'always' })
  const observed = hostKey.data
  const fingerprint = observed?.fingerprint || ''
  const [activate, setActivate] = useState(false)
  const [hostname, setHostname] = useState('')
  const [zone, setZone] = useState(() => suggestedZone(usedZones))
  const [alias, setAlias] = useState('')
  const conflict = usedZones.some(other => other && (zone === other || zone.endsWith('.' + other) || other.endsWith('.' + zone)))
  const [owner, setOwner] = useState('')
  const [https, setHttps] = useState('9443')
  const [wg, setWg] = useState('51820')
  const [panel, setPanel] = useState('19443')
  const [subnet, setSubnet] = useState('10.77.0.0/24')
  const panelZone = zone || 'panels.home.arpa'
  const panelName = (owner || 'office') + '.' + panelZone
  const vpsIp = [hostname, selected?.host].find(value => value && /^\d{1,3}(\.\d{1,3}){3}$/.test(value))
  const [jobId, setJobId] = useState(() => sessionStorage.getItem('fleet-install-job') || '')
  const completed = useRef('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const job = useQuery({ queryKey: ['fleet', 'relay-job', jobId], enabled: Boolean(jobId),
    queryFn: () => serverTasksApi.get(jobId),
    refetchInterval: query => query.state.data?.status === 'running' || !query.state.data ? 1500 : false })
  const busy = pending || Boolean(jobId && !job.isError && (!job.data || job.data.status === 'running'))
  useEffect(() => {
    onBusy?.(busy)
    return () => onBusy?.(false)
  }, [busy, onBusy])
  const valid = observed?.status === 'trusted' && !hostKey.isFetching && !hostKey.isError
  const checked = valid && job.data?.status === 'succeeded' && job.data.config?.action === 'inspect'
    && String(job.data.target_id) === server && job.data.config?.fingerprint === fingerprint
  const state = job.data?.result && 'group_state' in job.data.result ? job.data.result.group_state : undefined
  const inspected = checked && state === 'free'
  useEffect(() => {
    if (server || !job.data) return
    const previous = servers.data?.find(item => item.id === job.data?.target_id)
    if (previous) { setServer(String(previous.id)); setHostname(previous.host) }
  }, [server, servers.data, job.data])
  const inspection = job.data?.config?.action === 'inspect'
  const operation = inspection ? t('VPS check', 'Проверка VPS') : t('Group deployment', 'Развёртывание группы')
  const outcome = job.data?.status === 'succeeded' ? t('Completed', 'Готово')
    : job.data?.status === 'running' ? t('In progress', 'Выполняется')
    : job.data?.status === 'cancelled' ? t('Cancelled', 'Отменено') : t('Failed', 'Ошибка')
  useEffect(() => {
    const result = job.data?.result
    if (job.data?.status === 'succeeded' && result && 'controller' in result && typeof result.controller === 'string'
      && completed.current !== jobId) {
      completed.current = jobId
      sessionStorage.removeItem('fleet-install-job')
      const savedName = sessionStorage.getItem('fleet-job-name:' + jobId)
      sessionStorage.removeItem('fleet-job-name:' + jobId)
      onDeployed?.(result.controller, savedName || alias.trim() || job.data.target_name || undefined)
    }
  }, [job.data, jobId, onDeployed, alias])
  async function start(action: 'inspect' | 'deploy-group') {
    if (!valid || busy || (action === 'deploy-group' && !inspected)) return
    if (action === 'deploy-group' && !await confirm({
      title: t('Deploy group?', 'Развернуть группу?'),
      body: t(`Install the controller, WireGuard and WSS on ${selected?.name} (${selected?.host})?`,
        `Установить контроллер, WireGuard и WSS на ${selected?.name} (${selected?.host})?`),
      confirmLabel: t('Deploy', 'Развернуть'),
      cancelLabel: t('Cancel', 'Отмена'),
    })) return
    setPending(true)
    setError('')
    try {
      const result = await http.post<{ job_id: string }>(`/fleet/relays/${server}/jobs`,
        action === 'inspect' ? { action, fingerprint } : { action, fingerprint, hostname, zone, owner,
          subnet, wg_port: Number(wg), https_port: Number(https), panel_port: Number(panel), enable_firewall: activate })
      setJobId(result.data.job_id)
      if (action === 'deploy-group' && alias.trim()) sessionStorage.setItem('fleet-job-name:' + result.data.job_id, alias.trim())
      sessionStorage.setItem('fleet-install-job', result.data.job_id)
    } catch { setError(t('Could not start the server task.', 'Не удалось запустить задачу на сервере.')) }
    finally { setPending(false) }
  }
  function chooseServer(item?: Server) {
    setServer(item ? String(item.id) : '')
    setHostname(item?.host || '')
    setAlias('')
    setActivate(false); setJobId(''); setError('')
    sessionStorage.removeItem('fleet-install-job')
  }
  return <><section className="group-form">
    <h2>{t('Deploy a group', 'Развернуть группу')}</h2>
    <fieldset disabled={busy} className="space-y-4">
      <div className="grid gap-4 md:grid-cols-2">
        <div><label>{t('Saved VPS', 'Сохранённый VPS')}<SearchableSelect value={server} onChange={nextValue =>
          chooseServer(servers.data?.find(s => String(s.id) === nextValue))
        }><option value="">{t('Select a server', 'Выберите сервер')}</option>
          {servers.data?.map(item => <option key={item.id} value={item.id} data-hint={item.host}>{item.name}</option>)}</SearchableSelect></label>
          <button type="button" className="mt-2" onClick={() => setAdding(true)}>{t('Add server', 'Добавить сервер')}</button></div>
        {server && <div aria-live="polite">
          {hostKey.isFetching ? <p>{t('Checking SSH host key…', 'Получаем SSH-ключ сервера…')}</p>
            : hostKey.isError ? <><p role="alert">{t('Could not read the SSH host key.', 'Не удалось получить SSH-ключ.')}</p>
              <button onClick={() => void hostKey.refetch()}>{t('Retry', 'Повторить')}</button></>
            : observed && <>
              <p>{observed.status === 'trusted' ? t('SSH host key verified', 'SSH-ключ проверен')
                : observed.status === 'new' ? t('First SSH connection', 'Первое SSH-подключение')
                : t('SSH host key changed. Connection blocked.', 'SSH-ключ изменился. Подключение заблокировано.')}</p>
              <p>{observed.host}:{observed.port} · {observed.algorithm}</p><code>{fingerprint}</code>
              {observed.status === 'new' && <><p>{t('Verify the fingerprint in the VPS console before trusting this key.', 'Сверьте отпечаток в консоли VPS у хостера перед подтверждением.')}</p>
                <button onClick={async () => {
                  setPending(true); setError('')
                  try {
                    await http.post(`/fleet/relays/${server}/host-key`, { host: observed.host, port: observed.port, fingerprint })
                    await hostKey.refetch()
                  } catch { setError(t('Could not confirm the SSH key.', 'Не удалось подтвердить SSH-ключ.')); await hostKey.refetch() }
                  finally { setPending(false) }
                }}>{t('Trust this key', 'Доверять этому ключу')}</button></>}
            </>}
        </div>}
      </div>
      {observed && observed.status !== 'trusted' && <details><summary>{t('Verify the fingerprint', 'Как сверить отпечаток')}</summary>
        <p>{t('In the hosting console, compare the matching key from this list.', 'В консоли хостера сравните показанный отпечаток с ключом соответствующего типа.')}</p>
        <code>for k in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "$k" -E sha256; done</code>
      </details>}
      {servers.isError && <p role="alert">{t('Server list unavailable.', 'Список серверов недоступен.')}</p>}
      <button disabled={!valid} onClick={() => start('inspect')}>{t('Inspect server', 'Проверить сервер')}</button>
      {job.data && <div role="status" className="space-y-2 rounded-lg border border-gray-700 p-3 text-sm">
        <div className="flex flex-wrap items-center gap-2"><strong>{operation}{job.data.target_name && ' · ' + job.data.target_name}</strong>
          <span className={'rounded px-2 py-0.5 text-xs ' + (job.data.status === 'succeeded' ? 'bg-green-500/10 text-green-500' :
            job.data.status === 'failed' ? 'bg-red-500/10 text-red-500' : 'bg-gray-800 text-gray-300')}>{outcome}</span></div>
        {inspection && job.data.status === 'succeeded' && <p>{inspected
          ? t('Server available. Name the first box and review the panel address.', 'Сервер свободен. Укажите имя первой коробки и проверьте адрес панели.')
          : checked && state === 'present'
            ? t('This VPS already contains a group or its installation data. Choose another VPS or go back and select Join a group.', 'На этом VPS уже есть группа или данные её установки. Выберите другой VPS или вернитесь назад и нажмите «Присоединиться к группе».')
            : t('Select the VPS and run Inspect server again to check that it is available.', 'Выберите VPS и снова нажмите «Проверить сервер», чтобы проверить, свободен ли он.')}</p>}
        {job.data.error && <p role="alert">{job.data.error}</p>}
        {job.data.status === 'running'
          ? <LiveRelayLog key={jobId} jobId={jobId} />
          : job.data.log_tail && <details open={job.data.status === 'failed'}><summary>{t('Task log', 'Журнал задачи')}</summary>
            <LogPanel frames={[]} fallbackTail={job.data.log_tail} /></details>}
      </div>}
      {inspected && <>
        <div className="grid gap-4 md:grid-cols-2">
          <div><label>{t('Group name', 'Название группы')}<input maxLength={60} value={alias} placeholder={selected?.name} onChange={event => setAlias(event.target.value)} /></label>
            <p>{t('Shown in this browser. Defaults to the VPS name.', 'Сохранится в этом браузере. По умолчанию используется название VPS.')}</p></div>
          <div><label>{t('Administrator box ID', 'Имя основной коробки')}<input aria-describedby="group-owner-tip" value={owner} placeholder="office" onChange={e => setOwner(e.target.value.trim())} /></label>
            <p id="group-owner-tip">{t('The first part of this box’s panel name. Use lowercase letters, digits or an internal hyphen, e.g. office.', 'Первая часть адреса панели этой коробки. Например, office или mini-pc. Подойдут строчные латинские буквы, цифры и дефис внутри имени.')}</p></div>
        </div>
        <div className="space-y-2 rounded-lg border border-gray-800 p-3">
          <p>{t('Panel address after deployment', 'Адрес панели после установки')}</p><code>{`https://${panelName}:${panel || '19443'}/`}</code>
          <p>{t('Allow these ports at your hosting provider', 'Откройте порты у хостера')} · TCP {https}, {panel} · UDP {wg}</p>
        </div>
        {(!hostname || !zone || conflict) && <p role="alert">{conflict ? t('This DNS zone overlaps another group. Choose another in Advanced settings.', 'DNS-зона пересекается с другой группой. Измените её в дополнительных настройках.')
          : t('Check the host and DNS zone in Advanced settings.', 'Укажите адрес и DNS-зону в дополнительных настройках.')}</p>}
        <details className="space-y-4"><summary>{t('Advanced settings', 'Дополнительные настройки')}</summary>
        <div className="grid gap-4 md:grid-cols-2">
          <div><label>{t('Controller host', 'Адрес контроллера')}<input aria-describedby="group-host-tip" value={hostname} onChange={e => setHostname(e.target.value.trim())} /></label>
            <p id="group-host-tip">{t('Public IP or hostname the boxes use to reach the VPS. Enter the host only.', 'Публичный IP или доменное имя VPS, к которому подключатся коробки. Введите только адрес, без https:// и порта.')}</p></div>
          <div><label>{t('Panel DNS zone', 'DNS-зона панелей')}<input aria-describedby="group-zone-tip" value={zone} placeholder="panels.home.arpa" onChange={e => setZone(e.target.value.trim())} /></label>
            <p id="group-zone-tip">{t('Shared suffix for panel names. For a local test enter panels.home.arpa. For your own domain use a subdomain such as panels.example.com. Omit the wildcard.', 'Общая часть имён панелей. Для теста введите panels.home.arpa. Для своего домена укажите поддомен, например panels.example.com. Звёздочку в поле вводить не нужно.')}</p></div>
          <div><label>{t('Overlay subnet', 'Подсеть WireGuard')}<input aria-describedby="group-subnet-tip" value={subnet} onChange={e => setSubnet(e.target.value)} /></label>
            <p id="group-subnet-tip">{t('Private /24 network for tunnel addresses. Keep 10.77.0.0/24 if it is free on your LANs and VPNs.', 'Внутренняя сеть /24 для туннеля. Оставьте 10.77.0.0/24, если эта подсеть свободна в ваших локальных сетях и VPN.')}</p></div>
        </div>
        <div className="rounded-lg border border-gray-800 p-3 space-y-2">
          <p>{t('This box configures its DNS for the whole group. Joining boxes do the same. Phones using PiTun for DNS can open the panel by name.', 'Эта коробка настроит свой DNS для всей группы. Остальные сделают это при вступлении. На телефоне, который использует DNS PiTun, панель откроется по имени.')}</p>
          <details><summary>{t('For devices using another DNS server', 'Если устройство использует другой DNS')}</summary>
            <p>{t('For a test on Windows, add one line per box to the hosts file on the browser computer.', 'Для теста в Windows добавьте по строке на коробку в файл hosts на компьютере с браузером.')}</p>
            <code>{'C:\\Windows\\System32\\drivers\\etc\\hosts'}</code>
            <code>{vpsIp || t('<public VPS IP>', '<публичный IP VPS>')} {panelName}</code>
            <p>{t('With your own DNS zone, create a wildcard A record pointing to the public IPv4 address of the VPS.', 'Если управляете DNS этой зоны, создайте A-запись для всех коробок и укажите публичный IPv4 вашего VPS.')}</p>
            <code>*.{panelZone} A {vpsIp || t('<public VPS IP>', '<публичный IP VPS>')}</code>
          </details>
        </div>
        <p>{t('Allow these inbound ports in the hosting firewall. HTTPS/WSS connects the boxes to the controller and carries backup traffic. WireGuard is the primary tunnel. Panel TLS is the browser entry point.', 'Разрешите эти входящие порты у хостера. HTTPS/WSS (TCP) нужен для связи коробок с контроллером и резервного туннеля. WireGuard (UDP) — основной туннель. Panel TLS (TCP) — порт для браузера.')}</p>
        <div className="grid gap-3 sm:grid-cols-3">
          {([['HTTPS / WSS', https, setHttps], ['WireGuard · UDP', wg, setWg], ['Panel TLS', panel, setPanel]] as const).map(([label, value, set]) =>
            <label key={label}>{label}<input type="number" min={1024} max={65535} value={value} onChange={e => set(e.target.value)} /></label>)}
        </div>
        <label className="flex items-center gap-2"><input type="checkbox" checked={activate} onChange={e => setActivate(e.target.checked)} />
          {t('Enable UFW if inactive', 'Включить UFW, если он выключен')}</label>
        <p>{t('If UFW is already active, leave this unchecked. Before enabling it, check the allow rules for other VPS services.', 'Если UFW уже работает, оставьте флажок пустым. Перед включением UFW проверьте разрешающие правила для других сервисов VPS.')}</p>
        </details>
        <button className="group-primary" disabled={!hostname || !zone || conflict || !owner} onClick={() => start('deploy-group')}>{t('Deploy group', 'Развернуть группу')}</button>
      </>}
    </fieldset>
    {(error || job.isError) && <p role="alert">{error || t('Task status unavailable.', 'Статус задачи недоступен.')}</p>}
  </section>
    {adding && <ServerForm onClose={() => setAdding(false)} onSubmit={async data => {
      const item = await createServer.mutateAsync(data as ServerCreate)
      cache.setQueryData<Server[]>(['servers'], rows => rows?.some(row => row.id === item.id) ? rows : [...(rows || []), item])
      chooseServer(item)
    }} />}
  </>
}

function LiveRelayLog({ jobId }: { jobId: string }) {
  const t = useT()
  const { frames, error, done } = useServerTaskStream(jobId)
  return <section className="rounded-lg border border-gray-800 bg-gray-950">
    <h3 className="px-3 pt-2">{t('Live console', 'Консоль установки')}</h3>
    <LogPanel frames={frames} fallbackTail={null} />
    {(error || done === 'unknown') && <p className="px-3 pb-2">{t('Console disconnected. Reload to reconnect.', 'Связь с консолью прервана. Обновите страницу для подключения.')}</p>}
  </section>
}
