import { useQuery } from '@tanstack/react-query'
import { Boxes } from 'lucide-react'
import { resourcesApi } from '@/api/client'
import { useT } from '@/hooks/useT'
import type { ProcessRow } from '@/types'

// What each part does, for the "Description" column. Matched by name; naive
// sidecars are named per node, hence the prefix rule.
function describe(name: string, t: (en: string, ru: string) => string): string {
  if (name === 'pitun backend') return t('API and background jobs: subscriptions, checks, circles, statistics.', 'API и фоновые задачи: подписки, проверки, круги, статистика.')
  if (name === 'xray') return t('The core that routes traffic by your rules.', 'Ядро, которое маршрутизирует трафик по вашим правилам.')
  if (name === 'PiTun Recovery') return t('Emergency panel on port 911. Runs even when Docker is down.', 'Аварийная панель на порту 911. Работает даже при остановке Docker.')
  if (name === 'System DoH') return t('Encrypts DNS queries from the box itself over HTTPS.', 'Шифрует DNS-запросы самой коробки через HTTPS.')
  if (name === 'DNS Failover Tunnel') return t('Carries client DoH queries through the selected node.', 'Передаёт DoH-запросы клиентов через выбранную ноду.')
  if (name === 'pitun-backend') return t('Includes the API, Xray and the active DNS tunnel.', 'Включает API, Xray и активный DNS-туннель.')
  if (name === 'pitun-nginx') return t('Front door: serves the web UI and proxies the API.', 'Входной прокси: отдаёт веб-интерфейс и проксирует API.')
  if (name === 'pitun-frontend') return t('The web UI files.', 'Файлы веб-интерфейса.')
  if (name === 'pitun-hostapd') return t('Wi-Fi access point (router mode).', 'Точка доступа Wi-Fi (режим роутера).')
  if (name === 'pitun-dnsmasq') return t('DHCP server for the LAN (router mode).', 'DHCP-сервер для LAN (режим роутера).')
  if (name.startsWith('pitun-naive')) return t('NaiveProxy sidecar for one node.', 'Сайдкар NaiveProxy для одной ноды.')
  return ''
}

function subtitle(p: ProcessRow, t: (en: string, ru: string) => string) {
  const kind = { process: t('process', 'процесс'), container: t('container', 'контейнер'),
    service: t('host service', 'служба хоста') }[p.kind]
  const statuses: Record<string, string> = {
    active: t('running', 'работает'), running: t('running', 'работает'),
    inactive: t('stopped', 'остановлена'), failed: t('failed', 'ошибка'),
    activating: t('starting', 'запускается'), deactivating: t('stopping', 'останавливается'),
    unknown: t('unknown', 'нет данных'),
  }
  const threads = /^(\d+) threads$/.exec(p.note)
  const note = threads ? t(`${threads[1]} threads`, `потоков ${threads[1]}`) : statuses[p.note] ?? p.note
  return note ? `${kind} · ${note}` : kind
}

// Host services are independent of Docker.
// The host-wide gauges say the box is busy; this says by which part.
export function ProcessesCard() {
  const t = useT()
  const { data, isLoading, isError } = useQuery({
    queryKey: ['resources', 'processes'],
    queryFn: () => resourcesApi.processes(),
    refetchInterval: 15_000,
    staleTime: 10_000,
  })

  if (isLoading) return <div className="h-24 rounded-xl border border-gray-800 bg-gray-900/50 animate-pulse" />
  if (isError || !data) return null

  const maxMem = Math.max(1, ...data.processes.map((p) => p.mem_mb ?? 0))

  return (
    <div className="rounded-xl border border-gray-800 bg-gray-900/50">
      <div className="px-4 py-3 border-b border-gray-800">
        <h2 className="text-sm font-semibold text-gray-200 flex items-center gap-2">
          <Boxes className="h-4 w-4 text-brand-400" />
          {t('What PiTun is using', 'Что использует PiTun')}
        </h2>
        <p className="text-[11px] text-gray-500 mt-0.5">
          {t(
            `CPU is relative to one core (${data.host.cpu_count} total). Process memory is included in the backend container. Host services are counted separately.`,
            `CPU указан в процентах от одного ядра. Всего ядер — ${data.host.cpu_count}. Память процессов уже учтена в контейнере backend. Службы хоста учитываются отдельно.`,
          )}
        </p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-gray-500">
            <tr>
              <th className="px-4 py-2 text-left font-medium">{t('Part', 'Часть')}</th>
              <th className="px-3 py-2 text-left font-medium">{t('Description', 'Описание')}</th>
              <th className="px-3 py-2 text-right font-medium">CPU</th>
              <th className="px-3 py-2 text-left font-medium w-1/3">{t('Memory', 'Память')}</th>
              <th className="px-3 py-2 text-left font-medium">{t('Limit', 'Лимит')}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-800">
            {data.processes.map((p) => {
              const ofLimit = p.mem_limit_mb && p.mem_mb != null ? Math.min(100, Math.round((p.mem_mb / p.mem_limit_mb) * 100)) : null
              const width = p.mem_mb ? Math.max(2, Math.round((p.mem_mb / maxMem) * 100)) : 0
              const hot = ofLimit !== null && ofLimit > 85
              return (
                <tr key={`${p.kind}:${p.name}`}>
                  <td className="px-4 py-1.5">
                    <div className="text-gray-100">{p.name}</div>
                    <div className="text-[11px] text-gray-500">{subtitle(p, t)}</div>
                  </td>
                  <td className="px-3 py-1.5 text-xs text-gray-400 max-w-[22rem]">{describe(p.name, t)}</td>
                  <td className="px-3 py-1.5 text-right tabular-nums text-gray-200">{p.cpu_percent == null ? '—' : p.cpu_percent.toFixed(1) + '%'}</td>
                  <td className="px-3 py-1.5">
                    <div className="flex items-center gap-2">
                      <div className="h-1.5 flex-1 rounded-full bg-gray-800 overflow-hidden">
                        <div className={hot ? 'h-full bg-red-500' : 'h-full bg-brand-500'} style={{ width: `${width}%` }} />
                      </div>
                      <span className="tabular-nums text-gray-300 w-16 text-right">{p.mem_mb == null ? '—' : p.mem_mb.toFixed(p.mem_mb > 0 && p.mem_mb < 1 ? 1 : 0) + ' MB'}</span>
                    </div>
                  </td>
                  <td className="px-3 py-1.5 text-xs text-gray-400 whitespace-nowrap">
                    {p.mem_limit_mb
                      ? <span className={hot ? 'text-red-400' : ''}>{p.mem_limit_mb.toFixed(0)} MB{ofLimit != null && ` (${ofLimit}%)`}</span>
                      : t('none', 'нет')}
                  </td>
                </tr>
              )
            })}
            {data.processes.length === 0 && (
              <tr><td colSpan={5} className="px-4 py-4 text-center text-gray-500">{t('Nothing to show yet.', 'Пока нечего показывать.')}</td></tr>
            )}
          </tbody>
        </table>
      </div>
      {data.docker_error && (
        <p className="px-4 py-2 text-[11px] text-amber-400 border-t border-gray-800">
          {t('Containers are not shown:', 'Контейнеры не показаны:')} {data.docker_error}.
        </p>
      )}
    </div>
  )
}
