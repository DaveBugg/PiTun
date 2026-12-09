// Classic worker: OpenSSL and its temporary filesystem live only for this issuance.
let key
let csr
let wasm

async function openssl() {
  return self.Module({ locateFile: () => wasm, print() {}, printErr() {} })
}

self.onmessage = async ({ data }) => {
  try {
    if (data.action === 'request') {
      if (!csr) {
        importScripts(data.runtime)
        wasm = data.wasm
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
