import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { networkApi, systemApi, type HostInterface } from '@/api/client'
import type { SystemSettings } from '@/types'
import { NetworkPorts } from '@/components/NetworkPorts'
import { ConfirmProvider } from '@/components/ConfirmModal'
import RouterPage from '@/pages/Router'

const wired: HostInterface = {
  name: 'wan0', mac: '02:00:00:00:00:01', wireless: false, ap_capable: false, wifi_detail: '',
  wifi_modes: [], up: true, carrier: true, ipv4: '198.51.100.10', cidr: 24,
  is_default_route: true, speed_mbps: 1000,
}
const lan = { ...wired, name: 'lan0', mac: '02:00:00:00:00:02', is_default_route: false, ipv4: null, master: 'br-lan' }
const wifi = { ...lan, name: 'wifi0', wireless: true, ap_capable: true, mac: '02:00:00:00:00:03' }

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

it('identifies wired ports, highlights carrier changes temporarily and keeps Wi-Fi separate', () => {
  vi.useFakeTimers()
  const view = (up: boolean) => <NetworkPorts ports={[wired, { ...lan, carrier: up }, wifi]} wan="wan0" lan={['lan0', 'wifi0']} />
  const { rerender } = render(view(false))
  expect(screen.getByText('WAN')).toBeVisible()
  expect(screen.getAllByText('LAN')).toHaveLength(2)
  expect(screen.getByText('1000 Mbps')).toBeVisible()
  expect(screen.getByText('No link')).toBeVisible()
  expect(screen.getByText('Wi-Fi active')).toBeVisible()
  expect(screen.queryByText('Just changed')).toBeNull()
  rerender(view(true))
  expect(screen.getAllByText('Cable connected')).toHaveLength(2)
  expect(screen.getByText('Just changed')).toBeVisible()
  expect(screen.getAllByText('1000 Mbps')).toHaveLength(2)
  act(() => vi.advanceTimersByTime(12000))
  expect(screen.queryByText('Just changed')).toBeNull()
  rerender(view(false))
  expect(screen.getByText('Just changed')).toBeVisible()
})

it('stages an explicit DHCP request when the current host still has a static address', async () => {
  vi.spyOn(systemApi, 'getSettings').mockResolvedValue({
    operating_mode: 'router', lan_interface: 'lan0', wan_interface: 'wan0',
    wan_mode: 'dhcp', wifi_enabled: false, dhcp_enabled: true,
  } as SystemSettings)
  vi.spyOn(networkApi, 'interfaces').mockResolvedValue({ items: [wired, lan], count: 2, router_capable: true })
  vi.spyOn(networkApi, 'routerModePending').mockResolvedValue({ pending: false, seconds_left: 0 })
  vi.spyOn(networkApi, 'lanStatus').mockResolvedValue({ address: '192.168.10.1/24', link: 'lan0', covered: true })
  vi.spyOn(networkApi, 'getState').mockResolvedValue({ ip: wired.ipv4, cidr: 24, mode: 'static',
    interface: 'wan0', manager: 'networkmanager', gateway: '198.51.100.1', warnings: [], dns: [] })
  vi.spyOn(networkApi, 'diagnoseWan').mockResolvedValue({ findings: [] })
  const save = vi.spyOn(systemApi, 'updateSettings').mockResolvedValue({} as never)
  const user = userEvent.setup()
  render(<QueryClientProvider client={new QueryClient()}>
    <ConfirmProvider><RouterPage /></ConfirmProvider>
  </QueryClientProvider>)
  expect(await screen.findByLabelText('Router IP on LAN')).toHaveValue('192.168.10.1')
  await user.click(await screen.findByRole('button', { name: 'Prepare DHCP switch' }))
  expect(screen.queryByLabelText('Router IP on LAN')).toBeNull()
  expect(save).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }))
  expect(save).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Apply DHCP' }))
  expect(save).toHaveBeenCalledExactlyOnceWith({ wan_mode: 'dhcp' })
})
