import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { http } from '@/api/client'
import { BrowserPermissions } from '../BrowserPermissions'
import { ConfirmProvider } from '../ConfirmModal'
import * as credentials from '@/lib/browserCredential'

it('keeps revoked devices collapsed, including a newly revoked one, without edit controls', async () => {
  const row = { id: 'a', label: 'Laptop', certificate: 'public', devices: ['home'], revoked: false,
    revision: 1, expires_at: '2035-01-01T00:00:00Z' }
  let browsers = [{ ...row, id: 'b', label: 'Old phone', revoked: true }, row]
  const get = vi.spyOn(http, 'get').mockImplementation(async () => ({ data: { devices: ['home'], browsers } }))
  const remove = vi.spyOn(http, 'delete').mockImplementation(async () => {
    browsers = browsers.map(entry => ({ ...entry, revoked: true }))
    return {}
  })
  try {
    render(<QueryClientProvider client={new QueryClient()}><ConfirmProvider><BrowserPermissions /></ConfirmProvider></QueryClientProvider>)
    expect(await screen.findByText('Laptop')).toBeVisible()
    expect(screen.getByText('Old phone')).not.toBeVisible()
    const history = screen.getByText('Revoked (1)')
    await userEvent.click(history)
    expect(screen.getByText('Old phone')).toBeVisible()
    expect(screen.getAllByRole('button', { name: 'Edit access' })).toHaveLength(1)
    await userEvent.click(history)
    await userEvent.click(screen.getByRole('button', { name: 'Revoke access' }))
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Revoke' }))
    expect(await screen.findByText('Revoked (2)')).toBeVisible()
    expect(screen.getByText('Laptop')).not.toBeVisible()
    expect(screen.queryByRole('button', { name: 'Edit access' })).toBeNull()
    expect(screen.getByLabelText('Browser name')).toBeVisible()
  } finally { get.mockRestore(); remove.mockRestore() }
})

it('issues a browser credential for selected boxes and updates existing access', async () => {
  const row = { id: 'abc', label: 'Laptop', certificate: 'public', devices: ['home', 'retired'], revoked: false,
    revision: 1, expires_at: '2027-01-01T00:00:00Z' }
  const data = { devices: ['home', 'office'], browsers: [] as typeof row[] }
  const get = vi.spyOn(http, 'get').mockImplementation(async () => ({ data: { ...data } }))
  const post = vi.spyOn(http, 'post').mockImplementation(async () => {
    data.browsers = [row]
    return { data: row }
  })
  const put = vi.spyOn(http, 'put').mockResolvedValue({})
  try {
    const user = userEvent.setup()
    render(<QueryClientProvider client={new QueryClient()}><ConfirmProvider><BrowserPermissions /></ConfirmProvider></QueryClientProvider>)
    await user.click(screen.getByText('Which certificates do I install?'))
    await user.click(screen.getByText('Safari · iPhone / iPad'))
    expect(screen.getByText(/Enable it under General/)).toBeVisible()
    await user.type(await screen.findByLabelText('Browser name'), 'Laptop')
    const csr = '-----BEGIN CERTIFICATE REQUEST-----\nfixture'
    await user.click(screen.getByLabelText(/Use an existing certificate request/))
    await user.upload(screen.getByLabelText(/public certificate request/i), new File([csr], 'browser.csr'))
    expect(screen.getByRole('button', { name: 'Issue browser certificate' })).toBeDisabled()
    await user.click(screen.getByLabelText('home'))
    await user.type(screen.getByRole('searchbox', { name: 'Find a box' }), 'OFF')
    expect(screen.queryByLabelText('home')).toBeNull()
    expect(screen.getByLabelText('office')).not.toBeChecked()
    await user.click(screen.getByRole('button', { name: 'Issue browser certificate' }))
    const article = within(await screen.findByRole('article'))
    await user.click(article.getByText('Edit access'))
    expect(post).toHaveBeenCalledWith('/fleet/browsers', { label: 'Laptop', csr, devices: ['home'] })
    expect(article.getByRole('link')).toHaveAttribute('download')
    const filter = article.getByRole('searchbox')
    await user.type(filter, 'unknown')
    expect(article.getByRole('status')).toHaveTextContent('Nothing matches')
    await user.keyboard('{Escape}')
    expect(article.getByLabelText('home')).toBeChecked()
    await user.click(article.getByLabelText('home'))
    await user.click(article.getByLabelText('office'))
    await user.click(article.getByText('Save access'))
    expect(put).toHaveBeenCalledWith('/fleet/browsers/abc', { devices: ['office'], revision: 1 })
    await user.click(article.getByText('Revoke access'))
    await user.click(within(screen.getByRole('dialog')).getByText('Cancel'))
    expect(screen.queryByRole('dialog')).toBeNull()
  } finally { get.mockRestore(); post.mockRestore(); put.mockRestore() }
})

