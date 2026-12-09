import { expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { InfoTip } from '../InfoTip'

it('keeps hidden help out of page layout and lets a keyboard user dismiss it inside a dialog', async () => {
  const user = userEvent.setup()
  const escape = vi.fn()
  const { container } = render(<div onKeyDown={event => { if (event.key === 'Escape') escape() }}>
    <InfoTip text="Panel help" />
  </div>)
  expect(screen.queryByRole('tooltip')).toBeNull()
  await user.tab()
  expect(screen.getByRole('note')).toHaveAccessibleDescription('Panel help')
  expect(container).not.toContainElement(screen.getByRole('tooltip'))
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('tooltip')).toBeNull()
  expect(escape).not.toHaveBeenCalled()
  await user.hover(screen.getByRole('note'))
  expect(screen.getByRole('tooltip')).toBeVisible()
  await user.unhover(screen.getByRole('note'))
  expect(screen.queryByRole('tooltip')).toBeNull()
})
