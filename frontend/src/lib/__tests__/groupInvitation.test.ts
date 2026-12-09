import { describe, expect, it } from 'vitest'
import { previewInvitation } from '../groupInvitation'

const invite = {
  format: 1, suggested_name: 'Office', role: 'user', wg_address: '10.77.0.2/32',
  device_id: 'device', controller_public_key: 'fixture', enrollment_id: 'invite',
  enrollment_token: 'fixture-secret', expires_at: '2027-01-01T00:00:00Z',
  controller_urls: ['wss://fleet.example.test/agent/connect'],
}

describe('group invitation preview', () => {
  it('only returns display fields', () => {
    expect(previewInvitation(JSON.stringify(invite), 0)).toEqual({
      deviceId: 'device', name: 'Office', role: 'user', address: invite.wg_address,
      expiry: invite.expires_at, controller: 'fleet.example.test',
    })
  })
  it.each([{ format: 2 }, { enrollment_token: '' }, { role: 'owner' },
    { wg_address: '10.77.0.999/32' }, { controller_urls: ['ws://fleet.example.test'] }])(
    'rejects malformed invitations', patch => {
      expect(() => previewInvitation(JSON.stringify({ ...invite, ...patch }), 0)).toThrow()
    })
  it('rejects invitations at expiration', () => {
    expect(() => previewInvitation(JSON.stringify(invite), Date.parse(invite.expires_at))).toThrow('expired')
  })
})
