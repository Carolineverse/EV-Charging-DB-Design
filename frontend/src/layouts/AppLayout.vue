<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { portalConfig } from '../portal'
import { portalBase } from '../access'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const config = computed(() => auth.user ? portalConfig[auth.user.role_code] : null)
const pageTitle = computed(() => route.meta.title ?? auth.moduleFor(String(route.params.key ?? ''))?.label ?? '工作台')
const menuSearch = computed(() => {
  const groups = auth.groups.map(group => ({
    ...group, items: group.items.filter(item => item.implemented),
  })).filter(group => group.items.length)
  if (auth.user?.role_code !== 'R04') return groups

  const sections = [
    { group: '充电服务', keys: ['personal-dashboard', 'public-stations', 'charging-start', 'charging-progress', 'orders'] },
    { group: '我的账户', keys: ['vehicles', 'fleet-invitations-self', 'coupons-self', 'wallet', 'personal-invoice-apply'] },
    { group: '服务支持', keys: ['feedback-self', 'notifications'] },
  ]
  const items = groups.flatMap(group => group.items)
  const arranged = sections.map(section => ({
    group: section.group,
    items: section.keys.flatMap(key => items.filter(item => item.key === key)),
  })).filter(group => group.items.length)
  const assigned = new Set(sections.flatMap(section => section.keys))
  return [...arranged, ...groups.map(group => ({
    ...group, items: group.items.filter(item => !assigned.has(item.key)),
  })).filter(group => group.items.length)]
})

function logout() {
  auth.logout()
  router.replace('/login')
}
</script>

<template>
  <div v-if="auth.user && config" class="app-shell" :class="`portal-${auth.user.portal}`">
    <aside class="sidebar">
      <router-link :to="`/${portalBase(auth.user.role_code)}`" class="brand">
        <span class="brand-mark">EV</span>
        <div><strong>青禾充电</strong><small>QINGHE ENERGY</small></div>
      </router-link>
      <div class="portal-label">{{ config.portalName }}</div>
      <el-menu :default-active="route.path" :default-openeds="menuSearch.map(group => group.group)" router class="navigation">
        <el-sub-menu v-for="group in menuSearch" :key="group.group" :index="group.group">
          <template #title>{{ group.group }}</template>
          <el-menu-item v-for="item in group.items" :key="item.key" :index="item.path" :route="item.path">
            <span>{{ item.label }}</span>
            <span v-if="!item.implemented" class="menu-dot" title="页面待开发" />
          </el-menu-item>
        </el-sub-menu>
      </el-menu>
      <div class="sidebar-foot">{{ auth.user.role_name }}<br />{{ config.portalName }}</div>
    </aside>
    <section class="workspace">
      <header class="topbar">
        <div>
          <p class="breadcrumb">{{ config.portalName }} / {{ pageTitle }}</p>
          <h2>{{ pageTitle }}</h2>
        </div>
        <div class="account-area">
          <router-link :to="`/${portalBase(auth.user.role_code)}/notifications`" class="text-link">消息中心</router-link>
          <div class="account-copy"><strong>{{ auth.user.display_name }}</strong><span>{{ auth.user.role_name }} · {{ auth.user.role_code }}</span></div>
          <el-button plain @click="logout">退出</el-button>
        </div>
      </header>
      <main class="page-content"><router-view :key="route.path" /></main>
    </section>
  </div>
</template>
