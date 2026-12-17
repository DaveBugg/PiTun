import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { ShieldAlert, LoaderCircle } from 'lucide-react'
import { recoveryApi, type RecoveryAction, type RecoveryStatus } from '@/api/client'
import { useConfirm } from '@/components/ConfirmModal'
import { useT } from '@/hooks/useT'

export function RecoveryPanel({ hint }: { hint?: string | null }) {
  const { data } = useQuery({
    queryKey: ['recovery'],
    queryFn: () => recoveryApi.status(),
    refetchInterval: 5000,
    retry: false,
  })
  if (!data || (data.reason === 'ok' && !hint)) return null
  return <RecoveryReport status={data} hint={hint} />
}

function RecoveryReport({ status, hint }: { status: RecoveryStatus; hint?: string | null }) {
  const t = useT()
  const confirm = useConfirm()
  const qc = useQueryClient()
  const { running, invalid, backup, guarded, reason, fallback, booting } = status
  const job = useMutation({
    mutationFn: (action: RecoveryAction) =>
      recoveryApi.run(action, action === 'disable' ? invalid.map(r => r.id) : []),
    onSettled: () => {
      for (const key of ['recovery', 'system', 'rules', 'routing', 'geo', 'geodata']) {
        void qc.invalidateQueries({ queryKey: [key] })
      }
    },
  })
  const titles = {
    ok: t('Configuration needs attention', 'Проверьте конфигурацию'),
    boot: t('Starting network services…', 'Запускаем сетевые службы…'),
    down: t('Xray is offline', 'Xray не запущен'),
    stopped: t('Xray is stopped', 'Xray остановлен'),
    rules: t('Invalid routing rules', 'Ошибка в правилах маршрутизации'),
    geo: t('Check the GeoData files', 'Проверьте базы GeoData'),
    config: t('Xray configuration failed', 'Ошибка конфигурации Xray'),
    network: t('Network setup failed', 'Не удалось настроить сеть'),
    fallback: t('Running a working copy', 'Запущена рабочая копия'),
  }
  const labels = {
    check: t('Check configuration', 'Проверить конфигурацию'),
    retry: running ? t('Apply settings', 'Применить настройки') : t('Start Xray', 'Запустить Xray'),
    disable: t('Disable invalid rules and start', 'Отключить ошибочные правила и запустить'),
    restore_geo: t('Restore GeoData', 'Восстановить GeoData'),
    restore: t('Start working copy', 'Запустить рабочую копию'),
  }
  const explain = {
    check: '',
    retry: running ? t('PiTun will restart Xray with the current settings.', 'PiTun перезапустит Xray с текущими настройками.') : '',
    disable: t('Only the listed rules will be disabled. Check how this affects routing before you continue.',
      'Отключим только указанные правила. Маршрут трафика может измениться. Проверьте список перед запуском.'),
    restore_geo: t('Replace both local GeoData files and restart Xray with the current settings?',
      'Заменить обе базы GeoData из локальной копии и перезапустить Xray с текущими настройками?'),
    restore: t('Start Xray with the previous routes, nodes and GeoData? Saved settings will stay unchanged. Fix them before the next restart.',
      'Запустить Xray с прежними маршрутами, нодами и базами GeoData? Настройки в панели сохранятся. Исправьте их до следующего перезапуска.'),
  }
  const run = async (action: RecoveryAction) => {
    if (explain[action] && !await confirm({
      title: labels[action], body: explain[action], confirmLabel: labels[action], danger: action !== 'retry',
    })) return
    job.mutate(action)
  }
  const primary = invalid.length ? 'disable' : reason === 'geo' && backup ? 'restore_geo' : 'retry'
  const choices: RecoveryAction[] = [primary, 'check']
  if (backup && primary !== 'restore_geo') choices.push('restore_geo')
  if (backup && !fallback) choices.push('restore')

  return (
    <section aria-label="PiTun Recovery" className="mx-3 mt-4 rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-gray-900 sm:mx-5 dark:border-amber-700/60 dark:bg-gray-900 dark:text-gray-100">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h2 className="flex items-center gap-2 font-semibold">
          <ShieldAlert className="h-5 w-5 text-amber-700 dark:text-amber-400" /> PiTun Recovery
        </h2>
        <span role="status" className="text-amber-900 dark:text-amber-200">{titles[reason]}</span>
      </div>
      {!running && status.kill_switch && (
        <p className="mt-2">{guarded
          ? t('Kill switch active. Internet access is restricted. You can fix the settings here.',
            'Kill switch активен. Доступ в интернет ограничен. Настройки можно исправить здесь.')
          : t('Could not confirm kill switch protection.', 'Не удалось подтвердить защиту kill switch.')}</p>
      )}
      {running && !fallback && !booting && <p className="mt-2">{t('Xray is still running.', 'Xray продолжает работать.')}</p>}
      {fallback && <p className="mt-2">{t('Temporary copy in use. Fix and apply the saved settings.',
        'Работает временная копия. Исправьте и примените сохранённые настройки.')}</p>}
      {invalid.length > 0 && <p className="mt-2 wrap-anywhere">
        {t('Check the address type in rules', 'Проверьте тип адреса в правилах')}{' '}
        {invalid.map(r => '#' + r.id + ' (' + r.type + ')').join(', ')}.{' '}
        {t('Keep domains and IP addresses in separate rules.', 'Разнесите домены и IP-адреса по разным правилам.')}
      </p>}
      {hint && !invalid.length && <p className="mt-2 wrap-anywhere text-xs">{hint}</p>}
      {!booting && (
        <div className="mt-3 flex flex-wrap gap-2">
          {choices.map(action => <button key={action} type="button" disabled={job.isPending} onClick={() => run(action)}
            className={'flex items-center gap-1 rounded-lg px-3 py-2 text-left text-xs font-medium disabled:opacity-60 ' +
              (action === primary ? 'bg-sky-700 text-white hover:bg-sky-800 dark:bg-sky-600' :
              'border border-gray-300 bg-white hover:bg-gray-100 dark:border-gray-700 dark:bg-gray-800 dark:hover:bg-gray-700')}>
            {job.isPending && job.variables === action && <LoaderCircle className="h-4 w-4 animate-spin" />}
            {labels[action]}
          </button>)}
        </div>
      )}
      {job.isError && <p role="alert" className="mt-2 text-red-800 dark:text-red-300">
        {t('Operation failed. Check the rules, selected node, proxy mode and diagnostics.',
          'Не удалось выполнить действие. Проверьте правила, выбранную ноду, режим прокси и диагностику.')}
      </p>}
      {job.isSuccess && job.variables === 'check' &&
        <p role="status" className="mt-2">{t('Valid configuration. No changes applied.', 'Конфигурация прошла проверку. Изменения не применялись.')}</p>}
      <nav className="mt-3 flex flex-wrap gap-x-4 gap-y-2 text-xs font-medium text-sky-800 underline underline-offset-2 dark:text-sky-300">
        <Link to="/routing">{t('Routing', 'Маршрутизация')}</Link>
        <Link to="/nodes">{t('Nodes', 'Ноды')}</Link>
        <Link to="/geodata">GeoData</Link>
        <Link to="/diagnostics">{t('Diagnostics', 'Диагностика')}</Link>
      </nav>
    </section>
  )
}
