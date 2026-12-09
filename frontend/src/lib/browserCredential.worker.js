// Classic worker. Only the creator selects the two local build assets.
const assets = new URL(self.location.href).searchParams
function asset(name, extension) {
  const url = new URL(assets.get(name), self.location.origin)
  if (url.origin !== self.location.origin || url.username || url.password || url.search || url.hash)
    throw new Error('Invalid OpenSSL asset')
  const dev = '/node_modules/openssl-wasm/bin/openssl-3.5.10/openssl.' + extension
  if (url.pathname !== dev && !(/^\/assets\/openssl-[\w-]+\.(js|wasm)$/.test(url.pathname)
      && url.pathname.endsWith('.' + extension))) throw new Error('Unexpected OpenSSL asset')
  return url.href
}
const wasm = asset('wasm', 'wasm')
importScripts(asset('runtime', 'js'))
let key
let csr

async function openssl() {
  return self.Module({ locateFile: () => wasm, print() {}, printErr() {} })
}

self.onmessage = async event => {
  // Dedicated workers normally receive an empty origin from their creator.
  if (event.origin && event.origin !== self.location.origin) return
  const { data } = event
  try {
    if (data.action === 'request') {
      if (!csr) {
        const module = await openssl()
        const code = module.callMain(['req', '-new', '-batch', '-newkey', 'ec', '-pkeyopt',
          'ec_paramgen_curve:P-256', '-noenc', '-subj', '/CN=browser', '-keyout', '/key', '-out', '/csr'])
        if (code !== 0) throw new Error()
        key = module.FS.readFile('/key')
        csr = module.FS.readFile('/csr', { encoding: 'utf8' })
      }
      self.postMessage(csr)
    } else if (data.action === 'export' && key) {
      const module = await openssl()
      module.FS.writeFile('/key', key)
      module.FS.writeFile('/cert', data.certificate)
      module.FS.writeFile('/password', data.password)
      const code = module.callMain(['pkcs12', '-export', '-inkey', '/key', '-in', '/cert',
        '-name', data.label, '-passout', 'file:/password', '-out', '/browser.p12'])
      if (code !== 0) throw new Error()
      const output = module.FS.readFile('/browser.p12')
      self.postMessage(output, [output.buffer])
    } else throw new Error()
  } catch {
    self.postMessage(null)
  }
}
