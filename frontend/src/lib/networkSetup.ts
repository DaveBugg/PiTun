import type { GatewayLanSettings, HostInterface, InterfaceInventory, NetworkState, RouterModeStatus } from '@/api/client'
import type { SystemSettings } from '@/types'

export function gatewayLanFor(port: HostInterface): GatewayLanSettings | null {
  const { ipv4, cidr, name } = port
  if (!/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}$/.test(name)) return null
  if (!ipv4 || cidr === null || !Number.isInteger(cidr) || cidr < 0 || cidr > 32) return null

  const parts = ipv4.split('.')
  if (parts.length !== 4 || parts.some(part => !/^(0|[1-9][0-9]{0,2})$/.test(part) || Number(part) > 255)) {
    return null
  }
  const octets = parts.map(Number)
  const first = octets[0]
  if (first === 0 || first === 127 || first >= 224 || (first === 169 && octets[1] === 254)) return null

  const subnet = octets.map((octet, index) => {
    const bits = Math.max(0, Math.min(8, cidr - index * 8))
    const blockSize = 2 ** (8 - bits)
    return Math.floor(octet / blockSize) * blockSize
  })

  return {
    interface: name,
    gateway_ip: ipv4,
    lan_cidr: `${subnet.join('.')}/${cidr}`,
    lan_interface: name,
  }
}

export interface NetworkSnapshot {
  ports: InterfaceInventory
  host: NetworkState
  settings: SystemSettings
  pending: boolean
  runtime?: RouterModeStatus
}

export type NetworkDraft = Pick<SystemSettings,
  'operating_mode' | 'wan_interface' | 'lan_interface' | 'wan_mode' | 'wan_static_address' |
  'wan_static_gateway' | 'wan_static_dns' | 'wan_pppoe_user' | 'wan_mac_clone' |
  'dhcp_enabled' | 'dhcp_pool_start' | 'dhcp_pool_end'
> & { wan_vlan_id?: string; wan_pppoe_password?: string }

export function suggestedLan({ ports, host, settings }: NetworkSnapshot, router: boolean) {
  if (router) return settings.operating_mode === 'router' ? settings.lan_interface || '' : ''
  const usable = ports.items.filter(gatewayLanFor)
  return usable.find(p => p.name === host.interface)?.name ??
    usable.find(p => p.name === settings.interface)?.name ?? (usable.length === 1 ? usable[0].name : '')
}

function ipValue(ip?: string | null) {
  if (!ip) return null
  const parts = ip.split('.')
  if (parts.length !== 4 || parts.some(p => !/^(0|[1-9][0-9]{0,2})$/.test(p) || +p > 255)) return null
  if (+parts[0] === 0 || +parts[0] === 127 || +parts[0] >= 224 || ip.startsWith('169.254.')) return null
  return parts.reduce((n, p) => n * 256 + Number(p), 0)
}

function range(ip: string | null, prefix: number | null) {
  const value = ipValue(ip)
  if (value === null || prefix === null || !Number.isInteger(prefix) || prefix < 1 || prefix > 32) return null
  const size = 2 ** (32 - prefix)
  const first = Math.floor(value / size) * size
  return { first, last: first + size - 1, value }
}

type Range = NonNullable<ReturnType<typeof range>>
const contains = (net: Range, ip: number | null) => ip !== null && ip > net.first && ip < net.last
const overlaps = (a: Range, b: Range) => a.first <= b.last && b.first <= a.last

