import { expect, it, vi } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { XuiServer } from '@/types'
import { xuiApi } from '@/api/client'
import XuiPage from '../Xui'

vi.mock('@/api/client', () => ({
  xuiApi: {
    listServers: vi.fn(),
    listInbounds: vi.fn(),
    panelXray: vi.fn(),
    panelUpdateInfo: vi.fn(),
  },
}))
vi.mock('@/components/ConfirmModal', () => ({ useConfirm: () => vi.fn() }))
vi.mock('@/components/XrayPolicySection', () => ({ XrayPolicySection: () => null }))

function panel(id: number): XuiServer {
  return {
    id, server_id: id, server_name: 'Panel ' + id, server_host: 'box' + id + '.example.org',
    mode: 'bare', panel_port: 9443, panel_basepath: '/panel', panel_user: 'test',
    created_at: '2026-01-01', updated_at: '2026-01-01',
  }
}

it('keeps retries on the chosen route and resets Direct when another panel is selected', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: 2, retryDelay: 1, staleTime: Infinity } } })
  const user = userEvent.setup()
  vi.mocked(xuiApi.listServers).mockResolvedValue([panel(1), panel(2)])
  vi.mocked(xuiApi.listInbounds).mockRejectedValueOnce(new Error('panel timeout')).mockResolvedValue([])
  vi.mocked(xuiApi.panelXray).mockResolvedValue({
    panel_version: '3.11.0', xray_version: '26.10.21', xray_state: 'running', xray_error: null, versions: [],
  })
  vi.mocked(xuiApi.panelUpdateInfo).mockResolvedValue({
    supported: true, channel: 'stable', current: '3.11.0', latest: '3.11.0', update_available: false,
  })

  render(<QueryClientProvider client={client}><XuiPage /></QueryClientProvider>)
  const error = await screen.findByRole('alert')
  expect(error).toHaveTextContent(/active node|активную ноду/)
  expect(xuiApi.listInbounds).toHaveBeenCalledTimes(1)
  expect(screen.getByRole('switch')).toHaveAttribute('aria-checked', 'false')
  await user.click(within(error).getByRole('button', { name: /Retry|Повторить/ }))
  await screen.findByText(/No inbounds yet|Инбаундов пока нет/)
  expect(vi.mocked(xuiApi.listInbounds).mock.calls).toEqual([[1, false], [1, false]])

  await user.click(screen.getByRole('switch'))
  await waitFor(() => expect(xuiApi.listInbounds).toHaveBeenLastCalledWith(1, true))
  await user.click(screen.getByRole('button', { name: /Panel 2/ }))
  await waitFor(() => expect(xuiApi.listInbounds).toHaveBeenLastCalledWith(2, false))
  expect(screen.getByRole('switch')).toHaveAttribute('aria-checked', 'false')
  for (const read of [xuiApi.listInbounds, xuiApi.panelXray, xuiApi.panelUpdateInfo]) {
    expect(vi.mocked(read).mock.calls).toContainEqual([1, true])
    expect(vi.mocked(read).mock.calls).not.toContainEqual([2, true])
    expect(read).toHaveBeenLastCalledWith(2, false)
  }
})
