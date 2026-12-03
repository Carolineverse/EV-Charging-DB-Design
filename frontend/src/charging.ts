export function stageCopy(stage:string) {
  const stages:Record<string,{title:string;description:string}> = {
    STARTING:{title:'正在启动',description:'启动请求已提交，正在等待设备确认。'},
    CHARGING:{title:'正在充电',description:'请保持充电枪连接，行程补能正在进行。'},
    STOPPING:{title:'正在结束充电',description:'停止指令已提交，请等待设备确认后再拔枪。'},
    PRICING:{title:'充电已结束，正在核价',description:'枪位已释放，系统正在核对计量与分时费用。核价完成后即可支付。'},
    CHECKOUT:{title:'充电已结束，待确认费用',description:'查看费用并选择是否使用优惠券。'},
    PAYABLE:{title:'充电完成',description:'账单已生成，请查看费用明细并完成支付。'},
    PAID:{title:'支付完成',description:'本次充电已结清，祝您一路顺风。'},
    ATTENTION:{title:'需要处理',description:'设备处理出现异常，请查看指令状态或联系运营人员。未确认停止前请勿拔枪。'},
  }
  return stages[stage] ?? {title:'状态待确认',description:'请刷新状态或联系运营人员。'}
}

export function durationText(start:string|null|undefined, end:string|undefined|null) {
  if (!start || !end) return '—'
  const seconds = Math.max(0, Math.floor((Date.parse(end)-Date.parse(start))/1000))
  if (!Number.isFinite(seconds)) return '—'
  return `${Math.floor(seconds/3600).toString().padStart(2,'0')}:${Math.floor(seconds/60%60).toString().padStart(2,'0')}:${(seconds%60).toString().padStart(2,'0')}`
}