export function reviewNetwork(snapshot: NetworkSnapshot, draft: NetworkDraft, t: (en: string, ru: string) => string) {
  const { host, ports, settings, pending } = snapshot
  const cfg = { ...settings, ...draft }
  const router = cfg.operating_mode === 'router'
  const selected = ports.items.find(p => p.name === (draft.lan_interface ?? suggestedLan(snapshot, router)))
  const runtime = snapshot.runtime
  const lan = router && selected && runtime?.lan_interface === selected.name && runtime.lan_address && runtime.lan_prefix
    ? { ...selected, ipv4: runtime.lan_address, cidr: runtime.lan_prefix } : selected
  const wan = router ? ports.items.find(p => p.name === cfg.wan_interface) : undefined
  const proposal = lan && gatewayLanFor(lan)
  const subnet = lan && range(lan.ipv4, lan.cidr)
  const errors: string[] = []
  const warnings: string[] = []
  if (pending) errors.push(t('A router change is awaiting confirmation. Resolve it in the banner, then recheck.', 'Уже идёт проверка режима роутера. Дождитесь отката или подтвердите работу в верхней панели и повторите проверку.'))
  if (router && (!ports.router_capable || ports.items.length < 2)) {
    errors.push(t('Router mode needs two physical ports.', 'Для режима роутера нужны два физических порта.'))
  }
  if (!router && settings.operating_mode === 'router') {
    errors.push(t('To stop an active router, first restore your upstream router and switch modes on the Router page.', 'Сначала восстановите основной роутер и отключите действующий режим роутера на странице «Роутер».'))
  }
  if (router && (settings.lan_extra_interfaces || settings.wifi_enabled)) {
    errors.push(t('Use the Router page to preserve your bridge or Wi-Fi configuration.', 'Для сети с мостом или Wi-Fi продолжите на странице «Роутер», где видны все порты и настройки.'))
  }
  if (!lan) errors.push(t('Select a LAN port.', 'Выберите порт LAN.'))
  else if (!proposal || !subnet || !contains(subnet, subnet.value)) {
    errors.push(t('LAN needs a usable IPv4 address and prefix. Assign one on the box, then recheck.', 'Нужен IPv4 с маской для локальной сети. Задайте его на LAN-порту коробки и повторите проверку.'))
  } else {
    if (!lan.up || !lan.carrier) warnings.push(t('Check the LAN cable and link before continuing.', 'Проверьте кабель и состояние соединения LAN.'))
    if (ports.items.some(p => p.name !== lan.name && p.ipv4 === lan.ipv4)) {
      errors.push(t('Another port has the same IPv4 address as LAN.', 'Этот IPv4 уже назначен другому порту коробки.'))
    }
    if (!router) {
      if (host.interface !== lan.name) errors.push(t('Select the interface with the default route or use advanced network settings.', 'Выберите интерфейс с маршрутом по умолчанию или настройте сеть вручную в «Настройках».'))
      else if (host.ip !== lan.ipv4 || host.cidr !== lan.cidr) errors.push(t('Interface data changed. Recheck the network.', 'Данные интерфейса изменились. Повторите проверку.'))
      if (!host.gateway) errors.push(t('No default gateway detected. Check your router and LAN settings.', 'Шлюз по умолчанию не найден. Проверьте подключение к роутеру.'))
      else if (ports.items.some(p => p.ipv4 === host.gateway)) errors.push(t('Routing loop. The gateway is the box itself. Correct the host route first.', 'Петля маршрутизации. Шлюз указывает на саму коробку. Исправьте маршрут хоста.'))
      else if (!contains(subnet, ipValue(host.gateway))) errors.push(t('The upstream gateway must be a usable address inside the LAN subnet.', 'Адрес роутера должен быть доступным адресом внутри подсети LAN.'))
      if (host.mode === 'dhcp') warnings.push(t('Reserve the box address. Exclude it from changes to the DHCP gateway handed to clients.', 'Закрепите адрес коробки. Исключите её из изменения шлюза, который DHCP выдаёт клиентам.'))
      if (!host.dns.length) warnings.push(t('No host DNS servers detected. Check name resolution.', 'DNS-серверы коробки не найдены. Проверьте открытие сайтов по имени.'))
      if (ports.items.some(p => {
        const other = range(p.ipv4, p.cidr)
        return p.name !== lan.name && other && overlaps(subnet, other)
      })) warnings.push(t('Another port shares this subnet. Check the return route.', 'Подсеть пересекается с сетью другого порта. Проверьте обратный маршрут.'))
      warnings.push(...host.warnings)
    } else {
      if (lan.wireless || wan?.wireless) errors.push(t('Use the Router page for wireless port roles.', 'Для настройки беспроводных портов откройте «Роутер».'))
      if (lan.name === host.interface && host.mode === 'dhcp') errors.push(t('Set a static LAN IPv4 on the box before switching.', 'Сначала задайте постоянный IPv4 для LAN в системе коробки.'))
      const start = ipValue(cfg.dhcp_pool_start)
      const end = ipValue(cfg.dhcp_pool_end)
      if (cfg.dhcp_enabled !== false && (cfg.dhcp_pool_start || cfg.dhcp_pool_end)) {
        if (start === null || end === null || !contains(subnet, start) || !contains(subnet, end) || start > end) {
          errors.push(t('Enter an ordered DHCP range inside LAN, or clear both fields.', 'Задайте диапазон DHCP по возрастанию внутри LAN или очистите оба поля.'))
        } else if (start <= subnet.value && end >= subnet.value) {
          errors.push(t('The DHCP pool includes PiTun IP.', 'Диапазон DHCP включает адрес PiTun IP.'))
        }
      }
      if (wan && wan.name !== lan.name) {
        const isStatic = cfg.wan_mode === 'static'
        const [ip, prefix] = (cfg.wan_static_address || '').split('/')
        const uplink = isStatic
          ? (/^[^/]+\/[0-9]{1,2}$/.test(cfg.wan_static_address || '') ? range(ip, Number(prefix)) : null)
          : (cfg.wan_mode === 'pppoe' || Number(cfg.wan_vlan_id) > 0) ? null : range(wan.ipv4, wan.cidr)
        if (uplink && overlaps(subnet, uplink)) errors.push(t('WAN and LAN subnets overlap. Use different networks.', 'Подсети WAN и LAN пересекаются. Выберите разные сети.'))
        if (!isStatic && !uplink) warnings.push(t('Check the WAN subnet after the provider assigns an address.', 'Проверьте подсеть WAN после получения адреса от провайдера.'))
        if (isStatic) {
          const gateway = ipValue(cfg.wan_static_gateway)
          if (!uplink || !contains(uplink, uplink.value) || !contains(uplink, gateway) || gateway === uplink.value) errors.push(t('Check the static WAN address, prefix and gateway.', 'Проверьте статический адрес WAN, его префикс и шлюз.'))
          if (cfg.wan_static_dns && cfg.wan_static_dns.split(/[,\s]+/).some(s => ipValue(s) === null)) errors.push(t('Check the WAN DNS addresses.', 'Проверьте адреса DNS для WAN.'))
        }
      }
    }
  }
  if (router) {
    if (!wan) errors.push(t('Select a WAN port.', 'Выберите порт WAN.'))
    else if (wan.name === lan?.name) errors.push(t('WAN and LAN need separate ports.', 'Для WAN и LAN нужны разные порты.'))
    if (!/^\d{1,4}$/.test(String(cfg.wan_vlan_id ?? 0)) || Number(cfg.wan_vlan_id) > 4094) errors.push(t('VLAN must be 0–4094.', 'Для VLAN укажите 0–4094.'))
    if (cfg.wan_mode === 'pppoe' && (!cfg.wan_pppoe_user?.trim() || (!draft.wan_pppoe_password && settings.wan_mode !== 'pppoe'))) {
      errors.push(t('Enter the PPPoE credentials provided by your ISP.', 'Введите данные PPPoE от провайдера.'))
    }
  }
  return { errors, warnings: [...new Set(warnings)], proposal, router, lan, wan, cfg }
}
