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

function ipValue(ip?: string | null, network = false) {
  if (!ip) return null
  const parts = ip.split('.')
  if (parts.length !== 4 || parts.some(p => !/^(0|[1-9][0-9]{0,2})$/.test(p) || +p > 255)) return null
  if (!network && (+parts[0] === 0 || +parts[0] === 127 || +parts[0] >= 224 || ip.startsWith('169.254.'))) return null
  return parts.reduce((n, p) => n * 256 + Number(p), 0)
}

function range(ip: string | null, prefix: number | null, network = false) {
  const value = ipValue(ip, network)
  if (value === null || prefix === null || !Number.isInteger(prefix) || prefix < 1 || prefix > 32) return null
  const size = 2 ** (32 - prefix)
  const first = Math.floor(value / size) * size
  return { first, last: first + size - 1, value }
}

type Range = NonNullable<ReturnType<typeof range>>
const contains = (net: Range, ip: number | null) => ip !== null && ip > net.first && ip < net.last
const overlaps = (a: Range, b: Range) => a.first <= b.last && b.first <= a.last

function parseSubnet(address: string | null | undefined, network = false) {
  if (!address || !/^[^/]+\/[0-9]{1,2}$/.test(address)) return null
  const [ip, prefix] = address.split('/')
  return range(ip, Number(prefix), network)
}

function formatIp(value: number) {
  return [24, 16, 8, 0].map(bits => (value >>> bits) & 255).join('.')
}

// Mirrors dhcp.default_pool_for without materializing every address in a wide LAN.
function automaticPool(net: Range) {
  if (net.last - net.first < 5) return null
  const middle = (net.first + net.last + 1) / 2
  return net.value < middle
    ? [formatIp(middle), formatIp(net.last - 1)]
    : [formatIp(net.first + 2), formatIp(middle - 1)]
}

const lanCandidates = ['192.168.42.1', '192.168.43.1', '192.168.44.1', '10.42.0.1', '172.20.42.1']

// A recommendation never becomes the address used for Apply. Only the kernel
// (or the running router's LAN bridge) can supply that address.
function recommendLan({ ports, host }: NetworkSnapshot, proposedWan: Range | null) {
  if (!ports.setup) return null
  const occupied = [
    proposedWan, range(host.ip, host.cidr), range(host.gateway, 32),
    ...ports.items.map(port => range(port.ipv4, port.cidr)),
    ...ports.setup.networks.map(entry => parseSubnet(entry.cidr, true)),
  ]
  for (const ip of lanCandidates) {
    const subnet = range(ip, 24)!
    if (!occupied.some(other => other && overlaps(subnet, other))) {
      return { ip, cidr: ip + '/24', alternative: ip !== lanCandidates[0], subnet }
    }
  }
  return null
}

type Translate = (en: string, ru: string) => string

function reviewDhcp(
  subnet: Range, cfg: Pick<NetworkDraft, 'dhcp_pool_start' | 'dhcp_pool_end'>,
  ports: InterfaceInventory, t: Translate,
) {
  const auto = !cfg.dhcp_pool_start && !cfg.dhcp_pool_end
  const pool = auto ? automaticPool(subnet) : null
  const start = ipValue(pool?.[0] ?? cfg.dhcp_pool_start)
  const end = ipValue(pool?.[1] ?? cfg.dhcp_pool_end)
  let error: string | undefined
  if (auto && !pool) {
    error = t('LAN is too small for automatic DHCP. Use a larger subnet or disable DHCP.', 'Для автоматического DHCP нужно больше адресов. Расширьте подсеть LAN или отключите DHCP.')
  } else if (start === null || end === null || !contains(subnet, start) || !contains(subnet, end) || start > end) {
    error = t('Enter an ordered DHCP range inside LAN, or clear both fields.', 'Задайте диапазон DHCP по возрастанию внутри LAN или очистите оба поля.')
  } else if (start <= subnet.value && end >= subnet.value) {
    error = t('The DHCP pool includes PiTun IP.', 'Диапазон DHCP включает адрес PiTun IP.')
  } else {
    const alias = ports.setup?.networks.find(n => {
      const ip = n.source === 'address' && ipValue(n.cidr.split('/')[0])
      return ip && start <= ip && ip <= end
    })
    if (alias) {
      error = t('Choose a DHCP range that excludes this local IP', 'Задайте диапазон DHCP без этого адреса коробки') + ' · ' + alias.cidr.split('/')[0]
    }
  }
  return { pool, error }
}

