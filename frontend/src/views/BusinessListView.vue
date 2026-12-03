<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { request } from '../api'
import type { Page } from '../types'
import { useAuthStore } from '../stores/auth'
import { displayCell, settlementStatus } from '../status'
import { ElMessageBox } from 'element-plus'
import { useRouter } from 'vue-router'
import { portalBase } from '../access'

const props = defineProps<{ kind: 'devices' | 'fleetOrders' | 'monthlyBills' | 'orders' | 'alarms' | 'settlements' | 'cards' | 'workorders' }>()
const auth = useAuthStore()
const router = useRouter()
const cardNumber = ref('')
const saving = ref(false)
const dispatchAlarm=ref('')
const candidates=ref<{staff_id:string;staff_name:string}[]>([])
const engineer=ref('')
const success = ref('')
type Cell = string | number | null
type Column = { key: string; label: string; values?: Record<string, string> }

const equipmentStates = { UNKNOWN: '未知', IDLE: '空闲', OCCUPIED: '占用', FAULT: '故障', OFFLINE: '离线', RETIRED: '已退役' }
const lists: Record<typeof props.kind, { endpoint: string; columns: Column[] }> = {
  cards: {
    endpoint: '/api/enterprise/cards',
    columns: [
      { key: 'card_no', label: '卡号' }, { key: 'enterprise_card_id', label: '企业卡编号' },
      { key: 'status', label: '状态', values: { ACTIVE: '有效', CANCELLED: '已注销' } },
      { key: 'issued_at', label: '开卡时间' },
    ],
  },
  workorders: {
    endpoint: '/api/workorders',
    columns: [
      { key: 'work_order_id', label: '工单编号' }, { key: 'alarm_name', label: '故障内容' },
      { key: 'pile_id', label: '充电桩' }, { key: 'assigned_at', label: '派单时间' },
      { key: 'accept_deadline', label: '响应截止' },
      { key: 'status', label: '状态', values: { PENDING_ACCEPT: '待接单', PENDING_ARRIVAL: '待到场', PROCESSING: '处理中', PENDING_REVIEW: '待复核', COMPLETED: '已完成', TERMINATED: '已终止' } },
    ],
  },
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
      { key: 'settlement_state', label: '账单状态', values: { PAID: '已核销结清', CONFIRMED: '已确认', GENERATED: '已生成' } },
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
  return column.values?.[String(value)] ?? displayCell(value, column.key)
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

async function createCard() {
  if (saving.value || !/^[A-Za-z0-9_-]{1,40}$/.test(cardNumber.value.trim())) {
    error.value = '卡号须为 1–40 位字母、数字、下划线或连字符'
    return
  }
  try { await ElMessageBox.confirm(`将为本企业开通卡号 ${cardNumber.value.trim()}，请确认卡号正确。`, '确认开卡', { confirmButtonText: '确认开通', cancelButtonText: '取消' }) }
  catch { return }
  saving.value = true
  error.value = ''
  success.value = ''
  try {
    await request('/api/enterprise/cards', { method: 'POST', body: JSON.stringify({ card_no: cardNumber.value.trim() }) })
    cardNumber.value = ''
    success.value = '企业卡已开通'
    await load()
  } catch (reason) { error.value = reason instanceof Error ? reason.message : '开卡失败' }
  finally { saving.value = false }
}

async function acceptOrder(id: string) {
  if (saving.value) return
  try { await ElMessageBox.confirm(`确认接收工单 ${id}？接单后进入待到场状态。`, '确认接单', { confirmButtonText: '确认接单', cancelButtonText: '取消' }) }
  catch { return }
  saving.value = true
  error.value = ''
  try {
    await request(`/api/workorders/${id}/accept`, { method: 'POST' })
    success.value = '接单成功，请按工单要求前往场站'
    await load(result.value.page)
  } catch (reason) { error.value = reason instanceof Error ? reason.message : '接单失败' }
  finally { saving.value = false }
}

async function confirmBill(row: Record<string, Cell>) {
  if (saving.value) return
  const id = String(row.enterprise_settlement_id)
  try { await ElMessageBox.confirm(`账单 ${id}，账期 ${row.billing_period_start}，金额 ${row.total_amount} 元。请先核对账单，确认后将记录确认时间。`, '确认企业月结账单', { confirmButtonText: '确认账单', cancelButtonText: '继续核对' }) }
  catch { return }
  saving.value = true
  error.value = ''
  try {
    await request(`/api/enterprise/monthly-bills/${encodeURIComponent(id)}/confirm`, { method: 'POST' })
    success.value = '账单已确认'
    await load(result.value.page)
  } catch (reason) { error.value = reason instanceof Error ? reason.message : '确认失败' }
  finally { saving.value = false }
}
async function prepareDispatch(id:string){
  error.value=''
  try{candidates.value=(await request<{items:typeof candidates.value}>(`/api/alarms/${id}/dispatch-candidates`)).items;dispatchAlarm.value=id;engineer.value=''}catch(e){error.value=e instanceof Error?e.message:'无法读取可派工程师'}
}
async function dispatch(){
  if(!engineer.value || saving.value)return
  try{await ElMessageBox.confirm('确认向选定工程师派发此告警？系统会再次核验在岗、可接单和场站分配。','首次派单',{confirmButtonText:'确认派单',cancelButtonText:'取消'})}catch{return}
  saving.value=true;error.value=''
  try{const response=await request<{work_order_id:string}>(`/api/alarms/${dispatchAlarm.value}/dispatch`,{method:'POST',body:JSON.stringify({engineer_staff_id:engineer.value})});await router.push(`/admin/workorders/${response.work_order_id}`)}catch(e){error.value=e instanceof Error?e.message:'派单失败'}finally{saving.value=false}
}
async function showOrder(id: string) {
  await router.push(`/${portalBase(auth.user!.role_code)}/orders/${id}`)
}
</script>

<template>
  <section class="panel">
    <div v-if="kind==='settlements' && auth.hasPermission('SETTLEMENT_GENERATE')" class="filter-bar"><el-button type="primary" @click="router.push('/service/settlement-preview')">结算生成预览</el-button></div>
    <form v-if="kind === 'cards' && auth.hasPermission('ENTERPRISE_CARD_MANAGE')" class="filter-bar" @submit.prevent="createCard">
      <el-input v-model="cardNumber" placeholder="输入新企业卡号" maxlength="40" class="keyword-input" />
      <el-button type="primary" native-type="submit" :loading="saving">开通企业卡</el-button>
    </form>
    <el-alert v-if="success" :title="success" type="success" closable @close="success = ''" />
    <form v-if="kind === 'devices'" class="filter-bar" @submit.prevent="search">
      <el-input v-model="keyword" clearable placeholder="场站名称、场站编号、桩号或枪号" maxlength="100" class="keyword-input" />
      <el-button type="primary" native-type="submit" :disabled="loading">查询</el-button>
    </form>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <section v-if="kind==='alarms' && dispatchAlarm" class="panel"><h3>告警 {{ dispatchAlarm }} · 首次派单</h3><p>仅显示在岗、可接单且有该场站有效分配的工程师。</p><el-select v-model="engineer" placeholder="选择工程师"><el-option v-for="item in candidates" :key="item.staff_id" :label="item.staff_name" :value="item.staff_id"/></el-select><el-button type="primary" :disabled="!engineer || saving" @click="dispatch">确认派单</el-button><el-button @click="dispatchAlarm=''">取消</el-button><el-empty v-if="!candidates.length" description="当前没有符合条件的工程师，请核对值班和场站分配"/></section>
    <el-table v-loading="loading" :data="result.items" class="data-table" :empty-text="error ? '数据暂不可用' : '当前范围内暂无记录'">
      <el-table-column v-for="column in config.columns" :key="column.key" :label="column.label" min-width="130" show-overflow-tooltip>
        <template #default="{ row }"><el-tag v-if="kind==='settlements' && column.key==='status'" :type="settlementStatus(row.status).type" effect="light">{{settlementStatus(row.status).label}}</el-tag><template v-else>{{ format(row[column.key], column) }}</template></template>
      </el-table-column>
      <el-table-column v-if="kind === 'devices'" label="操作" width="105">
        <template #default="{ row }"><router-link :to="`/${portalBase(auth.user!.role_code)}/devices/${encodeURIComponent(String(row.pile_id))}`" class="text-link">查看档案</router-link></template>
      </el-table-column>
      <el-table-column v-if="kind === 'workorders'" label="操作" width="120">
        <template #default="{ row }"><router-link :to="`/${portalBase(auth.user!.role_code)}/workorders/${row.work_order_id}`" class="text-link">查看详情</router-link></template>
      </el-table-column>
      <el-table-column v-if="kind==='settlements'" label="操作" width="145"><template #default="{row}"><el-button type="primary" plain size="small" @click="router.push(`/${portalBase(auth.user!.role_code)}/settlements/${row.settlement_id}`)">核对明细</el-button></template></el-table-column>
      <el-table-column v-if="kind==='alarms' && auth.hasPermission('WORKORDER_DISPATCH')" label="派单" width="120"><template #default="{row}"><el-button link type="primary" @click="prepareDispatch(String(row.alarm_id))">首次派单</el-button></template></el-table-column>
      <el-table-column v-if="kind === 'orders'" label="账单" width="120"><template #default="{ row }"><el-button link type="primary" @click="showOrder(String(row.order_id))">费用明细</el-button></template></el-table-column>
      <el-table-column v-if="kind === 'monthlyBills'" label="详情" width="110"><template #default="{row}"><el-button link type="primary" @click="router.push(`/enterprise/monthly-bills/${encodeURIComponent(String(row.enterprise_settlement_id))}`)">核对明细</el-button></template></el-table-column>
      <el-table-column v-if="kind === 'monthlyBills' && auth.hasPermission('ENTERPRISE_BILL_CONFIRM')" label="操作" width="120">
        <template #default="{ row }"><el-button v-if="row.settlement_state === 'GENERATED'" type="primary" :loading="saving" @click="confirmBill(row)">确认账单</el-button></template>
      </el-table-column>
    </el-table>
    <el-pagination
      v-if="result.total" background layout="total, prev, pager, next"
      :disabled="loading" :total="result.total" :page-size="result.size" :current-page="result.page"
      @current-change="load"
    />
  </section>
</template>
