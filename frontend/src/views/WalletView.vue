<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { request } from '../api'

type Wallet = {
  wallet_balance: string | null
  wallet_status: string | null
  wallet_updated_at: string | null
}

const wallet = ref<Wallet | null>(null)
const loading = ref(true)
const error = ref('')

onMounted(async () => {
  try {
    const result = await request<{ wallet: Wallet | null }>('/api/wallet')
    wallet.value = result.wallet
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '账户余额加载失败'
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <section v-loading="loading" class="panel" aria-label="钱包余额">
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <el-descriptions v-else-if="wallet && wallet.wallet_balance !== null" title="我的钱包" :column="1">
      <el-descriptions-item label="可见余额">¥{{ wallet.wallet_balance }}</el-descriptions-item>
      <el-descriptions-item label="钱包状态">{{ wallet.wallet_status }}</el-descriptions-item>
      <el-descriptions-item label="更新时间">{{ wallet.wallet_updated_at?.replace('T', ' ') ?? '—' }}</el-descriptions-item>
    </el-descriptions>
    <el-empty v-else-if="!loading" description="当前账号暂无钱包记录" />
  </section>
</template>
