export type RoleCode = 'R01' | 'R02' | 'R03' | 'R04' | 'R05'
export type DataScope = 'ALL' | 'ASSIGNED' | 'SELF' | 'ENTERPRISE' | 'PUBLIC'

export interface PermissionGrant {
  permission_code: string
  permission_name: string
  module_code: string
  action_code: string
  data_scope: DataScope
}

export interface Account {
  account_id: number
  username: string
  role_id: number
  role_code: RoleCode
  role_name: string
  subject_type: 'STAFF' | 'PERSONAL' | 'ENTERPRISE'
  portal: 'staff' | 'personal' | 'enterprise'
  display_name: string
  staff_id: string | null
  user_id: string | null
  enterprise_id: string | null
  permissions: PermissionGrant[]
}

export interface MenuItem {
  key: string
  label: string
  path: string
  permission_code: string
  data_scope: DataScope
  implemented: boolean
  action_permissions: string[]
}

export interface MenuGroup {
  group: string
  items: MenuItem[]
}

export interface Page<T> {
  items: T[]
  page: number
  size: number
  total: number
}

export interface Station {
  station_id: string
  station_name: string
  address: string
  business_hours: string
  status: 'OPERATING' | 'SUSPENDED' | 'CLOSED'
  operator_id: string
  operator_name: string
  pile_count: number
  gun_count: number
  idle_gun_count: number
  fault_gun_count: number
}

export interface Notification {
  notification_id: number
  business_type: 'ALARM' | 'WORKORDER'
  business_id: number
  event_code: string
  content: string
  delivery_status: 'PENDING' | 'SENT' | 'FAILED'
  sent_at: string | null
  created_at: string
}
