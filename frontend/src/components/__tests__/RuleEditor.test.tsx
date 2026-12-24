/**
 * Regression guard for the wave-1 split-harden fix at
 * frontend/src/components/RuleEditor.tsx lines 46-57.
 *
 * Before the fix:
 *   - `'node:'`    → customNode = `''`    (render-safe by accident)
 *   - `'node:abc'` → customNode = `'abc'` (submitted NaN id later)
 *   - `'node:5'`   → customNode = `'5'`   (ok)
 *
 * After the fix (regex `^node:(\d+)$`):
 *   - `'node:'`    → `''`
 *   - `'node:abc'` → `''`   ← the actual regression we're locking in
 *   - `'node:5'`   → `'5'`
 *
 * We verify by rendering the editor with the given initial action and
 * reading the SearchableSelect button bound to `customNode`: a parsed
 * id shows the node's name, the empty fallback shows the placeholder.
 */
import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'

const listDevices = vi.hoisted(() => vi.fn())
vi.mock('@/api/client', () => ({
  http: { get: vi.fn().mockResolvedValue({ data: { geosite: [], geoip: [] } }) },
  devicesApi: { list: listDevices },
  balancersApi: { list: vi.fn().mockResolvedValue([]) },
}))

import { RuleEditor } from '@/components/RuleEditor'

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={qc}>{ui}</QueryClientProvider>
}

describe('<RuleEditor> MAC matches', () => {
  it('combines searched devices with manual entries and saves unique normalized addresses', async () => {
    const user = userEvent.setup()
    const save = vi.fn()
    listDevices.mockResolvedValueOnce([
      { mac: '02:00:00:00:00:aa', name: 'Laptop', ip: '192.0.2.10', is_online: true, routing_set_id: 7 },
      { mac: '02-00-00-00-00-BB', hostname: 'Console', is_online: false },
    ])
    render(wrap(<RuleEditor initial={{ name: 'Games', rule_type: 'mac', action: 'direct' }}
      routingSetId={7} onSave={save} onCancel={vi.fn()} />))
    const field = screen.getByRole('textbox', { name: 'Match Value' })
    await user.type(field, '02-00-00-00-00-CC,02:00:00:00:00:cc')
    const picker = await screen.findByRole('combobox', { name: 'Add a known device' })
    await user.click(picker)
    await user.type(screen.getByRole('searchbox'), '192.0.2.10')
    expect(screen.queryByRole('option', { name: /Console/ })).toBeNull()
    await user.click(screen.getByRole('option', { name: /Laptop/ }))
    await user.click(picker)
    expect(screen.getByRole('option', { name: /Laptop/ })).toBeDisabled()
    await user.click(screen.getByRole('option', { name: /Console.*Outside this set/ }))
    await user.click(screen.getByRole('button', { name: 'Save Rule' }))
    expect(save).toHaveBeenCalledWith(expect.objectContaining({
      rule_type: 'mac', action: 'direct', match_value: '02:00:00:00:00:cc,02:00:00:00:00:aa,02:00:00:00:00:bb',
    }))
  })

  it('recognizes existing MACs when editing and removes only the requested device', async () => {
    const user = userEvent.setup()
    listDevices.mockResolvedValueOnce([{ mac: '02:00:00:00:00:aa', name: 'Laptop', is_online: true }])
    render(wrap(<RuleEditor initial={{ rule_type: 'mac', match_value: '02-00-00-00-00-AA,02:00:00:00:00:bb' }}
      onSave={vi.fn()} onCancel={vi.fn()} />))
    await user.click(await screen.findByRole('button', { name: /Remove Laptop/ }))
    expect(screen.getByRole('textbox', { name: 'Match Value' })).toHaveValue('02:00:00:00:00:bb')
  })

  it('keeps manual entry available when the device list fails', async () => {
    const user = userEvent.setup()
    const save = vi.fn()
    listDevices.mockRejectedValueOnce(new Error('offline'))
    render(wrap(<RuleEditor initial={{ name: 'New', rule_type: 'mac' }} onSave={save} onCancel={vi.fn()} />))
    expect(await screen.findByText(/Could not load devices/)).toBeInTheDocument()
    await user.type(screen.getByRole('textbox', { name: 'Match Value' }), '02-00-00-00-00-AA')
    await user.click(screen.getByRole('button', { name: 'Save Rule' }))
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ match_value: '02:00:00:00:00:aa' }))
  })
})

describe('<RuleEditor> action parsing', () => {
  const nodeOptions = [
    { id: 5, name: 'Node Five' },
    { id: 9, name: 'Node Nine' },
  ]

  it('extracts the node id from a well-formed "node:5"', () => {
    const { getByRole } = render(
      wrap(
        <RuleEditor
          initial={{ action: 'node:5' }}
          nodeOptions={nodeOptions}
          onSave={vi.fn()}
          onCancel={vi.fn()}
        />,
      ),
    )
    expect(getByRole('combobox', { name: 'Node Five' })).toBeInTheDocument()
  })

  it('falls back to empty on malformed "node:abc" (THE regression)', () => {
    const { getByRole, queryByRole } = render(
      wrap(
        <RuleEditor
          // Cast: these are deliberately malformed strings that the type
          // system forbids but reality can produce (corrupted DB row,
          // old migration artefact). We're asserting the parser tolerates
          // them without blowing up the form.
          initial={{ action: 'node:abc' as never }}
          nodeOptions={nodeOptions}
          onSave={vi.fn()}
          onCancel={vi.fn()}
        />,
      ),
    )
    expect(getByRole('combobox', { name: 'Select node…' })).toBeInTheDocument()
    expect(queryByRole('combobox', { name: 'Node Five' })).not.toBeInTheDocument()
  })

  it('falls back to empty on bare "node:"', () => {
    const { getByRole, queryByRole } = render(
      wrap(
        <RuleEditor
          initial={{ action: 'node:' as never }}
          nodeOptions={nodeOptions}
          onSave={vi.fn()}
          onCancel={vi.fn()}
        />,
      ),
    )
    expect(getByRole('combobox', { name: 'Select node…' })).toBeInTheDocument()
    expect(queryByRole('combobox', { name: 'Node Nine' })).not.toBeInTheDocument()
  })
})
