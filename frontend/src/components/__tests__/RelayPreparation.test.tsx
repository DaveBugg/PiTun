import { ConfirmProvider } from '@/components/ConfirmModal'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { http } from '@/api/client'
import * as api from '@/api/client'
import { RelayPreparation } from '../RelayPreparation'

it('shows streamed installer output while the deployment is still running', async () => {
  sessionStorage.setItem('fleet-install-job', 'live')
  const ws = { close: vi.fn(), onmessage: null as WebSocket['onmessage'] }
  const socket = vi.spyOn(api, 'createServerTaskSocket').mockReturnValue(ws as unknown as WebSocket)
  const get = vi.spyOn(http, 'get').mockImplementation(async path => ({ data: path === '/servers' ? []
    : { status: 'running', target_id: 8, config: { action: 'deploy-group' } } }))
  try {
    render(<QueryClientProvider client={new QueryClient()}><ConfirmProvider><RelayPreparation /></ConfirmProvider></QueryClientProvider>)
    await screen.findByText('Live console')
    expect(socket).toHaveBeenCalledWith('live')
    act(() => ws.onmessage?.call(ws as unknown as WebSocket, new MessageEvent('message', {
      data: JSON.stringify({ event: 'log', kind: 'stdout', line: 'Configuring fail2ban' }),
    })))
    expect(screen.getByText('Configuring fail2ban')).toBeVisible()
  } finally { sessionStorage.removeItem('fleet-install-job'); get.mockRestore(); socket.mockRestore() }
})

