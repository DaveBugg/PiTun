import { ConfirmProvider } from '@/components/ConfirmModal'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { Group } from '../Group'
import { http } from '@/api/client'

const group = 'https://group.example.test'
const second = 'https://second.example.test'
const panel = 'https://office.panels.example.test:19443/'
const boxes = [
  { device_id: 'office', role: 'admin', panel_url: panel, transport: 'wireguard' },
  { device_id: 'lab', role: 'user', panel_url: panel.replace('office', 'lab'), transport: 'wss' },
  { device_id: 'cabin', role: 'user', panel_url: panel.replace('office', 'cabin'), transport: 'offline' },
]
const office = { controller: group, enrolled: true, managed: true, panel_url: panel, device_id: 'office', dns_zone: 'panels.example.test', wg_port: 51820 }

afterEach(() => {
  vi.restoreAllMocks()
  localStorage.removeItem('fleet-selected')
  localStorage.removeItem('fleet-alias:' + group)
})

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { refetchOnMount: false, staleTime: 30000 } } })
  render(<QueryClientProvider client={client}><ConfirmProvider><Group /></ConfirmProvider></QueryClientProvider>)
  return client
}

function setup(secondRole = 'user') {
  const overview = { role: 'admin', device_id: 'office', members: boxes, has_browsers: false, pending: [{ device_id: 'workshop', expires_at: 1999999999 }] }
  const get = vi.spyOn(http, 'get').mockImplementation(async (path, config) => {
    if (path === '/fleet/status') return { data: { enabled: true, groups: [office, { controller: second, enrolled: true }] } }
    if (path === '/fleet/members/overview') return { data: (config?.params as { group?: string })?.group === group ? overview
      : { role: secondRole, device_id: 'guest', members: [{ device_id: 'guest', role: secondRole, transport: 'wireguard' }] } }
    if (path === '/server-tasks') return { data: { jobs: [] } }
    if (path.startsWith('/fleet/browsers?group=')) return { data: { devices: path.includes('second') ? ['guest'] : ['office', 'lab'], browsers: [] } }
    throw new Error('Unexpected request ' + path)
  })
  show()
  return { get, overview }
}

