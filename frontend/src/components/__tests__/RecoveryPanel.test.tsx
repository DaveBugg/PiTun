import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { recoveryApi, type RecoveryStatus } from '@/api/client'
import { RecoveryPanel } from '../RecoveryPanel'

const confirm = vi.hoisted(() => vi.fn())
vi.mock('@/api/client', () => ({ recoveryApi: { status: vi.fn(), run: vi.fn() } }))
vi.mock('@/components/ConfirmModal', () => ({ useConfirm: () => confirm }))
vi.mock('@/hooks/useT', () => ({ useT: () => (_en: string, ru: string) => ru }))

function mount(overrides: Partial<RecoveryStatus>) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const data: RecoveryStatus = {
    reason: 'down', running: false, booting: false, backup: false, fallback: false,
    invalid: [], kill_switch: true, guarded: true, ...overrides,
  }
  vi.mocked(recoveryApi.status).mockResolvedValue(data)
  qc.setQueryData(['recovery'], data)
  render(<MemoryRouter><QueryClientProvider client={qc}><RecoveryPanel /></QueryClientProvider></MemoryRouter>)
}

afterEach(() => { cleanup(); vi.clearAllMocks() })

describe('PiTun Recovery', () => {
  it('stays hidden on a healthy or unconfigured box', () => {
    mount({ reason: 'ok' })
    expect(screen.queryByText('PiTun Recovery')).toBeNull()
  })

  it('shows a stopped proxy and starts only on request', async () => {
    mount({ reason: 'stopped' })
    expect(screen.getByText('Xray остановлен')).toBeTruthy()
    expect(screen.getByText(/Kill switch активен/)).toBeTruthy()
    expect(screen.queryByText('Запустить рабочую копию')).toBeNull()
    expect(recoveryApi.run).not.toHaveBeenCalled()
    fireEvent.click(screen.getByText('Запустить Xray'))
    await waitFor(() => expect(recoveryApi.run).toHaveBeenCalledWith('retry', []))
  })

  it('confirms exactly the listed rules, preserving the rest', async () => {
    mount({ reason: 'rules', invalid: [{ id: 8, type: 'domain' }, { id: 17, type: 'dst_ip' }] })
    expect(screen.getByText(/#17/)).toBeTruthy()
    confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true)
    const button = screen.getByText('Отключить ошибочные правила и запустить')
    fireEvent.click(button)
    await waitFor(() => expect(confirm).toHaveBeenCalledOnce())
    expect(recoveryApi.run).not.toHaveBeenCalled()
    fireEvent.click(button)
    await waitFor(() => expect(recoveryApi.run).toHaveBeenCalledWith('disable', [8, 17]))
  })

  it('separates restoring databases and temporarily starting a saved config', async () => {
    mount({ reason: 'geo', backup: true, guarded: null })
    expect(screen.getByText(/Не удалось подтвердить защиту/)).toBeTruthy()
    expect(screen.getByText('Запустить рабочую копию')).toBeTruthy()
    confirm.mockResolvedValueOnce(true)
    fireEvent.click(screen.getByText('Восстановить GeoData'))
    await waitFor(() => expect(recoveryApi.run).toHaveBeenCalledWith('restore_geo', []))
  })

  it('offers fixes while the previous process is still serving traffic', async () => {
    mount({ reason: 'config', running: true })
    expect(screen.getByText(/Xray продолжает работать/)).toBeTruthy()
    fireEvent.click(screen.getByText('Проверить конфигурацию'))
    await screen.findByText(/Конфигурация прошла проверку/)
    expect(recoveryApi.run).toHaveBeenCalledWith('check', [])
  })
})
