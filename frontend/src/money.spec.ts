import {describe,it,expect} from 'vitest'
import {cents,formatMoney} from './money'
describe('settlement financial previews',()=>{
 it('keeps negative sub-yuan and fractional adjustments signed',()=>{
  expect(cents('-0.50')).toBe(-50n)
  expect(cents('-1.25')).toBe(-125n)
  expect(formatMoney(cents('13.20')+cents('-0.50'))).toBe('12.70')
 })
 it('preserves amounts larger than the exact number range',()=>{
  expect(formatMoney(cents('9999999999999999.99')-cents('0.01'))).toBe('9999999999999999.98')
 })
 it('rejects partial or non-finite inputs instead of showing zero',()=>{
  for(const value of ['','NaN','1e3','1.001','--1'])expect(()=>cents(value)).toThrow()
 })
})
