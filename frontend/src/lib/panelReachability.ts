/**
 * Notice when the panel has stopped answering at THIS address, and remember
 * where else it can be reached.
 *
 * Switching to router mode makes the WAN port refuse new connections — that is
 * the point of it. But whoever flipped the switch is usually looking at the
 * panel on that very address, and the browser keeps the static bundle in its
 * HTTP cache, so the page carries on rendering while every request dies with
 * an empty response. The result is a working-looking panel emitting a stream
 * of console errors and no explanation anywhere on screen.
 *
 * So: while things work, remember the LAN address the box says it serves; when
 * requests start failing at the transport level, say where to go instead.
 * Transport failures and unavailable upstreams count. The browser only
 * switches to Recovery after the host confirms it has taken over.
 */

const LAN_KEY = 'pitun_lan_panel_url'
const FAILURES_BEFORE_ALARM = 3

let consecutiveFailures = 0
const listeners = new Set<(unreachable: boolean) => void>()

function emit(unreachable: boolean) {
  for (const fn of listeners) fn(unreachable)
}

export function subscribeReachability(fn: (unreachable: boolean) => void) {
  listeners.add(fn)
  return () => { listeners.delete(fn) }
}

/** Remember an address the panel is also reachable at (the LAN side). */
export function rememberLanPanel(ipv4: string | null | undefined) {
  if (!ipv4) return
  const url = `http://${ipv4}`
  if (url !== window.location.origin) localStorage.setItem(LAN_KEY, url)
}

export function lanPanelUrl(): string | null {
  const url = localStorage.getItem(LAN_KEY)
  return url && url !== window.location.origin ? url : null
}

/** Match the host listener. A router's upstream address is never a fallback. */
export function recoveryLanUrl(router: boolean, lan?: string | null, gateway?: string) {
  const ip = router ? lan : gateway
  if (!ip) return null
  const parts = ip.split('.')
  if (parts.length !== 4 || !parts.every(part => /^(0|[1-9]\d{0,2})$/.test(part) && Number(part) <= 255)) {
    return null
  }
  const [a, b] = parts.map(Number)
  return a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168)
    ? 'https://' + ip + ':911/' : null
}

export function noteRequestOutcome(reachedServer: boolean) {
  if (reachedServer) {
    if (consecutiveFailures > 0) {
      consecutiveFailures = 0
      emit(false)
    }
    return
  }
  consecutiveFailures += 1
  // One failed request is a blip — a reload mid-flight, a dropped wifi frame.
  // A run of them with nothing in between is the address going dark.
  if (consecutiveFailures === FAILURES_BEFORE_ALARM) emit(true)
}
