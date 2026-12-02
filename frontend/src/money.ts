// Exact cents for financial previews, including negative sub-unit adjustments.
export function cents(value:unknown):bigint{
 const text=String(value??'0')
 if(!/^-?\d+(\.\d{1,2})?$/.test(text))throw new Error('金额格式不正确')
 const negative=text.startsWith('-'),[whole,fraction='']=(negative?text.slice(1):text).split('.')
 const amount=BigInt(whole)*100n+BigInt(fraction.padEnd(2,'0'))
 return negative?-amount:amount
}
export function formatMoney(value:bigint):string{
 const absolute=value<0n?-value:value
 return `${value<0n?'-':''}${absolute/100n}.${String(absolute%100n).padStart(2,'0')}`
}
