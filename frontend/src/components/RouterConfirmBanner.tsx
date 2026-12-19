import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ShieldAlert, Loader2 } from 'lucide-react'

import { networkApi } from '@/api/client'
import { useT } from '@/hooks/useT'

/**
 * Commit-confirm banner for router mode.
 *
 * Router mode has no fallback — PiTun *is* the router — so an apply that
 * breaks the network would otherwise leave nobody able to undo it. The backend
 * reverts to gateway unless a human confirms, and this is where they do it.
 *
 * Rendered app-wide rather than on the Settings page: whoever needs to confirm
 * may well have reloaded the panel, landed on the dashboard, and would never
 * see a banner tucked inside a settings section. It polls fast, because the
 * number it shows is a countdown to the network changing under the user.
 */
export default function RouterConfirmBanner() {
  const t = useT()
  const qc = useQueryClient()

  const { data, dataUpdatedAt } = useQuery({
    queryKey: ['router-mode-pending'],
    queryFn: () => networkApi.routerModePending(),
    refetchInterval: 5_000,
  })

  // Count down from the server's own `seconds_left`, not from its absolute
  // deadline. The watchdog fires on the BOX's clock, and the two clocks need
  // not agree: a box whose RTC is local time while Linux reads it as UTC puts
  // the deadline hours away, and the banner then promised three hours where
  // three minutes were left — the one number here that must never be wrong.
  // A relative figure is immune to the offset; only elapsed time matters.
  const [elapsed, setElapsed] = useState(0)
  useEffect(() => {
    setElapsed(0)
    const id = setInterval(() => setElapsed((e) => e + 1), 1000)
    return () => clearInterval(id)
  }, [dataUpdatedAt])

  const confirm = useMutation({
    mutationFn: () => networkApi.confirmRouterMode(),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['router-mode-pending'] }),
  })

  const trial = data?.lan
  const pendingId = trial?.id ?? (data?.wifi ? 'wifi' : undefined)
  const previous = useRef<string | undefined>(undefined)
  useEffect(() => {
    if (previous.current && !pendingId) {
      // The timer can restore LAN without any action in this tab.
      for (const queryKey of [['router-lan'], ['system', 'settings'], ['network-state'],
        ['network-interfaces'], ['network-setup'], ['router-mode'], ['wifi-capabilities']]) {
        void qc.invalidateQueries({ queryKey })
      }
    }
    previous.current = pendingId
  }, [qc, pendingId])
  const resolve = useMutation({
    mutationFn: ({ id, keep }: { id: string; keep: boolean }) => networkApi.resolveLan(id, keep),
    meta: { inlineError: true },
    onSettled: () => qc.invalidateQueries({ queryKey: ['router-mode-pending'] }),
  })

  if (!data?.pending) return null

  const left = Math.max(0, Math.round((data.seconds_left ?? 0) - elapsed))
  const mm = String(Math.floor(left / 60)).padStart(2, '0')
  const ss = String(left % 60).padStart(2, '0')

  if (trial) {
    const url = 'https://' + trial.new.split('/')[0] + '/router'
    const busy = resolve.isPending || !trial.waiting || !left
    return <div role="status" className="sticky top-0 z-50 border-b border-amber-300 bg-amber-50 px-4 py-3 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200">
      <div className="flex flex-wrap items-center gap-2">
        <ShieldAlert className="h-4 w-4" />
        <strong>{t('Temporary LAN', 'Временная сеть LAN')}</strong>
        <span className="font-mono">{trial.old} → {trial.new}</span>
        <strong className="font-mono tabular-nums">{mm}:{ss}</strong>
      </div>
      <p className="my-2 leading-relaxed">
        {t('Reconnect to LAN and check the new address. Without confirmation the original network will return.',
          'Переподключитесь к LAN и проверьте новый адрес. Без подтверждения вернётся прежняя сеть.')}
        {' '}<a className="break-all font-mono underline" href={url}>{url}</a>
      </p>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="rounded-lg bg-brand-600 px-3 py-2 font-medium text-white disabled:opacity-50"
          disabled={busy} onClick={() => resolve.mutate({ id: trial.id, keep: true })}>
          {t('Keep new LAN', 'Оставить новую сеть')}
        </button>
        <button type="button" className="rounded-lg border border-current px-3 py-2 font-medium disabled:opacity-50"
          disabled={busy} onClick={() => resolve.mutate({ id: trial.id, keep: false })}>
          {t('Restore previous LAN', 'Вернуть прежнюю сеть')}
        </button>
      </div>
      {resolve.isError && resolve.variables.id === trial.id && <p role="alert" className="mt-2">
        {t('No confirmation received. Check the panel at the original address.', 'Подтверждение не получено. Проверьте панель по прежнему адресу.')}
      </p>}
    </div>
  }

  return (
    <div className="sticky top-0 z-50 border-b border-amber-300 dark:border-amber-800/60 bg-amber-50 dark:bg-amber-950/60 px-4 py-2.5">
      <div className="flex items-center gap-3 flex-wrap">
        <ShieldAlert className="h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
        <div className="flex-1 min-w-[16rem] text-[12px] text-amber-900 dark:text-amber-200">
          <span className="font-medium">
            {t('Router mode is on trial.', 'Режим роутера на испытании.')}
          </span>{' '}
          {data.wifi ? t('Check Wi-Fi and confirm. Without confirmation the previous wireless settings will return.',
            'Проверьте Wi-Fi и подтвердите изменение. Без подтверждения вернутся прежние настройки беспроводной сети.') : t(
            'If your network still works, confirm it. Otherwise PiTun switches back to gateway mode by itself — nothing you configured is lost.',
            'Если сеть работает — подтвердите. Иначе PiTun сам вернётся в режим шлюза, ничего из настроенного не потеряется.',
          )}
        </div>
        <span className="font-mono text-[13px] tabular-nums text-amber-900 dark:text-amber-200">
          {mm}:{ss}
        </span>
        <button
          type="button"
          onClick={() => confirm.mutate()}
          disabled={confirm.isPending}
          className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 hover:bg-amber-500 disabled:opacity-50 px-3 py-1.5 text-[12px] font-medium text-white"
        >
          {confirm.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          {t('Everything works — keep it', 'Всё работает — оставить')}
        </button>
      </div>
    </div>
  )
}
