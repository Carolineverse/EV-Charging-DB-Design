import { describe, expect, it } from 'vitest'
import { canOpenPath, findModule, flattenNavigation, portalRedirect } from './access'
import { portalConfig } from './portal'
import type { MenuGroup } from './types'

const groups: MenuGroup[] = [{
  group: '网络运营',
  items: [{
    key: 'stations',
    label: '场站管理',
    path: '/stations',
    permission_code: 'STATION_VIEW',
    data_scope: 'ALL',
    implemented: true,
    action_permissions: ['STATION_MANAGE'],
  }],
}]

describe('navigation access', () => {
  it('finds only server-authorized modules and paths', () => {
    expect(flattenNavigation(groups)).toHaveLength(1)
    expect(findModule(groups, 'stations')?.label).toBe('场站管理')
    expect(findModule(groups, 'roles')).toBeUndefined()
    expect(canOpenPath(groups, '/stations')).toBe(true)
    expect(canOpenPath(groups, '/modules/roles')).toBe(false)
  })
})

describe('role portals', () => {
  it('defines five distinct workbenches', () => {
    expect(Object.keys(portalConfig)).toEqual(['R01', 'R02', 'R03', 'R04', 'R05'])
    expect(new Set(Object.values(portalConfig).map((item) => item.title)).size).toBe(5)
  })

  it('keeps a staff account in its server-authorized routes', () => {
    const staffGroups = [{ ...groups[0]!, items: [{ ...groups[0]!.items[0]!, path: '/staff/stations' }] }]
    expect(portalRedirect('staff', staffGroups, { path: '/staff/stations', fullPath: '/staff/stations', portal: 'staff' })).toBeUndefined()
    expect(portalRedirect('staff', staffGroups, { path: '/staff/dashboard', fullPath: '/staff/dashboard', portal: 'staff' })).toBe('/403')
    expect(portalRedirect('staff', staffGroups, { path: '/enterprise/quotas', fullPath: '/enterprise/quotas', portal: 'enterprise' })).toBe('/403')
    expect(portalRedirect('staff', staffGroups, { path: '/stations', fullPath: '/stations?keyword=ABC' })).toBe('/staff/stations?keyword=ABC')
  })
})
