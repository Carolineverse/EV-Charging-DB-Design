<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { request } from '../api'
import type { Notification, Page } from '../types'

const result = ref<Page<Notification>>({ items: [], page: 1, size: 20, total: 0 })
const loading = ref(false)
const error = ref('')
const statusLabels = { PENDING: '待发送', SENT: '已发送', FAILED: '发送失败' }

function formatTime(value: string | null) {
  if (!value) return '—'
  return new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value))
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    result.value = await request<Page<Notification>>(`/api/notifications?page=${result.value.page}&size=${result.value.size}`)
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '通知加载失败'
  } finally {
    loading.value = false
  }
}

function changePage(page: number) {
  result.value.page = page
  load()
}

onMounted(load)
</script>

<template>
  <div>
    <section class="page-intro">
      <div><p class="eyebrow">NOTIFICATIONS</p><h1>我的通知</h1><p>仅查询接收账号为当前登录账号的通知，不接受客户端指定其他账号。</p></div>
      <el-tag size="large" effect="plain">SELF</el-tag>
    </section>
    <section class="panel">
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
      <el-table v-loading="loading" :data="result.items" class="data-table" empty-text="暂无通知">
        <el-table-column prop="notification_id" label="编号" width="90" />
        <el-table-column label="事件" min-width="190">
          <template #default="{ row }"><strong class="primary-cell">{{ row.event_code }}</strong><span class="secondary-cell">{{ row.business_type }} · {{ row.business_id }}</span></template>
        </el-table-column>
        <el-table-column prop="content" label="通知内容" min-width="300" show-overflow-tooltip />
        <el-table-column label="发送状态" width="110" align="center">
          <template #default="{ row }"><el-tag :type="row.delivery_status === 'SENT' ? 'success' : row.delivery_status === 'FAILED' ? 'danger' : 'warning'">{{ statusLabels[row.delivery_status as Notification['delivery_status']] }}</el-tag></template>
        </el-table-column>
        <el-table-column label="发送时间" min-width="175"><template #default="{ row }">{{ formatTime(row.sent_at) }}</template></el-table-column>
        <el-table-column label="创建时间" min-width="175"><template #default="{ row }">{{ formatTime(row.created_at) }}</template></el-table-column>
      </el-table>
      <el-pagination background layout="total, prev, pager, next" :total="result.total" :page-size="result.size" :current-page="result.page" @current-change="changePage" />
    </section>
  </div>
</template>
