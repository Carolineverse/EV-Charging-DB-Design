import {describe,it,expect} from 'vitest'
import {coverageError} from './tariffCoverage'
describe('daily tariff coverage',()=>{
  it('accepts one full day and midnight crossing',()=>{
    expect(coverageError([{start:'00:00:00',end:'24:00:00'}])).toBe('')
    expect(coverageError([{start:'22:00:00',end:'06:00:00'},{start:'06:00:00',end:'22:00:00'}])).toBe('')
  })
  it('rejects gaps and overlaps even if durations sum to 24 hours',()=>{
    expect(coverageError([{start:'00:00:00',end:'12:00:00'},{start:'11:00:00',end:'23:00:00'}])).not.toBe('')
  })
  it('rejects empty, equal, and invalid clocks',()=>{
    for(const rows of [[],[{start:'00:00:00',end:'00:00:00'}],[{start:'24:00:00',end:'24:00:00'}]])expect(coverageError(rows)).not.toBe('')
  })
  it('identifies the exact gap or overlap for the user',()=>{
    expect(coverageError([{start:'00:00:00',end:'12:00:00'},{start:'13:00:00',end:'24:00:00'}])).toContain('断档：12:00—13:00')
    expect(coverageError([{start:'00:00:00',end:'13:00:00'},{start:'12:00:00',end:'24:00:00'}])).toContain('重叠：12:00—13:00')
  })
})