it('restores a checked VPS on reload and shows the next deployment step', async () => {
  const fingerprint = 'SHA256:' + 'A'.repeat(43)
  sessionStorage.setItem('fleet-install-job', 'checked')
  const get = vi.spyOn(http, 'get').mockImplementation(async path => {
    if (path === '/servers') return { data: [{ id: 5, name: 'Lab', host: 'group.example.test' }] }
    if (path.endsWith('/host-key')) return { data: { status: 'trusted', fingerprint } }
    return { data: { status: 'succeeded', target_id: 5, target_name: 'Lab', result: { group_state: 'free' }, config: { action: 'inspect', fingerprint } } }
  })
  try {
    render(<QueryClientProvider client={new QueryClient()}><ConfirmProvider><RelayPreparation /></ConfirmProvider></QueryClientProvider>)
    expect(await screen.findByLabelText('Panel DNS zone')).toHaveValue('panels.home.arpa')
    expect(screen.getByLabelText('Panel DNS zone')).not.toBeVisible()
    expect(screen.getByLabelText('Saved VPS')).toHaveValue('5')
    expect(screen.getByText('VPS check · Lab')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Deploy group' })).toBeDisabled()
  } finally { sessionStorage.removeItem('fleet-install-job'); get.mockRestore() }
})

it('suggests a separate DNS zone and prevents overlap with connected groups', async () => {
  const fingerprint = 'SHA256:' + 'A'.repeat(43)
  sessionStorage.setItem('fleet-install-job', 'checked')
  const get = vi.spyOn(http, 'get').mockImplementation(async path => {
    if (path === '/servers') return { data: [{ id: 8, name: 'Lab', host: 'group.example.test' }] }
    if (path.endsWith('/host-key')) return { data: { status: 'trusted', fingerprint } }
    return { data: { status: 'succeeded', target_id: 8, config: { action: 'inspect', fingerprint }, result: { group_state: 'free' } } }
  })
  try {
    render(<QueryClientProvider client={new QueryClient()}><ConfirmProvider>
      <RelayPreparation usedZones={['panels.home.arpa']} />
    </ConfirmProvider></QueryClientProvider>)
    await userEvent.type(await screen.findByLabelText('Administrator box ID'), 'office')
    const zone = screen.getByLabelText('Panel DNS zone')
    expect(zone).toHaveValue('panels2.home.arpa')
    expect(screen.getByRole('button', { name: 'Deploy group' })).toBeEnabled()
    await userEvent.click(screen.getByText('Advanced settings'))
    await userEvent.clear(zone)
    await userEvent.type(zone, 'child.panels.home.arpa')
    expect(screen.getByRole('alert')).toHaveTextContent('overlaps')
    expect(screen.getByRole('button', { name: 'Deploy group' })).toBeDisabled()
  } finally { sessionStorage.removeItem('fleet-install-job'); get.mockRestore() }
})

it.each([
  [{ group_state: 'present' }, /already contains a group/],
  [undefined, /run Inspect server again/],
] as const)('hides deployment for an occupied or unchecked host', async (result, message) => {
  const fingerprint = 'SHA256:' + 'A'.repeat(43)
  sessionStorage.setItem('fleet-install-job', 'checked')
  const get = vi.spyOn(http, 'get').mockImplementation(async path => {
    if (path === '/servers') return { data: [{ id: 8, name: 'Lab', host: 'group.example.test' }] }
    if (path.endsWith('/host-key')) return { data: { status: 'trusted', fingerprint } }
    return { data: { status: 'succeeded', target_id: 8, config: { action: 'inspect', fingerprint }, result } }
  })
  try {
    render(<QueryClientProvider client={new QueryClient()}><ConfirmProvider><RelayPreparation /></ConfirmProvider></QueryClientProvider>)
    await screen.findByText('SSH host key verified')
    expect(await screen.findByText(message)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Deploy group' })).toBeNull()
  } finally { sessionStorage.removeItem('fleet-install-job'); get.mockRestore() }
})

it('creates and selects a VPS in the wizard and clears the previous host fingerprint', async () => {
  const get = vi.spyOn(http, 'get').mockImplementation(async path => ({ data: path === '/servers'
    ? [{ id: 8, name: 'Old VPS', host: 'old.example.test' }]
    : { status: path.includes('/8/') ? 'trusted' : 'new', fingerprint: 'SHA256:test', host: 'example.test', port: 22 } }))
  const post = vi.spyOn(http, 'post').mockResolvedValue({ data: { id: 12, name: 'New VPS', host: 'new.example.test' } })
  try {
    const user = userEvent.setup()
    render(<QueryClientProvider client={new QueryClient()}><ConfirmProvider><RelayPreparation /></ConfirmProvider></QueryClientProvider>)
    await user.click(await screen.findByLabelText('Saved VPS'))
    await user.type(screen.getByRole('searchbox'), 'old.example')
    await user.click(await screen.findByRole('option', { name: /Old VPS/ }))
    await screen.findByText('SSH host key verified')
    await user.click(screen.getByRole('button', { name: 'Add server' }))
    await user.click(screen.getByPlaceholderText('VPS FRA-1'))
    await user.paste('New VPS')
    await user.click(screen.getByPlaceholderText('192.0.2.10 or host.example.com'))
    await user.paste('new.example.test')
    await user.click(screen.getByRole('button', { name: 'Create' }))
    expect(await screen.findByText('New VPS')).toBeVisible()
    expect(screen.getByLabelText('Saved VPS')).toHaveValue('12')
    expect(await screen.findByText('First SSH connection')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Inspect server' })).toBeDisabled()
    expect(post).toHaveBeenCalledWith('/servers', expect.objectContaining({ name: 'New VPS', host: 'new.example.test' }))
  } finally { get.mockRestore(); post.mockRestore() }
})

it('inspects the selected VPS before deploying the group with the pinned SSH key', async () => {
  const pin = 'SHA256:' + 'A'.repeat(43)
  let trusted = false
  const get = vi.spyOn(http, 'get').mockImplementation(async path => {
    if (path === '/servers') return { data: [{ id: 8, name: 'Lab', host: 'group.example.test' }] }
    if (path.endsWith('/host-key')) return { data: { status: trusted ? 'trusted' : 'new', host: 'group.example.test', port: 22, fingerprint: pin } }
    return { data: { status: 'succeeded', target_id: 8, result: { group_state: 'free' }, config: { action: 'inspect', fingerprint: pin } } }
  })
  const post = vi.spyOn(http, 'post').mockImplementation(async path => {
    if (path.endsWith('/host-key')) trusted = true
    return { data: { job_id: 'sample' } }
  })
  try {
    const user = userEvent.setup()
    render(<QueryClientProvider client={new QueryClient()}><ConfirmProvider><RelayPreparation /></ConfirmProvider></QueryClientProvider>)
    await user.click(await screen.findByRole('combobox'))
    await user.click(await screen.findByRole('option', { name: /Lab/ }))
    expect(screen.getByText('Inspect server')).toBeDisabled()
    await user.click(await screen.findByRole('button', { name: 'Trust this key' }))
    await screen.findByText('SSH host key verified')
    expect(screen.queryByRole('button', { name: 'Deploy group' })).toBeNull()
    await user.click(screen.getByText('Inspect server'))
    await user.click(await screen.findByText('Advanced settings'))
    await user.clear(screen.getByLabelText('Panel DNS zone'))
    await user.paste('panels.example.test')
    await user.type(screen.getByLabelText('Administrator box ID'), 'office')
    expect(screen.getByText('https://office.panels.example.test:19443/')).toBeInTheDocument()
    await user.click(screen.getByText('For devices using another DNS server'))
    expect(screen.getByText('*.panels.example.test A <public VPS IP>')).toBeVisible()
    expect(screen.getByText('<public VPS IP> office.panels.example.test')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Deploy group' }))
    expect(screen.getByRole('dialog')).toHaveTextContent('Lab (group.example.test)')
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(post.mock.calls.some(([, body]) => (body as { action?: string })?.action === 'deploy-group')).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Deploy group' }))
    await user.click(screen.getByRole('button', { name: 'Deploy' }))
    expect(post).toHaveBeenLastCalledWith('/fleet/relays/8/jobs', {
      action: 'deploy-group', fingerprint: pin, hostname: 'group.example.test', zone: 'panels.example.test',
      owner: 'office', subnet: '10.77.0.0/24', wg_port: 51820, https_port: 9443, panel_port: 19443, enable_firewall: false,
    })
  } finally { get.mockRestore(); post.mockRestore() }
})
