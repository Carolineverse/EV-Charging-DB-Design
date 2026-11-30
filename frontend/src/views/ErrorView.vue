<script setup lang="ts">
defineProps<{ status: 403 | 404 }>()
</script>
<template>
  <main class="error-page">
    <p>{{ status }}</p><h1>{{ status === 403 ? '你暂时无权访问此页面' : '页面不存在' }}</h1>
    <span>{{ status === 403 ? '请使用当前角色已授权的功能。' : '请检查地址，或返回首页继续操作。' }}</span>
    <router-link to="/" class="error-home">返回首页</router-link>
  </main>
</template>
