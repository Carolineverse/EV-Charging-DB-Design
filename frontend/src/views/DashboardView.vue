<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { portalConfig } from '../portal'

const auth = useAuthStore()
const route = useRoute()
const config = computed(() => auth.user ? portalConfig[auth.user.role_code] : null)
const scopes = computed(() => [...new Set(auth.user?.permissions.map((item) => item.data_scope) ?? [])])
const ready = computed(() => auth.items.filter((item) => item.implemented && !item.path.endsWith('/dashboard')))
const pending = computed(() => auth.items.filter((item) => !item.implemented))
const scopeNames: Record<string, string> = { ALL: '全部授权数据', ASSIGNED: '有效分配范围', SELF: '本人数据', ENTERPRISE: '本企业数据', PUBLIC: '公共数据' }
</script>

<template>
  <div v-if="auth.user && config" class="dashboard">
    <section class="welcome-card">
      <div>
        <p class="eyebrow">{{ config.eyebrow }}</p>
        <h1>{{ route.meta.accountHome ? '账号工作区' : config.title }}</h1>
        <p>{{ config.description }}</p>
      </div>
      <div class="role-seal"><span>{{ auth.user.role_code }}</span><strong>{{ auth.user.role_name }}</strong></div>
    </section>

    <section class="metric-grid">
      <article><span>当前有效权限</span><strong>{{ auth.user.permissions.length }}</strong><small>直接读取数据库角色授权</small></article>
      <article><span>数据范围</span><strong class="scope-value">{{ scopes.map((scope) => scopeNames[scope]).join(' · ') }}</strong><small>由 FastAPI 与 SQL 共同约束</small></article>
      <article><span>已接入页面</span><strong>{{ ready.length + 1 }}</strong><small>工作台及真实只读业务页面</small></article>
      <article><span>待开发模块</span><strong>{{ pending.length }}</strong><small>仅显示入口，不提供伪操作</small></article>
    </section>

    <div class="dashboard-columns">
      <section class="panel">
        <div class="panel-heading"><div><p class="eyebrow">QUICK ACCESS</p><h3>可用功能</h3></div></div>
        <div class="quick-links">
          <router-link v-for="item in ready" :key="item.key" :to="item.path" class="quick-link">
            <div><strong>{{ item.label }}</strong><span>{{ scopeNames[item.data_scope] }}</span></div><b>→</b>
          </router-link>
        </div>
      </section>
      <section class="panel">
        <div class="panel-heading"><div><p class="eyebrow">ACCESS PROFILE</p><h3>我的权限概况</h3></div><el-tag type="success" effect="plain">{{ auth.user.portal }}</el-tag></div>
        <div class="permission-cloud">
          <span v-for="permission in auth.user.permissions" :key="permission.permission_code" :title="permission.permission_code">
            {{ permission.permission_name }}<small>{{ permission.data_scope }}</small>
          </span>
        </div>
      </section>
    </div>

    <section v-if="pending.length" class="panel pending-panel">
      <div class="panel-heading"><div><p class="eyebrow">ROADMAP</p><h3>已授权、待接入的业务模块</h3></div><span class="muted">不会发送业务请求</span></div>
      <div class="module-list">
        <router-link v-for="item in pending" :key="item.key" :to="item.path">
          <span>{{ item.label }}</span><small>{{ item.permission_code }}</small><el-tag size="small" effect="plain">待开发</el-tag>
        </router-link>
      </div>
    </section>
  </div>
</template>
