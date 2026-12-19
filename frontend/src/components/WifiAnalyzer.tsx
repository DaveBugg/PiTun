import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Activity, Loader2, Radio, Radar } from 'lucide-react'
import { networkApi, type WifiSurvey, type WifiBand } from '@/api/client'
import { useT } from '@/hooks/useT'
import { useConfirm } from '@/components/ConfirmModal'

const primary = 'inline-flex items-center gap-2 rounded-lg bg-brand-600 px-3 py-2 font-medium text-white hover:bg-brand-500 disabled:opacity-50'
const secondary = 'inline-flex items-center gap-2 rounded-lg border border-gray-700 px-3 py-2 font-medium hover:border-brand-500 disabled:opacity-50'

export function WifiAnalyzer({ ports, wan, capabilities, band, enabled, onChoose }: {
  ports: string[], wan: string, capabilities?: WifiSurvey, band: string, enabled: boolean
  onChoose: (band: WifiBand, channel: number) => void
}) {
  const t = useT()
  const confirm = useConfirm()
  const [focus, setFocus] = useState('')
  const [picked, setPicked] = useState('')
  const survey = useMutation({
    mutationFn: (scan: boolean) => networkApi.wifiSurvey(ports, wan, true, scan),
    meta: { inlineError: true },
    onSuccess: () => { setFocus(''); setPicked('') },
  })
  const run = async (scan: boolean) => {
    if (scan && !await confirm({
      title: t('Scan nearby networks?', 'Проверить соседние сети?'),
      body: t('The adapter will briefly listen on other channels. Wi-Fi clients may pause or disconnect. Only aggregate counts are returned. The access point will stay enabled.',
        'Адаптер ненадолго перейдёт на другие каналы. У клиентов возможна пауза или обрыв Wi-Fi. Точка останется включённой. В панель попадут только суммарные данные.'),
      confirmLabel: t('Scan', 'Сканировать'), cancelLabel: t('Cancel', 'Отмена'),
    })) return
    survey.mutate(scan)
  }
  const hw = survey.data ?? capabilities
  const resources = survey.data?.resources
  const panels = survey.data?.measurements?.flatMap(m => m.bands.map(b => ({ m, b, key: m.name + '/' + b.band }))) ?? []
  const active = panels.find(p => p.key === focus) ?? panels.find(p => p.b.band === band) ??
    panels.find(p => p.b.rows.some(row => row.channel === p.m.channel)) ?? panels[0]
  const dual = hw?.dual
  const code = (survey.error as { response?: { status?: number } } | null)?.response?.status
  const measured = active?.b.rows.some(row => row.busy != null)
  const countMax = Math.max(1, ...(active?.b.rows.map(row => row.count) ?? []))
  const canChoose = enabled && active && (band === 'dual' ?
    dual?.[active.b.band === '5' ? 1 : 0] === active.m.name : ports.length === 1)
  const multiple = ports.length > 1

  return <section className="space-y-3 rounded-xl border border-gray-800 bg-gray-950/60 p-3 text-xs text-gray-200 sm:p-4 dark:bg-gray-950/40 dark:text-gray-300">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="min-w-0">
        <h3 className="flex items-center gap-2 text-sm font-semibold text-gray-100">
          <Activity size={16} className="text-brand-500" />{t('Wi-Fi analysis', 'Анализ Wi-Fi')}
        </h3>
        <div className="mt-1 break-words font-mono text-[11px] text-gray-400">
          {hw?.radios.map(r => [r.model, r.name, r.driver, r.phy].filter(Boolean).join(' · ')).join(' / ') || ports.join(' · ')}
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={primary} onClick={() => void run(false)} disabled={survey.isPending}>
          {survey.isPending ? <Loader2 className="animate-spin" size={15} /> : <Radio size={15} />}
          {survey.isPending ? t('Measuring…', 'Измеряем…') : t('Analyze Wi-Fi', 'Анализировать Wi-Fi')}
        </button>
        <button type="button" className={secondary} onClick={() => void run(true)} disabled={survey.isPending}>
          <Radar size={15} />{t('Scan nearby networks', 'Проверить соседние сети')}
        </button>
      </div>
    </div>
    {hw && <p className="leading-relaxed">
      {dual ? <>
        <strong className="text-brand-700 dark:text-brand-300">{t('2.4 + 5 GHz available', 'Доступно 2,4 + 5 ГГц')}</strong>
        {' · '}{dual[0]} (2.4) · {dual[1]} (5). {t('Both bands share the same name and password. PiTun verifies both APs when applying.',
          'У сетей общее имя и пароль. При применении PiTun проверит запуск обеих точек.')}
        {multiple && band !== 'dual' && <span className="block text-amber-700 dark:text-amber-300">{t(
          'Select 2.4 + 5 GHz below or remove the extra radio from LAN.',
          'Выберите ниже 2,4 + 5 ГГц или уберите второй адаптер из LAN.')}</span>}
      </> : hw.radios.length === 1 && !hw.radios[0].concurrent ? t(
        'The driver does not advertise two access points on different channels. For simultaneous 2.4 + 5 GHz add another AP adapter to LAN.',
        'Драйвер не подтверждает работу двух точек на разных каналах. Для одновременной раздачи 2,4 + 5 ГГц добавьте в LAN второй адаптер с поддержкой точки доступа.') :
        t('No compatible pair of LAN radios and channels detected.', 'Совместимая пара радиомодулей и каналов в LAN не найдена.')}
    </p>}
    {!resources && !survey.error && <p className="text-gray-400">{t(
      'Analysis reads local counters without changing channels. Scan separately to compare nearby networks.',
      'Анализ читает счётчики без смены канала. Чтобы сравнить соседние сети, запустите их проверку отдельно.')}</p>}
    {survey.error && <p role="alert" className="text-amber-700 dark:text-amber-300">{code === 429 ?
      t('Wait a minute between scans.', 'Между проверками соседей подождите минуту.') : code === 409 ?
        t('Finish the network change or wait for the current scan.', 'Завершите настройку сети или дождитесь окончания проверки.') :
        t('Could not measure the selected LAN adapters. Check the port settings.', 'Не удалось опросить адаптеры. Проверьте выбор портов LAN.')}</p>}
    {resources && <div className="flex flex-wrap gap-x-5 gap-y-2 border-y border-gray-800 py-3">
      <span>{t('CPU', 'Процессор')} <b>{resources.cpu}%</b> · {resources.cores} {t('threads', 'потоков')}</span>
      <span>{t('Available memory', 'Свободно памяти')} <b>{(resources.free / 1024).toFixed(1)} / {(resources.total / 1024).toFixed(1)} {t('GiB', 'ГиБ')}</b></span>
      {survey.data?.measurements?.map(r => <span key={r.name} className="inline-flex flex-wrap items-center gap-1">
        <i className={'h-2 w-2 rounded-full ' + (r.ap ? 'bg-emerald-500' : 'bg-gray-400')} />{r.name} · {r.ap
          ? t('AP active', 'Точка работает') : t('AP inactive', 'Точка неактивна')}
        {r.channel && <> · {t('Channel', 'Канал')} <b>{r.channel}</b></>}
        {r.width && <> · {r.width} {t('MHz', 'МГц')}</>}
        {r.clients != null && <> · {t('Clients', 'Клиенты')} <b>{r.clients}</b></>}
      </span>)}
    </div>}
    {resources && !active && <p>{t('No eligible AP channels reported by the driver.', 'Драйвер не сообщил доступных каналов для раздачи.')}</p>}
    {active && <>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <strong>{t('Channel utilization', 'Занятость эфира')}</strong>
        <div className="flex flex-wrap gap-1 rounded-lg border border-gray-700 p-1">
          {panels.map(p => <button key={p.key} type="button" onClick={() => setFocus(p.key)} aria-pressed={p === active}
            className={'rounded-md px-3 py-1.5 ' + (p === active ? 'bg-brand-500/15 font-medium text-brand-700 dark:text-brand-300' : '')}>
            {multiple && p.m.name + ' · '}{t(p.b.band + ' GHz', p.b.band.replace('.', ',') + ' ГГц')}
          </button>)}
        </div>
      </div>
      <div className="space-y-1.5">
        {active.b.rows.map(row => {
          const selected = row.channel === active.b.recommended
          const current = survey.data?.measurements?.some(m =>
            (!multiple || m.name === active.m.name) && m.ap && m.channel === row.channel)
          const value = row.busy
          const adjacent = active.m.scan === 'complete'
          return <div key={row.channel} className={'grid grid-cols-[auto_1fr_auto] items-center gap-2 rounded-lg border px-2.5 py-2 sm:grid-cols-[5.5rem_1fr_4rem_9rem] ' +
            (selected ? 'border-brand-500 bg-brand-500/10' : 'border-gray-800')}>
            <span className="font-medium">{t('Channel', 'Канал')} {row.channel}</span>
            <div className="h-2 overflow-hidden rounded-full bg-gray-800">
              <div className={'h-full rounded-full ' + (value == null ? 'bg-brand-400' : value < 30 ? 'bg-emerald-400' : value < 65 ? 'bg-amber-400' : 'bg-rose-400')}
                style={{ width: (value ?? (!measured && adjacent ? 100 * row.count / countMax : 0)) + '%' }} />
            </div>
            <b className="text-right tabular-nums">{value == null ? '—' : value + '%'}</b>
            <div className="col-span-3 flex flex-wrap justify-end gap-2 text-[11px] empty:hidden sm:col-span-1">
              {current && <span className="font-medium text-brand-700 dark:text-brand-300">{t('Current', 'Текущий')}</span>}
              {selected && <span className="font-medium text-emerald-700 dark:text-emerald-400">{t('Best', 'Рекомендуем')}</span>}
              {adjacent && <span>{t('Nearby', 'Рядом')} · {row.count}</span>}
            </div>
          </div>
        })}
      </div>
      <div className="space-y-2 rounded-lg bg-gray-900 p-3 leading-relaxed" aria-live="polite">
        {active.m.scan === 'unavailable' && <p>{t('The driver could not scan while serving clients. The AP was left on.',
          'Драйвер не выполнил сканирование во время раздачи. Точку не отключали.')}</p>}
        {active.b.rows.some(r => r.busy == null) && <p className="text-gray-400">{t(
          'A dash means no reliable utilization measurement.', 'Прочерк означает, что драйвер не дал надёжный замер занятости.')}
          {!measured && active.m.scan === 'complete' && t(' Blue bars compare nearby network counts.', ' Синие полосы сравнивают число соседних сетей.')}</p>}
        {active.b.recommended ? <>
          <strong className="block">{t('Recommended channel', 'Рекомендуем канал')} {active.b.recommended}</strong>
          <p>{active.b.basis === 'busy' ? t('Lowest measured utilization.', 'Самая низкая измеренная занятость.') :
            t('Lower estimated interference based on nearby signal strength and overlapping primary channels.',
              'Ожидается меньше помех с учётом силы сигнала и пересечения основных каналов соседних сетей.')}</p>
          {canChoose && active.b.recommended !== active.m.channel && <button type="button" className={primary}
            onClick={() => { onChoose(active.b.band, active.b.recommended!); setPicked(active.key) }}>
            {t('Choose channel', 'Выбрать канал')} {active.b.recommended}</button>}
          {picked === active.key && <p>{t('Added to draft. Save and confirm after reconnecting.', 'Канал выбран в форме. Сохраните изменения и подтвердите после подключения.')}</p>}
        </> : <p>{t('No clear winner. Keep the current channel.', 'Для смены канала пока нет оснований. Оставьте текущий.')}
          {active.m.scan === 'off' && t(' Try scanning nearby networks.', ' Можно проверить соседние сети.')}</p>}
      </div>
    </>}
  </section>
}
