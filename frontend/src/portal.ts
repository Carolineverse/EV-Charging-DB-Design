import type { RoleCode } from './types'

export const portalConfig: Record<RoleCode, {
  title: string
  eyebrow: string
  description: string
  portalName: string
}> = {
  R01: {
    title: '平台运营总览',
    eyebrow: 'PLATFORM OPERATIONS',
    description: '统筹充电网络、运营配置与审批事项，数据范围以实际授权为准。',
    portalName: '平台管理端',
  },
  R02: {
    title: '我的运维工作台',
    eyebrow: 'FIELD OPERATIONS',
    description: '聚焦负责场站的设备、告警与维修任务，仅展示有效分配范围内的数据。',
    portalName: '运维工作台',
  },
  R03: {
    title: '客服与结算工作台',
    eyebrow: 'SERVICE & SETTLEMENT',
    description: '集中处理本人获派的客户服务、订单异常、退款与结算事项。',
    portalName: '业务处理端',
  },
  R04: {
    title: '我的充电服务',
    eyebrow: 'MY CHARGING',
    description: '查找公共充电站，管理本人车辆、订单、账户与服务反馈。',
    portalName: '个人用户中心',
  },
  R05: {
    title: '企业运营中心',
    eyebrow: 'FLEET MANAGEMENT',
    description: '管理本企业卡、车辆、用车人与额度，查看车队充电和月结账单。',
    portalName: '企业管理门户',
  },
}
