import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { http } from '@/api/client'
import { ConfirmProvider } from '@/components/ConfirmModal'
import { GatewayLanSection } from '@/components/GatewayLanSection'

afterEach(() => vi.restoreAllMocks())

it('derives a canonical subnet and saves all four settings only after confirmation', async () => {
  vi.spyOn(http, 'get').mockResolvedValue({
    data: { items: [
      { name: 'lan0', ipv4: '192.0.2.130', cidr: 25 },
      { name: 'lan1', ipv4: '192.0.2.256', cidr: 25 },
      { name: 'lan2', ipv4: '192.0.2.132', cidr: 33 },
      { name: 'lan3', ipv4: null, cidr: null },
    ] },
  })
  const put = vi.spyOn(http, 'put').mockResolvedValue({ status: 204 })
  const saved = vi.fn()
  const user = userEvent.setup()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ConfirmProvider><GatewayLanSection currentInterface="wlan0" onSaved={saved} /></ConfirmProvider>
    </QueryClientProvider>,
  )

  await user.click(screen.getByRole('button', { name: 'Configure Gateway LAN' }))
  await waitFor(() => expect(screen.getByRole('combobox')).toBeEnabled())
  await user.click(screen.getByRole('combobox'))
  const portName = 'lan0 · 192.0.2.130'
  expect(await screen.findByRole('option', { name: portName })).toBeVisible()
  expect(screen.getAllByRole('option')).toHaveLength(2)
  expect(screen.getByRole('button', { name: 'Review changes' })).toBeDisabled()
  await user.type(screen.getByRole('searchbox'), '192.0.2')
  await user.click(screen.getByRole('option', { name: portName }))
  const review = screen.getByRole('button', { name: 'Review changes' })
  await user.click(review)
  let dialog = within(screen.getByRole('dialog'))
  expect(dialog.getByText('192.0.2.128/25')).toBeVisible()
  await user.click(dialog.getByRole('button', { name: 'Cancel' }))
  expect(put).not.toHaveBeenCalled()

  await user.click(review)
  dialog = within(screen.getByRole('dialog'))
  await user.click(dialog.getByRole('button', { name: 'Save settings' }))
  expect(await screen.findByText('LAN settings saved')).toBeVisible()
  expect(put).toHaveBeenCalledExactlyOnceWith('/system/settings/gateway-lan', {
    interface: 'lan0',
    gateway_ip: '192.0.2.130',
    lan_cidr: '192.0.2.128/25',
    lan_interface: 'lan0',
  })
  expect(saved).toHaveBeenCalledOnce()
})
