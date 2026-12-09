import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, RefreshCw, Server } from 'lucide-react'
import { serverTasksApi } from '@/api/client'
import { useT } from '@/hooks/useT'
import { groupName, type Membership, type Overview } from '@/lib/groupOverview'
import { TransportBadge } from './GroupMembers'
import { PanelCertificateHelp } from './PanelCertificateHelp'
import { LogPanel } from './LogPanel'

function DeploymentLog({ controller }: { controller: string }) {
  const t = useT()
  const log = useQuery({ queryKey: ['fleet', 'deployment-log', controller], retry: false,
    queryFn: async () => {
      const { jobs } = await serverTasksApi.list({ kind: 'deploy-group', status: 'succeeded', limit: 100 })
      const job = jobs.find(j => j.protocol === 'fleet-relay' && j.result && 'controller' in j.result && j.result.controller === controller)
      return job ? (await serverTasksApi.get(job.id)).log_tail : null
    } })
  return <details>
    <summary>{t('Deployment log', 'Журнал установки')}</summary>
    {log.data ? <LogPanel frames={[]} fallbackTail={log.data} /> : <p className="mt-2">{log.isLoading
      ? t('Loading…', 'Загрузка…') : log.isError ? t('Cannot load the log.', 'Не удалось загрузить журнал.')
      : t('No saved installation log for this group on this box.', 'На этой коробке нет сохранённого журнала установки этой группы.')}</p>}
  </details>
}

export function GroupServer({ active, overview, refresh, refreshing, rename, busy, reconnect, downloadCA, goBack, diagnosing }: {
  diagnosing?: string
  active: Membership; overview?: Overview; refresh: () => Promise<void>; refreshing: boolean
  rename: (value: string) => void; busy: boolean; reconnect: () => void; downloadCA?: () => void; goBack?: () => void
}) {
  const t = useT()
  const [alias, setAlias] = useState(() => groupName(active.controller))
  const [checked, setChecked] = useState('')
  const panel = active.panel_url && new URL(active.panel_url)
  const zone = panel && panel.hostname.split('.').slice(1).join('.')
  const own = overview?.device_id || active.device_id
  const target = overview?.members.find(member => member.device_id === diagnosing)
  const rows = target ? [target] : overview?.members
  return <div className="grid items-start gap-4 xl:grid-cols-2">
    {goBack && <button className="flex items-center gap-2 text-sm text-brand-500 xl:col-span-2" onClick={goBack}><ArrowLeft size={16} />{t('Back to box', 'К коробке')}</button>}
    <section className="group-form">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex items-center gap-2"><Server size={18} className="text-brand-500" />{t('Group server', 'Сервер группы')}</h2>
        <span className={overview ? 'text-green-500' : 'text-red-500'}>{overview ? t('Controller reachable', 'Контроллер отвечает') : t('Check failed', 'Ошибка проверки')}</span>
      </div>
      <p className="break-all">{active.controller}</p>
      <form className="flex flex-wrap items-end gap-2" onSubmit={event => {
        event.preventDefault(); rename(alias); setAlias(groupName(active.controller))
      }}>
        <label className="min-w-0 flex-1">{t('Group name in this browser', 'Название группы в этом браузере')}
          <input value={alias} maxLength={60} onChange={event => setAlias(event.target.value)} /></label>
        <button disabled={alias.trim() === groupName(active.controller)}>{t('Save', 'Сохранить')}</button>
      </form>
      {active.managed && <details><summary>{t('Ports and DNS', 'Порты и DNS')}</summary>
        <div className="mt-3 space-y-2">
          <p>HTTPS / WSS · TCP {new URL(active.controller).port || '443'}</p>
          {active.wg_port && <p>WireGuard · UDP {active.wg_port}</p>}
          {panel && <p>Panel TLS · TCP {panel.port || '443'}</p>}
          {zone && <p className="break-all">DNS · {zone}</p>}
        </div></details>}
      {overview?.role === 'admin' && <DeploymentLog controller={active.controller} />}
    </section>
    <section className="group-form">
      <h2>{t('Connection diagnostics', 'Диагностика подключения')}</h2>
      {rows?.map(member => <div key={member.device_id} className="flex flex-wrap items-center justify-between gap-2">
        <span className="break-all">{member.device_id}{member.device_id === own && t(' · This box', ' · Эта коробка')}</span>
        <TransportBadge transport={member.transport} />
      </div>)}
      <p>{t('WireGuard is the primary tunnel. WSS takes over automatically when the tunnel fails.',
        'Основной канал — WireGuard. При потере связи коробка автоматически переходит на резервный WSS.')}</p>
      {rows?.some(m => m.transport === 'offline') && <p>{t('Check power and internet on the offline box. Reconnect its agent from that box’s local panel.',
        'На недоступной коробке проверьте питание и интернет. Для переподключения агента откройте локальную панель этой коробки.')}</p>}
      {zone && <p className="break-all">{active.dns_zone === zone
        ? t('Local DNS configured for ', 'Локальный DNS настроен для ') + zone
        : t('Local DNS rule missing. Reconnect this box.', 'Правило локального DNS отсутствует. Переподключите эту коробку.')}</p>}
      <div className="flex flex-wrap gap-2">
        <button className="inline-flex items-center gap-2" disabled={refreshing || busy} onClick={async () => {
          await refresh(); setChecked(new Date().toLocaleTimeString())
        }}><RefreshCw size={15} className={refreshing ? 'animate-spin' : ''} />{t('Check again', 'Проверить ещё раз')}</button>
        {active.managed && (!target || target.device_id === own) && <button disabled={busy} onClick={reconnect}>{t('Reconnect this box', 'Переподключить эту коробку')}</button>}
      </div>
      {checked && <p role="status">{t('Last manual check · ', 'Последняя ручная проверка · ')}{checked}</p>}
      {panel && (!target || target.device_id === own) && <><p>{t('On the device you use, check that PiTun handles DNS and both certificates are installed. Browser trust must be checked on the device.',
        'На устройстве проверьте, что DNS-запросы идут через PiTun и оба сертификата установлены. Проверить доверие браузера можно только на самом устройстве.')}</p>
        <button onClick={downloadCA}>{t('Download panel CA', 'Скачать CA панели')}</button><PanelCertificateHelp /></>}
    </section>
  </div>
}
