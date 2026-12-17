import { expect, it } from 'vitest'
import { recoveryLanUrl } from './panelReachability'

it('links to the private LAN even if the primary panel is being used over the upstream port', () => {
  expect(recoveryLanUrl(true, '10.24.0.1', '172.16.0.3')).toBe('https://10.24.0.1:911/')
  expect(recoveryLanUrl(true, null, '172.16.0.3')).toBeNull()
  expect(recoveryLanUrl(false, null, '172.16.0.3')).toBe('https://172.16.0.3:911/')
})

it.each(['192.0.2.1', '10.0.0.256', '10.1.1.1@example.org', '10.0.1', '010.0.0.1'])(
  'does not produce an unsafe recovery link for %s', ip => expect(recoveryLanUrl(true, ip)).toBeNull(),
)
