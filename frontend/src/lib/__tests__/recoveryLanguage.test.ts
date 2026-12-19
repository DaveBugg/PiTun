import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { expect, it, vi } from 'vitest'

const html = readFileSync('../scripts/rescue/index.html', 'utf8')
const script = readFileSync('../scripts/rescue/rescue.js', 'utf8')

it('allows home service repair while keeping database recovery keyed', async () => {
  const p = await openPage('/', { ready: false, home_repair: true, docker: false })
  expect(p.el('home-info').hidden).toBe(false)
  expect(p.el('key-fields').hidden).toBe(true)
  expect((p.el('key') as HTMLInputElement).required).toBe(false)
  p.lang('en')
  expect(p.el('home-info').textContent).toContain('Home mode')
  p.state.snapshot = 'pre.db'
  p.state.result = 'failed'
  await p.refresh()
  expect(p.el('key-fields').hidden).toBe(false)
  const input = p.el('confirm') as HTMLInputElement
  input.value = 'RESTORE'
  input.dispatchEvent(new Event('input'))
  p.el('database').click()
  expect(p.fetch).not.toHaveBeenCalledWith('./action', expect.anything())
  await p.submit()
  expect(p.fetch).toHaveBeenCalledWith('./action', expect.objectContaining({
    body: expect.stringContaining('"action":"repair","key":""'),
  }))
  p.state.home_repair = false
  await p.refresh()
  expect((p.el('key') as HTMLInputElement).required).toBe(true)
})

async function openPage(path: string, initial: Record<string, unknown> | null) {
  const page = new DOMParser().parseFromString(html, 'text/html')
  const url = new URL(path, 'https://panel.example.test:911')
  const replace = vi.fn()
  const replaceState = vi.fn()
  const state = { ...initial }
  const fetch = vi.fn(async (route: string) => {
    if (!initial) throw Error()
    return { ok: route === './status', json: async () => route === './status' ? state : { error: 'denied' } }
  })
  const runtime = {
    document: page, URL, URLSearchParams, fetch, history: { replaceState }, setTimeout: vi.fn(),
    location: Object.assign(url, { replace }), AbortSignal: { timeout: vi.fn() },
  }
  runInNewContext(script, runtime)
  await vi.waitFor(() => expect(runtime.setTimeout).toHaveBeenCalled())
  return {
    page, state, replace, replaceState, fetch,
    el: (id: string) => page.getElementById(id)!,
    lang: (code: string) => page.querySelector<HTMLButtonElement>('button[lang=' + code + ']')!.click(),
    refresh: () => runInNewContext('refresh()', runtime),
    submit: () => runInNewContext("submit('repair')", runtime),
  }
}

it('explains owner recovery offline without requesting the key or starting a repair', async () => {
  const p = await openPage('/', null)
  const instructions = p.el('owner-help') as HTMLDetailsElement
  const keyHelp = p.el('key-help') as HTMLDetailsElement
  instructions.open = keyHelp.open = true
  expect(instructions.textContent).toContain('Восстановить панель')
  expect(instructions.textContent).toContain('Открыть основную панель')
  expect(keyHelp.textContent).toContain('Скачать аварийный ключ')
  expect(p.el('repair-help').textContent).toContain('будут потеряны')
  for (const language of ['en', 'ru', 'en']) {
    p.lang(language)
    expect(keyHelp.open && instructions.open).toBe(true)
    expect(keyHelp.querySelector('code')?.textContent).toBe('sudo cat /var/lib/pitun-rescue/access.key')
    expect(instructions.querySelectorAll('li')).toHaveLength(3)
    expect(instructions.textContent).toContain('PiTun-Recovery')
    expect(instructions.textContent).toContain('SSH')
    expect(instructions.textContent).toContain('PiTun Recovery · 911')
    expect(instructions.querySelector('button, input, a, form')).toBeNull()
  }
  expect(keyHelp.textContent).toContain('Download recovery key')
  expect(instructions.textContent).toContain('Repair the panel')
  expect(p.el('repair-help').textContent).toContain('will be lost')
  expect(p.fetch).toHaveBeenCalledExactlyOnceWith('./status', expect.anything())
})

it('switches text and errors offline, without a second request or a redirect', async () => {
  const p = await openPage('/?auto=https', null)
  expect(p.el('message').textContent).toMatch(/Нет ответа/)
  p.lang('en')
  expect(p.el('message').textContent).toMatch(/not responding/)
  expect(p.el('title').textContent).toMatch(/Checking/)
  expect(p.page.documentElement.lang).toBe('en')
  expect(p.page.querySelector('[aria-pressed=true]')?.textContent).toBe('EN')
  expect(p.fetch).toHaveBeenCalledTimes(1)
  expect(p.replace).not.toHaveBeenCalled()
  expect(p.replaceState.mock.calls[0][2].search).toBe('?auto=https&lang=en')
})

it('preserves form input across languages and resets confirmation on a changed backup', async () => {
  const p = await openPage('/?lang=en', { docker: false, result: 'failed', snapshot: 'pre.db' })
  expect(p.el('title').textContent).toBe('Docker is stopped')
  expect(p.el('restore').textContent).toContain('lose changes')
  const key = p.el('key') as HTMLInputElement
  const confirm = p.el('confirm') as HTMLInputElement
  key.value = 'test-key'
  confirm.value = 'RESTORE'
  confirm.dispatchEvent(new Event('input'))
  p.lang('ru')
  expect(key.value).toBe('test-key')
  expect(confirm.value).toBe('RESTORE')
  const restore = p.el('database') as HTMLButtonElement
  expect(restore.disabled).toBe(false)
  expect(p.el('restore').textContent).toContain('будут потеряны')
  expect(p.replaceState.mock.calls[0][2].href).not.toContain(key.value)
  p.state.snapshot = 'next.db'
  await p.refresh()
  expect(confirm.value).toBe('')
  expect(restore.disabled).toBe(true)
  await p.submit()
  expect(key.value).toBe('')
  expect(p.el('message').textContent).toContain('Ключ не подходит')
  p.lang('en')
  expect(p.el('message').textContent).toContain('does not match')
})

it('retains the group origin and updates service state in the chosen language', async () => {
  const p = await openPage('/_pitun_recovery/?lang=en', { docker: true, busy: true })
  expect(p.el('title').textContent).toContain('Repairing')
  Object.assign(p.state, { busy: false, ready: true, ui: true, backend: true, edge: true })
  await p.refresh()
  expect(p.el('backend').textContent).toBe('Running')
  expect(p.el('back').getAttribute('href')).toBe('https://panel.example.test:911/')
  p.lang('ru')
  expect(p.el('title').textContent).toContain('Панель доступна')
  expect(p.el('edge').textContent).toBe('Работает')
  expect(p.el('form').hidden).toBe(true)
})
