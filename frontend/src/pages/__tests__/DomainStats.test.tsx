/**
 * Domains page: collection switch, search, selecting rows, turning a selection
 * into a rule, and cleaning up.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router-dom'

vi.mock('@/api/client', () => ({
  domainStatsApi: { list: vi.fn(), updateConfig: vi.fn(), filter: vi.fn(), traffic: vi.fn(), prune: vi.fn(),
    createRules: vi.fn(), destinations: vi.fn(), collectDestinations: vi.fn(), clearDestinations: vi.fn() },
  routingApi: { listRules: vi.fn() },
  nodesApi: { list: vi.fn() },
  balancersApi: { list: vi.fn() },
}))
vi.mock('@/hooks/useRoutingSets', () => ({ useRoutingSets: () => ({ data: [] }) }))
vi.mock('@/components/ConfirmModal', () => ({ useConfirm: () => async () => true }))

import { DomainStats } from '@/pages/DomainStats'
import { balancersApi, domainStatsApi, nodesApi, routingApi } from '@/api/client'
import type { DestinationPage, DomainStatsPage } from '@/types'

const now = new Date().toISOString()
const PAGE: DomainStatsPage = {
  items: [
    { domain: 'www.example.test', hits: 40, first_seen: now, last_seen: now, ips: ['203.0.113.46'], node_ids: [], subscribed: false, ignored: false },
    { domain: 'img.example.test', hits: 10, first_seen: now, last_seen: now, ips: [], node_ids: [], subscribed: false, ignored: false },
  ],
  total: 2,
  summary: { rows: 2, total_hits: 50, approx_bytes: 2048, oldest: now, newest: now, pending: 0, dropped: 0 },
  config: { enabled: true, retention_days: 90, max_rows: 20000, exclude_nodes: true, overrides: {} },
  filters: { hidden_hits: 0, hidden_rows: 0, subscription_rows: 0, manual_rows: 0, node_hits: 0 },
  log_level_ok: true,
}

function wrap(ui: ReactNode, path = '/statistics') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={qc}><MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter></QueryClientProvider>
}

const at = Math.floor(Date.now() / 1000)
const DEST: DestinationPage = {
  enabled: true, log_level_ok: true, degraded: false, dropped: 0, max_rows: 50000, interval: 10,
  by_device: true, devices: {
    '7': { name: 'Phone', hostname: 'handset', mac: '02:00:00:00:00:07', ip: '192.0.2.7', attempts: 5 },
    '8': { name: 'Tablet', mac: '02:00:00:00:00:08', ip: '192.0.2.8', attempts: 3 },
    local: { attempts: 2 },
  },
  at, total: 1, attempts: 10, errors: 1, scopes: { main: '', 'ep-1': 'Other' },
  routes: [{ tag: 'node-1', name: 'Exit', attempts: 8 }, { tag: 'direct', name: '', attempts: 2 }],
  items: [{ host: 'app.example.test', is_ip: false, last_seen: at, attempts: 10, errors: 1, paths: [
    { device: '7', route: 'node-1', network: 'tcp', port: 443, last_seen: at, attempts: 5, errors: 1 },
    { device: '8', route: 'node-1', network: 'udp', port: 443, last_seen: at, attempts: 3, errors: 0 },
    { device: 'local', route: 'direct', network: 'tcp', port: 80, last_seen: at, attempts: 2, errors: 0 },
  ] }],
}

async function overview() {
  render(wrap(<DomainStats />))
  await userEvent.click(screen.getByRole('button', { name: /Overview|Обзор/ }))
}

describe('<DomainStats>', () => {
  beforeEach(() => {
    vi.mocked(domainStatsApi.destinations).mockReset().mockResolvedValue(DEST)
    vi.mocked(domainStatsApi.collectDestinations).mockReset().mockResolvedValue({ enabled: true })
    vi.mocked(domainStatsApi.clearDestinations).mockReset().mockResolvedValue({ ok: true })
    vi.mocked(domainStatsApi.traffic).mockReset().mockResolvedValue({
      at: now, uptime: 180, active_node_id: 7, sockets: 4, pairs: 1,
      routes: [
        { tag: 'node-7', downlink: 900, uplink: 100, hour: { attempts: 13, errors: 2 },
          node: { id: 7, host: 'edge.example.test', port: 443, protocol: 'vless', country: 'DE', exit_ip: null, exit_checked_at: null } },
        { tag: 'direct', downlink: 100, uplink: 900, hour: null, node: null },
      ],
      peers: [{ ip: '203.0.113.46', port: 443, count: 4,
        matches: [{ id: 7, host: 'edge.example.test', source: 'dns', hidden: true }] }],
    })
    vi.mocked(domainStatsApi.filter).mockReset().mockResolvedValue(PAGE.config)
    vi.mocked(domainStatsApi.list).mockReset().mockResolvedValue(PAGE)
    vi.mocked(domainStatsApi.updateConfig).mockReset().mockResolvedValue(PAGE.config)
    vi.mocked(domainStatsApi.prune).mockReset().mockResolvedValue({ removed: 3, summary: PAGE.summary })
    vi.mocked(domainStatsApi.createRules).mockReset().mockResolvedValue({ mode: 'new', rule_id: 9, added: 2, already_present: 0 })
    vi.mocked(routingApi.listRules).mockReset().mockResolvedValue([
      { id: 5, name: 'Mine', rule_type: 'domain', match_value: 'example.com', action: 'proxy', order: 10, enabled: true } as never,
    ])
    vi.mocked(nodesApi.list).mockReset().mockResolvedValue([])
    vi.mocked(balancersApi.list).mockReset().mockResolvedValue([])
  })

  it('shows the latest path with its device while keeping full route shares', async () => {
    const user = userEvent.setup()
    const row = DEST.items[0]
    const paths = row.paths.map(p => p.route === 'direct'
      ? { ...p, device: '8' } : { ...p, last_seen: at - 90 })
    vi.mocked(domainStatsApi.destinations).mockResolvedValue({ ...DEST, items: [{ ...row, paths }] })
    render(wrap(<DomainStats />))
    const summary = await screen.findByRole('button', { name: /app\.example\.test/ })
    expect(summary).toHaveTextContent('Exit · #1')
    await user.click(screen.getByRole('combobox', { name: /Sort by|Сортировка/ }))
    await user.click(screen.getByRole('option', { name: /Latest first|Сначала новые/ }))
    const latest = await screen.findByRole('button', { name: /app\.example\.test.*DIRECT/ })
    expect(latest).toHaveTextContent('Tablet')
    await user.click(latest)
    expect(screen.getByText('80%')).toBeInTheDocument()
    expect(screen.getByText('20%')).toBeInTheDocument()
  })

  it('starts on destinations and filters by the observed route across ports', async () => {
    const user = userEvent.setup()
    render(wrap(<DomainStats />))
    await user.click(await screen.findByText('app.example.test'))
    expect(domainStatsApi.list).not.toHaveBeenCalled()
    expect(domainStatsApi.traffic).not.toHaveBeenCalled()
    expect(screen.getByText('TCP 443 · UDP 443')).toBeInTheDocument()
    expect(screen.getByText('80%')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /^Exit · #1$/ }))
    await waitFor(() => expect(domainStatsApi.destinations).toHaveBeenLastCalledWith(
      expect.objectContaining({ route: 'node-1', scope: 'main', offset: 0 })))
    await user.click(screen.getByRole('button', { name: /7 days|7 дней/ }))
    await user.type(screen.getByRole('searchbox'), 'test')
    await waitFor(() => expect(domainStatsApi.destinations).toHaveBeenLastCalledWith(
      expect.objectContaining({ q: 'test', hours: '168' })))
  })

  it('keeps destination collection and cleanup separate from DNS', async () => {
    vi.mocked(domainStatsApi.destinations).mockResolvedValue({ ...DEST, enabled: false, by_device: false, items: [], total: 0 })
    const user = userEvent.setup()
    render(wrap(<DomainStats />))
    expect(await screen.findByRole('checkbox', { name: /By device|По устройствам/ })).toBeDisabled()
    await user.click(await screen.findByRole('checkbox', { name: /Collect destinations|Собирать назначения/ }))
    await waitFor(() => expect(domainStatsApi.collectDestinations).toHaveBeenCalledWith(true))
    await user.click(screen.getByRole('button', { name: /Clear history|Очистить историю/ }))
    await waitFor(() => expect(domainStatsApi.clearDestinations).toHaveBeenCalled())
    expect(domainStatsApi.updateConfig).not.toHaveBeenCalled()
    expect(domainStatsApi.prune).not.toHaveBeenCalled()
  })

  it('shows devices per domain and filters by a device without changing collection', async () => {
    const user = userEvent.setup()
    render(wrap(<DomainStats />))
    await user.click(await screen.findByText('app.example.test'))
    expect(screen.getByText('50%')).toBeInTheDocument()
    expect(screen.getByText(/This box|Сама коробка/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Tablet · 192.0.2.8/ }))
    await waitFor(() => expect(domainStatsApi.destinations).toHaveBeenLastCalledWith(
      expect.objectContaining({ device: '8', offset: 0 })))
    expect(domainStatsApi.collectDestinations).not.toHaveBeenCalled()
  })

  it('accepts a Devices link and searches by name, address and MAC', async () => {
    const user = userEvent.setup()
    render(wrap(<DomainStats />, '/statistics?device=7'))
    const selector = await screen.findByRole('combobox', { name: /^(Device|Устройство)$/ })
    expect(selector).toHaveTextContent('Phone')
    expect(domainStatsApi.destinations).toHaveBeenCalledWith(expect.objectContaining({ device: '7' }))
    await user.click(selector)
    const search = await screen.findByPlaceholderText(/Name, IP or MAC|Имя, IP или MAC/)
    for (const input of ['Tablet', '192.0.2.8', '02:00:00:00:00:08']) {
      await user.clear(search)
      await user.type(search, input)
      expect(screen.getByRole('option', { name: /Tablet/ })).toBeInTheDocument()
      expect(screen.queryByRole('option', { name: /Phone/ })).not.toBeInTheDocument()
    }
    await user.click(screen.getByRole('option', { name: /Tablet/ }))
    await waitFor(() => expect(domainStatsApi.destinations).toHaveBeenLastCalledWith(expect.objectContaining({ device: '8' })))
  })

  it('turns on device attribution only by explicit opt-in', async () => {
    vi.mocked(domainStatsApi.destinations).mockResolvedValue({ ...DEST, by_device: false })
    render(wrap(<DomainStats />))
    await userEvent.click(await screen.findByRole('checkbox', { name: /By device|По устройствам/ }))
    await waitFor(() => expect(domainStatsApi.collectDestinations).toHaveBeenCalledWith(true, true))
    expect(domainStatsApi.updateConfig).not.toHaveBeenCalled()
  })

  it('creates a destination rule without using DNS answers', async () => {
    const user = userEvent.setup()
    render(wrap(<DomainStats />))
    await user.click(await screen.findByText('app.example.test'))
    await user.click(screen.getByRole('button', { name: /Create or extend|Создать или дополнить/ }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: /Create rule|Создать правило/ }))
    await waitFor(() => expect(domainStatsApi.createRules).toHaveBeenCalledWith(
      expect.objectContaining({ destination: 'app.example.test', use: 'domains' })))
  })

  it('lists domains with their counters and the disk estimate', async () => {
    await overview()
    expect(await screen.findByText('www.example.test')).toBeInTheDocument()
    expect(screen.getByText('40')).toBeInTheDocument()
    expect(screen.getByText(/2 domains|2 доменов/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /DNS filters|Фильтры DNS/ }))
    expect(await screen.findByText(/2.0 KB/)).toBeInTheDocument()
  })

  it('switches metrics and follows a probable TCP match to the hidden DNS record', async () => {
    const user = userEvent.setup()
    await overview()
    const route = await screen.findByRole('button', { name: /edge.example.test/ })
    expect(route).toHaveTextContent('50%')
    await user.click(screen.getByRole('button', { name: /Received|Получено/ }))
    expect(route).toHaveTextContent('90%')
    await user.click(route)
    expect(screen.getByText('13 / 2')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Related TCP|Связанные TCP/ }))
    expect(screen.getByText('203.0.113.46:443')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /View DNS record|Открыть запись DNS/ }))
    await waitFor(() => expect(domainStatsApi.list).toHaveBeenCalledWith(
      expect.objectContaining({ hidden: true, q: 'edge.example.test', exact: true })))
  })

  it('shares one node filter and keeps traffic independent from the hidden DNS counts', async () => {
    vi.mocked(domainStatsApi.list).mockResolvedValue({ ...PAGE,
      filters: { ...PAGE.filters, hidden_rows: 1, hidden_hits: 40, manual_rows: 1, node_hits: 40 } })
    const user = userEvent.setup()
    await overview()
    const checkbox = await screen.findByRole('checkbox', { name: /Exclude all|Исключить адреса/ })
    expect(checkbox).toBeChecked()
    expect(screen.getByText(/10 resolutions|10 разрешений/)).toBeInTheDocument()
    expect(screen.getByText('edge.example.test')).toBeInTheDocument()
    await user.click(checkbox)
    await waitFor(() => expect(domainStatsApi.updateConfig).toHaveBeenCalledWith({ exclude_nodes: false }))
    await user.click(screen.getByRole('button', { name: /DNS filters|Фильтры DNS/ }))
    expect(screen.getAllByRole('checkbox')).toHaveLength(2)
    expect(screen.queryByText(/\*\./)).not.toBeInTheDocument()
  })

  it('ignores future lookups only when requested, without deleting the row', async () => {
    const user = userEvent.setup()
    await overview()
    await user.click(await screen.findByRole('button', { name: /^(Hide|Скрыть) img.example.test/ }))
    const modal = within(screen.getByRole('dialog'))
    const checkbox = modal.getByRole('checkbox')
    expect(checkbox).not.toBeChecked()
    await user.click(checkbox)
    await user.click(modal.getByRole('button', { name: /^(Hide|Скрыть)$/ }))
    await waitFor(() => expect(domainStatsApi.filter).toHaveBeenCalledWith({ domain: 'img.example.test', mode: 'ignore' }))
    expect(domainStatsApi.prune).not.toHaveBeenCalled()
  })

  it('warns when xray logs too little for anything to be collected', async () => {
    vi.mocked(domainStatsApi.list).mockResolvedValue({ ...PAGE, log_level_ok: false })
    await overview()
    expect(await screen.findByText(/“info” or “debug”|«info» или «debug»/)).toBeInTheDocument()
  })

  it('says collection is off instead of showing an empty table without a reason', async () => {
    vi.mocked(domainStatsApi.list).mockResolvedValue({ ...PAGE, items: [], total: 0, config: { ...PAGE.config, enabled: false } })
    await overview()
    expect(await screen.findByText(/Collection is off|Сбор выключен/)).toBeInTheDocument()
  })

  it('switches collection on', async () => {
    vi.mocked(domainStatsApi.list).mockResolvedValue({ ...PAGE, config: { ...PAGE.config, enabled: false } })
    const user = userEvent.setup()
    await overview()
    await user.click(await screen.findByRole('checkbox', { name: /Collect domain statistics|Собирать статистику/ }))
    await waitFor(() => expect(domainStatsApi.updateConfig).toHaveBeenCalledWith({ enabled: true }))
  })

  it('sends the search after typing stops', async () => {
    const user = userEvent.setup()
    await overview()
    await screen.findByText('www.example.test')
    await user.type(screen.getByPlaceholderText(/Search a domain|Поиск по домену/), 'tube')
    await waitFor(() =>
      expect(vi.mocked(domainStatsApi.list).mock.calls.some(([p]) => p.q === 'tube')).toBe(true),
    )
  })

  it('creates a rule from the selected domains', async () => {
    const user = userEvent.setup()
    await overview()
    await user.click(await screen.findByRole('checkbox', { name: 'www.example.test' }))
    await user.click(screen.getByRole('checkbox', { name: 'img.example.test' }))
    await user.click(screen.getByRole('button', { name: /Create rule|Создать правило/ }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: /Create rule|Создать правило/ }))
    await waitFor(() => expect(domainStatsApi.createRules).toHaveBeenCalled())
    const body = vi.mocked(domainStatsApi.createRules).mock.calls[0][0]
    expect(body.domains?.sort()).toEqual(['img.example.test', 'www.example.test'])
    expect(body).toMatchObject({ use: 'domains', mode: 'new', action: 'proxy' })
    expect(await screen.findByText(/Rule created with 2|Правило создано, записей: 2/)).toBeInTheDocument()
  })

  it('can add the selection to an existing rule', async () => {
    vi.mocked(domainStatsApi.createRules).mockResolvedValue({ mode: 'append', rule_id: 5, added: 1, already_present: 1 })
    const user = userEvent.setup()
    await overview()
    await user.click(await screen.findByRole('checkbox', { name: 'www.example.test' }))
    await user.click(screen.getByRole('button', { name: /Create rule|Создать правило/ }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: /Add to an existing rule|В существующее правило/ }))
    await user.click(within(dialog).getByRole('combobox'))
    await user.type(screen.getByRole('searchbox'), 'Mine')
    await user.click(screen.getByRole('option', { name: /Mine/ }))
    await user.click(within(dialog).getByRole('button', { name: /^Add$|^Добавить$/ }))
    await waitFor(() => expect(domainStatsApi.createRules).toHaveBeenCalled())
    expect(vi.mocked(domainStatsApi.createRules).mock.calls[0][0]).toMatchObject({ mode: 'append', rule_id: 5 })
  })

  it('removes the selected domains', async () => {
    const user = userEvent.setup()
    await overview()
    await user.click(await screen.findByRole('checkbox', { name: 'img.example.test' }))
    await user.click(screen.getByRole('button', { name: /^Remove$|^Удалить$/ }))
    await waitFor(() => expect(domainStatsApi.prune).toHaveBeenCalledWith({ domains: ['img.example.test'] }))
  })

  it('cleans up by age', async () => {
    const user = userEvent.setup()
    await overview()
    await user.click(await screen.findByRole('button', { name: /Clean up|Очистка/ }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: /^Remove$|^Удалить$/ }))
    await waitFor(() => expect(domainStatsApi.prune).toHaveBeenCalledWith({ older_than_days: 30 }))
  })
})
