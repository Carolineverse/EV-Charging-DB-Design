import { describe, expect, it } from 'vitest'
import { durationText, stageCopy } from './charging'

describe('charging progress', () => {
  it('keeps stop confirmation, pricing and payable stages distinct', () => {
    expect(stageCopy('STOPPING').description).toContain('等待设备确认')
    expect(stageCopy('PRICING').description).toContain('核价完成后')
    expect(stageCopy('PAYABLE').title).toBe('充电完成')
    expect(stageCopy('ATTENTION').description).toContain('请勿拔枪')
  })
  it('uses the confirmed server interval and handles absent or invalid time', () => {
    expect(durationText('2026-11-30T23:59:00','2026-12-01T00:02:05')).toBe('00:03:05')
    expect(durationText(null,'2026-12-01T00:02:05')).toBe('—')
    expect(durationText('invalid','invalid')).toBe('—')
  })
})
