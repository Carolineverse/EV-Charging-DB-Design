export type InvoiceState = { label: string; type: 'primary'|'success'|'warning'|'danger'|'info' }
const states: Record<number, InvoiceState> = {
  0: {label:'红冲待审批',type:'warning'},
  1: {label:'已登记蓝票',type:'success'},
  [-1]: {label:'已登记红票',type:'primary'},
  2: {label:'失败',type:'danger'},
  3: {label:'已驳回',type:'info'},
}
export function invoiceState(value: number): InvoiceState {
  return states[value] ?? {label:'状态待核实',type:'info'}
}
export function invoiceMonth(value: string): string {
  return /^\d{4}(0[1-9]|1[0-2])$/.test(value) ? `${value.slice(0,4)}年${value.slice(4)}月` : '账期待核实'
}
