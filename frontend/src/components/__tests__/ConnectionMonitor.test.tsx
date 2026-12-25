import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'

import { endpointsApi, serversApi, subsApi, systemApi } from '@/api/client'
import { ConnectionMonitor, ConnectionProvider } from '@/components/ConnectionMonitor'
import { ProxyEndpointsSection } from '@/components/ProxyEndpointsSection'
import { ConfirmProvider } from '@/components/ConfirmModal'
import { NodeCard } from '@/components/NodeCard'
import { useAppStore } from '@/store'
import type { ConnectionLive, ConnectionSeries, Node } from '@/types'

const original = useAppStore.getState().lang
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  useAppStore.setState({ lang: original })
})

const marker = { ts: 105, previous_id: 3, next_id: 9, reason: 'failover' as const, errors: 7 }
const series: ConnectionSeries = {
  start: 100, until: 114, step: 5, switches: [marker],
  points: [{ attempts: 13, errors: 6 }, { attempts: 3, errors: 1 }, { attempts: 2, errors: 0 }],
}
const normal: ConnectionLive = {
  ts: 120, state: 'running', phase: null, last_switch: null,
  nodes: { 3: { attempts: 9, errors: [0, 3, 0, 1] }, 9: { attempts: 10, errors: [0, 0, 0, 0] } },
}

function mountFlows(state: ConnectionLive['state'] = 'running', firstPid = 201) {
  useAppStore.setState({ lang: 'ru' })
  const live = vi.spyOn(systemApi, 'getConnectionLive').mockResolvedValue({
    ...normal, state, last_switch: marker, phase: { node_id: 9, state: 'reserve' },
    endpoints: {
      9: { state: 'running', pid: firstPid, nodes: {
        9: { attempts: 4, errors: [0, 0, 1] }, 3: { attempts: 5, errors: [0, 1, 1] },
      } },
      10: { state: 'running', pid: 202, nodes: { 9: { attempts: 1, errors: [0, 0, 0] } } },
    },
  })
  vi.spyOn(endpointsApi, 'list').mockResolvedValue([
    { id: 9, name: 'First', socks_port: 1081, enabled: true, mode: 'routing_set', order: 0,
      balancer_id: 7, pid: 201, running: true, created_at: '2026-01-01' },
    { id: 10, name: 'Second', socks_port: 1082, enabled: true, mode: 'global', order: 1,
      node_id: 9, pid: 202, running: true, created_at: '2026-01-01' },
    { id: 11, name: 'Stopped', socks_port: 1083, enabled: false, mode: 'global', order: 2,
      node_id: 3, pid: null, running: false, created_at: '2026-01-01' },
  ])
  const mainHistory = vi.spyOn(systemApi, 'getConnectionHistory').mockResolvedValue(series)
  const endpointHistory = vi.spyOn(endpointsApi, 'getConnectionHistory').mockResolvedValue({ ...series, switches: [] })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}>
    <ConfirmProvider><ConnectionProvider>
      <ConnectionMonitor dashboard nodeId={9} />
      <ProxyEndpointsSection />
    </ConnectionProvider></ConfirmProvider>
  </QueryClientProvider>)
  return { live, user: userEvent.setup(), mainHistory, endpointHistory }
}

