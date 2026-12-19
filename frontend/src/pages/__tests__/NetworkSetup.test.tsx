import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'

import { diagnosticsApi, networkApi, systemApi, type HostInterface } from '@/api/client'
import { ConfirmProvider } from '@/components/ConfirmModal'
import { reviewNetwork, type NetworkSnapshot } from '@/lib/networkSetup'
import { NetworkSetup, SetupEntry } from '@/pages/NetworkSetup'
import type { SystemSettings } from '@/types'

function port(name: string, ipv4: string, cidr = 25): HostInterface {
  return { name, ipv4, cidr, mac: '', up: true, carrier: true, is_default_route: name === 'lan0',
    wireless: false, ap_capable: null, wifi_detail: '', wifi_modes: [] }
}

function snapshot(): NetworkSnapshot {
  return {
    ports: { items: [port('lan0', '192.0.2.130'), port('wan0', '198.51.100.10', 24)], count: 2, router_capable: true },
    host: { interface: 'lan0', mode: 'static', manager: 'ifupdown', ip: '192.0.2.130', cidr: 25,
      gateway: '192.0.2.129', dns: ['192.0.2.129'], warnings: [] },
    settings: { operating_mode: 'gateway', interface: 'old0', lan_cidr: '192.0.2.0/24', router_ip: '192.0.2.1',
      wan_mode: 'dhcp', dhcp_enabled: true } as SystemSettings,
    pending: false,
  }
}

const english = (en: string) => en
const router = { operating_mode: 'router', lan_interface: 'lan0', wan_interface: 'wan0' } as const

function freshRouter(data = snapshot(), upstream = '192.168.50') {
  const [lan, wan] = data.ports.items
  Object.assign(lan, { ipv4: null, cidr: null, is_default_route: false })
  Object.assign(wan, { ipv4: upstream + '.20', cidr: 24, is_default_route: true })
  Object.assign(data.host, { interface: wan.name, ip: wan.ipv4, cidr: 24, gateway: upstream + '.1' })
  data.ports.setup = { networks: [], panel_ips: [wan.ipv4!] }
  return data
}

it.each(['192.168.50', '192.168.40', '192.168.42'])('keeps gateway mode in the actual %s subnet', upstream => {
  const data = freshRouter(snapshot(), upstream)
  const review = reviewNetwork(data, {}, english)
  expect(review.errors).toEqual([])
  expect(review.suggestion).toBeNull()
  expect(review.proposal).toMatchObject({ gateway_ip: upstream + '.20', lan_cidr: upstream + '.0/24' })
  data.ports.setup!.networks.push({ device: 'br0', source: 'address', cidr: upstream + '.1/24' })
  expect(reviewNetwork(data, {}, english).errors.join()).toContain('Routing loop')
})

it.each([
  ['192.168.50', '192.168.42.1'],
  ['192.168.40', '192.168.42.1'],
  ['192.168.42', '192.168.43.1'],
])('suggests a separate LAN for WAN %s and never saves the suggestion as a live IP', (upstream, expected) => {
  const data = freshRouter(snapshot(), upstream)
  const review = reviewNetwork(data, router, english)
  expect(review.suggestion?.cidr).toBe(expected + '/24')
  expect(review.proposal).toBeNull()
  expect(review.errors.join()).toContain('Waiting for a static IPv4')
  const prefix = expected.slice(0, -1)
  expect(review.pool).toEqual([prefix + '128', prefix + '254'])
  expect(review.warnings.join()).toContain('certificate does not cover')
  data.ports.setup!.panel_ips = [expected]
  expect(reviewNetwork(data, router, english).warnings.join()).not.toContain('certificate')
})

it('accounts for draft WAN, a secondary address, a VPN route and a saved profile together', () => {
  const data = freshRouter()
  const draft = { ...router, wan_mode: 'static', wan_static_address: '192.168.43.20/23',
    wan_static_gateway: '192.168.43.1' } as const
  expect(reviewNetwork(data, draft, english).suggestion?.ip).toBe('192.168.44.1')
  data.ports.setup!.networks = [
    { source: 'address', device: 'br0', cidr: '192.168.44.129/25' },
    { source: 'route', device: 'wg0', cidr: '10.42.0.200/32' },
  ]
  expect(reviewNetwork(data, draft, english).suggestion?.ip).toBe('172.20.42.1')
  data.ports.setup!.networks.push({ source: 'saved', device: 'eth2', cidr: '172.20.42.2/24' })
  const review = reviewNetwork(data, draft, english)
  expect(review.suggestion).toBeNull()
  expect(review.errors.join()).toContain('All suggested LAN subnets overlap')
})