it('clears the previous device request and filter for a new grant', async () => {
  const get = vi.spyOn(http, 'get').mockResolvedValue({ data: { devices: ['home', 'office'], browsers: [] } })
  const client = new QueryClient()
  const form = (device: string) => <QueryClientProvider client={client}>
    <ConfirmProvider><BrowserPermissions grant={{ device }} /></ConfirmProvider>
  </QueryClientProvider>
  try {
    const user = userEvent.setup()
    const view = render(form('home'))
    await user.type(await screen.findByLabelText('Browser name'), 'Laptop')
    await user.type(screen.getByRole('searchbox'), 'home')
    await user.click(screen.getByLabelText(/Use an existing certificate request/))
    await user.upload(screen.getByLabelText(/public certificate request/i), new File(['old'], 'old.csr'))
    view.rerender(form('office'))
    expect(screen.getByLabelText('Browser name')).toHaveValue('')
    expect(screen.getByRole('searchbox')).toHaveValue('')
    expect(screen.getByLabelText('office')).toBeChecked()
    expect(screen.getByLabelText('home')).not.toBeChecked()
    expect(screen.getByLabelText(/Use an existing certificate request/)).not.toBeChecked()
    await user.type(screen.getByLabelText('Browser name'), 'Phone')
    await user.click(screen.getByLabelText(/Use an existing certificate request/))
    expect(screen.getByRole('button', { name: 'Issue browser certificate' })).toBeDisabled()
  } finally { get.mockRestore() }
})

it('prepares an installable file and sends only the public request and grants', async () => {
  const csr = '-----BEGIN CERTIFICATE REQUEST-----\nfixture'
  const session = { request: vi.fn().mockResolvedValue(csr), export: vi.fn().mockResolvedValue(new Uint8Array([1, 2])), close: vi.fn() }
  const worker = vi.spyOn(credentials, 'browserCredential').mockReturnValue(session)
  const get = vi.spyOn(http, 'get').mockResolvedValue({ data: { devices: ['home', 'office'], browsers: [] } })
  const post = vi.spyOn(http, 'post').mockResolvedValue({ data: { certificate: 'public' } })
  const original = globalThis.URL
  class TestURL extends original {
    static createObjectURL = vi.fn(() => 'blob:test')
    static revokeObjectURL = vi.fn()
  }
  vi.stubGlobal('URL', TestURL)
  try {
    const user = userEvent.setup()
    const view = render(<QueryClientProvider client={new QueryClient()}><BrowserPermissions group="https://group.example.test" /></QueryClientProvider>)
    await user.type(await screen.findByLabelText('Browser name'), 'Phone')
    expect(screen.queryByLabelText(/public certificate request/i)).toBeNull()
    await user.click(screen.getByLabelText('office'))
    await user.click(screen.getByRole('button', { name: 'Prepare access file' }))
    expect(await screen.findByRole('link', { name: 'Download access file (.p12)' })).toHaveAttribute('download', 'pitun-browser.p12')
    expect(post).toHaveBeenCalledWith('/fleet/browsers?group=https%3A%2F%2Fgroup.example.test', { label: 'Phone', devices: ['office'], csr })
    expect(session.export).toHaveBeenCalledWith('public', 'Phone', expect.stringMatching(/^[0-9a-f]{24}$/))
    expect(session.close).toHaveBeenCalledOnce()
    view.unmount()
    expect(TestURL.revokeObjectURL).toHaveBeenCalledWith('blob:test')
  } finally { worker.mockRestore(); get.mockRestore(); post.mockRestore(); vi.unstubAllGlobals() }
})
