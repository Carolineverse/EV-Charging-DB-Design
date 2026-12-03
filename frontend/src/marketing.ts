import { cents } from './money'

export type MarketingDraft = {
  promotion_type?: 'GENERAL' | 'NEW_USER'
  promotion_name: string; face_value: string; min_spend: string; issue_quantity: number
  issue_start_at: string; issue_end_at: string; valid_start_at: string; valid_end_at: string
  station_ids: string[]; member_level_scope: 'ALL' | 'SPECIFIED'; member_level_ids: string[]; redemption_rule: string
}
export type MarketingOptions = { staff: { account_id: string; staff_name: string }[]; stations: { station_id: string; station_name: string }[]; levels: { member_level_id: string; level_name: string }[]; server_time: string }
export type MarketingDetail = { title: string; draft: (MarketingDraft & { promotion_type: string; target_audience: string }) | null; content_hash: string; issued_quantity: number; status: string | null; review_result: string | null; pending_review: boolean; submission_id: string | null; history: { action: string; at: string; staff_name: string; result: Record<string, unknown> }[] }

export function emptyMarketingDraft(): MarketingDraft {
  return { promotion_type: 'GENERAL', promotion_name: '', face_value: '', min_spend: '0.00', issue_quantity: 100, issue_start_at: '', issue_end_at: '', valid_start_at: '', valid_end_at: '', station_ids: [], member_level_scope: 'ALL', member_level_ids: [], redemption_rule: '' }
}

export function marketingErrors(draft: MarketingDraft, step: number): string[] {
  const errors: string[] = []
  if (step === 0 || step === 2) {
    if (!draft.promotion_name.trim()) errors.push('请填写活动名称')
    try { if (cents(draft.face_value) <= 0n) errors.push('券面额须大于0元') } catch { errors.push('券面额最多保留两位小数') }
    try { if (cents(draft.min_spend) < 0n) errors.push('使用门槛不能为负数') } catch { errors.push('使用门槛最多保留两位小数') }
    if (!Number.isInteger(draft.issue_quantity) || draft.issue_quantity < 1 || draft.issue_quantity > 2147483647) errors.push('发行总量须为正整数')
    const complete = (value: string) => /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,3})?$/.test(value)
    if (!complete(draft.issue_start_at) || !complete(draft.issue_end_at)) errors.push('请选择完整的发放时间')
    else if (draft.issue_start_at >= draft.issue_end_at) errors.push('发放结束须晚于开始时间')
    if (!complete(draft.valid_start_at) || !complete(draft.valid_end_at)) errors.push('请选择完整的使用有效期')
    else if (draft.valid_start_at >= draft.valid_end_at) errors.push('使用结束须晚于开始时间')
    if (draft.issue_end_at && draft.valid_end_at && draft.issue_end_at > draft.valid_end_at) errors.push('发放结束不能晚于使用截止时间')
  }
  if (step === 1 || step === 2) {
    if (!draft.station_ids.length) errors.push('请至少选择一个适用场站')
    if (new Set(draft.station_ids).size !== draft.station_ids.length) errors.push('适用场站不能重复')
    if (draft.member_level_scope === 'SPECIFIED' && !draft.member_level_ids.length) errors.push('请至少选择一个会员等级')
    if (!draft.redemption_rule.trim()) errors.push('请填写使用说明')
  }
  return errors
}

export function marketingState(value: { status: string | null; review_result: string | null; pending_review: boolean }): string {
  if (!value.status) return '待拟方案'
  if (value.status === 'PAUSED') return '已暂停'
  if (value.status === 'ENDED') return '已结束'
  if (value.status === 'ACTIVE') return '已启用'
  if (value.pending_review) return '待审核'
  if (value.review_result === 'REJECTED') return '已驳回'
  return '草稿'
}

// Keep a request ID for an unchanged operation, including retries after a lost response.
export function operationRequests() {
  const requests = new Map<string, { signature: string; id: string }>()
  return {
    body<T extends object>(action: string, payload: T): T & { request_id: string } {
      const signature = JSON.stringify(payload)
      const previous = requests.get(action)
      const id = previous?.signature === signature ? previous.id : crypto.randomUUID()
      requests.set(action, { signature, id })
      return { ...payload, request_id: id }
    },
    clear(action: string) { requests.delete(action) },
  }
}
