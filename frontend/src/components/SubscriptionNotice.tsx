import { AlertTriangle, Megaphone } from 'lucide-react'
import { useT } from '@/hooks/useT'
import type { Subscription } from '@/types'

export function SubscriptionNotice({ sub }: { sub: Pick<Subscription, 'provider_notice' | 'last_error'> }) {
  const t = useT()
  const notice = sub.provider_notice
  const error = sub.last_error
  if (!notice && !error) return null
  const placeholder = error?.trim().toLowerCase() === 'panel: notice'
  const Icon = error ? AlertTriangle : Megaphone
  return (
    <div className={`mt-2 flex gap-2 rounded-md border px-2.5 py-2 text-xs leading-5 ${error
      ? 'border-amber-500/30 bg-amber-500/5 text-amber-700 dark:text-amber-300'
      : 'border-brand-500/30 bg-brand-500/5 text-brand-700 dark:text-brand-300'}`}>
      <Icon aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="min-w-0 [overflow-wrap:anywhere]">
        {notice && <>
          <div className="font-semibold">{t('Provider message', 'Сообщение провайдера')}</div>
          <div className="whitespace-pre-line" dir="auto">{notice}</div>
        </>}
        {error && <div className={notice ? 'mt-1' : undefined}>
          {placeholder
            ? t('The provider sent no usable nodes. The node list is unchanged.',
                'Провайдер не прислал доступных нод. Список остался без изменений.')
            : <>{t('Refresh failed', 'Ошибка обновления')} · {error}</>}
        </div>}
      </div>
    </div>
  )
}
