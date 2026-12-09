import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { systemApi, updateApi } from '@/api/client'
import { ConfirmProvider } from '@/components/ConfirmModal'
import { Settings } from '@/pages/Settings'
import type { SystemSettings } from '@/types'

vi.mock('@/components/HostNetworkSection', () => ({ default: () => null }))
vi.mock('@/components/BackupSection', () => ({ default: () => null }))
vi.mock('@/components/ResourceLimitsForm', () => ({ ResourceLimitsForm: () => null }))

afterEach(() => vi.restoreAllMocks())

it('keeps unsaved general settings when opening the separate assistant route', async () => {
  vi.spyOn(systemApi, 'getSettings').mockResolvedValue({ socks_port: 1080 } as SystemSettings)
  vi.spyOn(updateApi, 'status').mockResolvedValue({
    state: 'idle', pct: 0, step: '', message: '', ok: null, request_pending: false,
  })
  const user = userEvent.setup()

  render(
    <QueryClientProvider client={new QueryClient()}>
      <ConfirmProvider>
        <MemoryRouter initialEntries={['/settings']}>
          <Routes>
            <Route path="/settings" element={<Settings />}>
              <Route path="assistant" element={<h2>Assistant configuration</h2>} />
            </Route>
          </Routes>
        </MemoryRouter>
      </ConfirmProvider>
    </QueryClientProvider>,
  )

  const getPorts = () => screen.getByText('Service Ports').closest('details')!
  const portsHeading = await screen.findByText('Service Ports')
  expect(getPorts()).not.toHaveAttribute('open')
  await user.click(portsHeading)
  expect(getPorts()).toHaveAttribute('open')
  const port = within(getPorts()).getByDisplayValue('1080')
  await user.clear(port)
  await user.type(port, '1081')
  await user.click(portsHeading)
  expect(getPorts()).not.toHaveAttribute('open')

  await user.click(screen.getByText('Timezone'))
  await user.click(screen.getByRole('combobox', { name: /UTC/ }))
  await user.type(screen.getByRole('searchbox'), 'berlin{Enter}')
  expect(screen.getByRole('combobox', { name: /Europe\/Berlin/ })).toBeVisible()

  await user.click(screen.getByRole('link', { name: /AI Assistant.*beta/i }))
  expect(screen.getByRole('heading', { name: 'Assistant configuration' })).toBeVisible()
  expect(screen.queryByText('Service Ports')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()

  await user.click(screen.getByRole('link', { name: 'General' }))
  await user.click(screen.getByText('Timezone'))
  expect(screen.getByRole('combobox', { name: /Europe\/Berlin/ })).toBeVisible()
  await user.click(screen.getByText('Service Ports'))
  expect(within(getPorts()).getByDisplayValue('1081')).toBeVisible()
})