it('treats a wide WAN or extra physical port as occupied even without a connected route', () => {
  const data = freshRouter()
  data.ports.items[1].cidr = 16
  data.ports.items.push(port('lan2', '10.42.0.8', 24))
  expect(reviewNetwork(data, router, english).suggestion?.ip).toBe('172.20.42.1')
})

it('honours both halves of a split default route', () => {
  const data = freshRouter()
  data.ports.setup!.networks = ['0.0.0.0/1', '128.0.0.0/1'].map(cidr => ({ source: 'route', device: 'wg0', cidr }))
  expect(reviewNetwork(data, router, english).suggestion).toBeNull()
})

it('checks a secondary LAN IP against the automatic and explicit DHCP pool', () => {
  const data = freshRouter()
  Object.assign(data.ports.items[0], { ipv4: '192.168.42.1', cidr: 24 })
  data.ports.setup!.networks = [{ source: 'address', device: 'lan0', cidr: '192.168.42.200/24' }]
  const manual = { ...router, dhcp_pool_start: '192.168.42.10', dhcp_pool_end: '192.168.42.200' }
  expect(reviewNetwork(data, router, english).errors.join()).toContain('192.168.42.200')
  expect(reviewNetwork(data, manual, english).errors.join()).toContain('192.168.42.200')
  expect(reviewNetwork(data, { ...manual, dhcp_pool_end: '192.168.42.199' }, english).errors).toEqual([])
  data.ports.setup!.networks[0].device = 'wan0'
  expect(reviewNetwork(data, { ...router, dhcp_enabled: false }, english).errors.join()).toContain('overlap')
})

it('never offers an address on partial scans, offline profiles, bridge ports or an existing router', () => {
  const data = freshRouter()
  data.ports.setup = null
  expect(reviewNetwork(data, router, english).errors.join()).toContain('Could not inspect')
  data.ports.setup = { networks: [{ source: 'saved', device: 'lan0', cidr: '192.168.40.1/24' }], panel_ips: null }
  const offline = reviewNetwork(data, router, english)
  expect(offline.errors.join()).toContain('192.168.40.1/24')
  expect(offline.suggestion).toBeNull()
  expect(offline.proposal).toBeNull()
  data.ports.setup.networks = []
  data.ports.items[0].master = 'br0'
  expect(reviewNetwork(data, router, english).suggestion).toBeNull()
  data.ports.items[0].master = ''
  Object.assign(data.settings, router)
  expect(reviewNetwork(data, {}, english).suggestion).toBeNull()
})

it('uses the existing static LAN on reruns and validates the DHCP range against it', () => {
  const data = freshRouter()
  Object.assign(data.settings, router)
  Object.assign(data.ports.items[0], { ipv4: '192.168.40.254', cidr: 24 })
  data.ports.setup!.networks = [{ source: 'route', device: 'lan0', cidr: '192.168.40.0/24' }]
  const live = reviewNetwork(data, {}, english)
  expect(live.errors).toEqual([])
  expect(live.proposal?.gateway_ip).toBe('192.168.40.254')
  expect(live.suggestion).toBeNull()
  expect(live.pool).toEqual(['192.168.40.2', '192.168.40.127'])
  const old = { dhcp_pool_start: '192.168.42.2', dhcp_pool_end: '192.168.42.254' }
  expect(reviewNetwork(data, old, english).errors.join()).toContain('ordered DHCP')
  expect(reviewNetwork(data, { ...old, dhcp_enabled: false }, english).errors).toEqual([])
  data.ports.items[0].cidr = 30
  expect(reviewNetwork(data, {}, english).errors.join()).toContain('too small')
})

it.each([
  ['missing address', null, 'No default gateway'],
  ['loop', '192.0.2.130', 'Routing loop'],
  ['another local port', '198.51.100.10', 'Routing loop'],
  ['wrong subnet', '192.0.2.1', 'inside the LAN'],
  ['network address', '192.0.2.128', 'inside the LAN'],
  ['broadcast', '192.0.2.255', 'inside the LAN'],
] as const)('rejects a gateway conflict: %s', (_, gateway, message) => {
  const data = snapshot()
  data.host.gateway = gateway
  expect(reviewNetwork(data, {}, english).errors.join()).toContain(message)
})

