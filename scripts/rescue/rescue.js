'use strict'
const el = id => document.getElementById(id)
const source = new URLSearchParams(location.search).get('auto')
const auto = source === 'http' || source === 'https'
const back = location.pathname === '/_pitun_recovery/' ? location.origin + '/' :
  (source === 'http' ? 'http://' : 'https://') + location.hostname + '/'
el('back').href = back
let snapshot = null, sending = false, previous = null
let current = null, notice = ''
let lang = new URLSearchParams(location.search).get('lang') === 'en' ? 'en' : 'ru'
const texts = [...document.querySelectorAll('[data-en]')].map(node => [node, node.textContent])
const t = (en, ru) => lang === 'en' ? en : ru
const messages = {
  cooldown: ['Wait five minutes between home repairs.', 'Между запусками без ключа нужно подождать пять минут.'],
  denied: ['The key does not match this device. Check your recovery file.', 'Ключ не подходит. Проверьте, для какой коробки он выдан.'],
  rate: ['Too many attempts. Wait a minute.', 'Слишком много попыток. Подождите минуту.'],
  busy: ['Recovery is already in progress.', 'Восстановление уже выполняется.'],
  bad: ['The data changed. Check the current status again.', 'Данные изменились. Проверьте состояние ещё раз.'],
  updating: ['PiTun is updating. Wait for the update to finish.', 'Идёт обновление PiTun. Дождитесь его завершения.'],
  failed: ['Services did not start. Check free disk space and Docker on this device.', 'Службы не запустились. Проверьте свободное место и состояние Docker на хосте.'],
  offline: ['Recovery is not responding. Check your connection to the device.', 'Нет ответа от аварийной службы. Проверьте подключение к коробке.'],
}

function message(key) {
  notice = key
  el('message').textContent = Array.isArray(messages[key]) ? t(...messages[key]) : ''
}

function available(state) {
  return state.ready && !state.fallback && state.docker
}

function render(state) {
  if (!state) return
  for (const id of ['docker','backend','ui','edge']) {
    el(id).dataset.ok = String(state[id])
    el(id).textContent = state[id] ? t('Running', 'Работает') : t('No response', 'Нет ответа')
  }
  const ready = available(state)
  el('title').textContent = state.busy ? t('Repairing the panel…', 'Восстанавливаем панель…')
    : ready ? t('Panel is available', 'Панель доступна')
    : !state.docker ? t('Docker is stopped', 'Docker не запущен')
    : !state.backend ? t('Panel server is not responding', 'Сервер панели не отвечает')
    : !state.ui ? t('Web interface is not responding', 'Веб-интерфейс не отвечает')
    : t('Checking panel access…', 'Проверяем доступ к панели…')
  el('lead').textContent = state.busy
    ? t('Keep the device powered on while we check each service.', 'Не выключайте коробку. Проверяем службы по очереди.')
    : ready ? t('The main panel is responding. No repair is needed.', 'Основная панель отвечает. Восстановление не требуется.')
    : t('Recovery runs on this device. You can start services without SSH or internet access.',
      'Аварийная панель работает на самой коробке. Можно запустить службы без SSH и доступа в интернет.')
}

function language(value) {
  lang = value
  document.documentElement.lang = lang
  for (const [node, ru] of texts) node.textContent = t(node.dataset.en, ru)
  el('key').placeholder = t('From the PiTun Recovery file', 'Из файла PiTun Recovery')
  el('languages').setAttribute('aria-label', t('Language', 'Язык'))
  for (const btn of el('languages').querySelectorAll('button')) {
    btn.setAttribute('aria-pressed', String(btn.lang === lang))
  }
  render(current)
  message(notice)
}

for (const btn of el('languages').querySelectorAll('button')) {
  btn.onclick = () => {
    language(btn.lang)
    const url = new URL(location.href)
    url.searchParams.set('lang', lang)
    history.replaceState(null, '', url)
  }
}
language(lang)

async function refresh() {
  if (sending) return
  try {
    const response = await fetch('./status', { cache: 'no-store', signal: AbortSignal.timeout(16000) })
    if (!response.ok) throw Error()
    const state = await response.json()
    if (sending) return
    current = state
    render(state)
    const ready = available(state)
    el('form').hidden = ready || state.busy
    el('back').hidden = !ready
    if (snapshot !== state.snapshot) {
      el('confirm').value = ''
      el('database').disabled = true
    }
    snapshot = state.snapshot
    el('restore').hidden = !snapshot || state.backend || state.result !== 'failed'
    const home = state.home_repair === true && state.ready === false
    el('home-info').hidden = !home
    el('key-fields').hidden = home && el('restore').hidden
    el('key').required = !home
    el('backup').textContent = snapshot || ''
    if (previous !== state.result || state.busy || ready || notice === 'offline') {
      message(ready ? '' : state.result)
    }
    previous = state.result
    if (ready && !state.busy && auto) location.replace(back)
  } catch {
    message('offline')
  }
}
async function submit(action) {
  if (sending) return
  const home = action === 'repair' && current?.home_repair && current.ready === false
  if (action === 'database' && !el('key').value.trim()) {
    el('key').required = true
    el('key').value = ''
    el('key').reportValidity()
    el('key').required = !current?.home_repair
    return
  }
  if (!el('form').reportValidity()) return
  sending = true
  message('')
  el('repair').disabled = el('database').disabled = true
  try {
    const response = await fetch('./action', { method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({ action, key:home ? '' : el('key').value.trim(), snapshot, confirm:el('confirm').value }),
      signal:AbortSignal.timeout(16000) })
    const body = await response.json()
    message(response.ok ? '' : Array.isArray(messages[body.error]) ? body.error : 'offline')
  } catch {
    message('offline')
  } finally {
    el('key').value = el('confirm').value = ''
    el('repair').disabled = sending = false
    await refresh()
  }
}
el('form').onsubmit = event => { event.preventDefault(); submit('repair') }
el('confirm').oninput = () => { el('database').disabled = el('confirm').value !== 'RESTORE' }
el('database').onclick = () => submit('database')
async function poll() {
  await refresh()
  setTimeout(poll, 3500)
}
poll()
