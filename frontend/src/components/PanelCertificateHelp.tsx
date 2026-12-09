import { useT } from '@/hooks/useT'

export function PanelCertificateHelp() {
  const t = useT()
  return <details className="rounded-lg border border-gray-800 p-3 text-sm">
    <summary className="cursor-pointer font-medium">{t('Which certificates do I install?', 'Какие сертификаты установить в браузер?')}</summary>
    <div className="mt-3 space-y-3">
      <p>{t('The panel CA (.crt) verifies the box you are opening. Download it directly from the local interface of each box you use.',
        'CA панели (.crt) позволяет браузеру проверить подлинность коробки. Скачайте его из локального интерфейса каждой коробки, к которой подключаетесь.')}</p>
      <p>{t('Your personal browser certificate (.p12) works across the group. Under Access, select the allowed boxes and issue the certificate. You can change that list later.',
        'Личный сертификат браузера (.p12) действует на всю группу. В разделе «Доступ» выберите разрешённые коробки и выдайте сертификат. Список можно менять без перевыпуска.')}</p>
      {[
        ['Chrome / Edge · Windows', t('Open the panel CA and choose Install certificate → Current User → Trusted Root Certification Authorities. Open your .p12, select Current User → Personal and enter its export password.',
          'Откройте CA панели → «Установить сертификат» → «Текущий пользователь» → «Поместить все сертификаты в следующее хранилище» → «Доверенные корневые центры сертификации». Затем откройте .p12, выберите «Текущий пользователь» → «Личное» и введите пароль экспорта.')],
        ['Firefox · Windows / macOS / Linux', t('Open Settings → Privacy & Security → Certificates → View Certificates. Under Authorities, import the panel CA and trust it to identify websites. Under Your Certificates, import the .p12 and enter its password.',
          'Откройте «Настройки» → «Приватность и защита» → «Сертификаты» → «Просмотр сертификатов». На вкладке центров сертификации импортируйте CA панели и разрешите доверять ему для идентификации сайтов. На вкладке «Ваши сертификаты» импортируйте .p12 и введите пароль.')],
        ['Safari / Chrome · macOS', t('In Keychain Access, import the panel CA into the login keychain. Open its Trust settings and select Always Trust for SSL. Import your .p12 into the same keychain with its password.',
          'В «Связке ключей» импортируйте CA панели в связку «Вход». Откройте его настройки доверия и для SSL выберите «Всегда доверять». В ту же связку импортируйте .p12 и введите пароль.')],
        ['Safari · iPhone / iPad', t('Open the panel CA on the device and install the downloaded profile in Settings → General → VPN & Device Management. Enable it under General → About → Certificate Trust Settings. Open your .p12, install its profile and enter the export password.',
          'Откройте CA панели на устройстве и установите загруженный профиль в «Настройки» → «Основные» → «VPN и управление устройством». В разделе «Основные» → «Об этом устройстве» → «Доверие сертификатам» включите доверие к этому CA. Откройте .p12, установите его профиль и введите пароль экспорта.')],
        ['Chrome · Android', t('Search Settings for “Install a certificate”. Choose CA certificate for the panel CA. For your .p12 choose VPN & app user certificate, enter the password and give it a recognizable name. Menu names vary by device.',
          'Найдите в настройках «Установить сертификат». Для CA панели выберите «Сертификат ЦС». Для .p12 выберите пользовательский сертификат VPN и приложений, введите пароль и задайте узнаваемое имя. Названия пунктов зависят от устройства.')],
      ].map(([label, steps]) => <details key={label}><summary className="cursor-pointer">{label}</summary><p className="mt-1">{steps}</p></details>)}
      <p>{t('Reopen the panel by its DNS name. When prompted, select your personal certificate, then sign in to PiTun.',
        'Снова откройте панель по её DNS-имени. Когда браузер предложит выбрать сертификат, укажите личный сертификат, затем войдите в PiTun.')}</p>
    </div>
  </details>
}
