import { ChoiceFilter } from '@/components/ChoiceFilter'
import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { MonitorSmartphone, Plus } from 'lucide-react'
import { isAxiosError } from 'axios'
import { useT } from '@/hooks/useT'
import { http } from '@/api/client'
import { useConfirm } from './ConfirmModal'
import { PanelCertificateHelp } from './PanelCertificateHelp'
import { browserCredential } from '@/lib/browserCredential'

interface BrowserEntry {
  id: string
  label: string
  devices: string[]
  revoked: boolean
  revision: number
  certificate: string
  expires_at: string
}

function DeviceChoices({ devices, selected, change }: {
  devices: string[]; selected: string[]; change: (ids: string[]) => void
}) {
  const t = useT()
  return <fieldset className="space-y-1"><legend>{t('Allowed boxes', 'Доступные коробки')}</legend>
    {devices.length === 0 && <p>{t('No registered boxes available.', 'Нет зарегистрированных коробок.')}</p>}
    <ChoiceFilter items={devices} text={id => id} label={t('Find a box', 'Поиск по коробкам')}>
      {visible => (
        visible.map(id => <label key={id} className="flex items-center gap-2">
          <input type="checkbox" checked={selected.includes(id)}
            onChange={event => change(event.target.checked ? [...selected, id] : selected.filter(item => item !== id))} />
          {id}
        </label>)
      )}
    </ChoiceFilter>
  </fieldset>
}

function CertificateRow({ row, devices, refresh, group }: {
  group?: string; row: BrowserEntry; devices: string[]; refresh: () => Promise<unknown>
}) {
  const t = useT()
  const [selected, setSelected] = useState(row.devices)
  const [editing, setEditing] = useState(false)
  const confirm = useConfirm()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function save(revoke: boolean) {
    if (revoke && !await confirm({ title: t(`Revoke the browser certificate for ${row.label}?`, `Отозвать сертификат браузера «${row.label}»?`),
      confirmLabel: t('Revoke', 'Отозвать'), cancelLabel: t('Cancel', 'Отмена'), danger: true })) return
    setBusy(true)
    setError('')
    try {
      const path = '/fleet/browsers/' + row.id + (group ? '?group=' + encodeURIComponent(group) : '')
      if (revoke) await http.delete(path)
      else await http.put(path, { devices: selected.filter(id => devices.includes(id)), revision: row.revision })
      await refresh()
      setEditing(false)
    } catch (reason) {
      if (isAxiosError(reason) && reason.response?.status === 409) {
        await refresh()
        setError(t('Permissions changed. Review the current selection.', 'Права уже изменились. Проверьте выбранные коробки.'))
      } else setError(t('Could not update browser access.', 'Не удалось обновить права браузера.'))
    }
    finally { setBusy(false) }
  }
  return <article className="space-y-3 border-t border-gray-800 pt-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex min-w-0 items-center gap-3"><MonitorSmartphone size={19} className="shrink-0 text-brand-500" />
        <div className="min-w-0"><h3 className="break-all font-semibold text-gray-100">{row.label}</h3>
          <p className="break-words">{row.devices.join(' · ') || t('No panels allowed', 'Нет разрешённых панелей')}</p></div></div>
      <div className="flex flex-wrap gap-2">
        <button disabled={busy} aria-expanded={editing} onClick={() => { setEditing(!editing); setSelected(row.devices) }}>
          {editing ? t('Cancel', 'Отмена') : t('Edit access', 'Изменить доступ')}</button>
        <button disabled={busy} onClick={() => save(true)}>{t('Revoke access', 'Отозвать доступ')}</button>
      </div>
    </div>
    <p>{t('Expires', 'Действует до')} <time dateTime={row.expires_at}>{new Date(row.expires_at).toLocaleDateString(t('en-US', 'ru-RU'), { day: 'numeric', month: 'long', year: 'numeric' })}</time></p>
    {editing && <fieldset disabled={busy} className="space-y-2">
      <DeviceChoices devices={devices} selected={selected} change={setSelected} />
      <div className="flex flex-wrap gap-4">
        <button onClick={() => save(false)}>{t('Save access', 'Сохранить доступ')}</button>
        <a className="inline-flex items-center rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 font-medium hover:bg-gray-700" download={`pitun-browser-${row.id}.crt`} href={'data:application/x-pem-file;charset=utf-8,' + encodeURIComponent(row.certificate)}>{t('Download public certificate (.crt)', 'Скачать открытый сертификат (.crt)')}</a>
      </div>
      <p>{t('The .crt contains only the public certificate. To sign in on a device, install the .p12 access file with its password.',
        'В файле .crt только открытый сертификат. Для входа установите на устройстве файл доступа .p12 с паролем.')}</p>
    </fieldset>}
    {error && <p role="alert">{error}</p>}
  </article>
}

