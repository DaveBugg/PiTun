import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'

import { serversApi, templatesApi } from '@/api/client'
import { ConfirmProvider } from '@/components/ConfirmModal'
import { Servers } from '@/pages/Servers'
import { useAppStore } from '@/store'
import type { Server, ServerDeployment } from '@/types'

const server: Server = {
  id: 8, name: 'Test VPS', host: 'server.example.test', port: 22, user: 'admin',
  auth_type: 'key', has_password: false, has_private_key: true, has_passphrase: false, status: 'online',
}

const initialLang = useAppStore.getState().lang
afterEach(() => {
  vi.restoreAllMocks()
  useAppStore.setState({ lang: initialLang })
})

function mount(servers: Server[], lang: 'en' | 'ru' = 'en', plans: ServerDeployment[] = []) {
  useAppStore.setState({ lang })
  vi.spyOn(serversApi, 'list').mockResolvedValue(servers)
  vi.spyOn(serversApi, 'listDeployments').mockResolvedValue(plans)
  vi.spyOn(templatesApi, 'list').mockResolvedValue([])
  const deploy = vi.spyOn(serversApi, 'deploy').mockRejectedValue(new Error('Mock job error'))
  const save = vi.spyOn(serversApi, 'upsertDeployment').mockResolvedValue({} as ServerDeployment)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}>
    <ConfirmProvider><MemoryRouter><Servers /></MemoryRouter></ConfirmProvider>
  </QueryClientProvider>)
  return { user: userEvent.setup(), deploy, save }
}

it.each(['en', 'ru'] as const)('explains all three options without manual downloads in %s', async lang => {
  const { deploy, save } = mount([], lang)
  const guide = within(screen.getByRole('region', { name: /Connection options|Варианты подключения/ }))
  expect(guide.getAllByRole('article')).toHaveLength(3)
  for (const name of ['NaiveProxy', 'WireGuard', 'x-ui-pro / 3x-ui']) {
    expect(guide.getByRole('heading', { name })).toBeVisible()
  }
  expect(guide.getByText(lang === 'ru' ? /После добавления сервера/ : /After adding a server/)).toBeVisible()
  expect(guide.queryByRole('button')).toBeNull()
  expect(guide.queryByRole('link')).toBeNull()
  expect(await screen.findByRole('button', { name: /Add the first server|Добавить первый сервер/ })).toBeVisible()
  expect(screen.queryByRole('button', { name: /^(Install|Установить)$/ })).toBeNull()
  expect(deploy).not.toHaveBeenCalled()
  expect(save).not.toHaveBeenCalled()
})

it('opens the SSH installer for the selected VPS and only deploys on explicit submit', async () => {
  const { user, deploy } = mount([server, { ...server, id: 9, name: 'Offline', status: 'offline' }])
  const [install, offline] = await screen.findAllByRole('button', { name: 'Install' })
  expect(offline).toBeDisabled()
  expect(screen.queryByTitle(/Get install script/)).toBeNull()
  await user.click(install)
  const modal = within(screen.getByRole('dialog'))
  await user.click(modal.getByRole('button', { name: /x-ui/ }))
  expect(modal.queryByRole('button', { name: 'Save plan' })).toBeNull()
  await user.click(modal.getByRole('button', { name: /WireGuard/ }))
  expect(deploy).not.toHaveBeenCalled()
  await user.click(modal.getByRole('button', { name: 'Run install' }))
  expect(deploy).toHaveBeenCalledExactlyOnceWith(8, {
    protocol: 'wireguard', config: expect.objectContaining({ server_port: 51820 }),
  }, false)
})

it('keeps the active deployment separate from drafts for other protocols', async () => {
  const { user, save, deploy } = mount([server], 'en', [{
    id: 5, server_id: server.id, protocol: 'naive', status: 'deployed', last_node_id: 7,
    config: { domain: 'proxy.example.test', email: 'admin@example.test' },
  }])
  await screen.findByText(/linked to Node/)
  await user.click(screen.getByRole('button', { name: 'Install' }))
  const modal = within(screen.getByRole('dialog'))
  expect(modal.getByDisplayValue('proxy.example.test')).toBeVisible()
  expect(modal.queryByRole('button', { name: 'Save plan' })).toBeNull()
  await user.click(modal.getByRole('button', { name: /WireGuard/ }))
  expect(modal.getByRole('button', { name: 'Save plan' })).toBeVisible()
  expect(save).not.toHaveBeenCalled()
  expect(deploy).not.toHaveBeenCalled()
})

it.each(['naive', 'wireguard'])('saves a %s plan without installing or downloading anything', async protocol => {
  const { user, save, deploy } = mount([server])
  await user.click(await screen.findByRole('button', { name: 'Install' }))
  const modal = within(screen.getByRole('dialog'))
  if (protocol === 'naive') {
    await user.type(modal.getByPlaceholderText('proxy.example.com'), 'proxy.example.test')
    await user.type(modal.getByPlaceholderText('me@example.com'), 'admin@example.test')
  } else {
    await user.click(modal.getByRole('button', { name: /WireGuard/ }))
    await user.type(modal.getByPlaceholderText('phone-1'), 'client')
  }
  await user.click(modal.getByRole('button', { name: 'Save plan' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(deploy).not.toHaveBeenCalled()
  expect(save).toHaveBeenCalledTimes(1)
  const [id, kind, plan] = save.mock.calls[0]
  expect([id, kind, plan.protocol]).toEqual([8, protocol, protocol])
  expect(plan.config).not.toHaveProperty('ssh_port')
  expect(plan.config).not.toHaveProperty('client_name')
  if (kind === 'naive') {
    expect(plan.config).toMatchObject({ domain: 'proxy.example.test', naive_pass: expect.stringMatching(/^[\w-]{32}$/) })
  } else {
    expect(plan.config).toMatchObject({ server_port: 51820 })
  }
})
