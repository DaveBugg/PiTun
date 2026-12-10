import { QueryClientProvider, QueryObserver, type QueryKey } from '@tanstack/react-query'
import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'

import { autocheckApi, nodesApi, serversApi, subsApi, systemApi, xuiApi } from '@/api/client'
import { ConfirmProvider } from '@/components/ConfirmModal'
import { SubscriptionRefreshTracker, trackSubscription } from '@/components/SubscriptionRefreshTracker'
import { useServers } from '@/hooks/useServers'
import { useSettingsDraft } from '@/hooks/useSettingsDraft'
import { createPanelQueryClient, invalidateNodes } from '@/lib/panelQueries'
import { Nodes } from '@/pages/Nodes'
import XuiPage from '@/pages/Xui'
import type { Node, NodePage, Server, Subscription, SystemSettings, XuiInbound, XuiServer } from '@/types'

vi.mock('@/components/NodeCard', () => ({ NodeCard: ({ node }: { node: Node }) => <p>{node.name}</p> }))
vi.mock('@/components/XrayPolicySection', () => ({ XrayPolicySection: () => null }))
vi.mock('@/components/PanelXrayCard', () => ({ PanelXrayCard: () => null }))
vi.mock('@/components/PanelUpdateCard', () => ({ PanelUpdateCard: () => null }))

let client = createPanelQueryClient()
afterEach(() => {
  cleanup()
  client.clear()
  client = createPanelQueryClient()
  vi.restoreAllMocks()
  localStorage.clear()
})

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(done => { resolve = done })
  return { promise, resolve }
}

function page(...names: string[]): NodePage {
  return { items: names.map((name, i) => ({ id: i + 1, name, enabled: true } as Node)),
    total: names.length, offset: 0, limit: 25 }
}