export function BrowserPermissions({ group, localPanel, grant, visible = true }: {
  visible?: boolean
  grant?: { device?: string }
  group?: string
  localPanel?: { url: string; downloadCA: () => void }
} = {}) {
  const t = useT()
  const endpoint = '/fleet/browsers' + (group ? '?group=' + encodeURIComponent(group) : '')
  const cache = useQueryClient()
  const inventory = useQuery({ queryKey: ['fleet', 'browsers', group],
    queryFn: async () => (await http.get<{ devices: string[]; browsers: BrowserEntry[] }>(endpoint)).data,
    retry: false, enabled: visible, staleTime: 0, refetchOnMount: 'always' })
  async function refreshPermissions() {
    await Promise.all([inventory.refetch(), cache.invalidateQueries({ queryKey: ['fleet', 'overview', group] })])
  }
  const [creating, setCreating] = useState(!!grant)
  const [label, setLabel] = useState('')
  const [file, setFile] = useState<File>()
  const [selected, setSelected] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [generation, setGeneration] = useState(0)
  const [manual, setManual] = useState(false)
  const pending = useRef<ReturnType<typeof browserCredential> | undefined>(undefined)
  const [download, setDownload] = useState<{ id: string; url: string; password: string; label: string; devices: string[] }>()
  useEffect(() => {
    if (download && inventory.data?.browsers.some(row => row.id === download.id && row.revoked)) setDownload(undefined)
  }, [download, inventory.data])
  useEffect(() => {
    if (grant) {
      // An explicit grant starts a new device. Simply revisiting the tab preserves the draft.
      setLabel('')
      setFile(undefined)
      setManual(false)
      setError('')
      setGeneration(n => n + 1)
      setCreating(true)
      setSelected(grant.device ? [grant.device] : [])
    }
  }, [grant])
  useEffect(() => () => pending.current?.close(), [])
  useEffect(() => () => { if (download) URL.revokeObjectURL(download.url) }, [download])
  async function issue() {
    if (busy || (manual && !file)) return
    setBusy(true)
    setError('')
    try {
      let csr: string
      if (manual && file) {
        if (file.size > 4096) throw new Error()
        csr = await file.text()
      } else {
        pending.current ??= browserCredential()
        csr = await pending.current.request()
      }
      if (!csr.trim().startsWith('-----BEGIN CERTIFICATE REQUEST-----') || csr.includes('PRIVATE KEY')) throw new Error()
      const devices = selected.filter(id => inventory.data?.devices.includes(id))
      const { data } = await http.post<BrowserEntry>(endpoint, { label: label.trim(), devices, csr })
      if (!manual && pending.current) {
        const password = Array.from(crypto.getRandomValues(new Uint8Array(12)), n => n.toString(16).padStart(2, '0')).join('')
        const bytes = await pending.current.export(data.certificate, label.trim(), password)
        const url = URL.createObjectURL(new Blob([bytes], { type: 'application/x-pkcs12' }))
        setDownload({ id: data.id, url, password, label: label.trim(), devices })
        pending.current.close()
        pending.current = undefined
      }
      setCreating(false)
      setLabel(''); setSelected([]); setFile(undefined); setGeneration(n => n + 1)
      await refreshPermissions()
    } catch { setError(manual ? t('Check the P-256 request and selected boxes.', 'Проверьте запрос P-256 и список коробок.')
      : t('Could not prepare the file. Check the controller connection and try again.', 'Не удалось подготовить файл. Проверьте связь с контроллером и повторите попытку.')) }
    finally { setBusy(false) }
  }
  const active = inventory.data?.browsers.filter(row => !row.revoked) ?? []
  const revoked = inventory.data?.browsers.filter(row => row.revoked) ?? []
  const empty = active.length === 0
  return <section className="group-form max-w-4xl">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><h2>{t('Devices with access', 'Устройства с доступом')}</h2>
        <p>{t('One password-protected file per device. Choose which panels it can open.', 'Один файл с паролем на устройство. Выберите, какие панели оно сможет открывать.')}</p>
      </div>
      {inventory.data && !empty && !download && <button className="group-primary inline-flex items-center gap-2" disabled={busy}
        onClick={() => { setCreating(!creating); setSelected([]); setManual(false); setFile(undefined); setError(''); setLabel('') }}>
        {!creating && <Plus size={16} />}{creating ? t('Cancel', 'Отмена') : t('Grant access', 'Выдать доступ')}</button>}
    </div>
    <PanelCertificateHelp />
    {inventory.isError ? <p role="alert">{isAxiosError(inventory.error) && inventory.error.response?.status === 403
      ? t('Manage browser access from an administrator box.', 'Управляйте правами браузеров с коробки администратора.')
      : t('Browser permissions unavailable.', 'Не удалось получить права браузеров.')}</p>
      : !inventory.data ? <p>{t('Loading permissions…', 'Загрузка разрешений…')}</p> : <>
        {download ? <div className="space-y-3 rounded-lg border border-brand-500/40 p-4">
          <strong>{t('Access ready', 'Доступ готов')} · {download.label}</strong>
          <p>{t('Download the file to the device where you will open the panels. Open it and enter this password when prompted. Save the password before leaving this page.',
            'Скачайте файл на устройство, с которого будете открывать панели. Откройте файл и введите пароль ниже. Сохраните пароль перед выходом с этой страницы.')}</p>
          <a className="group-primary inline-flex rounded-lg px-4 py-2" download="pitun-browser.p12" href={download.url}>{t('Download access file (.p12)', 'Скачать файл доступа (.p12)')}</a>
          <label>{t('Installation password', 'Пароль для установки')}<input readOnly value={download.password} onFocus={e => e.currentTarget.select()} /></label>
          <p>{t('Windows: open pitun-browser.p12 → Current User → Next. Enter the password above and finish the import into Personal. You can check it in certmgr.msc → Personal → Certificates; its details should say you have the private key.',
            'Windows: откройте pitun-browser.p12 → «Текущий пользователь» → «Далее». Введите пароль выше и завершите импорт в «Личное». Проверка: Win+R → certmgr.msc → «Личное» → «Сертификаты». В свойствах сертификата должно быть указано, что у вас есть закрытый ключ.')}</p>
          <p>{t('For each new panel, get its CA on that box under Boxes → Settings. Install it once, then choose Open and sign in to PiTun.',
            'Для каждой новой панели один раз установите её CA. Скачайте его на самой коробке в разделе «Коробки» через кнопку настроек. Затем нажмите «Открыть» и войдите в PiTun.')}</p>
          {localPanel && download.devices.includes(new URL(localPanel.url).hostname.split('.')[0]) &&
            <div className="flex flex-wrap gap-2"><button onClick={localPanel.downloadCA}>{t('Download this panel’s CA', 'Скачать CA этой панели')}</button>
              <a className="group-primary inline-flex rounded-lg px-4 py-2" href={localPanel.url} target="_blank" rel="noreferrer">{t('Open this panel', 'Открыть панель')}</a></div>}
          <div className="flex flex-wrap gap-2">
            <button onClick={() => { setDownload(undefined); setCreating(false) }}>{t('Done', 'Готово')}</button>
            <button onClick={() => { setDownload(undefined); setCreating(true) }}>{t('Set up another device', 'Подключить другое устройство')}</button>
          </div>
        </div> : (creating || empty) && <fieldset disabled={busy} className="space-y-3 rounded-lg border border-gray-800 p-4">
          <legend>{t('Issue access to a device', 'Выдать доступ устройству')}</legend>
          <p>{t('Give the browser a recognizable name so you can find it later, for example to revoke access if a phone is lost.',
            'Укажите понятное имя, чтобы позже найти устройство в списке и, например, отозвать доступ при потере телефона.')}</p>
          <label className="block">{t('Browser name', 'Имя браузера')}<input placeholder={t('Anna’s phone', 'Телефон Анны')} maxLength={80}
            value={label} onChange={event => setLabel(event.target.value)} /></label>
          <DeviceChoices key={generation} devices={inventory.data.devices} selected={selected} change={setSelected} />
          <label className="flex items-center gap-2"><input type="checkbox" checked={manual}
            onChange={event => { setManual(event.target.checked); setFile(undefined) }} />
            {t('Use an existing certificate request (advanced)', 'Использовать готовый запрос сертификата (для специалистов)')}</label>
          {manual && <><label className="block">{t('Public certificate request (.csr)', 'Запрос сертификата (.csr)')}<input key={generation} className="block" type="file"
            accept=".csr,.pem" onChange={event => setFile(event.target.files?.[0])} /></label>
          <details><summary>{t('Prepare and import a browser certificate', 'Как создать и импортировать сертификат')}</summary>
            <p>{t('On a trusted computer with OpenSSL, open a terminal in a new folder. Run this command and set a password for the key. It creates two files. Give only browser.csr to the administrator. Keep browser.key on this computer.',
              'На доверенном компьютере с OpenSSL откройте терминал в новой папке. Выполните команду и задайте пароль для ключа. Появятся два файла. Передайте администратору только запрос browser.csr. Личный ключ browser.key оставьте у себя.')}</p>
            <code className="break-all">openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -subj /CN=browser -keyout browser.key -out browser.csr</code>
            <p>{t('After issuance, download the certificate from the list below. Save it as browser.crt next to browser.key. Run the next command in that folder, enter the key password and choose an export password. The resulting browser.p12 is the file to install on the device.',
              'После выдачи скачайте сертификат из списка ниже и сохраните под именем browser.crt рядом с browser.key. Выполните вторую команду в той же папке. Введите пароль ключа и задайте пароль экспорта. Получившийся browser.p12 установите на нужном устройстве по инструкции выше.')}</p>
            <code className="break-all">openssl pkcs12 -export -inkey browser.key -in browser.crt -out browser.p12</code>
          </details>
          <p>{t('Upload the device owner’s .csr request, tick the boxes they may open and choose Issue browser certificate. Later, edit the selection under that browser and choose Save access.',
            'Загрузите файл запроса .csr от владельца устройства, отметьте нужные коробки и нажмите «Выдать сертификат». Чтобы изменить права позже, поменяйте отметки у этого браузера в списке ниже и нажмите «Сохранить доступ».')}</p>
          </>}
          <button className="group-primary" disabled={!label.trim() || (manual && !file) || !selected.some(id => inventory.data?.devices.includes(id))} onClick={issue}>{busy ? t('Preparing…', 'Подготовка…') : manual
            ? t('Issue browser certificate', 'Выдать сертификат') : t('Prepare access file', 'Подготовить файл доступа')}</button>
        </fieldset>}
        {error && <p role="alert">{error}</p>}
        {active.map(row => <CertificateRow key={row.id + ':' + row.revision}
          group={group} row={row} devices={inventory.data.devices} refresh={refreshPermissions} />)}
        {revoked.length > 0 && <details className="border-t border-gray-800 pt-4">
          <summary className="font-medium">{t('Revoked', 'Отозванные')} ({revoked.length})</summary>
          <ul className="mt-2 divide-y divide-gray-800">
            {revoked.map(row => <li key={row.id} className="flex items-center gap-3 py-3 text-gray-400">
              <MonitorSmartphone size={17} className="shrink-0" />
              <span className="break-all">{row.label}</span>
            </li>)}
          </ul>
        </details>}
      </>}
  </section>
}
