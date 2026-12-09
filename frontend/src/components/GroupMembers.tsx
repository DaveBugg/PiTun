import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { Box, ExternalLink, KeyRound, Plus, Settings2, Smartphone } from 'lucide-react'
import { useT } from '@/hooks/useT'
import { http } from '@/api/client'
import { useConfirm } from './ConfirmModal'
import { PanelCertificateHelp } from './PanelCertificateHelp'
import type { Member, Membership, Overview, Transport } from '@/lib/groupOverview'

export function TransportBadge({ transport }: { transport?: Transport }) {
  const t = useT()
  const online = transport === 'wireguard' || transport === 'wss'
  return <div className="space-y-0.5 text-xs">
    <span className={'flex items-center gap-1.5 font-medium ' + (transport === 'wireguard' ? 'text-green-500' : transport === 'wss' ? 'text-amber-500' : 'text-gray-400')}>
      <span className="h-2 w-2 rounded-full bg-current" />{online ? t('Online', 'В сети') : transport === 'offline' ? t('Offline', 'Нет связи') : t('Unknown', 'Нет данных')}
    </span>
    {online && <span className="block text-gray-400">{transport === 'wireguard' ? 'WireGuard' : t('WSS · backup', 'WSS · резерв')}</span>}
  </div>
}

