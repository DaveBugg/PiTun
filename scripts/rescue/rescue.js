'use strict'
const el = id => document.getElementById(id)
const source = new URLSearchParams(location.search).get('auto')
const auto = source === 'http' || source === 'https'
const back = location.pathname === '/_pitun_recovery/' ? location.origin + '/' :
  (source === 'http' ? 'http://' : 'https://') + location.hostname + '/'
el('back').href = back
let snapshot = null, sending = false, previous = null
const messages = {
  denied: 'Ключ не подходит. Проверьте, для какой коробки он выдан.',
  rate: 'Слишком много попыток. Подождите минуту.',
  busy: 'Восстановление уже выполняется.',
  bad: 'Данные изменились. Проверьте состояние ещё раз.',
  updating: 'Идёт обновление PiTun. Дождитесь его завершения.',
  failed: 'Службы не запустились. Проверьте свободное место и состояние Docker на хосте.',
  offline: 'Нет ответа от аварийной службы. Проверьте подключение к коробке.',
}
async function refresh() {
  if (sending) return
  try {
    const response = await fetch('./status', { cache: 'no-store', signal: AbortSignal.timeout(16000) })
    if (!response.ok) throw Error()
    const state = await response.json()
    if (sending) return
    for (const id of ['docker','backend','ui','edge']) {
      el(id).dataset.ok = String(state[id])
      el(id).textContent = state[id] ? 'Работает' : 'Нет ответа'
    }
    const ready = state.ready && !state.fallback && state.docker
    const heading = state.busy ? 'Восстанавливаем панель…' : ready ? 'Панель доступна' :
      !state.docker ? 'Docker не запущен' : !state.backend ? 'Сервер панели не отвечает' :
      !state.ui ? 'Веб-интерфейс не отвечает' : 'Проверяем доступ к панели…'
    el('title').textContent = heading
    el('lead').textContent = state.busy ? 'Не выключайте коробку. Проверяем службы по очереди.' :
      ready ? 'Обычная панель снова отвечает. Здесь ничего менять не нужно.' :
      'Аварийная панель работает на самой коробке. Можно запустить службы без SSH и доступа в интернет.'
    el('form').hidden = ready || state.busy
    el('back').hidden = !ready
    if (snapshot !== state.snapshot) el('confirm').value = ''
    snapshot = state.snapshot
    el('restore').hidden = !snapshot || state.backend || state.result !== 'failed'
    el('backup').textContent = snapshot || ''
    if (previous !== state.result || state.busy || ready || el('message').textContent === messages.offline) {
      el('message').textContent = ready ? '' : messages[state.result] || ''
    }
    previous = state.result
    if (ready && !state.busy && auto) location.replace(back)
  } catch {
    el('message').textContent = messages.offline
  }
}
async function submit(action) {
  if (sending || !el('form').reportValidity()) return
  sending = true
  el('message').textContent = ''
  el('repair').disabled = el('database').disabled = true
  try {
    const response = await fetch('./action', { method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({ action, key:el('key').value.trim(), snapshot, confirm:el('confirm').value }),
      signal:AbortSignal.timeout(16000) })
    const body = await response.json()
    el('message').textContent = response.ok ? '' : messages[body.error] || messages.offline
  } catch {
    el('message').textContent = messages.offline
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
