import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, waitFor } from '@testing-library/react'
import PanelUnreachableBanner from '../PanelUnreachableBanner'

vi.mock('@/lib/panelReachability', () => ({
  lanPanelUrl: () => null,
  subscribeReachability: (fn: (value: boolean) => void) => { fn(true); return () => {} },
}))
vi.mock('@/hooks/useT', () => ({ useT: () => (en: string) => en }))

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('checks the host marker without forwarding credentials and ignores a normal SPA response', async () => {
  const request = vi.fn().mockResolvedValue(new Response('<html></html>', { headers: { 'Content-Type': 'text/html' } }))
  vi.stubGlobal('fetch', request)
  const { unmount } = render(<PanelUnreachableBanner />)
  await waitFor(() => expect(request).toHaveBeenCalledWith('/.well-known/pitun-rescue',
    expect.objectContaining({ cache: 'no-store', credentials: 'omit', redirect: 'error' })))
  unmount()
  expect(request.mock.calls[0][1].signal.aborted).toBe(true)
})
