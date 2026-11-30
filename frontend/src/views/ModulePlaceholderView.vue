<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { useAuthStore } from '../stores/auth'

const route = useRoute()
const auth = useAuthStore()
const module = computed(() => auth.moduleFor(String(route.params.key)))
const permission = computed(() => auth.user?.permissions.find((item) => item.permission_code === module.value?.permission_code))
const actions = computed(() => module.value?.action_permissions.map((code) => ({
  code,
  name: auth.user?.permissions.find((item) => item.permission_code === code)?.permission_name ?? code,
})) ?? [])
</script>

<template>
  <div v-if="module" class="module-page">
    <section class="page-intro">
      <div><p class="eyebrow">{{ module.permission_code }}</p><h1>{{ module.label }}</h1><p>该入口由当前角色的真实授权生成，业务查询与操作接口将在对应阶段接入。</p></div>
      <el-tag size="large" effect="plain" type="warning">待开发</el-tag>
    </section>
    <section class="module-status panel">
      <div class="status-illustration"><span>RBAC</span></div>
      <div class="status-copy">
        <h2>权限边界已就绪，业务页面尚未实现</h2>
        <p>当前页面不会发送业务请求，也不会展示模拟数据或可点击的伪操作按钮。</p>
        <dl>
          <div><dt>页面权限</dt><dd>{{ permission?.permission_name }} <code>{{ module.permission_code }}</code></dd></div>
          <div><dt>数据范围</dt><dd><el-tag effect="plain">{{ module.data_scope }}</el-tag></dd></div>
          <div><dt>当前账号</dt><dd>{{ auth.user?.display_name }} · {{ auth.user?.role_code }}</dd></div>
        </dl>
      </div>
    </section>
    <section v-if="actions.length" class="panel action-panel">
      <div class="panel-heading"><div><p class="eyebrow">BUTTON PERMISSIONS</p><h3>已识别操作授权</h3></div><span class="muted">按钮随业务 API 一并实现</span></div>
      <div class="action-list"><div v-for="action in actions" :key="action.code"><span>{{ action.name }}</span><code>{{ action.code }}</code><el-tag size="small" type="info">未接入</el-tag></div></div>
    </section>
    <el-button type="primary" plain @click="$router.push('/dashboard')">返回工作台</el-button>
  </div>
</template>