it('Nodes → X-UI export → Nodes shows cached rows immediately and the export without reloading', async () => {
  const user = userEvent.setup()
  const fresh = deferred<NodePage>()
  const fetchPage = vi.spyOn(nodesApi, 'listPage').mockResolvedValueOnce(page('Existing')).mockReturnValue(fresh.promise)
  const allNodes = vi.spyOn(nodesApi, 'list').mockResolvedValue([])
  vi.spyOn(systemApi, 'status').mockResolvedValue({ running: false } as never)
  vi.spyOn(autocheckApi, 'get').mockResolvedValue({ is_sweeping: false } as never)
  vi.spyOn(subsApi, 'list').mockResolvedValue([])
  vi.spyOn(xuiApi, 'listServers').mockResolvedValue([{ id: 8, server_host: 'example.test', server_name: 'Demo',
    panel_basepath: '/panel', panel_port: 443, mode: 'bare' } as XuiServer])
  const inbounds = vi.spyOn(xuiApi, 'listInbounds').mockResolvedValue([{
    id: 11, remark: 'Demo inbound', port: 443, enable: true, protocol: 'vless',
    settings: JSON.stringify({ clients: [{ id: 'client-id', email: 'demo' }] }),
    streamSettings: '{}', sniffing: '{}',
  } as XuiInbound])
  const exported = vi.spyOn(xuiApi, 'exportInboundClientToNode').mockResolvedValue({ node_id: 2, reused: false })
  const check = vi.spyOn(xuiApi, 'healthcheckServer')
  render(<QueryClientProvider client={client}><ConfirmProvider><MemoryRouter initialEntries={['/nodes']}>
    <Link to="/nodes">Go nodes</Link><Link to="/xui">Go panel</Link>
    <Routes><Route path="/nodes" element={<Nodes />} /><Route path="/xui" element={<XuiPage />} /></Routes>
  </MemoryRouter></ConfirmProvider></QueryClientProvider>)

  expect(await screen.findByText('Existing')).toBeInTheDocument()
  await user.click(screen.getByText('Go panel'))
  await user.click(await screen.findByText('Demo inbound'))
  await user.click(screen.getByRole('button', { name: /Export to Nodes|Экспорт в Nodes/ }))
  await screen.findByText(/Node #2/)
  expect(exported).toHaveBeenCalledWith(8, 11, 'client-id')
  expect(fetchPage).toHaveBeenCalledTimes(1)
  await user.click(screen.getByText('Go nodes'))
  expect(screen.getByText('Existing')).toBeInTheDocument()
  expect(fetchPage).toHaveBeenCalledTimes(2)
  fresh.resolve(page('Existing', 'Exported'))
  expect(await screen.findByText('Exported')).toBeInTheDocument()
  expect(allNodes).not.toHaveBeenCalled()
  await user.click(screen.getByText('Go panel'))
  await user.click(await screen.findByText('Demo inbound'))
  expect(screen.getByText(/Node #2/)).toBeInTheDocument()
  expect(inbounds).toHaveBeenCalledTimes(1)
  expect(check).not.toHaveBeenCalled()
})

it('shares an in-flight read across fast navigation, multiple cards and a failed refresh', async () => {
  client.setQueryData(['servers'], [{ id: 1, name: 'Cached' }])
  const pending = deferred<Server[]>()
  const list = vi.spyOn(serversApi, 'list').mockReturnValue(pending.promise)
  const check = vi.spyOn(serversApi, 'testAll')
  function Card() {
    const { data } = useServers()
    return <span>{data?.[0]?.name}</span>
  }
  const view = (count: number) => <QueryClientProvider client={client}>
    {Array.from({ length: count }, (_, i) => <Card key={i} />)}
  </QueryClientProvider>
  const { rerender } = render(view(1))
  rerender(view(0))
  rerender(view(4))
  expect(screen.getAllByText('Cached')).toHaveLength(4)
  expect(list).toHaveBeenCalledTimes(1)
  pending.resolve([{ id: 1, name: 'Current' } as Server])
  await waitFor(() => expect(screen.getAllByText('Current')).toHaveLength(4))
  rerender(view(5))
  expect(list).toHaveBeenCalledTimes(1)
  client.setQueryDefaults(['servers'], { retry: false })
  list.mockRejectedValueOnce(new Error('offline'))
  rerender(view(0))
  rerender(view(1))
  await waitFor(() => expect(client.getQueryState(['servers'])?.status).toBe('error'))
  expect(screen.getByText('Current')).toBeInTheDocument()
  expect(check).not.toHaveBeenCalled()
})

it('revalidates only the visible page and ignores a late response started before an export', async () => {
  const current = ['nodes', 'page', { offset: 0, limit: 25, protocol: 'vless' }]
  const hidden = ['nodes', 'page', { offset: 25, limit: 25 }]
  client.setQueryData(current, page('Old'))
  client.setQueryData(hidden, page('Other'))
  const slow = deferred<NodePage>()
  const read = vi.fn().mockReturnValueOnce(slow.promise).mockResolvedValue(page('Updated'))
  const observer = new QueryObserver(client, { queryKey: current, queryFn: read })
  const stop = observer.subscribe(() => {})
  await invalidateNodes(client)
  slow.resolve(page('Late'))
  await slow.promise
  expect(client.getQueryData(current)).toEqual(page('Updated'))
  expect(client.getQueryState(hidden)?.isInvalidated).toBe(true)
  expect(client.getQueryData(hidden)).toEqual(page('Other'))
  expect(read).toHaveBeenCalledTimes(2)
  stop()
})

it('refreshes local inventories, respects remote cache age and leaves manual probes alone', async () => {
  async function mounts(queryKey: QueryKey, age = 0, invalidate = false) {
    client.setQueryData(queryKey, 'cached', { updatedAt: Date.now() - age })
    if (invalidate) await client.invalidateQueries({ queryKey })
    const read = vi.fn().mockResolvedValue('new')
    const observer = new QueryObserver(client, { queryKey, queryFn: read })
    const stop = observer.subscribe(() => {})
    const calls = read.mock.calls.length
    // Let this mount finish before measuring another visit to the same key.
    await client.getQueryCache().find({ queryKey, exact: true })?.promise
    stop()
    return calls
  }
  for (const key of [['subscriptions'], ['devices', undefined], ['routing', 'rules'], ['routing-sets'],
    ['balancers'], ['nodecircles'], ['servers'], ['dns', 'rules'], ['xui', 'servers'], ['xui', 'chains']]) {
    expect(await mounts(key), JSON.stringify(key)).toBe(1)
  }
  for (const key of [['xui', 'inbounds', 1, false], ['xui', 'panel-update', 1, false], ['system', 'settings']]) {
    expect(await mounts(key)).toBe(0)
    expect(await mounts(key, 31_000)).toBe(1)
    expect(await mounts(key, 0, true)).toBe(1)
  }
  for (const key of [['xui', 'ports', 1], ['diagnostics', 'health'], ['wan-diagnose'], ['system', 'stats']]) {
    expect(await mounts(key, 90_000)).toBe(0)
  }
})

it('preserves local settings edits while refreshing untouched fields in the background', async () => {
  const user = userEvent.setup()
  client.setQueryData(['system', 'settings'], { router_ip: '192.0.2.1', lan_cidr: '192.0.2.0/24' },
    { updatedAt: Date.now() - 65_000 })
  const fresh = deferred<SystemSettings>()
  vi.spyOn(systemApi, 'getSettings').mockReturnValue(fresh.promise)
  function Editor() {
    const { val, set } = useSettingsDraft()
    return <><input aria-label="Router" value={String(val('router_ip'))}
      onChange={event => set('router_ip', event.target.value)} /><output>{val('lan_cidr')}</output></>
  }
  render(<QueryClientProvider client={client}><Editor /></QueryClientProvider>)
  const field = screen.getByLabelText('Router')
  expect(field).toHaveValue('192.0.2.1')
  await user.clear(field)
  await user.type(field, '192.0.2.3')
  fresh.resolve({ router_ip: '192.0.2.2', lan_cidr: '192.0.2.0/25' } as SystemSettings)
  expect(await screen.findByText('192.0.2.0/25')).toBeInTheDocument()
  expect(field).toHaveValue('192.0.2.3')
})

it('observes subscription completion across navigation and refreshes the affected lists once', async () => {
  const list = vi.spyOn(subsApi, 'list').mockResolvedValue([{ id: 2, last_updated: 'new' } as Subscription])
  client.setQueryData(['subscriptions'], [{ id: 2, last_updated: 'before' }])
  client.setQueryData(['nodes', 'page', {}], page('Old'))
  client.setQueryData(['nodecircles'], [])
  render(<QueryClientProvider client={client}><SubscriptionRefreshTracker /></QueryClientProvider>)
  expect(list).not.toHaveBeenCalled()
  act(() => trackSubscription(client, 2, 'before'))
  await waitFor(() => expect(client.getQueryData(['subscription-refreshes'])).toEqual({}))
  expect(client.getQueryState(['nodes', 'page', {}])?.isInvalidated).toBe(true)
  expect(client.getQueryState(['nodecircles'])?.isInvalidated).toBe(true)
  expect(list).toHaveBeenCalledTimes(1)
})