it('opens on boxes, indicates fallback and shows diagnostics for offline boxes', async () => {
  const { get } = setup()
  expect(await screen.findByText('2 of 3 online')).toBeVisible()
  expect(screen.getByText('WSS · backup')).toBeVisible()
  expect(screen.getByText('Set up your first browser')).toBeVisible()
  expect(screen.getByText('workshop')).toBeVisible()
  expect(screen.getAllByRole('link', { name: 'Open' })).toHaveLength(2)
  expect(screen.getAllByRole('link')[0]).toHaveAttribute('href', panel)
  expect(screen.queryByText('Saved VPS')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Check' }))
  expect(screen.getByText('Controller reachable')).toBeVisible()
  expect(screen.getByText(/Local DNS configured/)).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Check again' }))
  expect(await screen.findByText(/Last manual check/)).toBeVisible()
  expect(get.mock.calls.filter(([url]) => url === '/fleet/members/overview')).toHaveLength(4)
  expect(screen.getByText('cabin')).toBeVisible()
  expect(screen.queryByText('Reconnect this box')).toBeNull()
  const name = screen.getByLabelText('Group name in this browser')
  await userEvent.clear(name)
  await userEvent.type(name, 'Home')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(screen.getByRole('combobox')).toHaveTextContent('Home · Administrator')
  await userEvent.click(screen.getByRole('combobox'))
  await userEvent.type(screen.getByRole('searchbox'), 'group.example')
  expect(screen.getByRole('option', { name: /Home · Administrator/ })).toBeVisible()
})

it('protects the last admin and asks before promoting another box', async () => {
  setup()
  const put = vi.spyOn(http, 'put').mockResolvedValue({})
  await userEvent.click(await screen.findByRole('button', { name: 'Settings for office' }))
  expect(screen.getByRole('button', { name: 'Remove admin role' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Settings for lab' }))
  const promote = screen.getByRole('button', { name: 'Make admin' })
  await userEvent.click(promote)
  await userEvent.click(within(screen.getByRole('dialog')).getByText('Cancel'))
  expect(put).not.toHaveBeenCalled()
  await userEvent.click(promote)
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Make admin' }))
  expect(put).toHaveBeenCalledWith('/fleet/members/lab?group=' + encodeURIComponent(group), { role: 'admin' })
})

it('enables groups on first use and rejects an invalid file before enrollment', async () => {
  let enabled = false
  vi.spyOn(http, 'get').mockImplementation(async () => ({ data: { enabled } }))
  const post = vi.spyOn(http, 'post').mockImplementation(async () => { enabled = true; return { data: {} } })
  show()
  expect(await screen.findByText('Create a group')).toBeVisible()
  expect(screen.queryByText('Access')).toBeNull()
  await userEvent.click(screen.getByText('Join a group'))
  await userEvent.upload(await screen.findByLabelText('Invitation file'), new File(['{}'], 'invitation.json', { type: 'application/json' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Invalid group invitation.')
  expect(post).toHaveBeenCalledExactlyOnceWith('/fleet/enable')
})

it('shows only the member’s box and hides all administrative actions when changing groups', async () => {
  const { get } = setup()
  await userEvent.click(await screen.findByRole('button', { name: 'Invite a box' }))
  expect(screen.getByLabelText('Box name')).toBeVisible()
  await userEvent.click(screen.getByRole('combobox'))
  await userEvent.type(screen.getByRole('searchbox'), 'second{Enter}')
  expect(await screen.findByText('My box')).toBeVisible()
  expect(screen.getByText('guest')).toBeVisible()
  expect(screen.queryByText('office')).toBeNull()
  expect(screen.queryByText('Access')).toBeNull()
  expect(screen.queryByText('Invite a box')).toBeNull()
  expect(get.mock.calls.some(([path]) => path.startsWith('/fleet/browsers'))).toBe(false)
  await userEvent.click(screen.getByRole('button', { name: 'Group' }))
  expect(screen.getByText('Create a group')).toBeVisible()
  expect(screen.getByText('Join a group')).toBeVisible()
})

it('preselects only the requested box and isolates permissions between groups', async () => {
  const { get } = setup('admin')
  await userEvent.click(await screen.findByRole('button', { name: 'Settings for lab' }))
  await userEvent.click(screen.getAllByRole('button', { name: 'Grant access' })[0])
  expect(await screen.findByLabelText('lab')).toBeChecked()
  expect(screen.getByLabelText('office')).not.toBeChecked()
  await userEvent.type(screen.getByLabelText('Browser name'), 'Phone')
  await userEvent.click(screen.getByRole('button', { name: 'Boxes' }))
  await userEvent.click(screen.getByRole('button', { name: 'Access' }))
  expect(screen.getByLabelText('Browser name')).toHaveValue('Phone')
  await userEvent.click(screen.getByRole('combobox'))
  await userEvent.type(screen.getByRole('searchbox', { name: 'Search…' }), 'second{Enter}')
  await userEvent.click(await screen.findByRole('button', { name: 'Access' }))
  expect(await screen.findByLabelText('guest')).not.toBeChecked()
  expect(screen.queryByLabelText('lab')).toBeNull()
  expect(screen.getByLabelText('Browser name')).toHaveValue('')
  expect(get.mock.calls.map(([url]) => url)).toContain('/fleet/browsers?group=' + encodeURIComponent(second))
  expect(get.mock.calls.map(([url]) => url)).not.toContain('/fleet/browsers')
})

it('does not expose administrator actions on controller failure', async () => {
  vi.spyOn(http, 'get').mockImplementation(async path => {
    if (path === '/fleet/status') return { data: { enabled: true, groups: [office] } }
    throw new Error('unavailable')
  })
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent('Controller unavailable')
  expect(screen.getByRole('button', { name: 'Reconnect this box' })).toBeVisible()
  expect(screen.queryByText('Invite a box')).toBeNull()
  expect(screen.queryByText('Grant access')).toBeNull()
})

it('refreshes available boxes when reopening Access and preserves the form over a transient outage', async () => {
  let online = true
  let devices = ['office']
  vi.spyOn(http, 'get').mockImplementation(async path => {
    if (path === '/fleet/status') return { data: { enabled: true, groups: [office] } }
    if (!online) throw new Error('offline')
    if (path === '/fleet/members/overview') return { data: { role: 'admin', device_id: 'office', members: boxes } }
    return { data: { devices, browsers: [] } }
  })
  const client = show()
  await userEvent.click(await screen.findByText('Access'))
  await userEvent.type(await screen.findByLabelText('Browser name'), 'Tablet')
  expect(screen.queryByLabelText('lab')).toBeNull()
  await userEvent.click(screen.getByText('Boxes'))
  devices = ['office', 'lab']
  await userEvent.click(screen.getByText('Access'))
  expect(await screen.findByLabelText('lab')).toBeVisible()
  online = false
  await act(async () => { await client.refetchQueries({ queryKey: ['fleet', 'overview'] }) })
  expect(await screen.findByRole('alert')).toHaveTextContent('Controller unavailable')
  expect(screen.queryByRole('button', { name: 'Access' })).toBeNull()
  online = true
  await userEvent.click(screen.getByText('Check again'))
  expect(await screen.findByRole('textbox', { name: 'Browser name' })).toHaveValue('Tablet')
})

it('previews an invitation before joining and selects the newly registered membership', async () => {
  let joined = false
  const invitation = { format: 1, suggested_name: 'Guest', role: 'user', device_id: 'guest',
    controller_urls: ['wss://second.example.test/agent/connect'], controller_public_key: 'public',
    enrollment_id: 'invitation', enrollment_token: 'one-use', expires_at: new Date(Date.now() + 60000).toISOString(),
    wg_address: '10.77.0.3/32', controller_ca: 'test CA', panel_zone: 'panels.example.test' }
  vi.spyOn(http, 'get').mockImplementation(async path => path === '/fleet/status'
    ? { data: { enabled: true, groups: joined ? [{ controller: second, enrolled: true }] : [] } }
    : { data: { role: 'user', device_id: 'guest', members: [{ device_id: 'guest', role: 'user' }] } })
  const post = vi.spyOn(http, 'post').mockImplementation(async path => {
    if (path === '/fleet/enrollment/complete') joined = true
    return { data: { connected: joined } }
  })
  show()
  await userEvent.click(await screen.findByText('Join a group'))
  await userEvent.upload(screen.getByLabelText('Invitation file'), new File([JSON.stringify(invitation)], 'new.json', { type: 'application/json' }))
  expect(await screen.findByText('Guest')).toBeVisible()
  expect(screen.queryByText('one-use')).toBeNull()
  expect(post).not.toHaveBeenCalled()
  await userEvent.click(screen.getByText('Trust controller and join'))
  expect(await screen.findByText('My box')).toBeVisible()
  expect(screen.getByRole('combobox')).toHaveValue(second)
  expect(post).toHaveBeenCalledWith('/fleet/enrollment/complete', expect.objectContaining({ controller: second, device_id: 'guest' }))
})
