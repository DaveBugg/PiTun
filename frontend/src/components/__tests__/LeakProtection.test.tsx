import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'

import { diagnosticsApi, dnsApi, type LeakReport } from '@/api/client'
import { ConfirmProvider } from '../ConfirmModal'
import { LeakAlert, LeakDiagnostics, LeakSettings } from '../LeakProtection'
import { DnsTrace } from '../DnsTrace'
import { HostDoh } from '../HostDoh'
import { DnsSwitchControl } from '../DnsSwitch'

vi.mock('@/hooks/useT', () => ({ useT: () => (en: string) => en }))
afterEach(() => { cleanup(); vi.restoreAllMocks() })

function mount(view: React.ReactNode, patch: Partial<LeakReport> = {}) {
  vi.spyOn(dnsApi, 'switchStatus').mockResolvedValue({
    pools: [{ key: 'circle-1', name: 'Work' }, { key: 'subscription-3', name: 'Travel' }],
    pool: '', primary: '', name: null, reason: 'waiting', candidates: 0, failures: 0,
    last_check: null, last_change: null, outbound: null,
  })
  vi.spyOn(dnsApi, 'hostDoh').mockResolvedValue({ enabled: false, eligible: ['192.0.2.1'], protected: [], other: [] })
  let report: LeakReport = {
    policy: { enabled: false, block_dot: true, block_doh: false },
    interface: 'br-lan', available: true, applied: true, counts: {}, ipv6_disabled: true,
    resolvers: { host: ['192.0.2.1'], container: ['fd00::1'] }, dns_mode: 'plain',
    plain_exceptions: false, monitor: 'pending', risks: [], ...patch,
  }
  const get = vi.spyOn(diagnosticsApi, 'leakProtection').mockImplementation(async () => report)
  const put = vi.spyOn(diagnosticsApi, 'setLeakProtection').mockImplementation(async policy => {
    report = { ...report, policy }
  })
  const client = new QueryClient()
  render(<QueryClientProvider client={client}>
    <MemoryRouter initialEntries={['/settings#leak-protection']}>
      <ConfirmProvider>{view}</ConfirmProvider>
    </MemoryRouter>
  </QueryClientProvider>)
  return { client, get, put, user: userEvent.setup() }
}

const on = { enabled: true, block_dot: true, block_doh: false }

it('allows searching for a backup without changing the configured primary', async () => {
  const change = vi.fn()
  const { user } = mount(<DnsSwitchControl nodes={[{ id: 8, name: 'Home' }]} path="node-8"
    doh backup="" onChange={change} />)
  await user.click(screen.getByRole('combobox', { name: /Backup if/ }))
  await user.type(screen.getByRole('searchbox'), 'work')
  await user.click(await screen.findByRole('option', { name: /Work/ }))
  expect(change).toHaveBeenCalledWith('node-8', 'circle-1')
  await user.click(screen.getByRole('combobox', { name: 'DNS goes through' }))
  await user.click(await screen.findByRole('option', { name: /Travel/ }))
  expect(change).toHaveBeenCalledWith('subscription-3', '')
})

it('shows verified backup and failback in Diagnostics', async () => {
  const { client } = mount(<LeakDiagnostics />, { dns_paths: [
    { role: 'dns_upstream', host: '192.0.2.1', outbound: 'node-9', transport: 'doh', local: false },
  ] })
  await screen.findByText('Configured DNS paths', { exact: false })
  const state = { pool: 'circle-1', pools: [{ key: 'circle-1', name: 'Work' }], last_check: null,
    primary: 'node-8', outbound: 'node-9', name: 'Remote', reason: 'fallback', candidates: 2, failures: 0, last_change: null }
  vi.mocked(dnsApi.switchStatus).mockResolvedValue(state)
  await client.invalidateQueries()
  expect(await screen.findByText(/Using a verified backup/)).toBeVisible()
  expect(screen.getByText('Remote · node-9')).toBeVisible()
  vi.mocked(dnsApi.switchStatus).mockResolvedValue({ ...state, reason: 'restored', name: 'Home', outbound: 'node-8' })
  await client.invalidateQueries()
  expect(await screen.findByText(/Primary restored/)).toBeVisible()
  expect(screen.getByText('Home · node-8')).toBeVisible()
})
const apply = () => screen.getByRole('button', { name: 'Apply protection settings' })

it('keeps the draft on refresh, confirms the exact options and never writes on cancel', async () => {
  const { user, client, put } = mount(<LeakSettings />)
  const toggle = await screen.findByRole('switch', { name: 'Protect LAN clients' })
  const doh = screen.getByRole('switch', { name: 'Block known DoH addresses' })
  expect(doh).toBeDisabled()
  await user.click(toggle)
  await client.invalidateQueries()
  expect(toggle).toBeChecked()
  expect(doh).not.toBeChecked()
  await user.click(apply())
  expect(await screen.findByText(/Strict Private DNS/)).toBeVisible()
  await user.click(screen.getByText('Cancel'))
  expect(put).not.toHaveBeenCalled()
  await user.click(apply())
  await user.click(screen.getByText('Apply'))
  expect(await screen.findByText('Protection settings saved')).toBeVisible()
  expect(put.mock.calls[0][0]).toEqual(on)
  expect(screen.getByText('Rules active')).toBeVisible()
})

