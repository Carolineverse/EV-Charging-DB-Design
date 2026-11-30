<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const form = reactive({ username: '', password: '' })
const submitting = ref(false)
const error = ref('')

async function submit() {
  error.value = ''
  if (!form.username.trim() || !form.password) {
    error.value = '请输入用户名和密码'
    return
  }
  submitting.value = true
  try {
    await auth.login(form.username.trim(), form.password)
    const redirect = typeof route.query.redirect === 'string' && route.query.redirect.startsWith('/') && !route.query.redirect.startsWith('//')
      ? route.query.redirect
      : '/'
    await router.replace(redirect)
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '登录失败，请稍后重试'
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <main class="login-page">
    <section class="login-hero">
      <div class="hero-brand"><span class="brand-mark">EV</span> 青禾充电 · 运营服务平台</div>
      <div class="hero-copy">
        <p class="eyebrow">QINGHE ENERGY</p>
        <h1>让充电网络<br />清晰、可靠地运转。</h1>
        <p>连接场站、车队和每一位车主。<br />从日常充电到运营管理，让每一程顺畅出发。</p>
      </div>
    </section>
    <section class="login-panel">
      <div class="login-card">
        <p class="eyebrow">WELCOME BACK</p>
        <h2>登录工作台</h2>
        <p class="muted">系统将自动识别角色与可用数据范围</p>
        <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon class="login-error" />
        <form @submit.prevent="submit">
          <label for="username">用户名</label>
          <el-input id="username" v-model="form.username" size="large" maxlength="50" autocomplete="username" placeholder="请输入账号" />
          <label for="password">密码</label>
          <el-input id="password" v-model="form.password" size="large" type="password" maxlength="256" autocomplete="current-password" show-password placeholder="请输入密码" />
          <el-button type="primary" size="large" native-type="submit" :loading="submitting" class="login-submit">登录</el-button>
        </form>
        <p class="login-note">使用你的平台账号登录。连续登录失败可能导致账号暂时不可用。</p>
      </div>
    </section>
  </main>
</template>
