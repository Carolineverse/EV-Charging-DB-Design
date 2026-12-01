<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { request } from '../api'
import type { Page, Station } from '../types'
import { useAuthStore } from '../stores/auth'
import { displayCell } from '../status'

const auth = useAuthStore()
const detail = ref<{ station: Record<string, string>; guns: { gun_id: string; label:string; remote_start_available:boolean; pile_id: string; gun_type: string; max_output_power_kw: string; status: string }[] } | null>(null)
const detailLoading = ref(false)
async function openDetail(stationId: string) {
  if (detailLoading.value) return
  detailLoading.value = true
  error.value = ''
  try { detail.value = await request(`/api/stations/${encodeURIComponent(stationId)}`) }
  catch (reason) { error.value = reason instanceof Error ? reason.message : '详情加载失败' }
  finally { detailLoading.value = false }
}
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
      <div><p class="eyebrow">CHARGING NETWORK</p><h1>{{ auth.user?.portal === 'personal' ? '找充电站' : '场站与设备概览' }}</h1><p>查看营业时间、空闲枪位和场站设施。</p></div>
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
      <div v-if="auth.user?.portal === 'personal'" class="station-cards" v-loading="loading">
        <article v-for="station in result.items" :key="station.station_id" class="station-card">
          <div class="station-card-top"><span class="station-pictogram">EV</span><el-tag type="success">{{ station.idle_gun_count }} 把空闲</el-tag></div>
          <h3>{{ station.station_name }}</h3><p>{{ station.address }}</p>
          <div class="station-card-info"><span>{{ station.business_hours }}</span><span>{{ station.gun_count }} 把充电枪</span></div>
          <el-button @click="openDetail(station.station_id)" :loading="detailLoading">查看场站</el-button>
        </article>
        <el-empty v-if="!loading && !result.items.length" description="当前没有匹配的充电站" />
      </div>
      <el-table v-else v-loading="loading" :data="result.items" class="data-table" empty-text="当前范围内没有场站">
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
        <el-table-column label="详情" width="110"><template #default="{ row }"><el-button link type="primary" @click="openDetail(row.station_id)">查看场站</el-button></template></el-table-column>
      </el-table>
      <el-pagination background layout="total, prev, pager, next" :total="result.total" :page-size="result.size" :current-page="result.page" @current-change="changePage" />
    </section>
    <section v-if="detail" class="panel station-detail">
      <div class="panel-heading"><h3>{{ detail.station.station_name }}</h3><el-button @click="detail = null">收起详情</el-button></div>
      <p>{{ detail.station.address }} · {{ detail.station.business_hours }}</p><p class="muted">停车费用 {{ detail.station.parking_fee_standard }}</p>
      <el-table :data="detail.guns" empty-text="该场站暂未配置充电枪">
        <el-table-column prop="label" label="充电枪" /><el-table-column prop="pile_id" label="充电桩" />
        <el-table-column prop="gun_type" label="类型"><template #default="{ row }">{{ displayCell(row.gun_type, 'gun_type') }}</template></el-table-column><el-table-column prop="max_output_power_kw" label="最大功率 / kW" />
        <el-table-column prop="status" label="当前状态"><template #default="{ row }">{{ displayCell(row.status, 'status') }}</template></el-table-column>
        <el-table-column v-if="auth.hasPermission('CHARGING_START')" label="充电" width="140">
          <template #default="{ row }"><router-link v-if="row.remote_start_available && row.status === 'IDLE'" :to="{ path:'/driver/charging/start', query:{ gun:row.gun_id } }" class="text-link">选择并充电</router-link><span v-else class="muted">{{ row.remote_start_available ? '暂不可用' : '暂未开放远程启动' }}</span></template>
        </el-table-column>
      </el-table>
    </section>
  </div>
</template>
