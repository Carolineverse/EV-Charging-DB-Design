import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useAuthStore } from './auth'
import type { Account, MenuGroup, RoleCode } from '../types'

class MemoryStorage {
  private values = new Map<string, string>()
  getItem(key: string) { return this.values.get(key) ?? null }
  setItem(key: string, value: string) { this.values.set(key, value) }
  removeItem(key: string) { this.values.delete(key) }
}

const roles: RoleCode[] = ['R01', 'R02', 'R03', 'R04', 'R05']

function account(roleCode: RoleCode): Account {
  const roleId = Number(roleCode.slice(1))
  return {
    account_id: roleId,
    username: roleCode.toLowerCase(),
    role_id: roleId,
    role_code: roleCode,
    role_name: roleCode,
    subject_type: roleCode === 'R04' ? 'PERSONAL' : roleCode === 'R05' ? 'ENTERPRISE' : 'STAFF',
    portal: roleCode === 'R04' ? 'personal' : roleCode === 'R05' ? 'enterprise' : 'staff',
    display_name: roleCode,
    staff_id: null,
    user_id: roleCode === 'R04' ? 'U01' : null,
    enterprise_id: roleCode === 'R05' ? 'E01' : null,
    permissions: [{
      permission_code: 'NOTIFICATION_VIEW',
      permission_name: '查看本人通知',
      module_code: 'R',
      action_code: 'VIEW',
      data_scope: 'SELF',
    }],
  }
}

const groups: MenuGroup[] = [{
  group: '消息中心',
  items: [{
    key: 'notifications',
    label: '我的通知',
    path: '/notifications',
    permission_code: 'NOTIFICATION_VIEW',
    data_scope: 'SELF',
    implemented: true,
    action_permissions: [],
  }],
}]

beforeEach(() => {
  setActivePinia(createPinia())
  vi.stubGlobal('sessionStorage', new MemoryStorage())
})

describe('authentication store', () => {
  it.each(roles)('loads %s identity, permissions and navigation', async (roleCode) => {
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input)
      const body = path.endsWith('/api/auth/login')
        ? { access_token: `token-${roleCode}`, token_type: 'bearer', expires_at: '2026-11-30T12:30:00Z' }
        : path.endsWith('/api/auth/me')
          ? account(roleCode)
          : { groups }
      return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }))
    const auth = useAuthStore()
    await auth.login(roleCode.toLowerCase(), 'secret')
    expect(auth.user?.role_code).toBe(roleCode)
    expect(auth.loaded).toBe(true)
    expect(auth.hasPermission('NOTIFICATION_VIEW')).toBe(true)
    expect(auth.hasPermission('ROLE_GRANT')).toBe(false)
    expect(auth.moduleFor('notifications')?.path).toBe('/notifications')
    expect(sessionStorage.getItem('ev_access_token')).toBe(`token-${roleCode}`)
  })

  it('clears a rejected session', async () => {
    sessionStorage.setItem('ev_access_token', 'expired')
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ detail: '登录已失效' }), { status: 401 })))
    const auth = useAuthStore()
    await expect(auth.loadSession()).rejects.toThrow('登录已失效')
    expect(auth.token).toBeNull()
    expect(auth.user).toBeNull()
    expect(sessionStorage.getItem('ev_access_token')).toBeNull()
  })
})
