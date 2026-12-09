import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { expect, it, vi } from 'vitest'

const source = readFileSync('src/lib/browserCredential.worker.js', 'utf8')
const origin = 'https://panel.example.test'
const runtime = '/assets/openssl-test.js'
const wasm = '/assets/openssl-test.wasm'

function start(script: string, binary: string, load: (url: string) => void) {
  const location = new URL('/assets/worker.js', origin)
  location.searchParams.set('runtime', script)
  location.searchParams.set('wasm', binary)
  const self = { location, postMessage: vi.fn(), onmessage: vi.fn() }
  runInNewContext(source, { URL, self, importScripts: load })
  return self
}

it.each([
  ['https://other.example.test' + runtime, wasm],
  [runtime, '//other.example.test' + wasm],
  ['/assets/other.js', wasm],
  [runtime, '/assets/openssl-test.wasm?override'],
  [wasm, runtime],
])('rejects unexpected asset locations before loading code (%s, %s)', (script, binary) => {
  const load = vi.fn()
  expect(() => start(script, binary, load)).toThrow(/OpenSSL asset/)
  expect(load).not.toHaveBeenCalled()
})

it('only loads the bundled runtime and ignores messages from foreign origins', async () => {
  const load = vi.fn()
  const worker = start(runtime, wasm, load)
  expect(load).toHaveBeenCalledWith(origin + runtime)
  await worker.onmessage({ origin: 'https://other.example.test', data: { action: 'request' } })
  expect(worker.postMessage).not.toHaveBeenCalled()
  await worker.onmessage({ origin: '', data: { action: 'request', runtime: '/unexpected.js' } })
  expect(load).toHaveBeenCalledTimes(1)
  // The fake worker has no OpenSSL instance, so an accepted request reports failure.
  expect(worker.postMessage).toHaveBeenCalledWith(null)
})