it('shares polling but isolates main failover from multi-node endpoint statistics and history', async () => {
  const { live, user, mainHistory, endpointHistory } = mountFlows()
  const first = await screen.findByRole('button', { name: /Есть ошибки TCP.*3 за 15 с/ })
  expect(screen.getAllByText('Проверяем резерв')).toHaveLength(1)
  expect(screen.getAllByText(/При сбое · #3 → #9/)).toHaveLength(1)
  expect(screen.getByText('Ошибок TCP нет')).toBeInTheDocument()
  expect(live).toHaveBeenCalledTimes(1)
  expect(endpointHistory).not.toHaveBeenCalled()
  await user.click(first)
  expect(await screen.findByText('Ошибки TCP · :1081')).toBeInTheDocument()
  expect(screen.getByText('#9 · Попыток 4 · Ошибок 1')).toBeInTheDocument()
  expect(screen.getByText('#3 · Попыток 5 · Ошибок 2')).toBeInTheDocument()
  expect(screen.queryByText(/Переключения/)).not.toBeInTheDocument()
  expect(endpointHistory).toHaveBeenCalledWith(9, '15m')
  await user.click(screen.getByRole('button', { name: '7 дн' }))
  expect(endpointHistory).toHaveBeenLastCalledWith(9, '7d')
  await user.click(screen.getByText('Ошибок TCP нет'))
  expect(endpointHistory).toHaveBeenLastCalledWith(10, '15m')
  await user.click(screen.getByText('Xray остановлен'))
  expect(endpointHistory).toHaveBeenLastCalledWith(11, '15m')
  expect(mainHistory).not.toHaveBeenCalled()
})

it('ignores stale endpoint PIDs and keeps the other endpoint live while main Xray is off', async () => {
  mountFlows('stopped', 999)
  expect(await screen.findByText('Нет данных')).toBeInTheDocument()
  expect(screen.getByText('Ошибок TCP нет')).toBeInTheDocument()
  expect(screen.getAllByText('Xray остановлен')).toHaveLength(2)
  expect(screen.queryByText('Есть ошибки TCP')).not.toBeInTheDocument()
})

function mount(snapshot: Partial<ConnectionLive> = {}, cards = false) {
  useAppStore.setState({ lang: 'ru' })
  const live = vi.spyOn(systemApi, 'getConnectionLive').mockResolvedValue({ ...normal, ...snapshot })
  const history = vi.spyOn(systemApi, 'getConnectionHistory').mockResolvedValue(series)
  vi.spyOn(serversApi, 'list').mockResolvedValue([])
  vi.spyOn(subsApi, 'list').mockResolvedValue([])
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}>
    <ConnectionProvider>
      {cards ? [3, 9, 15].map(id => (
        <NodeCard key={id} node={{ id, name: 'Node ' + id, address: 'example.test', protocol: 'vless', enabled: true } as Node} />
      )) : <ConnectionMonitor dashboard nodeId={9} />}
    </ConnectionProvider>
  </QueryClientProvider>)
  return { live, history, user: userEvent.setup(), client }
}

it('shares a live snapshot across ordinary node cards and scopes history to the selected card', async () => {
  const { live, history, user } = mount({}, true)
  const button = await screen.findByRole('button', { name: /Есть ошибки TCP.*4 за 15 с/ })
  expect(screen.getByText('Ошибок TCP нет')).toBeInTheDocument()
  expect(screen.getByText('Нет трафика TCP')).toBeInTheDocument()
  expect(live).toHaveBeenCalledTimes(1)
  expect(history).not.toHaveBeenCalled()
  await user.click(button)
  expect(history).toHaveBeenCalledWith('15m', 3)
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
  await user.click(button)
  expect(screen.queryByRole('slider')).not.toBeInTheDocument()
})

