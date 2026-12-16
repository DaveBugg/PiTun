import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'

import { circleApi, nodesApi, subsApi, systemApi } from '@/api/client'
import { ConfirmProvider } from '@/components/ConfirmModal'
import { NodeCircles } from '@/pages/NodeCircles'
import { useAppStore } from '@/store'
import type { Node, NodeCircle, Subscription, SystemSettings } from '@/types'

const original = useAppStore.getState().lang
afterEach(() => {
  vi.restoreAllMocks()
  useAppStore.setState({ lang: original })
})

function mount(mode: NodeCircle['mode'] = 'speed', lang: 'en' | 'ru' = 'en', excludedNames: string[] = [], fallbackCount = 0) {
  useAppStore.setState({ lang })
  const circle: NodeCircle = {
    id: 8, name: 'Evening', mode, enabled: true, interval_min: 10, interval_max: 25,
    current_index: 0, node_ids: [1, 2, 4], subscription_ids: [17], min_speed_mbps: 50,
    max_latency_ms: 1500, speed_top: [[2, 89.4], [4, null]], excluded_name_parts: excludedNames,
  }
  vi.spyOn(nodesApi, 'list').mockResolvedValue([
    { id: 1, name: 'Node One', subscription_id: 17 },
    { id: 2, name: 'Node Two', subscription_id: 17 },
    { id: 3, name: 'North Manual' },
    { id: 4, name: 'Fourth', subscription_id: 19 },
    ...Array.from({ length: fallbackCount }, (_, i) => ({ id: i + 5, name: `Backup ${i + 1}` })),
  ] as Node[])
  vi.spyOn(subsApi, 'list').mockResolvedValue([
    { id: 17, name: 'North Pool', node_count: 2 },
    { id: 19, name: 'Other', node_count: 1 },
  ] as Subscription[])
  vi.spyOn(systemApi, 'getSettings').mockResolvedValue({
    failover_enabled: fallbackCount > 0, failover_node_ids: fallbackCount ? [1] : [],
  } as SystemSettings)
  vi.spyOn(circleApi, 'list').mockResolvedValue([circle])
  const update = vi.spyOn(circleApi, 'update').mockResolvedValue(circle)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}>
    <ConfirmProvider><MemoryRouter><NodeCircles /></MemoryRouter></ConfirmProvider>
  </QueryClientProvider>)
  return { user: userEvent.setup(), update }
}

it('keeps all fallback nodes reachable in a bounded list and resets scroll on search', async () => {
  const { user } = mount('speed', 'en', [], 100)
  const group = await screen.findByRole('group', { name: 'Fallback nodes' })
  expect(group).toHaveClass('overflow-y-auto', 'max-h-25')
  expect(group.className).not.toMatch(/\w+:max-h-/)
  const search = screen.getByRole('searchbox', { name: 'Search fallback nodes' })
  expect(group).not.toContainElement(search)
  expect(group.querySelectorAll('button')).toHaveLength(104)
  group.scrollTop = 200
  await user.type(search, 'Backup 100')
  expect(group.scrollTop).toBe(0)
  expect(within(group).getByRole('button')).toHaveTextContent('Backup 100')
  await user.type(search, 'x')
  expect(within(group).getByText('No nodes match')).toBeVisible()
  await user.clear(search)
  expect(within(group).getByRole('button', { pressed: true })).toHaveTextContent('Node One')
})

it('explains accelerated failover only when enabled and keeps the explanation collapsed', async () => {
  const { user } = mount('speed', 'ru', [], 1)
  const summary = await screen.findByText('Как PiTun замечает сбои связи?')
  const explanation = screen.getByText(/3 из 4 запросов/)
  expect(explanation).not.toBeVisible()
  await user.click(summary)
  expect(explanation).toBeVisible()
})

it('shows standby ranking from the server and explains that emergency switching is off', async () => {
  mount('speed', 'ru')
  const panel = within(await screen.findByRole('region', { name: 'Порядок резерва' }))
  const rows = panel.getAllByRole('listitem')
  expect(rows[0]).toHaveTextContent('Node Two')
  expect(rows[0]).toHaveTextContent('89.4 Мбит/с')
  expect(rows[1]).toHaveTextContent('Нет замера')
  expect(panel.getByText(/Автопереключение при сбое выключено/)).toBeVisible()
  expect(panel.queryByText('Как PiTun замечает сбои связи?')).not.toBeInTheDocument()
})

