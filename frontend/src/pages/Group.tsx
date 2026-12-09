import { SearchableSelect } from '@/components/SearchableSelect'
import { useCallback, useRef, useState } from 'react'
import { useQueries, useQuery } from '@tanstack/react-query'
import { ArrowLeft, ChevronRight, FileInput, KeyRound, Network, Plus, Server, Workflow } from 'lucide-react'
import { isAxiosError } from 'axios'
import { http } from '@/api/client'
import { BrowserPermissions } from '@/components/BrowserPermissions'
import { GroupMembers } from '@/components/GroupMembers'
import { GroupServer } from '@/components/GroupServer'
import { RelayPreparation } from '@/components/RelayPreparation'
import { useT } from '@/hooks/useT'
import { previewInvitation } from '@/lib/groupInvitation'
import { groupName, nameGroup, overviewQuery, type Membership, type Overview } from '@/lib/groupOverview'

type Step = 'server' | 'devices' | 'access'
type Setup = 'new' | 'create' | 'join'
type Invitation = ReturnType<typeof previewInvitation> & { enrollment_id: string; enrollment_token: string; controller_ca?: string; panel_zone?: string }

export function Group() {
  const t = useT()
  const status = useQuery({ queryKey: ['fleet', 'status'], retry: false, refetchOnMount: 'always', queryFn: async () =>
    (await http.get<{ enabled: boolean; groups?: Membership[] }>('/fleet/status')).data })
  const groups = status.data?.groups || []
  const enrolled = groups.filter(g => g.enrolled)
  const [selected, setSelected] = useState(() => localStorage.getItem('fleet-selected') || '')
  const active = enrolled.find(g => g.controller === selected) || enrolled[0]
  const [setup, setSetup] = useState<Setup | undefined>(() => sessionStorage.getItem('fleet-install-job') ? 'create' : undefined)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [names, setNames] = useState<Record<string, string>>({})
  const views = useQueries({ queries: enrolled.map(g => overviewQuery(g.controller, g === active)) })
  const view = views[enrolled.indexOf(active)]
  const rename = useCallback((controller: string, value: string) => {
    nameGroup(controller, value)
    setNames(previous => ({ ...previous, [controller]: groupName(controller) }))
  }, [])
  const select = useCallback((controller: string) => {
    localStorage.setItem('fleet-selected', controller)
    setSelected(controller); setSetup(undefined); setError('')
  }, [])
  const deployed = useCallback((controller: string, name?: string) => {
    if (name) rename(controller, name)
    select(controller)
    void status.refetch()
  }, [rename, select, status.refetch])

  async function begin(choice: 'create' | 'join') {
    setBusy(true); setError('')
    try {
      if (!status.data?.enabled) {
        await http.post('/fleet/enable')
        await status.refetch({ throwOnError: true })
      }
      setSetup(choice)
    } catch { setError(t('Could not enable groups.', 'Не удалось включить управление группами.')) }
    finally { setBusy(false) }
  }
  const options = [
    { id: 'create', icon: Server, title: t('Create a group', 'Создать группу'),
      hint: t('Set up your VPS. This box will be its first administrator.', 'Настройте свой VPS. Эта коробка станет первым администратором группы.') },
    { id: 'join', icon: FileInput, title: t('Join a group', 'Присоединиться к группе'),
      hint: t('Open the invitation file from a group administrator.', 'Загрузите файл приглашения от администратора группы.') },
  ] as const
  const wizard = setup || !active
  return <section className="space-y-5 p-4 sm:p-6">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="flex items-center gap-2 text-xl font-bold text-gray-100"><Workflow className="h-5 w-5 text-brand-400" />PiTun's Group</h1>
      {active && !wizard && <div className="flex max-w-full items-center gap-2">
        <SearchableSelect aria-label={t('Group controller', 'Выбор группы')} className="min-w-0 max-w-xs rounded-lg border border-gray-700 bg-gray-900 p-2 text-sm text-gray-100"
          value={active.controller} onChange={select}>
          {enrolled.map((g, index) => {
            const role = views[index].isError ? undefined : views[index].data?.role
            const name = names[g.controller] || groupName(g.controller)
            const host = new URL(g.controller).host
            return <option key={g.controller} value={g.controller} data-hint={name !== host ? host : undefined}>{name}
              {role ? ' · ' + (role === 'admin' ? t('Administrator', 'Администратор') : t('Member', 'Участник')) : ''}
            </option>
          })}
        </SearchableSelect>
        <button className="fleet-button shrink-0" onClick={() => setSetup('new')}><Plus size={16} />{t('Group', 'Группа')}</button>
      </div>}
    </header>
    {status.isLoading && <p role="status">{t('Checking groups…', 'Загрузка групп…')}</p>}
    {status.isError && <div className="group-form"><p role="alert">{isAxiosError(status.error) && status.error.response?.status === 403
      ? t('Open the local PiTun panel to manage groups. Remote panel access is limited.', 'Управление группами доступно из локальной панели PiTun. Откройте её в сети коробки.')
      : t('Could not load groups.', 'Не удалось загрузить группы.')}</p>
      <button onClick={() => void status.refetch()}>{t('Retry', 'Повторить')}</button></div>}
    {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
    {status.data && !status.isError && wizard && <>
      {(active || setup === 'join' || setup === 'create') && <button className="inline-flex items-center gap-2 text-sm text-brand-500" disabled={busy}
        onClick={() => {
          if (setup === 'create') sessionStorage.removeItem('fleet-install-job')
          setSetup(setup === 'new' ? undefined : 'new'); setError('')
        }}>
        <ArrowLeft size={16} />{setup === 'new' ? t('Back to group', 'Вернуться в группу') : t('Back', 'Назад')}</button>}
      {setup === 'join' ? <JoinGroup groups={groups} onJoined={deployed} onBusy={setBusy} refresh={status.refetch} />
        : setup === 'create' ? <RelayPreparation onDeployed={deployed} onBusy={setBusy}
          usedZones={enrolled.map(g => g.dns_zone || (g.panel_url ? new URL(g.panel_url).hostname.split('.').slice(1).join('.') : ''))} />
        : <div className="max-w-4xl space-y-4">
          <p className="text-sm text-gray-400">{active
            ? t('This box can have a different role in each group.', 'У этой коробки могут быть разные роли в каждой группе. Действующие подключения сохранятся.')
            : t('Open your PiTun panels from a computer or phone. Choose how to connect this box.', 'Открывайте панели PiTun с компьютера или телефона. Выберите, как подключить эту коробку.')}</p>
          <div className="grid gap-4 md:grid-cols-2">{options.map(({ id, icon: Icon, title, hint }) =>
            <button key={id} disabled={busy} onClick={() => begin(id)} className="flex items-start gap-4 rounded-xl border border-gray-800 bg-surface-raised p-5 text-left hover:border-brand-500 disabled:opacity-50">
              <Icon size={22} className="shrink-0 text-brand-500" /><span className="space-y-1"><strong className="block text-gray-100">{title}</strong>
                <span className="block text-sm text-gray-400">{hint}</span></span><ChevronRight size={18} className="ml-auto shrink-0 text-gray-500" />
            </button>)}</div>
          {!status.data.enabled && <p className="text-xs text-gray-500">{t('Selecting an option enables groups on this box.', 'При выборе действия управление группами на этой коробке включится автоматически.')}</p>}
        </div>}
    </>}
    {active && view && <div hidden={!!wizard || status.isError}>
      <GroupWorkspace key={active.controller} active={active} overview={view.isError ? undefined : view.data}
        failed={view.isError} denied={isAxiosError(view.error) && view.error.response?.status === 403}
        refreshing={view.isFetching} refresh={async () => { await Promise.all([view.refetch(), status.refetch()]) }}
        rename={value => rename(active.controller, value)} />
    </div>}
  </section>
}

function JoinGroup({ groups, onJoined, onBusy, refresh }: {
  groups: Membership[]; onJoined: (group: string) => void; onBusy: (busy: boolean) => void; refresh: () => Promise<unknown>
}) {
  const t = useT()
  const [file, setFile] = useState<Invitation>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const generation = useRef(0)
  const origin = file ? 'https://' + file.controller : ''
  const invited = groups.find(item => item.controller === origin)

  async function inspect(upload?: File) {
    const current = ++generation.current
    setFile(undefined); setError('')
    if (!upload) return
    try {
      if (upload.size > 65536) throw new Error(t('Invitation exceeds 64 KiB.', 'Размер приглашения превышает 64 КиБ.'))
      const raw = await upload.text()
      const preview = previewInvitation(raw)
      const { enrollment_id, enrollment_token, controller_ca, panel_zone } = JSON.parse(raw)
      if (current === generation.current) setFile({ ...preview, enrollment_id, enrollment_token, controller_ca, panel_zone })
    } catch (reason) {
      if (current === generation.current) setError(reason instanceof Error && reason.message.includes('expired')
        ? t('This invitation has expired.', 'Срок приглашения истёк. Попросите администратора создать новое.')
        : upload.size > 65536 ? t('Invitation exceeds 64 KiB.', 'Размер приглашения превышает 64 КиБ.')
        : t('Invalid group invitation.', 'Не удалось прочитать приглашение. Выберите JSON-файл, который вам передал администратор.'))
    }
  }
  async function join() {
    if (!file || busy || invited?.enrolled) return
    setBusy(true); onBusy(true); setError('')
    try {
      if (!invited) await http.post('/fleet/controllers', { origin })
      const { data } = await http.post('/fleet/enrollment/complete', { controller: origin, device_id: file.deviceId,
        enrollment_id: file.enrollment_id, enrollment_token: file.enrollment_token, controller_ca: file.controller_ca, panel_zone: file.panel_zone })
      if (file.controller_ca && !data.connected) await http.post('/fleet/connection', { origin })
      onJoined(origin)
    } catch (reason) {
      await refresh()
      setError(isAxiosError(reason) && reason.response?.status === 409 ? reason.response.data.detail
        : t('Could not connect. Check the invitation and controller. If registered, retry from the box settings.',
          'Не удалось подключиться. Проверьте приглашение и контроллер. Если коробка уже зарегистрирована, повторите подключение в её настройках.'))
    } finally { setBusy(false); onBusy(false) }
  }
  return <section className="group-form max-w-2xl">
    <h2>{t('Join a group', 'Присоединиться к группе')}</h2>
    <p>{t('Use an invitation from a trusted administrator. Check the server and box name before joining.',
      'Выберите файл от администратора, которому доверяете. Перед подключением проверьте адрес сервера и имя коробки.')}</p>
        <label>{t('Invitation file', 'Файл приглашения')}<input disabled={busy} type="file" accept=".json,application/json" onChange={e => {
          void inspect(e.target.files?.[0]); e.target.value = ''
        }} /></label>
        {file && <div className="rounded-lg bg-gray-900 p-3 text-sm text-gray-300"><strong>{file.name}</strong> · {file.role === 'admin' ? t('Administrator', 'Администратор') : t('Member', 'Участник')}<p>{origin} · {file.address}</p>
          {file.panel_zone && <p>{t('Local DNS zone', 'Зона локального DNS')}: {file.panel_zone}</p>}
          <p>{t('Expires', 'Действует до')} {new Date(file.expiry).toLocaleString()}</p></div>}
        {file && !invited?.enrolled && <button className="group-primary" disabled={busy} onClick={join}>
          {t('Trust controller and join', 'Доверять контроллеру и вступить')}</button>}
    {invited?.enrolled && <button onClick={() => onJoined(origin)}>{t('Already registered · Open group', 'Коробка уже зарегистрирована · Открыть группу')}</button>}
    {error && <p role="alert">{error}</p>}
  </section>
}

function GroupWorkspace({ active, overview, failed, denied, refreshing, refresh, rename }: {
  active: Membership; overview?: Overview; failed: boolean; denied: boolean; refreshing: boolean
  refresh: () => Promise<void>; rename: (name: string) => void
}) {
  const t = useT()
  const admin = overview?.role === 'admin'
  const [choice, setChoice] = useState<Step>('devices')
  const [diagnosing, setDiagnosing] = useState<string>()
  const [grant, setGrant] = useState<{ device?: string }>()
  const [accessVisited, setAccessVisited] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const step = admin || choice === 'server' ? choice : 'devices'
  const group = active.controller
  const tabs = [
    { id: 'devices', label: t('Boxes', 'Коробки'), icon: Network },
    { id: 'access', label: t('Access', 'Доступ'), icon: KeyRound },
    { id: 'server', label: t('Server', 'Сервер'), icon: Server },
  ] as const
  function navigate(tab: Step) {
    setDiagnosing(undefined)
    setChoice(tab); setError(''); setNotice('')
    if (tab === 'access') setAccessVisited(true)
  }
  async function boxAction(ca: boolean) {
    if (!active) return
    setBusy(true); setError(''); setNotice('')
    try {
      if (ca) {
        const { data } = await http.get<{pem: string}>('/fleet/panel-ca', { params: { group: active.controller } })
        const link = document.createElement('a')
        link.href = 'data:application/x-pem-file;charset=utf-8,' + encodeURIComponent(data.pem)
        link.download = new URL(active.panel_url!).hostname + '-ca.crt'
        link.click()
      } else {
        await http.post('/fleet/connection', { origin: active.controller })
        await refresh()
        setNotice(t('Agent reconnected.', 'Агент переподключён.'))
      }
    } catch (reason) { setError(isAxiosError(reason) && reason.response?.status === 409 ? reason.response.data.detail : t('Box operation failed.', 'Не удалось выполнить операцию на коробке.')) }
    finally { setBusy(false) }
  }
  if (!overview && !failed) return <p role="status" className="text-sm text-gray-400">{t('Contacting the controller…', 'Проверяем связь с контроллером…')}</p>
  const downloadCA = active.panel_url ? () => void boxAction(true) : undefined
  return <div className="space-y-5">
    {admin && <nav aria-label={t('Group management', 'Управление группой')} className="flex gap-3 border-b border-gray-800 sm:gap-6">
      {tabs.map(({ id, label, icon: Icon }) => <button key={id} aria-current={step === id ? 'page' : undefined}
        onClick={() => navigate(id)} className={'-mb-px flex items-center gap-1.5 border-b-2 px-1 pb-3 pt-1 text-sm font-medium ' +
        (step === id ? 'border-brand-500 text-brand-500' : 'border-transparent text-gray-400 hover:text-gray-100')}>
        <Icon size={16} />{label}</button>)}
    </nav>}
    {error && <p className="text-sm text-red-500" role="alert">{error}</p>}
    {notice && <p className="text-sm text-green-500" role="status">{notice}</p>}
    {failed && <p role="alert" className="rounded-lg border border-red-500/30 p-3 text-sm text-red-500">{denied
      ? t('The controller refused this box. Ask an administrator to check its registration.', 'Контроллер отклонил запрос этой коробки. Попросите администратора проверить регистрацию.')
      : t('Controller unavailable. Check the server address and network.', 'Нет связи с контроллером. Проверьте адрес сервера и подключение к сети.')}</p>}
    {overview && step === 'devices' && <GroupMembers group={group} active={active} overview={overview} refresh={refresh}
      downloadCA={downloadCA} onCheck={device => { navigate('server'); setDiagnosing(device); void refresh() }}
      onGrant={device => { setGrant({ device }); navigate('access') }} />}
    {accessVisited && (admin || (failed && !denied)) && <div hidden={!admin || step !== 'access'}>
      <BrowserPermissions group={group} grant={grant} visible={admin && step === 'access'}
        localPanel={active.panel_url && downloadCA ? { url: active.panel_url, downloadCA } : undefined} />
    </div>}
    {(step === 'server' || failed) && <GroupServer active={active} overview={overview} refresh={refresh} refreshing={refreshing}
      rename={rename} busy={busy} reconnect={() => void boxAction(false)} downloadCA={downloadCA} diagnosing={diagnosing}
      goBack={!admin && !failed ? () => navigate('devices') : undefined} />}
  </div>
}
