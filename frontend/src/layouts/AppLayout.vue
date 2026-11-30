<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { portalConfig } from '../portal'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const config = computed(() => auth.user ? portalConfig[auth.user.role_code] : null)
const pageTitle = computed(() => route.meta.title ?? auth.moduleFor(String(route.params.key ?? ''))?.label ?? '工作台')

function logout() {
  auth.logout()
  router.replace('/login')
}
</script>

<template>
  <div v-if="auth.user && config" class="app-shell" :class="`portal-${auth.user.portal}`">
    <aside class="sidebar">
      <router-link :to="`/${auth.user.portal}`" class="brand">
        <span class="brand-mark">EV</span>
        <div><strong>充电运营</strong><small>EV CHARGING PLATFORM</small></div>
      </router-link>
      <div class="portal-label">{{ config.portalName }}</div>
      <el-menu :default-active="route.path" router class="navigation">
        <el-sub-menu v-for="group in auth.groups" :key="group.group" :index="group.group">
          <template #title>{{ group.group }}</template>
          <el-menu-item v-for="item in group.items" :key="item.key" :index="item.path" :route="item.path">
            <span>{{ item.label }}</span>
            <span v-if="!item.implemented" class="menu-dot" title="页面待开发" />
          </el-menu-item>
        </el-sub-menu>
      </el-menu>
      <div class="sidebar-foot">RBAC · 数据范围由服务端执行</div>
    </aside>
    <section class="workspace">
      <header class="topbar">
        <div>
          <p class="breadcrumb">{{ config.portalName }} / {{ pageTitle }}</p>
          <h2>{{ pageTitle }}</h2>
        </div>
        <div class="account-area">
          <el-tag effect="plain" type="success">30 分钟会话</el-tag>
          <div class="account-copy"><strong>{{ auth.user.display_name }}</strong><span>{{ auth.user.role_name }} · {{ auth.user.role_code }}</span></div>
          <el-button plain @click="logout">退出</el-button>
        </div>
      </header>
      <main class="page-content"><router-view :key="route.path" /></main>
    </section>
  </div>
</template>