it('allows recovery with a missing port, keeps the draft after failure', async () => {
  const { user, put } = mount(<LeakSettings />, { available: false, policy: on, applied: false })
  put.mockRejectedValueOnce(new Error())
  const toggle = await screen.findByRole('switch', { name: 'Protect LAN clients' })
  expect(apply()).toBeDisabled()
  await user.click(toggle)
  await user.click(apply())
  await user.click(screen.getByText('Apply'))
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not apply')
  expect(toggle).not.toBeChecked()
  expect(screen.queryByText('Protection settings saved')).toBeNull()
})

it('shows counters and distinguishes host and container DNS', async () => {
  mount(<LeakDiagnostics />, { policy: on, counts: { dns: 17, dot: 5, ipv6: 0 } })
  expect(await screen.findByText('17')).toBeVisible()
  expect(screen.getByText('0')).toBeVisible()
  expect(screen.getByText(/System DNS/)).toHaveTextContent('192.0.2.1')
  expect(screen.getByText(/Backend DNS/)).toHaveTextContent('fd00::1')
  expect(screen.getByText(/An IPv6 DNS entry remains/)).toBeVisible()
  expect(screen.getByText(/Configure protection/)).toHaveAttribute('href', '/settings#leak-protection')
})

it('links the dashboard warning to diagnostics when LAN routers advertise DNS', async () => {
  mount(<LeakAlert />, { policy: on, risks: ['dns', 'gateway'], monitor: 'observed' })
  const link = await screen.findByRole('link')
  expect(link).toHaveAttribute('href', '/diagnostics')
  expect(link).toHaveTextContent(/another DNS server/)
  expect(link).toHaveTextContent(/IPv6 gateway/)
})

it('ignores stale LAN findings when protection is off', async () => {
  const { client } = mount(<LeakAlert />, { risks: ['gateway'] })
  await waitFor(() => expect(client.isFetching()).toBe(0))
  expect(screen.queryByRole('link')).toBeNull()
})

it('distinguishes a local rule, an unencrypted public server and an IPv6 advertisement', async () => {
  mount(<LeakDiagnostics />, { policy: on, risks: ['dns'], advertised_dns: ['fd00::2'], dns_mode: 'doh',
    dns_paths: [
      { host: '192.0.2.5', role: 'dns_upstream', local: false, transport: 'doh', outbound: 'node-2' },
      { host: '192.0.2.6', role: 'ru-dns', local: false, transport: 'plain', outbound: 'direct' },
      { host: '10.0.0.1', role: 'pitun-dns-rule', local: true, transport: 'plain', outbound: 'direct' },
    ] })
  expect(await screen.findByText(/fd00::2/)).toBeVisible()
  expect(screen.getByText('node-2')).toBeVisible()
  expect(screen.getByText('192.0.2.6').parentElement).toHaveTextContent('Unencrypted')
  expect(screen.getByText('10.0.0.1').parentElement).toHaveTextContent('Local')
})

it('requires confirmation before enabling the independent host service', async () => {
  const save = vi.spyOn(dnsApi, 'setHostDoh').mockResolvedValue({ enabled: true, protected: ['192.0.2.1'], eligible: ['192.0.2.1'], other: [] })
  const { user } = mount(<HostDoh />)
  await user.click(await screen.findByRole('button', { name: 'Enable host DoH' }))
  expect(save).not.toHaveBeenCalled()
  const buttons = screen.getAllByRole('button', { name: 'Enable host DoH' })
  await user.click(buttons[buttons.length - 1])
  expect(await screen.findByText('DoH · 192.0.2.1')).toBeVisible()
  expect(save.mock.calls[0][0]).toBe(true)
})

it('shows actual DNS and site exits separately and clears stale evidence', async () => {
  vi.spyOn(dnsApi, 'trace').mockResolvedValue({ domain: 'example.org', transport: 'doh', server: '192.0.2.1',
    outbound: 'node-4', site_outbound: 'node-9', latency_ms: 23, resolved_ips: ['192.0.2.2'] })
  const { user } = mount(<DnsTrace />)
  const input = screen.getByRole('textbox')
  await user.type(input, 'example.org{Enter}')
  expect(await screen.findByText(/Encrypted DNS response/)).toBeVisible()
  expect(screen.getByText('node-4').parentElement).toHaveTextContent('DNS via')
  expect(screen.getByText('node-9').parentElement).toHaveTextContent('Website via')
  await user.clear(input)
  expect(screen.queryByText('node-4')).toBeNull()
})

it('never reports encryption for a local answer without evidence', async () => {
  vi.spyOn(dnsApi, 'trace').mockResolvedValue({ domain: 'example.org', site_outbound: null, latency_ms: 2, resolved_ips: ['192.0.2.2'] })
  const { user } = mount(<DnsTrace target="example.org" />)
  await user.click(screen.getByRole('button', { name: 'Trace DNS route' }))
  expect(await screen.findByText(/No evidence/)).toBeVisible()
  expect(screen.queryByText(/Encrypted DNS response/)).toBeNull()
})

it('distinguishes NXDOMAIN from the diagnostic service being unavailable', async () => {
  vi.spyOn(dnsApi, 'trace').mockResolvedValue({ domain: 'example.org', site_outbound: 'node-3', latency_ms: 2,
    transport: 'udp', server: '192.0.2.1', resolved_ips: [], rcode: 3 })
  const { user } = mount(<DnsTrace target="example.org" />)
  await user.click(screen.getByRole('button', { name: 'Trace DNS route' }))
  expect(await screen.findByText(/NXDOMAIN/)).toBeVisible()
  expect(screen.getByText('DNS without encryption')).toBeVisible()
  expect(screen.queryByRole('alert')).toBeNull()
})
