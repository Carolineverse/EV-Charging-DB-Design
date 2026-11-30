<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { request } from '../api'
import type { Page } from '../types'

const props = defineProps<{ kind: 'devices' | 'fleetOrders' | 'monthlyBills' | 'orders' | 'alarms' | 'settlements' }>()
type Cell = string | number | null
type Column = { key: string; label: string; values?: Record<string, string> }

const equipmentStates = { UNKNOWN: '未知', IDLE: '空闲', OCCUPIED: '占用', FAULT: '故障', OFFLINE: '离线' }
const lists: Record<typeof props.kind, { endpoint: string; columns: Column[] }> = {
  devices: {
    endpoint: '/api/devices',
    columns: [
      { key: 'station_name', label: '场站' },
      { key: 'station_id', label: '场站编号' },
      { key: 'pile_id', label: '充电桩' },
      { key: 'pile_status', label: '桩状态', values: equipmentStates },
      { key: 'gun_id', label: '充电枪' },
      { key: 'gun_status', label: '枪状态', values: equipmentStates },
      { key: 'last_heartbeat_at', label: '最近心跳' },
      { key: 'gun_last_reported_at', label: '枪最近上报' },
    ],
  },
  fleetOrders: {
    endpoint: '/api/enterprise/fleet-orders',
    columns: [
      { key: 'order_id', label: '订单编号' },
      { key: 'gun_id', label: '充电枪' },
      { key: 'start_time', label: '开始时间' },
      { key: 'end_time', label: '结束时间' },
      { key: 'energy_kwh', label: '充电量（kWh）' },
      { key: 'status', label: '订单状态' },
    ],
  },
  monthlyBills: {
    endpoint: '/api/enterprise/monthly-bills',
    columns: [
      { key: 'enterprise_settlement_id', label: '账单编号' },
      { key: 'billing_period_start', label: '账期起始日' },
      { key: 'total_order_count', label: '订单数' },
      { key: 'total_energy_kwh', label: '总电量（kWh）' },
      { key: 'total_amount', label: '账单金额（元）' },
      { key: 'settlement_state', label: '账单状态', values: { PAID: '已付款', CONFIRMED: '已确认', GENERATED: '已生成' } },
    ],
  },
  orders: {
    endpoint: '/api/orders',
    columns: [
      { key: 'order_id', label: '订单编号' },
      { key: 'gun_id', label: '充电枪' },
      { key: 'created_at', label: '创建时间' },
      { key: 'status', label: '订单状态' },
    ],
  },
  alarms: {
    endpoint: '/api/alarms',
    columns: [
      { key: 'alarm_id', label: '告警编号' },
      { key: 'station_name', label: '场站' },
      { key: 'pile_id', label: '充电桩' },
      { key: 'gun_id', label: '充电枪' },
      { key: 'alarm_code', label: '告警代码' },
      { key: 'alarm_name', label: '告警名称' },
      { key: 'level_name', label: '告警等级' },
      { key: 'occurred_at', label: '发生时间' },
      { key: 'status', label: '状态', values: { PENDING: '待处理', PENDING_VERIFY: '待核验' } },
    ],
  },
  settlements: {
    endpoint: '/api/settlements',
    columns: [
      { key: 'settlement_id', label: '结算单编号' },
      { key: 'operator_name', label: '运营商' },
      { key: 'station_name', label: '场站' },
      { key: 'period_month', label: '账期' },
      { key: 'detail_count', label: '明细笔数' },
      { key: 'payable_amount', label: '应结金额（元）' },
      { key: 'status', label: '结算状态' },
    ],
  },
}

const config = lists[props.kind]
const keyword = ref('')
const appliedKeyword = ref('')
const result = ref<Page<Record<string, Cell>>>({ items: [], page: 1, size: 20, total: 0 })
const loading = ref(false)
const error = ref('')

function format(value: Cell | undefined, column: Column) {
  if (value == null) return '—'
  return column.values?.[String(value)] ?? String(value).replace(/^(\d{4}-\d{2}-\d{2})T/, '$1 ')
}

async function load(page = 1) {
  if (loading.value) return
  loading.value = true
  error.value = ''
  const query = new URLSearchParams({ page: String(page), size: String(result.value.size) })
  if (appliedKeyword.value) query.set('keyword', appliedKeyword.value)
  try {
    result.value = await request<Page<Record<string, Cell>>>(`${config.endpoint}?${query}`)
  } catch (reason) {
    result.value = { ...result.value, items: [], total: 0 }
    error.value = reason instanceof Error ? reason.message : '数据加载失败'
  } finally {
    loading.value = false
  }
}

function search() {
  if (loading.value) return
  appliedKeyword.value = keyword.value.trim()
  void load()
}

onMounted(() => load())
</script>

<template>
  <section class="panel">
    <form v-if="kind === 'devices'" class="filter-bar" @submit.prevent="search">
      <el-input v-model="keyword" clearable placeholder="场站名称、场站编号、桩号或枪号" maxlength="100" class="keyword-input" />
      <el-button type="primary" native-type="submit" :disabled="loading">查询</el-button>
    </form>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <el-table v-loading="loading" :data="result.items" class="data-table" :empty-text="error ? '数据暂不可用' : '当前范围内暂无记录'">
      <el-table-column v-for="column in config.columns" :key="column.key" :label="column.label" min-width="130" show-overflow-tooltip>
        <template #default="{ row }">{{ format(row[column.key], column) }}</template>
      </el-table-column>
    </el-table>
    <el-pagination
      v-if="result.total" background layout="total, prev, pager, next"
      :disabled="loading" :total="result.total" :page-size="result.size" :current-page="result.page"
      @current-change="load"
    />
  </section>
</template>
