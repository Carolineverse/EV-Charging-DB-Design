import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { request } from '../api'
import { findModule, flattenNavigation } from '../access'
import type { Account, MenuGroup } from '../types'

interface TokenResponse {
  access_token: string
  token_type: string
  expires_at: string
}

export const useAuthStore = defineStore('auth', () => {
  const token = ref(sessionStorage.getItem('ev_access_token'))
  const user = ref<Account | null>(null)
  const groups = ref<MenuGroup[]>([])
  const loaded = ref(false)
  const loading = ref(false)
  const items = computed(() => flattenNavigation(groups.value))

  function clear() {
    token.value = null
    user.value = null
    groups.value = []
    loaded.value = false
    sessionStorage.removeItem('ev_access_token')
  }

  async function loadSession() {
    const sessionToken = token.value
    if (!sessionToken) throw new Error('No access token')
    loading.value = true
    try {
      const [account, navigation] = await Promise.all([
        request<Account>('/api/auth/me'),
        request<{ groups: MenuGroup[] }>('/api/navigation'),
      ])
      if (token.value !== sessionToken) return
      user.value = account
      groups.value = navigation.groups
      loaded.value = true
    } catch (error) {
      if (token.value === sessionToken) clear()
      throw error
    } finally {
      loading.value = false
    }
  }

  async function login(username: string, password: string) {
    const response = await request<TokenResponse>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    })
    token.value = response.access_token
    sessionStorage.setItem('ev_access_token', response.access_token)
    await loadSession()
  }

  function hasPermission(code: string) {
    return user.value?.permissions.some((permission) => permission.permission_code === code) ?? false
  }

  function moduleFor(key: string) {
    return findModule(groups.value, key)
  }

  function logout() {
    clear()
  }

  return { token, user, groups, items, loaded, loading, login, loadSession, logout, hasPermission, moduleFor }
})
