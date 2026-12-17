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
  vi.restoreAllMocks()
  localStorage.clear()
})

function setup(initial = '/', dismissed = false) {
  const data = snapshot()
  vi.spyOn(diagnosticsApi, 'ipv6').mockRejectedValue(new Error('offline'))
  vi.spyOn(systemApi, 'networkSetupDismissed').mockResolvedValue(dismissed)
  const dismiss = vi.spyOn(systemApi, 'dismissNetworkSetup').mockResolvedValue(undefined)
  vi.spyOn(networkApi, 'interfaces').mockResolvedValue(data.ports)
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

it('reviews searched port choices and never acknowledges the router watchdog on its own', async () => {
  const { user, click, patch, put } = setup()
  const confirm = vi.spyOn(networkApi, 'confirmRouterMode')
  await user.click(await screen.findByText('PiTun is the router'))
  await click('Continue')
  for (const [label, name] of [['LAN port', 'lan0'], ['WAN port', 'wan0']]) {
    await user.click(screen.getByRole('combobox', { name: label }))
    await user.type(screen.getByRole('searchbox'), name)
    await user.click(screen.getByRole('option', { name: new RegExp(name) }))
  }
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
