import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'

import { diagnosticsApi, type IPv6Report } from '@/api/client'
import { IPv6Check, IPv6Result } from '../IPv6Check'

const quiet: IPv6Report = {
  disabled: true, requested: true, new_links_disabled: true, enabled_links: [], profile_errors: [],
  public_links: [], default_routes: [], private_uplink: '', lan: { interface: 'eth0', status: 'quiet', routers: [] },
}

afterEach(() => { vi.restoreAllMocks() })

it('keeps the optional upstream check separate from LAN results', async () => {
  vi.spyOn(diagnosticsApi, 'ipv6').mockResolvedValue({ ...quiet, private_uplink: 'wan0' })
  const uplink = vi.spyOn(diagnosticsApi, 'ipv6Uplink').mockResolvedValue({
    interface: 'wan0', status: 'observed', routers: [
      { gateway: false, dns: ['fd00::1'], source: 'fe80::1', prefixes: [], dhcpv6: true },
    ],
  })
  render(<QueryClientProvider client={new QueryClient()}><IPv6Check /></QueryClientProvider>)
  const button = await screen.findByRole('button', { name: 'Check upstream router' })
  expect(uplink).not.toHaveBeenCalled()
  await userEvent.click(button)
  expect(await screen.findByText(/DNS may bypass PiTun · fd00::1/)).toBeVisible()
  expect(screen.getByText('No router replied during the test.')).toBeVisible()
  expect(screen.queryByText('Devices may bypass PiTun')).toBeNull()
})

it('distinguishes client DNS bypass from host connectivity', () => {
  render(<IPv6Result report={{ ...quiet, lan: { interface: 'br-lan', status: 'observed', routers: [
    { gateway: false, dns: ['fd00::1'], source: 'fe80::1', prefixes: [], dhcpv6: false },
  ] } }} />)
  expect(screen.getByText('Devices may bypass PiTun')).toBeVisible()
  expect(screen.getByText(/without an IPv6 internet route/)).toBeVisible()
  expect(screen.getByText(/DNS · fd00::1/)).toBeVisible()
  expect(screen.getByText(/IPv6 · Disabled/)).toBeVisible()
})

it('warns about drift despite a saved preference and no default route', () => {
  render(<IPv6Result report={{ ...quiet, disabled: false, enabled_links: ['eth0'] }} />)
  expect(screen.getByText('IPv6 is still enabled on PiTun')).toBeVisible()
  expect(screen.getByText(/Enabled on eth0/)).toBeVisible()
})

it('reports partial results instead of success if routes or LAN are unknown', () => {
  render(<IPv6Result report={{ ...quiet, default_routes: null, lan: { ...quiet.lan, status: 'unavailable' } }} />)
  expect(screen.getByText('Check incomplete')).toBeVisible()
  expect(screen.queryByText(/No bypass signs/)).toBeNull()
})

it('can retry from the wizard and shows the actual route without claiming a proven leak', async () => {
  const request = vi.spyOn(diagnosticsApi, 'ipv6').mockRejectedValueOnce(new Error())
    .mockResolvedValueOnce({ ...quiet, default_routes: ['wan0'] })
  render(<QueryClientProvider client={new QueryClient()}><IPv6Check wizard /></QueryClientProvider>)
  expect(await screen.findByText(/Could not check IPv6/)).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Check again' }))
  expect(await screen.findByText('Default route · wan0')).toBeVisible()
  expect(screen.getByText('No router replied during the test.')).toBeVisible()
  expect(request).toHaveBeenCalledTimes(2)
})
