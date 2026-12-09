import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { useState } from 'react'
import userEvent from '@testing-library/user-event'

import { SearchableSelect } from '@/components/SearchableSelect'

const OPTIONS = [
  { value: '', label: 'None (single tunnel)' },
  { value: '1', label: 'Alpha node', hint: 'vless · 10.0.0.1' },
  { value: '2', label: 'Beta node', hint: 'trojan · 10.0.0.2' },
  { value: '3', label: 'Gamma node (offline)', hint: 'ss · 10.0.0.3' },
]

function Harness({ onChange = vi.fn() }: { onChange?: (v: string) => void }) {
  const [value, setValue] = useState('1')
  return (
    <SearchableSelect
      options={OPTIONS}
      value={value}
      onChange={(v) => {
        setValue(v)
        onChange(v)
      }}
      placeholder="Pick a node"
    />
  )
}

describe('<SearchableSelect>', () => {
  it('shows the selected option label on the closed button', () => {
    render(<Harness />)
    expect(screen.getByRole('combobox', { name: /Alpha node/ })).toBeInTheDocument()
  })

  it('filters options by label and hint substring', () => {
    render(<Harness />)
    fireEvent.click(screen.getByRole('combobox', { name: /Alpha node/ }))
    const input = screen.getByPlaceholderText('Search…')
    fireEvent.change(input, { target: { value: 'trojan' } })
    expect(screen.getByRole('option', { name: /Beta node/ })).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: /Gamma node/ })).not.toBeInTheDocument()
  })

  it('selects an option on click and closes the list', () => {
    const onChange = vi.fn()
    render(<Harness onChange={onChange} />)
    fireEvent.click(screen.getByRole('combobox', { name: /Alpha node/ }))
    fireEvent.click(screen.getByRole('option', { name: /Gamma node/ }))
    expect(onChange).toHaveBeenCalledWith('3')
    expect(screen.queryByPlaceholderText('Search…')).not.toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: /Gamma node/ })).toBeInTheDocument()
  })

  it('selects the highlighted option with Enter', () => {
    const onChange = vi.fn()
    render(<Harness onChange={onChange} />)
    fireEvent.click(screen.getByRole('combobox', { name: /Alpha node/ }))
    const input = screen.getByPlaceholderText('Search…')
    expect(input).toHaveAttribute('aria-activedescendant', screen.getByRole('option', { selected: true }).id)
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onChange).toHaveBeenCalledWith('2')
  })

  it('reports no matches for an unknown query', () => {
    render(<Harness />)
    fireEvent.click(screen.getByRole('combobox', { name: /Alpha node/ }))
    fireEvent.change(screen.getByPlaceholderText('Search…'), { target: { value: 'zzz' } })
    expect(screen.getByText('Nothing matches')).toBeInTheDocument()
  })

  it('finds compound labels, group names and numeric values, skipping disabled choices', async () => {
    const user = userEvent.setup()
    const change = vi.fn()
    render(<SearchableSelect value={0} onChange={change}>
      <option value={0}>Default</option>
      <optgroup label="Closed" disabled><option value={1}>Unavailable</option></optgroup>
      <optgroup label="Public">
        <option value={2} disabled>Paused</option>
        <option value={300}>Node {3} · {'Europe'}</option>
        <option value={400} data-hint="gateway.test">Node 4</option>
      </optgroup>
    </SearchableSelect>)
    await user.click(screen.getByRole('combobox', { name: 'Default' }))
    const input = screen.getByRole('searchbox')
    expect(input).toHaveFocus()
    expect(screen.getByRole('option', { name: 'Unavailable' })).toBeDisabled()
    await user.type(input, 'PUBLIC')
    expect(screen.getAllByRole('option')).toHaveLength(3)
    expect(screen.getByRole('option', { name: 'Paused' })).toBeDisabled()
    await user.keyboard('{ArrowDown}{ArrowUp}{ArrowUp}{Enter}')
    expect(change).toHaveBeenCalledWith('300')
    expect(screen.getByRole('combobox')).toHaveFocus()
    await user.keyboard('400')
    expect(screen.getByRole('option')).toHaveTextContent('gateway.test')
    await user.clear(screen.getByRole('searchbox'))
    await user.keyboard('europe')
    expect(screen.getByRole('option')).toHaveTextContent('Node 3 · Europe')
  })

  it('keeps keyboard input inside the open picker and resets it after dismissal', async () => {
    const user = userEvent.setup()
    const submit = vi.fn()
    const dismiss = vi.fn()
    const change = vi.fn()
    render(<form onKeyDown={event => { if (event.key === 'Escape') dismiss() }}
      onSubmit={event => { event.preventDefault(); submit() }}>
      <SearchableSelect options={OPTIONS} value="1" onChange={change} />
      <button type="submit">Save</button>
    </form>)
    const trigger = screen.getByRole('combobox')
    await user.click(trigger)
    await user.keyboard('missing{Enter}{Escape}')
    expect(trigger).toHaveFocus()
    expect(submit).not.toHaveBeenCalled()
    expect(change).not.toHaveBeenCalled()
    expect(dismiss).not.toHaveBeenCalled()
    await user.keyboard('{ArrowDown}')
    expect(screen.getByRole('searchbox')).toHaveValue('')
    await user.tab()
    expect(screen.getByRole('button', { name: 'Save' })).toHaveFocus()
    expect(screen.queryByRole('listbox')).toBeNull()
    await user.click(trigger)
    await user.click(document.body)
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
  })

  it('respects disabled fieldsets and blocks a stale choice while saving', async () => {
    const user = userEvent.setup()
    const change = vi.fn()
    const picker = (disabled: boolean) => <fieldset disabled={disabled}>
      <SearchableSelect value="1" onChange={change} options={OPTIONS} />
    </fieldset>
    const view = render(picker(true))
    await user.click(screen.getByRole('combobox'))
    expect(screen.queryByRole('searchbox')).toBeNull()
    view.rerender(picker(false))
    await user.click(screen.getByRole('combobox'))
    view.rerender(picker(true))
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(change).not.toHaveBeenCalled()
  })
})
