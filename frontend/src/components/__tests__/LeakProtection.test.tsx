import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'

import { diagnosticsApi, type LeakReport } from '@/api/client'
import { ConfirmProvider } from '../ConfirmModal'
import { LeakAlert, LeakDiagnostics, LeakSettings } from '../LeakProtection'

vi.mock('@/hooks/useT', () => ({ useT: () => (en: string) => en }))
afterEach(() => { cleanup(); vi.restoreAllMocks() })

function mount(view: React.ReactNode, patch: Partial<LeakReport> = {}) {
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
