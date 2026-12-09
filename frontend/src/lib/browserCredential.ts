import workerUrl from './browserCredential.worker.js?url&no-inline'
import runtime from 'openssl-wasm/bin/openssl-3.5.10/openssl.js?url'
import wasm from 'openssl-wasm/bin/openssl-3.5.10/openssl.wasm?url'

export function browserCredential() {
  const url = new URL(workerUrl, window.location.origin)
  url.searchParams.set('runtime', runtime)
  url.searchParams.set('wasm', wasm)
  const worker = new Worker(url)
  function run<T>(message: object): Promise<T> {
    return new Promise((resolve, reject) => {
      worker.onmessage = ({ data }) => data === null ? reject(new Error('Certificate operation failed')) : resolve(data)
      worker.onerror = () => reject(new Error('Certificate worker unavailable'))
      worker.postMessage(message)
    })
  }
  return {
    request: () => run<string>({ action: 'request' }),
    export: (certificate: string, label: string, password: string) =>
      run<Uint8Array<ArrayBuffer>>({ action: 'export', certificate, label, password }),
    close: () => worker.terminate(),
  }
}
