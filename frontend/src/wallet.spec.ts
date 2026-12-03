import { describe, it, expect } from 'vitest'
import { walletMoney, walletMovement, walletTime } from './wallet'

describe('wallet financial presentation', () => {
  it('distinguishes all ledger credits and debits without changing stored amounts', () => {
    for (const type of ['RECHARGE', 'REFUND', 'MANUAL_CREDIT'])
      expect(walletMovement(type, '0.01')).toMatchObject({ direction: 'credit', amount: '+0.01' })
    for (const type of ['CHARGE_PAYMENT', 'MANUAL_DEBIT'])
      expect(walletMovement(type, '12.30')).toMatchObject({ direction: 'debit', amount: '−12.30' })
  })
  it('never assumes a direction for an unknown transaction type', () => {
    expect(walletMovement('OTHER', '8')).toEqual({ label: '类型待核实', direction: 'unknown', amount: '8.00' })
  })
  it('flags invalid amounts instead of showing zero or reversing negative entries', () => {
    for (const value of [null, undefined, '', '0', '-1', 'NaN', '1.001'])
      expect(walletMovement('REFUND', value)).toMatchObject({ direction: 'unknown', amount: '待核实' })
    expect(walletMoney(null)).toBe('—')
    expect(walletMoney('-1')).toBe('待核实')
    expect(walletMoney('0')).toBe('0.00')
    expect(walletMoney('9999999999.99')).toBe('9999999999.99')
  })
  it('formats stored local time to seconds without shifting the date or timezone', () => {
    expect(walletTime('2026-12-01T11:47:27.850000')).toBe('2026-12-01 11:47:27')
    expect(walletTime(null)).toBe('—')
  })
})
