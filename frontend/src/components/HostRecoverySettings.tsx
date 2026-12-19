import { useState, type FormEvent } from 'react'
import { useLocation, useOutletContext } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Download, ExternalLink, KeyRound, Shield } from 'lucide-react'
import { recoveryApi } from '@/api/client'
import { useT } from '@/hooks/useT'
import { recoveryLanUrl } from '@/lib/panelReachability'
import { SettingsDisclosure } from './SettingsDisclosure'

const primary = 'inline-flex items-center gap-2 rounded-lg bg-brand-600 px-3 py-2 font-medium text-white hover:bg-brand-500 disabled:opacity-50'

export function HostRecoverySettings() {
  const t = useT()
  const layout = useOutletContext<{ openChangePw: () => void } | undefined>()
  const { hash } = useLocation()
  const { data: host, isPending, refetch } = useQuery({
    queryKey: ['recovery-host'], queryFn: recoveryApi.host, staleTime: 30_000, retry: false,
  })
  const urls = (host?.addresses ?? []).map(ip => recoveryLanUrl(true, ip)).filter((v): v is string => !!v)
  const here = urls.find(url => new URL(url).hostname === window.location.hostname)
  const direct = host?.group ? '/_pitun_recovery/' : here ?? urls[0]

  return (
    <SettingsDisclosure title="PiTun Recovery · 911" icon={<Shield className="h-4 w-4" />}
      id="recovery-key" expanded={hash === '#recovery-key' || undefined}
      description={t('Save the key before a failure and check emergency access.',
        'Заранее сохраните ключ и проверьте аварийный вход.')}>
      <div className="space-y-4 text-sm text-gray-200 dark:text-gray-300">
        {isPending ? <p>{t('Checking Recovery…', 'Проверяем Recovery…')}</p> : !host || !direct ?
          <div role="alert">
            <p>{t('The host recovery service is unavailable. Check that it is installed and running.',
              'Аварийная служба недоступна. Проверьте, установлена и запущена ли она на коробке.')}</p>
            <button type="button" className="mt-2 text-brand-700 dark:text-brand-400" onClick={() => void refetch()}>
              {t('Check again', 'Проверить ещё раз')}
            </button>
          </div> : <>
            <p>{t('If the panel stops responding, open a saved address to start Docker and the panel without SSH. By default, you need a recovery key.',
              'Если панель перестанет отвечать, откройте сохранённый адрес, чтобы запустить Docker и панель без SSH. По умолчанию для этого нужен аварийный ключ.')}</p>
            <div className="flex flex-wrap items-center gap-3">
              <a className={primary} href={direct} target="_blank" rel="noopener noreferrer">
                <ExternalLink size={15} />{t('Open Recovery', 'Открыть Recovery')}
              </a>
              <div className="space-y-1">
                {urls.map(url => <a key={url} href={url} className="block break-all font-mono text-xs text-brand-700 dark:text-brand-400 hover:underline"
                  target="_blank" rel="noopener noreferrer">{url}</a>)}
              </div>
            </div>
            <p className="text-xs text-gray-400">{host.group ? t(
              'Group access requires the running agent. If Docker stops, use a local address above.',
              'Для входа через группу нужен работающий агент. При остановке Docker используйте локальный адрес выше.') :
              t('Check certificate trust in advance. Each address works from its own network.',
                'Проверьте доверие к сертификату заранее. Каждый адрес доступен из своей сети.')}</p>
            {!host.group && <HomeMode locked={host.change_password || window.location.protocol !== 'https:'} />}
            <div className="space-y-3 border-t border-gray-800 pt-4">
              <p className="flex items-center gap-2 font-medium"><KeyRound size={16} />{t('Recovery key', 'Аварийный ключ')}</p>
              <p>{t('The file contains the addresses and the secret key for this box. Keep it offline in a safe place. Anyone with the file and network access can restart services or restore data.',
                'В файле будут адреса и ключ этой коробки. Сохраните его в надёжном месте вне коробки. С этим файлом и доступом к сети можно перезапускать службы и восстанавливать базу.')}</p>
              {host.group ? <p>{t('Download the key locally from this box’s HTTPS settings.',
                'Для скачивания ключа откройте настройки коробки по HTTPS из локальной сети.')}</p> :
              window.location.protocol !== 'https:' ? <>
                <p>{t('Download requires HTTPS. You may need to sign in again.',
                  'Для скачивания нужен HTTPS. Возможно, потребуется войти ещё раз.')}</p>
                <a className={primary} href={'https://' + window.location.hostname + '/settings#recovery-key'}>
                  <Download size={16} />{t('Continue over HTTPS', 'Перейти на HTTPS для скачивания')}
                </a>
              </> : host.change_password ? <>
                <p role="status" className="text-amber-700 dark:text-amber-300">{t(
                  'Set a personal administrator password first. The factory password is publicly known.',
                  'Сначала смените заводской пароль администратора. Он общедоступен и не подходит для выдачи ключа.')}</p>
                <button type="button" className={primary} onClick={layout?.openChangePw}>
                  {t('Change password', 'Сменить пароль')}
                </button>
              </> : <DownloadRecoveryKey />}
            </div>
          </>}
      </div>
    </SettingsDisclosure>
  )
}

