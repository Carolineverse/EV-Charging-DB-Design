import { cents, formatMoney } from './money'

const movements: Record<string, { label: string; direction: 'credit' | 'debit' }> = {
  RECHARGE: { label: '余额充值', direction: 'credit' },
  REFUND: { label: '订单退款', direction: 'credit' },
  MANUAL_CREDIT: { label: '人工入账', direction: 'credit' },
  CHARGE_PAYMENT: { label: '充电支付', direction: 'debit' },
  MANUAL_DEBIT: { label: '人工扣款', direction: 'debit' },
}

export function walletMoney(value: unknown): string {
  if (value === null || value === undefined) return '—'
  try {
    const amount = cents(value)
    return amount < 0n ? '待核实' : formatMoney(amount)
  } catch { return '待核实' }
}

// Ledger amounts are positive magnitudes; business type determines direction.
export function walletMovement(type: string, value: unknown) {
  const movement = movements[type]
  const unknown = { label: movement?.label ?? '类型待核实', direction: 'unknown', amount: '待核实' }
  if (value === null || value === undefined) return unknown
  try {
    const amount = cents(value)
    if (amount <= 0n) return unknown
    if (!movement) return { ...unknown, amount: formatMoney(amount) }
    return { ...movement, amount: `${movement.direction === 'credit' ? '+' : '−'}${formatMoney(amount)}` }
  } catch { return unknown }
}

export function walletTime(value: string | null | undefined): string {
  return value ? value.replace('T', ' ').split('.')[0]! : '—'
}
