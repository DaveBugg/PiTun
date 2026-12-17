import { readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { articleText, KnowledgeBase, SECTIONS } from './KnowledgeBase'
import { ASK_EVENT } from '@/components/AskAssistant'

it('ships the current bilingual manual with the standalone backend', () => {
  const path = resolve(process.cwd(), '../backend/app/assistant/knowledge.json')
  const rows = SECTIONS.map(({ id, title, keywords, content }) => ({
    id, title, keywords, text: { en: articleText(content.en).trim(), ru: articleText(content.ru).trim() },
  }))
  expect(new Set(rows.map(r => r.id)).size).toBe(rows.length)
  expect(rows.every(r => r.text.en && r.text.ru && /^[a-z0-9-]+$/.test(r.id))).toBe(true)
  const data = JSON.stringify(rows, null, 2) + '\n'
  if (import.meta.env.MODE === 'kb-sync') writeFileSync(path, data)
  expect(readFileSync(path, 'utf8').replace(/\r\n/g, '\n'), 'Run npm run kb:sync from frontend').toBe(data)
})

it('starts with the network fields and opens both setup guides even from filtered results', async () => {
  const client = new QueryClient()
  client.setQueryData(['assistant', 'settings'], { enabled: false })
  window.history.replaceState(null, '', '/kb')
  try {
    render(<QueryClientProvider client={client}><KnowledgeBase /></QueryClientProvider>)
    const start = document.getElementById('getting-started')!
    expect(within(start).getByRole('button', { expanded: true })).toBeTruthy()
    for (const field of ['PiTun IP', 'LAN CIDR', 'Router IP', 'Default gateway']) {
      expect(within(start).getByText(field)).toBeTruthy()
    }
    const links = within(start).getAllByRole('link')
    expect(links.map(a => a.getAttribute('href'))).toEqual(['#router-setup', '#gateway-router'])
    for (const link of links) {
      const id = link.getAttribute('href')!
      fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Router IP CIDR first setup' } })
      expect(document.querySelector(id)).toBeNull()
      fireEvent.click(link)
      await vi.waitFor(() => expect(document.querySelector(id + ' button')?.getAttribute('aria-expanded')).toBe('true'))
      expect((screen.getByRole('searchbox') as HTMLInputElement).value).toBe('')
    }
  } finally {
    window.history.replaceState(null, '', '/')
  }
})

it('opens the OpenWrt guide with separate entries for DHCP gateway and DNS', () => {
  const client = new QueryClient()
  client.setQueryData(['assistant', 'settings'], { enabled: false })
  window.history.replaceState(null, '', '/kb#openwrt')
  try {
    render(<QueryClientProvider client={client}><KnowledgeBase /></QueryClientProvider>)
    const section = document.getElementById('openwrt')!
    expect(within(section).getByRole('button', { expanded: true }).textContent).toContain('OpenWrt')
    expect(section.querySelector('pre')?.textContent).toBe('3,192.0.2.10\n6,192.0.2.10')
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'OpenWrt LuCI DHCP-Options' } })
    expect(document.getElementById('openwrt')).toBeTruthy()
    expect(document.getElementById('router-setup')).toBeNull()
  } finally {
    window.history.replaceState(null, '', '/')
  }
})

it('explains LAN IPv6 controls and links to the leak check in both languages', () => {
  const guide = SECTIONS.find(s => s.id === 'openwrt')!
  for (const lang of ['en', 'ru'] as const) {
    const view = render(guide.content[lang])
    for (const field of ['RA-Service', 'DHCPv6-Service', 'NDP-Proxy', 'IPv6 only']) {
      expect(view.container).toHaveTextContent(field)
    }
    expect(view.getByRole('link', { name: /IPv6/ })).toHaveAttribute('href', '/diagnostics')
    view.unmount()
  }
})

it('links to OpenWrt from the gateway guide in both languages', () => {
  const guide = SECTIONS.find(s => s.id === 'router-setup')!
  for (const lang of ['en', 'ru'] as const) {
    const view = render(guide.content[lang])
    expect(view.getByRole('link', { name: /OpenWrt/ }).getAttribute('href')).toBe('#openwrt')
    view.unmount()
  }
})

it('opens a linked article, filters article bodies and prepares a question without sending it', () => {
  const client = new QueryClient()
  client.setQueryData(['assistant', 'settings'], { enabled: true })
  window.history.replaceState(null, '', '/kb#browser-access')
  const ask = vi.fn()
  window.addEventListener(ASK_EVENT, ask)
  try {
    render(<QueryClientProvider client={client}><KnowledgeBase /></QueryClientProvider>)
    const article = within(document.getElementById('browser-access')!)
    expect(article.getByRole('button', { expanded: true })).toBeTruthy()
    fireEvent.click(article.getByRole('button', { name: /Спросить помощника|Ask the assistant/ }))
    expect(ask.mock.calls[0][0].detail).toContain('/kb#browser-access')
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: '9443 WSS' } })
    expect(document.getElementById('group')).toBeTruthy()
    expect(document.getElementById('getting-started')).toBeNull()
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzzznotarealword' } })
    expect(screen.getByRole('status').textContent).toContain('· 0')
  } finally {
    window.removeEventListener(ASK_EVENT, ask)
    window.history.replaceState(null, '', '/')
  }
})