it('previews name rules, keeps unrelated members and never turns a rule into an ID exclusion', async () => {
  const { user, update } = mount()
  await user.click(await screen.findByRole('button', { name: 'Edit Evening' }))
  const input = screen.getByRole('textbox', { name: 'Exclude by name' })
  await user.type(input, '%ONE%, one, Fourth, MANUAL{Enter}')
  expect(update).not.toHaveBeenCalled()
  await user.click(screen.getByText('Excluded by name: 1'))
  expect(screen.queryByRole('checkbox', { name: /Node One/ })).toBeNull()
  expect(screen.getByRole('checkbox', { name: /Fourth/ })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: /North Manual/ })).not.toBeChecked()
  await user.clear(input)
  expect(screen.getByRole('checkbox', { name: /Node One/ })).toBeChecked()
  await user.type(input, '%ONE%, one')
  await user.click(screen.getByRole('button', { name: 'Select all' }))
  await user.click(screen.getByRole('button', { name: 'Save Circle' }))
  await waitFor(() => expect(update).toHaveBeenCalledWith(8, expect.objectContaining({
    excluded_name_parts: ['ONE'], node_ids: [2, 4, 3], excluded_node_ids: [],
  })))
})

it('loads saved name filters and lets the user remove them', async () => {
  const { user, update } = mount('speed', 'ru', ['MOBILE', 'BRIDGE'])
  expect(await screen.findByText(/Исключить по имени · MOBILE, BRIDGE/)).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Изменить Evening' }))
  const input = screen.getByRole('textbox', { name: 'Исключить по имени' })
  expect(input).toHaveValue('MOBILE, BRIDGE')
  await user.clear(input)
  await user.type(input, 'x'.repeat(81))
  const save = screen.getByRole('button', { name: 'Сохранить круг' })
  expect(save).toBeDisabled()
  await user.clear(input)
  await user.click(save)
  await waitFor(() => expect(update).toHaveBeenCalledWith(8, expect.objectContaining({
    excluded_name_parts: [],
  })))
})

it('filters by subscription tag, node name and ID without clearing hidden checks', async () => {
  const { user, update } = mount()
  await user.click(await screen.findByRole('button', { name: 'Edit Evening' }))
  const filter = screen.getByRole('searchbox', { name: 'Search nodes and subscriptions' })
  await user.type(filter, '@nOrTh')
  expect(screen.queryByRole('checkbox', { name: /North Manual/ })).toBeNull()
  expect(screen.getByRole('checkbox', { name: /Node One/ })).toBeChecked()
  await user.click(screen.getByRole('button', { name: 'Clear shown' }))
  await user.clear(filter)
  expect(screen.getByRole('checkbox', { name: /Fourth/ })).toBeChecked()
  await user.type(filter, 'pool Two{Enter}')
  expect(screen.queryByRole('checkbox', { name: /Node One/ })).toBeNull()
  expect(update).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Select shown' }))
  await user.clear(filter)
  await user.type(filter, '#2')
  expect(screen.getByRole('checkbox', { name: /Node Two/ })).toBeChecked()
  await user.click(screen.getByRole('button', { name: 'Save Circle' }))
  await waitFor(() => expect(update).toHaveBeenCalledWith(8, expect.objectContaining({
    node_ids: [4, 2], excluded_node_ids: [1], subscription_ids: [17], mode: 'speed',
  })))
})

it('lets a linked Best circle opt in and keeps the existing thresholds', async () => {
  const { user, update } = mount('best')
  await user.click(await screen.findByRole('button', { name: 'Edit Evening' }))
  await user.click(screen.getAllByRole('combobox')[0])
  await user.click(screen.getByRole('option', { name: 'Top by speed' }))
  const sub = screen.getByRole('checkbox', { name: /^North Pool/ })
  await user.click(sub)
  expect(screen.getByRole('button', { name: 'Save Circle' })).toBeDisabled()
  await user.click(sub)
  await user.click(screen.getByRole('button', { name: 'Save Circle' }))
  await waitFor(() => expect(update).toHaveBeenCalledWith(8, expect.objectContaining({
    mode: 'speed', min_speed_mbps: 50, max_latency_ms: 1500,
  })))
})
