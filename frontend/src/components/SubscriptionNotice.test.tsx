import { render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { SubscriptionNotice } from './SubscriptionNotice'

vi.mock('@/hooks/useT', () => ({ useT: () => (_en: string, ru: string) => ru }))

test('shows the quota notice once and explains that existing nodes were kept', () => {
  const { rerender, container } = render(<SubscriptionNotice sub={{
    last_error: 'Panel: notice', provider_notice: 'Достигнут лимит трафика',
  }} />)
  expect(screen.getByText('Достигнут лимит трафика')).toBeTruthy()
  expect(screen.getByText(/Список остался без изменений/)).toBeTruthy()
  expect(screen.queryByText(/Panel: notice/)).toBeNull()
  rerender(<SubscriptionNotice sub={{}} />)
  expect(container.textContent).toBe('')
})

test('provider text stays inert and informational on success', () => {
  const { container } = render(<SubscriptionNotice sub={{ provider_notice: '<b>Maintenance</b>' }} />)
  expect(screen.getByText('<b>Maintenance</b>')).toBeTruthy()
  expect(container.querySelector('b')).toBeNull()
  expect(screen.queryByText(/Ошибка/)).toBeNull()
})
