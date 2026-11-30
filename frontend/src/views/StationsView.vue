<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { request } from '../api'
import type { Page, Station } from '../types'

const filters = reactive({ keyword: '', station_status: '' })
const result = ref<Page<Station>>({ items: [], page: 1, size: 20, total: 0 })
const loading = ref(false)
const error = ref('')
const pageTotals = computed(() => result.value.items.reduce((totals, station) => ({
  guns: totals.guns + station.gun_count,
  idle: totals.idle + station.idle_gun_count,
  fault: totals.fault + station.fault_gun_count,
}), { guns: 0, idle: 0, fault: 0 }))
const statusLabels = { OPERATING: '运营中', SUSPENDED: '暂停运营', CLOSED: '已关闭' }

async function load() {
  loading.value = true
  error.value = ''
  const params = new URLSearchParams({ page: String(result.value.page), size: String(result.value.size) })
  if (filters.keyword.trim()) params.set('keyword', filters.keyword.trim())
  if (filters.station_status) params.set('station_status', filters.station_status)
  try {
    result.value = await request<Page<Station>>(`/api/stations?${params}`)
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '场站数据加载失败'
  } finally {
    loading.value = false
  }
}

function search() {
  result.value.page = 1
  load()
}

function reset() {
  filters.keyword = ''
  filters.station_status = ''
  search()
}

function changePage(page: number) {
  result.value.page = page
  load()
}

onMounted(load)
</script>

<template>
  <div class="station-page">
    <section class="page-intro">
      <div><p class="eyebrow">CHARGING NETWORK</p><h1>场站与设备概览</h1><p>数据来自现有场站表与 v_A1StationDeviceOverview，查询范围由当前授权决定。</p></div>
      <el-tag size="large" effect="dark" type="success">只读查询</el-tag>
    </section>
    <section class="metric-grid compact">
      <article><span>可见场站</span><strong>{{ result.total }}</strong><small>符合当前数据范围</small></article>
      <article><span>本页充电枪</span><strong>{{ pageTotals.guns }}</strong><small>当前分页合计</small></article>
      <article><span>本页空闲枪</span><strong>{{ pageTotals.idle }}</strong><small>当前状态 IDLE</small></article>
      <article><span>本页故障枪</span><strong>{{ pageTotals.fault }}</strong><small>当前状态 FAULT</small></article>
    </section>
    <section class="panel">
      <div class="filter-bar">
        <el-input v-model="filters.keyword" clearable placeholder="搜索编号、名称或地址" class="keyword-input" @keyup.enter="search" />
        <el-select v-model="filters.station_status" clearable placeholder="全部状态" class="status-select">
          <el-option label="运营中" value="OPERATING" />
          <el-option label="暂停运营" value="SUSPENDED" />
          <el-option label="已关闭" value="CLOSED" />
        </el-select>
        <el-button type="primary" @click="search">查询</el-button>
        <el-button @click="reset">重置</el-button>
      </div>
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
      <el-table v-loading="loading" :data="result.items" class="data-table" empty-text="当前范围内没有场站">
        <el-table-column label="场站" min-width="210" fixed="left">
          <template #default="{ row }"><strong class="primary-cell">{{ row.station_name }}</strong><span class="secondary-cell">{{ row.station_id }}</span></template>
        </el-table-column>
        <el-table-column prop="operator_name" label="运营商" min-width="150" />
        <el-table-column prop="address" label="地址" min-width="220" show-overflow-tooltip />
        <el-table-column prop="business_hours" label="营业时间" min-width="130" />
        <el-table-column prop="pile_count" label="充电桩" width="90" align="right" />
        <el-table-column prop="gun_count" label="充电枪" width="90" align="right" />
        <el-table-column label="可用 / 故障" width="120" align="center">
          <template #default="{ row }"><span class="available-number">{{ row.idle_gun_count }}</span> / <span class="fault-number">{{ row.fault_gun_count }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="110" align="center">
          <template #default="{ row }"><el-tag :type="row.status === 'OPERATING' ? 'success' : row.status === 'SUSPENDED' ? 'warning' : 'info'" effect="light">{{ statusLabels[row.status as Station['status']] }}</el-tag></template>
        </el-table-column>
      </el-table>
      <el-pagination background layout="total, prev, pager, next" :total="result.total" :page-size="result.size" :current-page="result.page" @current-change="changePage" />
    </section>
  </div>
</template>
