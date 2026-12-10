import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'

import { ReorderList } from '@/components/ReorderList'
import { SelectionBox } from '@/components/SelectionBox'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

function list(order?: number[]) {
  const client = new QueryClient()
  const save = vi.fn<(ids: number[]) => Promise<void>>().mockResolvedValue(undefined)
  const user = userEvent.setup()
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    const id = this.querySelector(':scope > [data-item]')?.getAttribute('data-item')
    return new DOMRect(10, id === '8' ? 100 : 10, 300, 80)
  })
  const content = (items: number[], reason?: string) => (
    <QueryClientProvider client={client}>
      <ReorderList items={items.map(id => ({ id }))} label={item => String(item.id)}
        order={order} disabledReason={reason} onReorder={save}>
        {(item, handle) => <div data-item={item.id}>{handle}Row {item.id}</div>}
      </ReorderList>
    </QueryClientProvider>
  )
  const view = render(content([3, 8]))
  async function lift() {
    const first = screen.getAllByRole('button')[0]
    first.focus()
    await user.keyboard('[Space]')
    await waitFor(() => expect(first.closest('[data-dragging]')).toBeTruthy())
    await user.keyboard('[ArrowDown]')
  }
  return { save, user, lift, update: (ids: number[], reason?: string) => view.rerender(content(ids, reason)) }
}

it('keeps hidden rules in the priority payload and waits for drop to write', async () => {
  const { save, user, lift } = list([1, 3, 4, 8, 10])
  await lift()
  expect(save).not.toHaveBeenCalled()
  await user.keyboard('[Space]')
  await waitFor(() => expect(save).toHaveBeenCalledExactlyOnceWith([1, 4, 8, 3, 10]))
})

it('sends only visible node IDs, keeps the new order while saving and restores it on failure', async () => {
  const { save, user, lift } = list()
  let reject!: () => void
  save.mockReturnValue(new Promise<void>((_, fail) => { reject = () => fail(new Error('offline')) }))
  await lift()
  await user.keyboard('[Space]')
  await waitFor(() => expect(save).toHaveBeenCalledExactlyOnceWith([8, 3]))
  expect(screen.getAllByText(/^Row/)[0]).toHaveTextContent('Row 8')
  expect(screen.getAllByRole('button')[0]).toBeDisabled()
  reject()
  await waitFor(() => expect(screen.getAllByText(/^Row/)[0]).toHaveTextContent('Row 3'))
  expect(screen.getAllByRole('button')[0]).toBeEnabled()
})

it('cancels on Escape or changed membership and respects disabled lists', async () => {
  const { save, user, lift, update } = list()
  await lift()
  await user.keyboard('[Escape]')
  expect(document.querySelector('[data-dragging]')).toBeNull()
  await lift()
  update([3, 8, 12])
  await user.keyboard('[Space]')
  expect(save).not.toHaveBeenCalled()
  update([3, 8], 'Filter first')
  expect(screen.getAllByRole('button')[0]).toBeDisabled()
  update([3])
  expect(screen.queryByRole('button')).toBeNull()
})

it('retains a native keyboard-accessible mixed checkbox for bulk selection', async () => {
  const user = userEvent.setup()
  const onChange = vi.fn()
  const { rerender } = render(<SelectionBox label="Select rules" checked={false} mixed onChange={onChange} />)
  const control = screen.getByRole('checkbox', { name: 'Select rules' })
  expect(control).toBePartiallyChecked()
  await user.tab()
  await user.keyboard('[Space]')
  expect(onChange).toHaveBeenCalledOnce()
  rerender(<SelectionBox label="Select rules" checked onChange={onChange} />)
  expect(control).toBeChecked()
  expect(control).not.toBePartiallyChecked()
})