export function HomeMode({ locked }: { locked: boolean }) {
  const t = useT()
  const { data, refetch } = useQuery({ queryKey: ['recovery-home'], queryFn: recoveryApi.home, retry: false })
  const [picked, setPicked] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(false)
  const selected = data?.options.find(o => o.ip === picked) ?? data?.options[0]
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!data || locked || busy || (!selected && !data.configured)) return
    const input = event.currentTarget.elements.namedItem('homePassword') as HTMLInputElement
    const password = input.value
    input.value = ''
    setBusy(true)
    setError(false)
    try {
      await recoveryApi.setHome(data.configured ? null : selected!.ip, password)
      await refetch()
    } catch { setError(true) } finally { setBusy(false) }
  }
  return <form className="space-y-3 border-t border-gray-800 pt-4" onSubmit={save}>
    <div className="flex flex-wrap items-center gap-2">
      <strong>{t('Home mode', 'Домашний режим')}</strong>
      <span className="rounded-md bg-brand-500/10 px-2 py-1 text-xs text-brand-700 dark:text-brand-300">
        {!data ? t('Unavailable', 'Недоступен') : data.selected ? t('Enabled', 'Включён') + ' · ' + data.selected :
          data.configured ? t('LAN changed · key required', 'Сеть изменилась · нужен ключ') : t('Off', 'Выключен')}
      </span>
    </div>
    <p>{t('If the panel stops responding, anyone on this LAN can restart services without a key once every five minutes. Only enable this on a trusted network.',
      'Если панель перестанет отвечать, любой в этой сети сможет перезапустить службы без ключа раз в пять минут. Включайте только в доверенной сети.')}</p>
    <p className="text-xs text-gray-400">{t('Restoring data and accessing Recovery from other networks still require the key.',
      'Для восстановления базы и входа из других сетей ключ нужен всегда.')}</p>
    {data?.options.filter(o => !data.configured || data.selected === o.ip).map(o =>
      <label key={o.ip} className="flex items-center gap-2">
        {data.options.length > 1 && !data.configured && <input type="radio" name="homeLAN" disabled={locked || busy}
          checked={selected?.ip === o.ip} onChange={() => setPicked(o.ip)} />}
        <span className="break-all font-mono text-xs">{o.cidr} → https://{o.ip}:911/</span>
      </label>)}
    {locked ? <p className="text-xs text-amber-700 dark:text-amber-300">{t(
      'To change this mode, use HTTPS and a personal administrator password.',
      'Для изменения режима нужны HTTPS и собственный пароль администратора.')}</p> :
      data && (selected || data.configured) ? <div className="flex flex-wrap gap-2">
        <input type="password" autoComplete="current-password" name="homePassword" required disabled={busy}
          aria-label={t('Administrator password', 'Пароль администратора')} placeholder={t('Administrator password', 'Пароль администратора')}
          className="min-w-0 rounded-lg border border-gray-700 bg-gray-950 px-3 py-2" />
        <button className={primary} disabled={busy}>{data.configured ? t('Require key', 'Всегда требовать ключ') :
          t('Enable home mode', 'Включить домашний режим')}</button>
      </div> : <p>{t('No eligible LAN interface.', 'Нет подходящего интерфейса LAN.')}</p>}
    {error && <p role="alert">{t('Check your password and LAN, then retry.', 'Проверьте пароль и локальную сеть, затем повторите попытку.')}</p>}
  </form>
}

export function DownloadRecoveryKey() {
  const t = useT()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [sent, setSent] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const input = event.currentTarget.elements.namedItem('currentPassword') as HTMLInputElement
    const password = input.value
    input.value = ''
    setBusy(true)
    setSent(false)
    setError('')
    try {
      await recoveryApi.downloadKey(password)
      setSent(true)
    } catch (e) {
      const code = (e as { response?: { status?: number } }).response?.status
      setError(code === 429 ? t('Too many attempts. Try later.', 'Слишком много попыток. Попробуйте позже.') :
        code === 403 ? t('Verify your administrator password and HTTPS connection.',
          'Проверьте пароль администратора и подключение по HTTPS.') :
        code === 409 ? t('Change the factory password first.', 'Сначала смените заводской пароль.') :
        t('Download failed. Check Recovery and try again.', 'Скачать не удалось. Проверьте службу Recovery и повторите попытку.'))
    } finally { setBusy(false) }
  }
  return <form className="space-y-2" onSubmit={submit}>
    <label htmlFor="recovery-password" className="block text-xs">{t(
      'Confirm your administrator password', 'Подтвердите пароль администратора панели')}</label>
    <div className="flex flex-wrap items-center gap-2">
      <input id="recovery-password" name="currentPassword" type="password" autoComplete="current-password"
        required disabled={busy} className="min-w-0 flex-auto rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-gray-100 focus:border-brand-500" />
      <button type="submit" className={primary} disabled={busy}>
        <Download size={16} />{t('Download recovery key', 'Скачать аварийный ключ')}
      </button>
    </div>
    {error && <p role="alert" className="text-red-600 dark:text-red-400">{error}</p>}
    {sent && <p role="status" className="text-green-700 dark:text-green-400">{t(
      'Download started. Check the file in Downloads.', 'Скачивание началось. Проверьте файл в загрузках.')}</p>}
  </form>
}