it('preserves the previous node in Dashboard history and supports keyboard, touch and all periods', async () => {
  const { history, user } = mount({ last_switch: marker })
  await user.click(await screen.findByRole('button', { name: /Перешли на резерв/ }))
  expect(history).toHaveBeenCalledWith('15m', undefined)
  const chart = await screen.findByRole('slider')
  expect(chart).toHaveAttribute('aria-valuenow', '2')
  chart.focus()
  await user.keyboard('{ArrowLeft}')
  expect(chart).toHaveAttribute('aria-valuenow', '1')
  expect(chart).toHaveAttribute('aria-valuetext', expect.stringContaining('Ошибок 1 · Попыток 3'))
  expect(screen.getAllByText(/При сбое · #3 → #9 · Ошибок TCP 7/).length).toBeGreaterThan(1)
  expect(chart).not.toHaveAttribute('aria-valuetext', expect.stringContaining('Неудачных проверок'))
  vi.spyOn(chart, 'getBoundingClientRect').mockReturnValue({ left: 0, width: 300 } as DOMRect)
  fireEvent.pointerDown(chart, { clientX: 30, pointerType: 'touch' })
  expect(chart).toHaveAttribute('aria-valuenow', '0')
  await user.click(screen.getByRole('checkbox'))
  expect(history).toHaveBeenLastCalledWith('15m', 9)
  for (const [label, period] of [['1 ч', '1h'], ['24 ч', '24h'], ['7 дн', '7d']]) {
    await user.click(screen.getByRole('button', { name: label }))
    expect(history).toHaveBeenLastCalledWith(period, 9)
  }
})

it.each([
  ['checking', 'Проверяем связь'], ['reserve', 'Проверяем резерв'], ['unchanged', 'Резерв недоступен'],
] as const)('shows the active failover phase %s', async (state, label) => {
  mount({ phase: { node_id: 9, state } })
  expect(await screen.findByText(label)).toBeInTheDocument()
})

it.each([['disabled', 'Монитор недоступен'], ['stopped', 'Xray остановлен']] as const)(
  'keeps history accessible while the sensor is %s', async (state, label) => {
    const { user, history } = mount({ state })
    history.mockResolvedValue({ ...series, switches: [], points: [{ attempts: 0, errors: 0 }] })
    await user.click(await screen.findByText(label))
    expect(await screen.findByText('За этот период данных нет')).toBeInTheDocument()
    expect(screen.queryByText('Ошибок TCP нет')).not.toBeInTheDocument()
  })

it('distinguishes overlapping rotations and failed checks even with zero TCP errors', async () => {
  const { history, user } = mount()
  history.mockResolvedValue({
    ...series,
    points: series.points.map(() => ({ attempts: 0, errors: 0 })),
    switches: [
      { ...marker, errors: 0, cause: 'internet', failed_checks: 3 },
      { ...marker, reason: 'scheduled', errors: 0 },
      { ...marker, reason: 'rotation', errors: 0 },
    ],
    checks: [
      { ts: 100, node_id: 3, cause: 'internet', failures: 2 },
      { ts: 105, node_id: 3, cause: 'internet', failures: 1 },
    ],
  })
  await user.click(await screen.findByText('Ошибок TCP нет'))
  const chart = await screen.findByRole('slider')
  expect(chart.querySelector('.bg-red-500')).toBeInTheDocument()
  expect(chart.querySelector('.bg-brand-500')).toBeInTheDocument()
  expect(chart.querySelector('.bg-violet-400')).toBeInTheDocument()
  expect(chart.querySelectorAll('.bg-yellow-400')).toHaveLength(2)
  expect(screen.getByText('Неудачные проверки · 3')).toBeInTheDocument()
  vi.spyOn(chart, 'getBoundingClientRect').mockReturnValue({ left: 0, width: 300 } as DOMRect)
  fireEvent.pointerMove(chart, { clientX: 150 })
  expect(chart).toHaveAttribute('aria-valuetext', expect.stringContaining('Ошибок TCP 0 · Проверка интернета · Неудачных проверок перед сменой 3'))
  expect(chart).toHaveAttribute('aria-valuetext', expect.stringContaining('По расписанию'))
  expect(chart).toHaveAttribute('aria-valuetext', expect.stringContaining('Ротация вручную'))
  fireEvent.pointerDown(chart, { clientX: 50, pointerType: 'touch' })
  expect(chart).toHaveAttribute('aria-valuetext', expect.stringContaining('#3 · Проверка интернета · Сбоев за интервал 2'))
})

it('shows standalone checks without traffic or a switch', async () => {
  const { history, user } = mount()
  history.mockResolvedValue({
    ...series, switches: [], points: [{ attempts: 0, errors: 0 }],
    checks: [{ ts: 100, node_id: 9, cause: 'burst', failures: 2 }],
  })
  await user.click(await screen.findByText('Ошибок TCP нет'))
  expect(await screen.findByText('#9 · Веб-проверки после ошибок TCP · Сбоев за интервал 2')).toBeInTheDocument()
  expect(screen.queryByText('Журнал переключений')).not.toBeInTheDocument()
})

it('drops stale healthy state on failed polling and can retry a history request', async () => {
  const { user, history, live, client } = mount()
  await screen.findByText('Ошибок TCP нет')
  live.mockRejectedValue(new Error('offline'))
  await act(() => client.invalidateQueries({ queryKey: ['connections', 'live'] }))
  history.mockRejectedValueOnce(new Error('offline'))
  await user.click(await screen.findByText('Нет данных'))
  await user.click(await screen.findByText(/История недоступна/))
  await waitFor(() => expect(screen.getByRole('slider')).toBeInTheDocument())
})
