import { apiErrorText } from './apiError'

export function panelReadError(error: unknown, direct: boolean, t: (en: string, ru: string) => string) {
  const message = apiErrorText(error, t('The panel did not respond.', 'Панель не ответила.'))
  if (!/timeout|timed out/i.test(message)) return message
  return direct
    ? t('Direct connection timed out. Check the panel address, port and firewall.',
        'Панель не ответила при прямом подключении. Проверьте адрес, порт и правила файрвола.')
    : t('The panel did not respond through the active node. Check the node or try Direct if the panel may see your IP.',
        'Панель не ответила через активную ноду. Проверьте ноду или включите «Напрямую», если панели можно видеть ваш IP.')
}