it('rejects mismatched roles, partial detection and outstanding rollback windows', () => {
  const data = snapshot()
  expect(reviewNetwork(data, router, english).errors).toEqual([])
  expect(reviewNetwork(data, { ...router, wan_interface: 'lan0' }, english).errors.join()).toContain('separate ports')
  data.ports.items[1].ipv4 = '192.0.2.1'
  expect(reviewNetwork(data, router, english).errors.join()).toContain('overlap')
  data.ports.items[0].ipv4 = null
  data.ports.router_capable = false
  expect(reviewNetwork(data, router, english).errors.join()).toMatch(/two physical ports.*IPv4/)
  expect(reviewNetwork({ ...snapshot(), pending: true }, {}, english).errors.join()).toContain('awaiting confirmation')
})

it('checks static WAN subnet, DHCP bounds, PPPoE and VLAN', () => {
  const check = (d: Parameters<typeof reviewNetwork>[1]) => reviewNetwork(snapshot(), { ...router, ...d }, english).errors.join()
  expect(check({ wan_mode: 'static', wan_static_address: '192.0.2.1/24', wan_static_gateway: '192.0.2.2' })).toContain('overlap')
  expect(check({ wan_mode: 'static', wan_static_address: '198.51.100.1/24', wan_static_gateway: '192.0.2.2' })).toContain('static WAN')
  expect(check({ dhcp_pool_start: '192.0.2.129', dhcp_pool_end: '192.0.2.150' })).toContain('includes PiTun IP')
  expect(check({ dhcp_pool_start: '192.0.2.254', dhcp_pool_end: '192.0.2.200' })).toContain('ordered')
  expect(check({ dhcp_pool_start: '192.0.2.127', dhcp_pool_end: '192.0.2.200' })).toContain('ordered')
  expect(check({ dhcp_pool_start: '192.0.2.131', dhcp_pool_end: '192.0.2.254' })).toBe('')
  expect(check({ wan_mode: 'pppoe', wan_vlan_id: '4095' })).toMatch(/VLAN.*PPPoE/)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  localStorage.clear()
})

function setup(initial = '/', dismissed = false) {
  const data = snapshot()
  vi.spyOn(diagnosticsApi, 'ipv6').mockRejectedValue(new Error('offline'))
  vi.spyOn(systemApi, 'networkSetupDismissed').mockResolvedValue(dismissed)
  const dismiss = vi.spyOn(systemApi, 'dismissNetworkSetup').mockResolvedValue(undefined)
  vi.spyOn(networkApi, 'interfaces').mockResolvedValue(data.ports)
  vi.spyOn(networkApi, 'setupInterfaces').mockResolvedValue(data.ports)
  const host = vi.spyOn(networkApi, 'getState').mockResolvedValue(data.host)
  vi.spyOn(networkApi, 'routerModePending').mockResolvedValue({ pending: false, seconds_left: 0 })
  vi.spyOn(networkApi, 'probe').mockResolvedValue({ reachable: true, detail: 'OK' })
  vi.spyOn(systemApi, 'getSettings').mockResolvedValue(data.settings)
  const put = vi.spyOn(systemApi, 'updateGatewayLan').mockResolvedValue({} as never)
  const patch = vi.spyOn(systemApi, 'updateSettings').mockResolvedValue({} as never)
  const user = userEvent.setup()
  const view = render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <ConfirmProvider><MemoryRouter initialEntries={[initial]}><Routes>
      <Route path="/" element={<SetupEntry><h1>Dashboard</h1></SetupEntry>} />
      <Route path="/setup/network" element={<NetworkSetup />} />
    </Routes></MemoryRouter></ConfirmProvider>
  </QueryClientProvider>)
  const click = async (name: string) => user.click(await screen.findByRole('button', { name }))
  return { user, click, view, put, patch, host, data, dismiss }
}

it('skips globally without network writes and still allows manual setup', async () => {
  const { click, view, put, patch, dismiss } = setup()
  await click('Skip setup')
  expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeVisible()
  expect(put).not.toHaveBeenCalled()
  expect(patch).not.toHaveBeenCalled()
  expect(dismiss).toHaveBeenCalledTimes(1)
  view.unmount()
  localStorage.clear()
  const second = setup('/', true)
  expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeVisible()
  second.view.unmount()
  setup('/setup/network', true)
  expect(await screen.findByText('Keep my router')).toBeVisible()
})

it.each(['completed', 'skipped'])('imports the legacy %s preference once', async value => {
  localStorage.setItem('pitun_network_setup', value)
  const { dismiss } = setup()
  expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeVisible()
  await waitFor(() => expect(dismiss).toHaveBeenCalledTimes(1))
  expect(localStorage.getItem('pitun_network_setup')).toBeNull()
})

it('shows a failed preference write and permits a retry without applying the network', async () => {
  const { dismiss, click, put, patch } = setup()
  dismiss.mockRejectedValueOnce(new Error('offline'))
  await click('Skip setup')
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not save your choice')
  await click('Skip setup')
  expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeVisible()
  expect(put).not.toHaveBeenCalled()
  expect(patch).not.toHaveBeenCalled()
})

