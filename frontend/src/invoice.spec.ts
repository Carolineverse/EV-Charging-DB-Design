import {describe,expect,it} from 'vitest'
import {invoiceMonth,invoiceState,validateInvoiceAmount} from './invoice'
describe('operator invoice display',()=>{
 it('distinguishes pending, blue, red, failed and rejected records',()=>{
  expect([-1,0,1,2,3].map(v=>invoiceState(v).label)).toEqual(['已登记红票','红冲待审批','已登记蓝票','失败','已驳回'])
  expect(invoiceState(99).label).toBe('状态待核实')
 })
 it('does not invent a valid month from invalid input',()=>{
  expect(invoiceMonth('202611')).toBe('2026年11月')
  expect(invoiceMonth('202613')).toBe('账期待核实')
 })
 it('checks positive cents and exact remaining balance without floating point',()=>{
  expect(validateInvoiceAmount('0.30','0.30')).toBe('')
  expect(validateInvoiceAmount('90071992547409.91','90071992547409.92')).toBe('')
  for(const input of ['0','-1','1.001','x',''])expect(validateInvoiceAmount(input,'10')).not.toBe('')
  expect(validateInvoiceAmount('0.31','0.30')).toContain('超过')
 })
})