export function GroupMembers({ group, active, overview, refresh, onCheck, onGrant, downloadCA }: {
  group: string; active: Membership; overview: Overview; refresh: () => Promise<void>
  onCheck: (device?: string) => void; onGrant: (device?: string) => void; downloadCA?: () => void
}) {
  const t = useT()
  const confirm = useConfirm()
  const cache = useQueryClient()
  const scope = '?group=' + encodeURIComponent(group)
  const managed = active.managed
  const admin = overview.role === 'admin'
  const own = overview.device_id || active.device_id
  const members = overview.members
  const [expanded, setExpanded] = useState('')
  const [inviting, setInviting] = useState(false)
  const [sent, setSent] = useState('')
  const [device, setDevice] = useState('')
  const [address, setAddress] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const adminCount = members.filter(member => member.role === 'admin').length
  async function change(member: Member) {
    const role = member.role === 'admin' ? 'user' : 'admin'
    if (role === 'user' && adminCount === 1) return
    const action = role === 'admin' ? t('Make admin', 'Назначить администратором') : t('Remove admin role', 'Снять права администратора')
    if (!await confirm({ title: action, body: t(`Box: ${member.device_id}. Group: ${group}`, `Коробка: ${member.device_id}. Группа: ${group}`),
      confirmLabel: action, cancelLabel: t('Cancel', 'Отмена'), danger: role === 'user' })) return
    setBusy(true)
    setError('')
    try {
      await http.put('/fleet/members/' + encodeURIComponent(member.device_id) + scope, { role })
      await Promise.all([refresh(), cache.invalidateQueries({ queryKey: ['fleet', 'browsers', group] })])
    } catch (reason) {
      setError(isAxiosError(reason) && reason.response?.status === 409
        ? t('Assign a second administrator before removing this one.', 'Сначала назначьте другого администратора.')
        : t('Could not change the group role.', 'Не удалось изменить роль в группе.'))
      await refresh()
    } finally { setBusy(false) }
  }
  async function invite() {
    setBusy(true)
    setError('')
    try {
      const result = await http.post('/fleet/members/invitations' + scope,
        { device_id: device, wg_address: address || undefined, role: 'user' })
      const url = URL.createObjectURL(new Blob([JSON.stringify(result.data)], { type: 'application/json' }))
      const link = document.createElement('a')
      link.href = url
      link.download = device + '-invitation.json'
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      setSent(device)
      setInviting(false)
      await refresh()
      setDevice('')
      setAddress('')
    } catch { setError(t('Could not issue the invitation. Check the device ID and WireGuard address.', 'Не удалось выдать приглашение. Проверьте имя коробки и доступность адреса WireGuard.')) }
    finally { setBusy(false) }
  }

  const online = members.filter(m => m.transport === 'wireguard' || m.transport === 'wss').length
  const known = members.length > 0 && members.every(m => m.transport)
  const valid = (managed ? /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/ : /^[A-Za-z0-9_-]{1,64}$/).test(device)
  return <section className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><h2 className="font-semibold text-gray-100">{admin ? t('Group boxes', 'Коробки группы') : t('My box', 'Моя коробка')}</h2>
        <p className="mt-1 text-sm text-gray-400">{known ? t(`${online} of ${members.length} online`, `${online} из ${members.length} в сети`)
          : overview.legacy ? t('This controller does not report connection status.', 'Эта версия контроллера не передаёт состояние связи.') : group}</p></div>
      {admin && <button className="fleet-button fleet-accent" aria-expanded={inviting} disabled={busy}
        onClick={() => { setInviting(!inviting); setSent(''); setError('') }}>
        {!inviting && <Plus size={16} />}{inviting ? t('Cancel', 'Отмена') : t('Invite a box', 'Пригласить коробку')}</button>}
    </div>
    {admin && inviting && <fieldset className="group-form" disabled={busy}>
      <p>{t('Download the invitation and transfer it privately. On the new box, open PiTun’s Group → Join a group and select the file.',
        'Передайте файл владельцу новой коробки лично. На ней откройте PiTun’s Group → «Присоединиться к группе» и выберите этот файл.')}</p>
      <label>{t('Box name', 'Имя коробки')}<input value={device} placeholder="office" autoComplete="off"
        onChange={event => setDevice(event.target.value.trim())} /></label>
      {managed && <p>{t('Use lowercase Latin letters, numbers and internal hyphens. The new box joins as a member.',
        'Подойдут строчные латинские буквы, цифры и дефис внутри имени. Новая коробка получит роль участника.')}</p>}
      <details open={!managed}><summary>{t('WireGuard address', 'Адрес WireGuard')}</summary>
        <label>{t('WireGuard address (/32)', 'Адрес WireGuard (/32)')}<input value={address}
          placeholder={managed ? t('Assign automatically', 'Назначить автоматически') : undefined}
          onChange={event => setAddress(event.target.value.trim())} /></label></details>
      <button disabled={!valid || !(managed && !address || address.endsWith('/32'))}
        className="group-primary" onClick={invite}>{t('Create invitation file', 'Создать файл-приглашение')}</button>
    </fieldset>}
    {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
    {admin && sent && !members.some(m => m.device_id === sent) && <p role="status" className="text-sm text-brand-500">
      {t(`Invitation created for ${sent}. Open the file on the new box.`, `Приглашение для ${sent} создано. Откройте файл на новой коробке.`)}</p>}
    <div className="divide-y divide-gray-800 rounded-xl border border-gray-800 bg-surface-raised">
      {members.map(member => {
        const id = member.device_id
        const local = own === id || !!active.panel_url && active.panel_url === member.panel_url
        const last = member.role === 'admin' && adminCount === 1
        const panel = local && active.panel_url || member.panel_url
        const open = expanded === id
        return <article key={id} className="p-4 sm:px-5">
          <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 sm:grid-cols-[minmax(0,1fr)_9rem_auto]">
            <div className="flex min-w-0 items-center gap-3">
              <span className="hidden rounded-lg bg-brand-500/10 p-2.5 text-brand-500 min-[400px]:block"><Box size={19} /></span>
              <div className="min-w-0"><h3 className="break-all text-sm font-semibold text-gray-100">{id}</h3>
                <p className="mt-1 text-xs text-gray-400">{local && t('This box · ', 'Эта коробка · ')}
                  {member.role === 'admin' ? t('Administrator', 'Администратор') : t('Member', 'Участник')}</p></div>
            </div>
            <TransportBadge transport={member.transport} />
            <div className="col-span-2 flex gap-2 sm:col-span-1">
              {panel?.startsWith('https://') && member.transport !== 'offline'
                ? <a href={panel} target="_blank" rel="noreferrer" className="fleet-button min-w-28 flex-1"><ExternalLink size={15} />{t('Open', 'Открыть')}</a>
                : <button className="fleet-button min-w-28 flex-1" onClick={() => onCheck(id)}>{t('Check', 'Проверить')}</button>}
              <button className="fleet-button" aria-label={t('Settings for ', 'Настройки коробки ') + id} aria-expanded={open}
                onClick={() => setExpanded(open ? '' : id)}><Settings2 size={16} /></button>
            </div>
          </div>
          {open && <div className="mt-4 space-y-3 border-t border-gray-800 pt-4 text-sm">
            {panel && <p className="break-all text-gray-400">{panel}</p>}
            <div className="flex flex-wrap gap-2">
              <button className="fleet-button" onClick={() => onCheck(id)}>{t('Connection diagnostics', 'Диагностика подключения')}</button>
              {local && downloadCA && <button className="fleet-button" onClick={downloadCA}>{t('Download panel CA', 'Скачать CA панели')}</button>}
              {admin && <><button className="fleet-button" onClick={() => onGrant(id)}>{t('Grant access', 'Выдать доступ')}</button>
                <button className="fleet-button" disabled={busy || last} onClick={() => change(member)}>{member.role === 'admin'
                  ? t('Remove admin role', 'Снять права администратора') : t('Make admin', 'Назначить администратором')}</button></>}
            </div>
            {admin && last && <p className="text-xs text-gray-400">{t('Assign another administrator first.', 'Это последний администратор. Сначала назначьте другого.')}</p>}
            {local && panel && <PanelCertificateHelp />}
          </div>}
        </article>
      })}
      {admin && overview.pending?.map((row, i) => <div key={row.device_id + i} className="flex flex-wrap justify-between gap-2 p-4 text-sm">
        <strong className="break-all text-gray-200">{row.device_id}</strong>
        <span className="text-gray-400">{t('Waiting for connection · valid until ', 'Ожидает подключения · приглашение до ')}
          {new Date(row.expires_at * 1000).toLocaleString(t('en-US', 'ru-RU'))}</span>
      </div>)}
    </div>
    {admin ? <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-gray-800 px-4 py-4">
      <div className="flex items-center gap-3"><Smartphone size={20} className="shrink-0 text-brand-500" />
        <div><h3 className="text-sm font-semibold text-gray-100">{overview.has_browsers === false
          ? t('Set up your first browser', 'Подключите первый браузер') : t('Open a panel from your phone', 'Открыть панель с телефона')}</h3>
          <p className="mt-1 text-sm text-gray-400">{t('Choose which boxes this device can open.', 'Выберите, какие коробки будут доступны устройству.')}</p></div></div>
      <button className="fleet-button" onClick={() => onGrant(members.length === 1 ? members[0].device_id : undefined)}>
        <KeyRound size={16} />{t('Grant access', 'Выдать доступ')}</button>
    </div> : <div className="group-form">
      <h2>{t('Access from another device', 'Доступ с другого устройства')}</h2>
      <p>{t('Ask your administrator for an access file and its password. Install this panel’s CA on the device as well.',
        'Попросите у администратора файл доступа и пароль. На устройстве также установите сертификат доверия этой панели.')}</p>
      {downloadCA && <button onClick={downloadCA}>{t('Download panel CA', 'Скачать CA панели')}</button>}
      <button onClick={() => onCheck(own)}>{t('Connection diagnostics', 'Диагностика подключения')}</button>
      <PanelCertificateHelp />
    </div>}
  </section>
}