it('allows skipping when inspection failed', async () => {
  const { click, host, put } = setup()
  host.mockRejectedValue(new Error('offline'))
  expect(await screen.findByText(/Could not read the network/)).toBeVisible()
  await click('Skip setup')
  expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeVisible()
  expect(put).not.toHaveBeenCalled()
})

it('explains an incomplete router setup and protects an existing Wi-Fi bridge', async () => {
  const { data, click, patch, put } = setup()
  Object.assign(data.settings, { operating_mode: 'router', lan_interface: 'lan0', wan_interface: 'wan0', wifi_enabled: true })
  data.ports.items[0].ipv4 = null
  vi.spyOn(networkApi, 'routerMode').mockResolvedValue({
    configured_mode: 'router', lan_interface: 'lan0', wan_interface: 'wan0', lan_address: null, lan_prefix: null,
    dhcp: { running: false, exists: false, status: 'absent' },
  })
  expect(await screen.findByText(/Router mode needs an IPv4/)).toBeVisible()
  expect(screen.getByText(/DHCP is enabled in settings/)).toBeVisible()
  await click('Continue')
  expect(screen.getByText(/preserve your bridge/)).toBeVisible()
  expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled()
  expect(screen.getByRole('link', { name: /Open advanced settings/ })).toHaveAttribute('href', '/router')
  await click('Skip setup')
  expect(patch).not.toHaveBeenCalled()
  expect(put).not.toHaveBeenCalled()
})

it('recognizes a LAN IP owned by a bridge even if the primary interface has none', () => {
  const data = snapshot()
  data.settings = { ...data.settings, ...router, lan_extra_interfaces: 'lan1' }
  data.ports.items[0].ipv4 = null
  data.runtime = { configured_mode: 'router', lan_interface: 'lan0', wan_interface: 'wan0',
    lan_address: '192.0.2.130', lan_prefix: 25, dhcp: { running: true, exists: true, status: 'running' } }
  const report = reviewNetwork(data, {}, english)
  expect(report.proposal?.lan_cidr).toBe('192.0.2.128/25')
  expect(report.errors.join()).not.toContain('needs a usable IPv4')
})

it('distinguishes a live Wi-Fi bridge and static uplink from the unplugged port and DHCP selection', async () => {
  const { data, click, patch } = setup()
  freshRouter(data)
  Object.assign(data.settings, router, { wifi_enabled: true, lan_extra_interfaces: 'wifi0' })
  Object.assign(data.ports.items[0], { master: 'br0', up: false, carrier: false })
  data.ports.items.push({ ...data.ports.items[0], name: 'wifi0', wireless: true, up: true, carrier: true })
  data.ports.count = data.ports.items.length
  const runtime = { configured_mode: 'router', lan_interface: 'lan0', wan_interface: 'wan0',
    lan_address: '192.0.2.130', lan_prefix: 25, dhcp: { running: true, exists: true, status: 'running' } }
  vi.spyOn(networkApi, 'routerMode').mockResolvedValue(runtime)
  await click('Continue')
  expect(screen.getByText(/LAN · br0/)).toHaveTextContent('Current WAN · 192.168.50.20 · Static address')
  expect(screen.getByText(/Selected WAN mode · DHCP/)).toBeVisible()
  expect(screen.queryByText(/Check the LAN cable/)).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled()
  expect(patch).not.toHaveBeenCalled()
  const items = data.ports.items.map(p => p.wireless ? { ...p, master: 'br1' } : p)
  const detached = { ...data, runtime, ports: { ...data.ports, items } }
  expect(reviewNetwork(detached, {}, english).warnings.join()).toContain('Check the LAN cable')
})

it('shows existing differences and commits only detected values after confirmation', async () => {
  const { click, put, patch } = setup()
  await click('Continue')
  expect(await screen.findByText('Gateway responded.')).toBeVisible()
  expect(await screen.findByText('Could not check IPv6. You can try again.')).toBeVisible()
  expect(screen.getByText('192.0.2.128/25')).toBeVisible()
  expect(screen.getByText(/Saved · 192.0.2.1$/)).toBeVisible()
  await click('Continue')
  await click('Save LAN')
  expect(screen.getByRole('dialog')).toBeVisible()
  await click('Cancel')
  expect(put).not.toHaveBeenCalled()
  await click('Save LAN')
  await click('Save settings')
  expect(await screen.findByText('LAN settings saved')).toBeVisible()
  expect(systemApi.dismissNetworkSetup).toHaveBeenCalledTimes(1)
  expect(put).toHaveBeenCalledExactlyOnceWith({
    interface: 'lan0', lan_interface: 'lan0', gateway_ip: '192.0.2.130',
    lan_cidr: '192.0.2.128/25', router_ip: '192.0.2.129',
  })
  expect(patch).not.toHaveBeenCalled()
})

