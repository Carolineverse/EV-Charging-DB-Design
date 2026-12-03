<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { request } from '../api'
import { displayCell } from '../status'
import { walletTime } from '../wallet'

type Detail = {
  pile: Record<string, string | null>
  guns: {gun_id: string; status: string; max_output_power_kw: number}[]
  history: {history_id: string; gun_id: string | null; old_status: string | null; new_status: string; changed_at: string; change_reason: string}[]
  asset_cases: {asset_case_id: string; case_type: string; gun_id: string | null; status: string; submitted_at: string; reviewed_at: string | null}[]
  page: number
  total: number
}
const route = useRoute()
const detail = ref<Detail>()
const busy = ref(false)
const error = ref('')
const statusLabel = (status?: string | null) => status ? displayCell(status, 'status') : '—'
const caseLabels: Record<string, string> = { ACCEPTANCE: '验收', UPGRADE: '升级', MIGRATE: '迁移', RETIRE: '退役' }
const caseStates: Record<string, string> = { SUBMITTED: '待审批', APPROVED: '已批准', REJECTED: '已驳回', COMPLETED: '已完成' }

async function load(page = 1) {
  if (busy.value) return
  error.value = ''
  busy.value = true
  try {
    detail.value = await request<Detail>(`/api/devices/${encodeURIComponent(String(route.params.id))}?page=${page}`)
  } catch (reason) {
    detail.value = undefined
    error.value = reason instanceof Error ? reason.message : '设备档案加载失败'
  } finally {
    busy.value = false
  }
}
onMounted(() => load())
</script>

<template>
  <div class="device-detail" v-loading="busy">
    <header class="panel-heading">
      <h1>{{ detail?.pile.pile_id || '设备档案' }}</h1>
      <router-link :to="`/${route.params.portal}/devices`" class="text-link">返回设备列表</router-link>
    </header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-button v-if="error" @click="load()">重试</el-button>
    <template v-if="detail">
      <section class="panel">
        <h2>充电桩</h2>
        <el-descriptions :column="2" border>
          <el-descriptions-item label="场站">{{ detail.pile.station_name }}</el-descriptions-item>
          <el-descriptions-item label="状态">{{ statusLabel(detail.pile.status) }}</el-descriptions-item>
          <el-descriptions-item label="型号">{{ detail.pile.device_model }}</el-descriptions-item>
          <el-descriptions-item label="额定功率">{{ detail.pile.rated_power_kw }} kW</el-descriptions-item>
          <el-descriptions-item label="投运日期">{{ detail.pile.commissioned_date }}</el-descriptions-item>
          <el-descriptions-item label="质保到期">{{ detail.pile.warranty_end_date }}</el-descriptions-item>
          <el-descriptions-item label="通信协议">{{ detail.pile.communication_protocol }}</el-descriptions-item>
          <el-descriptions-item label="最近心跳">{{ walletTime(detail.pile.last_heartbeat_at) }}</el-descriptions-item>
        </el-descriptions>
      </section>
      <section class="panel">
        <h2>所属充电枪</h2>
        <el-table :data="detail.guns" row-key="gun_id" empty-text="暂无充电枪">
          <el-table-column prop="gun_id" label="枪号" />
          <el-table-column label="当前状态"><template #default="{row}">{{ statusLabel(row.status) }}</template></el-table-column>
          <el-table-column prop="max_output_power_kw" label="最大输出（kW）" />
        </el-table>
      </section>
      <section class="panel">
        <h2>近期资产事项</h2>
        <el-table :data="detail.asset_cases" row-key="asset_case_id" empty-text="暂无资产事项">
          <el-table-column prop="asset_case_id" label="事项编号" min-width="100" />
          <el-table-column label="类型" min-width="90"><template #default="{row}">{{ caseLabels[row.case_type] }}</template></el-table-column>
          <el-table-column label="设备" min-width="135"><template #default="{row}">{{ row.gun_id || detail.pile.pile_id }}</template></el-table-column>
          <el-table-column label="状态" min-width="100"><template #default="{row}"><el-tag :type="row.status === 'COMPLETED' ? 'success' : row.status === 'REJECTED' ? 'danger' : row.status === 'SUBMITTED' ? 'warning' : 'info'">{{ caseStates[row.status] }}</el-tag></template></el-table-column>
          <el-table-column label="申请时间" min-width="175"><template #default="{row}">{{ walletTime(row.submitted_at) }}</template></el-table-column>
          <el-table-column label="审批时间" min-width="175"><template #default="{row}">{{ walletTime(row.reviewed_at) }}</template></el-table-column>
        </el-table>
      </section>
      <section class="panel">
        <h2>状态变更记录</h2>
        <el-table :data="detail.history" row-key="history_id" empty-text="暂无状态变更记录">
          <el-table-column label="设备" min-width="135"><template #default="{row}">{{ row.gun_id || detail.pile.pile_id }}</template></el-table-column>
          <el-table-column label="变更时间" min-width="170"><template #default="{row}">{{ walletTime(row.changed_at) }}</template></el-table-column>
          <el-table-column label="状态变化" min-width="130"><template #default="{row}">{{ statusLabel(row.old_status) }} → {{ statusLabel(row.new_status) }}</template></el-table-column>
          <el-table-column prop="change_reason" label="原因" min-width="180" />
        </el-table>
        <el-pagination v-if="detail.total > 20" layout="prev, pager, next" :total="detail.total" :page-size="20"
          :current-page="detail.page" :disabled="busy" @current-change="load" />
      </section>
    </template>
  </div>
</template>

<style scoped>
.device-detail { display: grid; gap: 18px; min-width: 0; }
.device-detail .panel { border: 1px solid #b9cdd2; border-radius: 8px; min-width: 0; }
h2 { font-size: 17px; margin: 0 0 14px; }
</style>
