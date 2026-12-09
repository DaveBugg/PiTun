export function previewInvitation(json: string, now = Date.now()) {
  const invalid = () => new Error('Invalid group invitation.')
  let value
  try {
    value = JSON.parse(json)
  } catch {
    throw invalid()
  }
  if (!value || value.format !== 1 || !['admin', 'user'].includes(value.role)) throw invalid()
  const field = (name: string): string => {
    const text = value[name]
    if (typeof text !== 'string' || !text.trim()) throw invalid()
    return text
  }
  for (const key of ['enrollment_id', 'enrollment_token', 'device_id', 'controller_public_key']) field(key)
  const address = field('wg_address')
  if (!/^\d{1,3}(\.\d{1,3}){3}\/32$/.test(address) ||
      address.split('/')[0].split('.').some(octet => Number(octet) > 255)) throw invalid()
  const expiry = field('expires_at')
  const expiresAt = Date.parse(expiry)
  if (!Number.isFinite(expiresAt)) throw invalid()
  if (expiresAt <= now) throw new Error('This invitation has expired.')
  if (!Array.isArray(value.controller_urls)) throw invalid()
  const endpoint = value.controller_urls.find((url: unknown) => typeof url === 'string' && url.startsWith('wss://'))
  let controller
  try {
    controller = new URL(endpoint)
  } catch {
    throw invalid()
  }
  if (controller.username || controller.password || controller.search || controller.hash) throw invalid()
  const deviceId = field('device_id')
  if (!/^[a-zA-Z0-9_-]{1,64}$/.test(deviceId)) throw invalid()
  return { deviceId, name: field('suggested_name'), role: String(value.role), address, controller: controller.host, expiry }
}
