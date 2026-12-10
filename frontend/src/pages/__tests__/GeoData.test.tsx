import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'

import { geodataApi, systemApi } from '@/api/client'
import { ConfirmProvider } from '@/components/ConfirmModal'
import { GEO_PROFILES, type GeoProfile } from '@/lib/geoProfiles'
import { GeoData } from '@/pages/GeoData'
import { useAppStore } from '@/store'
import type { GeoDataStatus, GeoUpdateProgress, SystemSettings } from '@/types'

const [first, second, third] = GEO_PROFILES
const custom = { ...first.urls, geoip_url: 'https://example.test/own.dat' }
const initialLang = useAppStore.getState().lang

afterEach(() => {
  vi.restoreAllMocks()
  useAppStore.setState({ lang: initialLang })
})

function setup(initial: GeoProfile['urls'] = first.urls) {
  useAppStore.setState({ lang: 'ru' })
  let sources = { ...initial }
  let backup: GeoProfile['urls'] | undefined
  vi.spyOn(geodataApi, 'status').mockResolvedValue({} as GeoDataStatus)
  vi.spyOn(geodataApi, 'progress').mockResolvedValue({ active: false, files: {} } as GeoUpdateProgress)
  const download = vi.spyOn(geodataApi, 'update').mockResolvedValue({} as never)
  vi.spyOn(systemApi, 'getSettings').mockImplementation(async () =>
    ({ ...sources, has_custom_geo_profile: !!backup, geo_sources_version: 'version-' + save.mock.calls.length }) as SystemSettings)
  const save = vi.spyOn(systemApi, 'updateSettings').mockImplementation(async ({ geo_profile_action, expected_geo_version, ...patch }) => {
    if (!expected_geo_version) throw new Error('Missing source revision')
    if (geo_profile_action === 'remember') backup = sources
    sources = geo_profile_action === 'restore' ? { ...backup! } : { ...sources, ...patch }
    return {} as never
  })
  const open = () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    return render(<QueryClientProvider client={client}><ConfirmProvider><GeoData /></ConfirmProvider></QueryClientProvider>)
  }
  return { open, save, download, user: userEvent.setup() }
}

const card = (name: string) => screen.getByRole('article', { name })
const button = (name: string) => within(card(name)).getByRole('button')
const active = async (name: string) =>
  waitFor(() => expect(card(name)).toHaveAttribute('aria-current', 'true'))

it('saves all edited links together, remembers them across preset changes and restores them after remount', async () => {
  const { open, save, download, user } = setup()
  const page = open()
  await active(first.label)
  expect(screen.queryByRole('article', { name: 'Кастом' })).toBeNull()
  fireEvent.change(screen.getByLabelText('GeoIP URL'), { target: { value: '  ' + custom.geoip_url + '  ' } })
  expect(save).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Сохранить и выбрать «Кастом»' }))
  await active('Кастом')
  expect(save).toHaveBeenLastCalledWith({ ...custom, expected_geo_version: 'version-0' })
  expect(screen.getAllByRole('article')).toHaveLength(4)
  await user.click(button(second.label))
  await active(second.label)
  expect(save).toHaveBeenLastCalledWith({ ...second.urls, geo_profile_action: 'remember', expected_geo_version: 'version-1' })
  expect(screen.getByLabelText('GeoSite URL')).toHaveValue(second.urls.geosite_url)
  await user.click(button(third.label))
  await active(third.label)
  expect(save).toHaveBeenLastCalledWith({ ...third.urls, expected_geo_version: 'version-2' })
  page.unmount()
  open()
  await active(third.label)
  await user.click(button('Кастом'))
  await active('Кастом')
  expect(save).toHaveBeenLastCalledWith({ geo_profile_action: 'restore', expected_geo_version: 'version-3' })
  expect(screen.getByLabelText('GeoIP URL')).toHaveValue(custom.geoip_url)
  expect(screen.getByLabelText('GeoSite URL')).toHaveValue(custom.geosite_url)
  expect(screen.getByLabelText('GeoLite2 MMDB URL')).toHaveValue(custom.geoip_mmdb_url)
  expect(download).not.toHaveBeenCalled()
})

it('recognizes existing custom links and preserves drafts on cancellation and failed saves', async () => {
  const { open, save, user } = setup(custom)
  open()
  await active('Кастом')
  fireEvent.change(screen.getByLabelText('GeoIP URL'), { target: { value: first.urls.geoip_url } })
  await user.click(button(third.label))
  await user.click(screen.getByRole('button', { name: 'Продолжить редактирование' }))
  expect(save).not.toHaveBeenCalled()
  expect(screen.getByLabelText('GeoIP URL')).toHaveValue(first.urls.geoip_url)
  save.mockRejectedValueOnce(new Error('offline'))
  await user.click(screen.getByRole('button', { name: 'Сохранить и выбрать «Loyalsoldier»' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось сохранить')
  expect(save).toHaveBeenLastCalledWith({ ...first.urls, geo_profile_action: 'remember', expected_geo_version: 'version-0' })
  await active('Кастом')
  expect(screen.getByLabelText('GeoIP URL')).toHaveValue(first.urls.geoip_url)
  await user.click(screen.getByRole('button', { name: 'Отмена' }))
  expect(screen.getByLabelText('GeoIP URL')).toHaveValue(custom.geoip_url)
})

it('keeps one-time downloads independent of saved sources', async () => {
  const { open, save, user, download } = setup()
  open()
  await active(first.label)
  fireEvent.change(screen.getByPlaceholderText(first.urls.geoip_url), { target: { value: custom.geoip_url } })
  await user.click(screen.getByRole('button', { name: 'Загрузить всё' }))
  await waitFor(() => expect(download).toHaveBeenCalledWith(expect.objectContaining({ geoip_url: custom.geoip_url })))
  expect(save).not.toHaveBeenCalled()
  expect(screen.queryByRole('article', { name: 'Кастом' })).toBeNull()
  expect(screen.getByLabelText('GeoIP URL')).toHaveValue(first.urls.geoip_url)
})