it('refuses a stale snapshot and blocks a self-loop on recheck', async () => {
  const { click, host, data, put } = setup()
  await click('Continue')
  await screen.findByText('Gateway responded.')
  await click('Continue')
  await click('Save LAN')
  host.mockResolvedValue({ ...data.host, gateway: data.host.ip })
  await click('Save settings')
  expect(await screen.findByText(/The network changed/)).toBeVisible()
  expect(systemApi.dismissNetworkSetup).not.toHaveBeenCalled()
  expect(screen.getByText(/Routing loop/)).toBeVisible()
  expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled()
  expect(put).not.toHaveBeenCalled()
})

async function selectRouterPorts({ user, click }: ReturnType<typeof setup>) {
  await user.click(await screen.findByText('PiTun is the router'))
  await click('Continue')
  for (const [label, name] of [['LAN port', 'lan0'], ['WAN port', 'wan0']]) {
    await user.click(screen.getByRole('combobox', { name: label }))
    await user.type(screen.getByRole('searchbox'), name)
    await user.click(screen.getByRole('option', { name: new RegExp(name) }))
  }
}

it('copies a proposed IP, waits for the real address, then rechecks the DHCP preview', async () => {
  vi.stubGlobal('isSecureContext', true)
  const view = setup()
  const data = freshRouter(view.data)
  await selectRouterPorts(view)
  expect(screen.getByText('192.168.42.1/24')).toBeVisible()
  await view.click('Copy address')
  expect(await navigator.clipboard.readText()).toBe('192.168.42.1/24')
  expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled()
  const items = [{ ...data.ports.items[0], ipv4: '192.168.44.1', cidr: 24 }, data.ports.items[1]]
  vi.mocked(networkApi.interfaces).mockResolvedValue({ ...data.ports, items })
  vi.mocked(networkApi.setupInterfaces).mockResolvedValue({ ...data.ports, items })
  await view.click('Recheck')
  expect(await screen.findByText('192.168.44.1')).toBeVisible()
  expect(screen.queryByText('192.168.42.1/24')).not.toBeInTheDocument()
  expect(screen.getByText(/192.168.44.128 – 192.168.44.254/)).toBeVisible()
  expect(view.patch).not.toHaveBeenCalled()
  expect(view.put).not.toHaveBeenCalled()
})

it.each(['WAN', 'VPN'])('requires another review when %s changes during confirmation', async change => {
  const view = setup()
  const data = freshRouter(view.data)
  Object.assign(data.ports.items[0], { ipv4: '192.168.42.1', cidr: 24 })
  await selectRouterPorts(view)
  await view.click('Continue')
  await view.user.click(screen.getByRole('checkbox'))
  await view.click('Apply router settings')
  const fresh = structuredClone(data.ports)
  if (change === 'WAN') fresh.items[1].ipv4 = '192.168.42.2'
  else fresh.setup!.networks.push({ source: 'route', device: 'wg0', cidr: '192.168.42.0/23' })
  vi.mocked(networkApi.setupInterfaces).mockResolvedValue(fresh)
  await view.click('Apply now')
  expect(await screen.findByText(/The network changed/)).toBeVisible()
  expect(screen.getByText(/overlap/)).toBeVisible()
  expect(view.patch).not.toHaveBeenCalled()
  expect(view.dismiss).not.toHaveBeenCalled()
})

it('reviews searched port choices and never acknowledges the router watchdog on its own', async () => {
  const view = setup()
  const { user, click, patch, put } = view
  const confirm = vi.spyOn(networkApi, 'confirmRouterMode')
  await selectRouterPorts(view)
  await click('Continue')
  expect(screen.getByRole('button', { name: 'Apply router settings' })).toBeDisabled()
  await user.click(screen.getByRole('checkbox'))
  await click('Apply router settings')
  expect(patch).not.toHaveBeenCalled()
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Apply now' }))
  expect(await screen.findByText('Check the connection')).toBeVisible()
  expect(systemApi.dismissNetworkSetup).toHaveBeenCalledTimes(1)
  expect(patch).toHaveBeenCalledExactlyOnceWith({ ...router, wan_mode: 'dhcp' })
  expect(put).not.toHaveBeenCalled()
  expect(confirm).not.toHaveBeenCalled()
})
