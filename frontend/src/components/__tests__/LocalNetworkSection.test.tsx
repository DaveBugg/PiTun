import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { networkApi, type LanPreview } from '@/api/client'
import { ConfirmProvider } from '@/components/ConfirmModal'
import LocalNetworkSection from '@/components/LocalNetworkSection'
import RouterConfirmBanner from '@/components/RouterConfirmBanner'
import { MutationErrorToast } from '@/components/MutationErrorToast'

const preview: LanPreview = {
  link: 'br-lan', old: '192.168.10.1/24', new: '192.168.42.1/24', network: '192.168.42.0/24',
  revision: 'abc', certificate: true, dhcp: true, old_start: '192.168.10.100', old_end: '192.168.10.200',
  pool_start: '192.168.42.100', pool_end: '192.168.42.200',
}
const trial = { id: 'my-trial', new: preview.new, old: preview.old, waiting: true, seconds_left: 150 }
const idle = { pending: false, seconds_left: 0 }
const pending = { pending: true, seconds_left: 150, lan: trial }
const button = (name: string | RegExp) => screen.getByRole('button', { name })

afterEach(() => vi.restoreAllMocks())

function mount(bannerOnly = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  vi.spyOn(networkApi, 'lanStatus').mockResolvedValue({ link: preview.link, address: preview.old, covered: false })
  vi.spyOn(networkApi, 'previewLan').mockResolvedValue(preview)
  vi.spyOn(networkApi, 'applyLan').mockResolvedValue(trial)
  vi.spyOn(networkApi, 'confirmRouterMode').mockResolvedValue({ confirmed: true })
  const status = vi.spyOn(networkApi, 'routerModePending').mockResolvedValue(bannerOnly ? pending : idle)
  vi.spyOn(networkApi, 'resolveLan').mockImplementation(async () => {
    status.mockResolvedValue(idle)
    return {} as never
  })
  render(<QueryClientProvider client={client}><ConfirmProvider>
    <RouterConfirmBanner />
    <MutationErrorToast />
    {!bannerOnly && <LocalNetworkSection configured dirty={false} pending={false} />}
  </ConfirmProvider></QueryClientProvider>)
  return { user: userEvent.setup(), status, client }
}

it('previews the DHCP range without changing LAN, cancels and drops stale results on mask or IP edits', async () => {
  const { user } = mount()
  expect(await screen.findByLabelText('Router IP on LAN')).toHaveValue('192.168.10.1')
  expect(button('Check subnet')).toBeDisabled()
  await user.click(button(/Fill in/))
  await user.click(button('Check subnet'))
  expect(await screen.findByText(/192.168.42.100 – 192.168.42.200/)).toBeVisible()
  expect(networkApi.previewLan).toHaveBeenCalledExactlyOnceWith(preview.new, expect.anything())
  await user.click(button('Change LAN'))
  const modal = within(screen.getByRole('dialog'))
  expect(modal.getByText(/within 180 seconds/)).toBeVisible()
  await user.click(modal.getByRole('button', { name: 'Cancel' }))
  expect(networkApi.applyLan).not.toHaveBeenCalled()
  await user.click(screen.getByRole('combobox', { name: 'Subnet mask' }))
  await user.click(await screen.findByRole('option', { name: /\/27 ·/ }))
  expect(screen.queryByText('Change LAN')).toBeNull()
  vi.mocked(networkApi.previewLan).mockRejectedValueOnce({ response: { data: { detail: { code: 'overlap', context: ['192.168.42.6/24', 'wan0'] } } } })
  await user.click(button('Check subnet'))
  expect(await screen.findByRole('alert')).toHaveTextContent('192.168.42.6/24 · wan0')
  expect(screen.queryByLabelText('Dismiss error')).toBeNull()
  await user.clear(screen.getByLabelText('Router IP on LAN'))
  expect(screen.queryByRole('alert')).toBeNull()
  expect(button('Check subnet')).toBeDisabled()
})

it('requires explicit consent and exposes a separate timed LAN decision', async () => {
  const { user, status } = mount()
  await user.click(await screen.findByRole('button', { name: /Fill in/ }))
  await user.click(button('Check subnet'))
  await user.click(await screen.findByRole('button', { name: 'Change LAN' }))
  status.mockResolvedValue(pending)
  await user.click(button('Apply temporarily'))
  expect(await screen.findByText('Temporary LAN')).toBeVisible()
  expect(networkApi.applyLan).toHaveBeenCalledTimes(1)
  expect(vi.mocked(networkApi.applyLan).mock.calls[0][0]).toEqual(preview)
  expect(networkApi.resolveLan).not.toHaveBeenCalled()
  expect(screen.getByRole('link')).toHaveAttribute('href', 'https://192.168.42.1/router')
})

it.each([true, false])('resumes a pending LAN after login and submits only the requested decision (%s)', async keep => {
  const { user, client } = mount(true)
  client.setQueryData(['system', 'settings'], { dhcp_enabled: true })
  expect(await screen.findByText('02:30')).toBeVisible()
  await user.click(button(keep ? 'Keep new LAN' : 'Restore previous LAN'))
  expect(networkApi.resolveLan).toHaveBeenCalledExactlyOnceWith(trial.id, keep)
  expect(networkApi.confirmRouterMode).not.toHaveBeenCalled()
  await waitFor(() => expect(screen.queryByText('Temporary LAN')).toBeNull())
  await waitFor(() => expect(client.getQueryState(['system', 'settings'])?.isInvalidated).toBe(true))
})

it('does not allow a late confirmation', async () => {
  const { client } = mount(true)
  await screen.findByText('Temporary LAN')
  await client.cancelQueries({ queryKey: ['router-mode-pending'] })
  client.setQueryData(['router-mode-pending'], { ...pending, seconds_left: 0 })
  await waitFor(() => expect(button('Keep new LAN')).toBeDisabled())
})
