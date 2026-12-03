export const statusLabels: Record<string, string> = {
  CREATED: '已创建', CHARGING: '充电中', ENDED: '已结束', PRICED: '已核价',
  PENDING_PAYMENT: '待支付',
  PAID: '已结清', CANCELLED: '已取消', ABNORMAL: '异常',
  PENDING: '待处理', PENDING_VERIFY: '待核验', PROCESSING: '处理中',
  PENDING_REVIEW: '待复核', RECOVERED: '已恢复', CLOSED_UNCONFIRMED: '未确认关闭',
  ACTIVE: '有效', INACTIVE: '停用', IDLE: '空闲', OCCUPIED: '占用', FAULT: '故障',
  OFFLINE: '离线', RETIRED: '已退役', UNKNOWN: '未知', DC_FAST: '直流快充', AC_SLOW: '交流慢充',
}

export function settlementStatus(value: unknown): {label:string;type:'warning'|'primary'|'success'|'info'} {
  const states:Record<string,{label:string;type:'warning'|'primary'|'success'|'info'}>={
    '0':{label:'待对账',type:'warning'},
    '1':{label:'已确认待补票',type:'primary'},
    '2':{label:'已完成',type:'success'},
    '3':{label:'已作废',type:'info'},
  }
  return states[String(value)]??{label:'状态待核实',type:'info'}
}

export function displayCell(value: unknown, key: string): string {
  if (value === null || value === undefined) return '—'
  const label = String(value)
  if (key === 'status' || key === 'gun_type') return statusLabels[label] ?? label
  return label.replace(/^(\d{4}-\d{2}-\d{2})T/, '$1 ')
}
