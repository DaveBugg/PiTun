import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'

import { recoveryApi } from '@/api/client'
import { DownloadRecoveryKey, HostRecoverySettings } from '../HostRecoverySettings'

vi.mock('@/hooks/useT', () => ({ useT: () => (en: string) => en }))
afterEach(() => { cleanup(); vi.restoreAllMocks() })

function renderCard(group = false) {
  vi.spyOn(recoveryApi, 'host').mockResolvedValue({
    addresses: ['10.0.0.6', '10.24.0.1'], change_password: false, group,
  })
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={['/settings#recovery-key']}><HostRecoverySettings /></MemoryRouter>
  </QueryClientProvider>)
}

it('links to HTTPS before asking for the password on an HTTP origin', async () => {
  renderCard()
  const link = await screen.findByText('Continue over HTTPS')
  expect(link.getAttribute('href')).toBe('https://' + location.hostname + '/settings#recovery-key')
  expect(screen.queryByLabelText('Confirm your administrator password')).toBeNull()
  expect(screen.getByText('https://10.24.0.1:911/')).toBeVisible()
})

it('uses the group relay entry without a key download form', async () => {
  renderCard(true)
  expect(await screen.findByText('Open Recovery')).toHaveAttribute('href', '/_pitun_recovery/')
  expect(screen.queryByText('Continue over HTTPS')).toBeNull()
  expect(screen.queryByLabelText('Confirm your administrator password')).toBeNull()
})

it('clears the password on failure and success without rendering the key', async () => {
  const request = vi.spyOn(recoveryApi, 'downloadKey')
    .mockRejectedValueOnce({ response: { status: 403 } }).mockResolvedValueOnce()
  const user = userEvent.setup()
  render(<DownloadRecoveryKey />)
  const field = screen.getByLabelText('Confirm your administrator password')
  await user.type(field, 'wrong{Enter}')
  expect(await screen.findByRole('alert')).toHaveTextContent(/password/)
  expect(field).toHaveValue('')
  await user.type(field, 'personal{Enter}')
  expect(await screen.findByRole('status')).toHaveTextContent('Download started')
  expect(request).toHaveBeenLastCalledWith('personal')
  expect(field).toHaveValue('')
})