export function reviewNetwork(snapshot: NetworkSnapshot, draft: NetworkDraft, t: Translate) {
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
  const isStatic = cfg.wan_mode === 'static'
  const uplink = isStatic ? parseSubnet(cfg.wan_static_address)
    : !wan || cfg.wan_mode === 'pppoe' || Number(cfg.wan_vlan_id) > 0 ? null : range(wan.ipv4, wan.cidr)
  const networks = ports.setup?.networks ?? []
  const saved = networks.filter(n => n.device === lan?.name && n.source === 'saved')
  const newLan = router && settings.operating_mode !== 'router' && !pending &&
    lan && wan && lan.name !== wan.name && !lan.ipv4 && !lan.master && !lan.wireless && !wan.wireless &&
    !lan.is_default_route && lan.name !== host.interface && !settings.wifi_enabled && !settings.lan_extra_interfaces &&
    !networks.some(n => n.device === lan.name && n.source !== 'route') && (!isStatic || !!uplink)
  const suggestion = newLan ? recommendLan(snapshot, uplink) : null
  const planned = subnet ?? suggestion?.subnet
  const dhcp = router && planned && cfg.dhcp_enabled !== false ? reviewDhcp(planned, cfg, ports, t) : null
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
  if (router && lan?.master && runtime?.lan_interface !== lan.name) {
    errors.push(t('This port belongs to a bridge or bond. Choose a separate LAN port.', 'Этот порт входит в мост или объединение. Выберите отдельный порт LAN.'))
  }
  if (!lan) errors.push(t('Select a LAN port.', 'Выберите порт LAN.'))
  else if (router && !lan.ipv4 && saved.length) {
    errors.push(t('Saved LAN address. Connect the cable and recheck before applying.', 'У LAN есть сохранённый адрес. Подключите кабель и повторите проверку перед применением.') + ' ' + saved.map(n => n.cidr).join(', '))
  } else if (newLan && !ports.setup) {
    errors.push(t('Could not inspect host addresses and routes. Recheck before choosing a LAN IPv4.', 'Не удалось прочитать адреса и маршруты коробки. Повторите проверку перед выбором IPv4 для LAN.'))
  } else if (newLan && !suggestion) {
    errors.push(t('All suggested LAN subnets overlap existing networks. Choose a different static IPv4 subnet.', 'Все предложенные подсети LAN пересекаются с существующими сетями. Выберите другую подсеть для статического IPv4.'))
  } else if (suggestion) {
    errors.push(t('Waiting for a static IPv4 address on', 'Ожидаем постоянный IPv4 на порту') + ' ' + lan.name + '.')
  } else if (!proposal || !subnet || !contains(subnet, subnet.value)) {
    errors.push(t('LAN needs a usable IPv4 address and prefix. Assign one on the box, then recheck.', 'Нужен IPv4 с маской для локальной сети. Задайте его на LAN-порту коробки и повторите проверку.'))
  } else {
    const bridgeHasLink = router && lan.master && runtime?.lan_interface === lan.name && runtime.lan_address &&
      ports.items.some(p => p.name !== lan.name && p.master === lan.master && p.up && p.carrier)
    if ((!lan.up || !lan.carrier) && !bridgeHasLink) {
      warnings.push(t('Check the LAN cable and link before continuing.', 'Проверьте кабель и состояние соединения LAN.'))
    }
    const otherAddresses = networks.filter(n => n.source === 'address' && n.device !== lan.name && n.device !== lan.master)
    if (ports.items.some(p => p.name !== lan.name && p.ipv4 === lan.ipv4) ||
        otherAddresses.some(n => n.cidr.split('/')[0] === lan.ipv4)) {
      errors.push(t('Another port has the same IPv4 address as LAN.', 'Этот IPv4 уже назначен другому порту коробки.'))
    }
    if (!router) {
      if (host.interface !== lan.name) errors.push(t('Select the interface with the default route or use advanced network settings.', 'Выберите интерфейс с маршрутом по умолчанию или настройте сеть вручную в «Настройках».'))
      else if (host.ip !== lan.ipv4 || host.cidr !== lan.cidr) errors.push(t('Interface data changed. Recheck the network.', 'Данные интерфейса изменились. Повторите проверку.'))
      if (!host.gateway) errors.push(t('No default gateway detected. Check your router and LAN settings.', 'Шлюз по умолчанию не найден. Проверьте подключение к роутеру.'))
      else if (ports.items.some(p => p.ipv4 === host.gateway) || networks.some(n => n.source === 'address' && n.cidr.split('/')[0] === host.gateway)) errors.push(t('Routing loop. The gateway is the box itself. Correct the host route first.', 'Петля маршрутизации. Шлюз указывает на саму коробку. Исправьте маршрут хоста.'))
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
      if (wan && wan.name !== lan.name && uplink && overlaps(subnet, uplink)) {
        errors.push(t('WAN and LAN subnets overlap. Use different networks.', 'Подсети WAN и LAN пересекаются. Выберите разные сети.'))
      }
      const conflict = networks.find(n => {
        if (n.device === lan.name || (lan.master && n.device === lan.master)) return false
        // The primary WAN address is checked above. A secondary IP on
        // the same WAN can still conflict even if its primary IP is fine.
        if (wan && n.device === wan.name && (n.source !== 'address' || n.cidr === wan.ipv4 + '/' + wan.cidr)) return false
        const other = parseSubnet(n.cidr, true)
        return other && overlaps(subnet, other)
      })
      if (conflict) {
        const detail = [conflict.cidr, conflict.device].filter(Boolean).join(' · ')
        const message = t('LAN overlaps another network on this box', 'LAN пересекается с другой сетью коробки') + ' · ' + detail
        if (conflict.source === 'address') errors.push(message)
        else warnings.push(message)
      }
    }
  }
  if (router) {
    if (wan && isStatic) {
      const gateway = ipValue(cfg.wan_static_gateway)
      if (!uplink || !contains(uplink, uplink.value) || !contains(uplink, gateway) || gateway === uplink.value) errors.push(t('Check the static WAN address, prefix and gateway.', 'Проверьте статический адрес WAN, его префикс и шлюз.'))
      if (cfg.wan_static_dns && cfg.wan_static_dns.split(/[,\s]+/).some(s => ipValue(s) === null)) errors.push(t('Check the WAN DNS addresses.', 'Проверьте адреса DNS для WAN.'))
    } else if (wan && !uplink) warnings.push(t('Check the WAN subnet after the provider assigns an address.', 'Проверьте подсеть WAN после получения адреса от провайдера.'))
    if (dhcp?.error) errors.push(dhcp.error)
    if (subnet && !ports.setup) warnings.push(t('Could not inspect additional addresses and routes. Check them before applying.', 'Не удалось прочитать дополнительные адреса и маршруты. Проверьте их перед применением.'))
    const panelIp = suggestion?.ip ?? proposal?.gateway_ip
    if (panelIp && ports.setup && !ports.setup.panel_ips?.includes(panelIp)) {
      warnings.push(ports.setup.panel_ips
        ? t('The panel certificate does not cover this LAN IP. Keep your trusted panel address for HTTPS.', 'В сертификате панели нет этого IP LAN. Для HTTPS сохраните адрес, по которому панель уже открывается без предупреждений.')
        : t('Could not check the HTTPS certificate for this LAN IP.', 'Не удалось проверить сертификат HTTPS для этого IP LAN.'))
    }
    if (!wan) errors.push(t('Select a WAN port.', 'Выберите порт WAN.'))
    else if (wan.name === lan?.name) errors.push(t('WAN and LAN need separate ports.', 'Для WAN и LAN нужны разные порты.'))
    if (!/^\d{1,4}$/.test(String(cfg.wan_vlan_id ?? 0)) || Number(cfg.wan_vlan_id) > 4094) errors.push(t('VLAN must be 0–4094.', 'Для VLAN укажите 0–4094.'))
    if (cfg.wan_mode === 'pppoe' && (!cfg.wan_pppoe_user?.trim() || (!draft.wan_pppoe_password && settings.wan_mode !== 'pppoe'))) {
      errors.push(t('Enter the PPPoE credentials provided by your ISP.', 'Введите данные PPPoE от провайдера.'))
    }
  }
  return { errors, warnings: [...new Set(warnings)], proposal, suggestion, pool: dhcp?.pool ?? null, router, lan, wan, cfg }
}
