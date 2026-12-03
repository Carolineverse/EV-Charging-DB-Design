import { describe, it, expect } from 'vitest'
import { emptyMarketingDraft, marketingErrors, marketingState, operationRequests } from './marketing'

const valid = () => ({ ...emptyMarketingDraft(), promotion_name: '园区夜间优惠', face_value: '3.00', issue_start_at: '2026-12-04T00:00:00', issue_end_at: '2026-12-15T23:59:59', valid_start_at: '2026-12-04T00:00:00', valid_end_at: '2026-12-31T23:59:59', station_ids: ['ST01'], redemption_rule: '个人充电服务费抵扣' })
describe('marketing edits and retries', () => {
  it('validates the full proposal before submission', () => { expect(marketingErrors(valid(), 2)).toEqual([]); expect(marketingErrors(emptyMarketingDraft(), 2).length).toBeGreaterThan(4) })
  it('explains reversed and mismatched windows', () => {
    const draft = valid(); draft.issue_end_at = draft.issue_start_at
    expect(marketingErrors(draft, 0)).toContain('发放结束须晚于开始时间')
    draft.issue_end_at = '2027-01-01T00:00:00'
    expect(marketingErrors(draft, 0)).toContain('发放结束不能晚于使用截止时间')
  })
  it('rejects missing scoped membership and empty station selections', () => {
    expect(marketingErrors({ ...valid(), member_level_scope: 'SPECIFIED', station_ids: [] }, 1)).toEqual(['请至少选择一个适用场站', '请至少选择一个会员等级'])
  })
  it('does not round an invalid monetary value or issuance quantity', () => {
    expect(marketingErrors({ ...valid(), face_value: '1.001', issue_quantity: 1.5 }, 0)).toEqual(['券面额最多保留两位小数', '发行总量须为正整数'])
  })
  it('distinguishes an unsaved task, submitted proposal and rejected proposal', () => {
    expect(marketingState({ status: null, review_result: null, pending_review: false })).toBe('待拟方案')
    expect(marketingState({ status: 'DRAFT', review_result: null, pending_review: true })).toBe('待审核')
    expect(marketingState({ status: 'DRAFT', review_result: 'REJECTED', pending_review: false })).toBe('已驳回')
  })
  it('retries the same operation without issuing a new request ID, while allowing an intentional new issuance', () => {
    const requests = operationRequests(), payload = { username: 'USER01', content_hash: 'same' }
    const first = requests.body('issue', payload)
    expect(requests.body('issue', { ...payload }).request_id).toBe(first.request_id)
    expect(requests.body('issue', { ...payload, username: 'USER02' }).request_id).not.toBe(first.request_id)
    requests.clear('issue')
    expect(requests.body('issue', payload).request_id).not.toBe(first.request_id)
  })
})
