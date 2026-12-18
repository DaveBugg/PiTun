import { useQuery } from '@tanstack/react-query'
import { Activity, AlertTriangle } from 'lucide-react'
import { dnsApi, type DnsSwitchState } from '@/api/client'
import { useT } from '@/hooks/useT'
import { SearchableSelect, type SearchableSelectOption } from './SearchableSelect'

function useSwitchStatus() {
  return useQuery({
    queryKey: ['dns', 'switch'], queryFn: dnsApi.switchStatus, retry: false,
    refetchInterval: q => q.state.data?.pool ? 5000 : 30000,
  })
}

export function DnsSwitchStatus() {
  const { data, isError } = useSwitchStatus()
  if (!data?.pool) return null
  return <Status state={data} stale={isError} />
}

function Status({ state: s, stale }: { state: DnsSwitchState, stale: boolean }) {
  const t = useT()
  const labels: Record<string, string> = {
    primary: t('Primary node is working', 'Основная нода работает'),
    selected: t('Selected after a DoH check', 'Нода выбрана после проверки DoH'),
    restored: t('Primary restored after two successful checks', 'Основная нода вернулась после двух успешных проверок'),
    checking: t('No response. Checking again', 'Нет ответа. Проверяем ещё раз'),
    fallback: t('Primary unavailable. Using a verified backup', 'Основная нода недоступна. Работает проверенный резерв'),
    recovering: t('Primary responded. Waiting for confirmation', 'Основная нода ответила. Ждём повторной проверки'),
    searching: t('Testing candidates', 'Проверяем доступные ноды'),
    unavailable: t('No working node. Retrying without direct fallback', 'Нет рабочей ноды. Повторяем проверку без прямого выхода'),
    error: t('DNS monitor unavailable', 'Сбой проверки DNS'),
    waiting: t('Waiting for Xray', 'Ожидание запуска Xray'),
  }
  const alert = stale || !s.outbound || s.reason === 'checking' || s.reason === 'error'
  const Icon = alert ? AlertTriangle : Activity
  return <div role="status" className="space-y-1 rounded-lg border border-gray-800 bg-gray-950 p-3 text-xs [overflow-wrap:anywhere]">
    <div className="flex flex-wrap items-center gap-2 font-semibold text-gray-200">
      <Icon className={alert ? 'size-4 text-amber-500' : 'size-4 text-green-500'} />
      {t('Active DoH route', 'Текущий маршрут DoH')}
      <span className="text-brand-400">{s.name || '—'}{s.outbound && ' · ' + s.outbound}</span>
    </div>
    <p className={alert ? 'text-amber-700 dark:text-amber-300' : 'text-gray-300'}>
      {stale ? t('Status out of date', 'Нет свежих данных') : labels[s.reason] ?? '—'}
    </p>
    <p className="text-gray-400">
      {s.pools.find(p => p.key === s.pool)?.name ?? t('Source unavailable', 'Источник недоступен')}
      {' · '}{t('Candidates', 'Кандидатов')} {s.candidates}
      {s.last_check && ' · ' + t('Checked', 'Проверка') + ' ' + new Date(s.last_check * 1000).toLocaleTimeString()}
    </p>
  </div>
}

export function DnsSwitchControl({ nodes, path, backup, doh, onChange }: {
  nodes: { id: number, name: string }[]
  path: string
  backup: string
  doh: boolean
  onChange: (path: string, backup: string) => void
}) {
  const t = useT()
  const { data, isError } = useSwitchStatus()
  const manual = path.startsWith('node-')
  const auto = path.startsWith('circle-') || path.startsWith('subscription-')
  const pool = auto ? path : manual ? backup : ''
  const options: SearchableSelectOption[] = (data?.pools ?? []).map(p => ({
    value: p.key, label: (p.key.startsWith('circle-') ? 'NodeCircle' : t('Subscription', 'Подписка')) + ' · ' + p.name,
    group: t('Automatic selection', 'Автовыбор'), disabled: !doh,
  }))
  if (pool && !options.some(o => o.value === pool)) {
    options.push({ value: pool, label: pool + (data ? t(' (unavailable)', ' (недоступен)') : ''), disabled: true })
  }
  const nodeOptions: SearchableSelectOption[] = nodes.map(n => ({
    value: 'node-' + n.id, label: n.name, group: t('Nodes', 'Ноды'), hint: '#' + n.id,
  }))
  if (manual && !nodeOptions.some(o => o.value === path)) {
    nodeOptions.push({ value: path, label: path + t(' (unavailable)', ' (недоступна)'), disabled: true })
  }
  const title = t('DNS goes through', 'DNS идёт через')
  const reserve = t('Backup if the node fails', 'Резерв при сбое ноды')
  const style = 'w-full rounded-lg bg-gray-800 border border-gray-700 px-3 py-2 text-sm text-gray-100'
  return <div className="space-y-3">
    <div className={manual && (doh || backup) ? 'grid gap-3 md:grid-cols-2' : ''}>
      <div className="min-w-0 space-y-1">
        <p className="text-xs font-medium text-gray-400">{title}</p>
        <SearchableSelect value={path} aria-label={title} className={style}
          options={[
            { value: '', label: t('Follow routing rules', 'По правилам маршрутизации') },
            { value: 'direct', label: t('Direct', 'Напрямую') },
            ...options, ...nodeOptions,
          ]}
          onChange={next => onChange(next, next.startsWith('node-') ? backup : '')} />
      </div>
      {manual && (doh || backup) && <div className="min-w-0 space-y-1">
        <p className="text-xs font-medium text-gray-400">{reserve}</p>
        <SearchableSelect value={backup} aria-label={reserve} className={style}
          options={[{ value: '', label: t('Off', 'Выключен') }, ...options]}
          onChange={next => onChange(path, next)} />
      </div>}
    </div>
    <p className="text-xs text-gray-400">
      {!doh ? t('Choose DoH to enable automatic selection.', 'Для автовыбора нод включите DoH.')
        : pool ? t('PiTun checks actual DoH responses, starting with the fastest eligible nodes. It never switches to direct DNS on failure.',
          'PiTun проверяет DoH, начиная с самых быстрых подходящих нод. При сбое прямой DNS не включается.')
        : t('Select a circle or subscription to automatically check and replace DNS nodes.',
          'Выберите круг или подписку для автоматической проверки и замены DNS-ноды.')}
      {manual && backup && t(' Two successful checks restore the primary.', ' После двух успешных проверок PiTun вернётся к основной ноде.')}
      {pool && t(' Domain exceptions keep their own routes.', ' У доменных исключений остаются свои маршруты.')}
    </p>
    {isError && <p className="text-xs text-amber-600">{t('Cannot load DNS sources', 'Не удалось получить источники DNS')}</p>}
    {data?.pool && <Status state={data} stale={isError} />}
  </div>
}
