export type InvoiceState = { label: string; type: 'primary'|'success'|'warning'|'danger'|'info' }
export type InvoiceBill={settlement_id:string;period_month:string;station_name:string;operator_name:string;status:number;payable_amount:string;effective_amount:string;invoice_balance:string;invoice_count:number;pending_red_count:number}
export type InvoiceRecord={invoice_id:string;invoice_no:string|null;invoice_title:string;tax_number:string;amount:string;status:number;original_invoice_id:string|null;red_reason:string|null;created_at:string;issued_at:string|null;approved_at:string|null;verified_record:boolean;can_request_red:boolean;can_review:boolean}
export type InvoiceEvent={log_id:string;object_id:string;action_code:string;actor_name:string;occurred_at:string;data:{request:Record<string,unknown>}}
export type InvoiceDetail={summary:InvoiceBill;effective_amount:string;invoice_balance:string;pending_red_count:number;issues:string[];items:InvoiceRecord[];writes_enabled:boolean;can_register_blue:boolean;write_blockers:string[];context_hash:string;server_time:string;history:InvoiceEvent[]}
export function validateInvoiceAmount(amount:string,balance:string):string {
 if(!/^\d+(\.\d{1,2})?$/.test(amount))return '请填写大于0、最多两位小数的金额'
 const split=(v:string)=>{const [a,b='']=v.split('.');return BigInt(a!)*100n+BigInt(b.padEnd(2,'0'))}
 if(split(amount)<=0n)return '金额须大于0'
 if(split(amount)>split(balance))return '金额超过当前待补票余额'
 return ''
}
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
