export function coverageError(periods:{start:string;end:string}[]):string {
  const seconds=(value:string,end=false)=>{
    if(end && value==='24:00:00')return 86400
    if(!/^([01]\d|2[0-3]):[0-5]\d:[0-5]\d$/.test(value))return NaN
    const [h,m,s]=value.split(':').map(Number);return h!*3600+m!*60+s!
  }
  const points=new Map<number,number>([[0,0],[86400,0]])
  if(!periods.length)return '请添加价格时段'
  for(const period of periods){
    const a=seconds(period.start),b=seconds(period.end,true)
    if(!Number.isFinite(a)||!Number.isFinite(b))return '请选择每段起止时间'
    if(a===b)return '开始和结束不能相同；全天请选00:00至24:00'
    for(const [left,right] of a<b?[[a,b]]:[[a,86400],[0,b]]){
      points.set(left!, (points.get(left!)??0)+1);points.set(right!,(points.get(right!)??0)-1)
    }
  }
  const sorted=[...points.keys()].sort((a,b)=>a-b);let active=0
  const clock=(s:number)=>s===86400?'24:00':`${String(Math.floor(s/3600)).padStart(2,'0')}:${String(Math.floor(s%3600/60)).padStart(2,'0')}${s%60?':'+String(s%60).padStart(2,'0'):''}`
  for(let i=0;i<sorted.length-1;i++){
    active+=points.get(sorted[i]!)??0
    if(active!==1)return `存在${active===0?'断档':'重叠'}：${clock(sorted[i]!)}—${clock(sorted[i+1]!)}。请调整时段，完整覆盖24小时后再继续。`
  }
  return ''
}
