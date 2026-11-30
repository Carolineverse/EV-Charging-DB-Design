<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import { request } from '../api'
import { displayCell } from '../status'
import { useAuthStore } from '../stores/auth'

const route = useRoute()
const auth = useAuthStore()
type Row = Record<string,string | null>
const result = ref<{order:Row;segments:Row[]} | null>(null)
const error = ref('')
const success = ref('')
const busy = ref(false)
const amount = ref('')
const requestId = ref(crypto.randomUUID())
const remainder = computed(() => result.value ? Math.max(0,Number(result.value.order.gross_amount)-Number(result.value.order.discount_amount)-Number(result.value.order.paid_amount)).toFixed(2) : '0.00')
watch(amount, () => { requestId.value = crypto.randomUUID() })
async function load() {
  busy.value = true
  error.value = ''
  try {
    result.value = await request(`/api/orders/${route.params.id}`)
    amount.value = remainder.value
  } catch (reason) { error.value = reason instanceof Error ? reason.message : '账单加载失败' }
  finally { busy.value = false }
}
async function pay() {
  if (busy.value || !/^\d+(\.\d{1,2})?$/.test(amount.value) || Number(amount.value)<=0) {
    error.value = '请输入大于零且最多两位小数的金额'
    return
  }
  try { await ElMessageBox.confirm(`将从测试钱包余额支付 ${amount.value} 元，关联订单 ${route.params.id}。`,'确认余额支付',{confirmButtonText:'确认支付',cancelButtonText:'取消'}) }
  catch { return }
  busy.value = true
  error.value = ''
  try {
    await request(`/api/orders/${route.params.id}/payments`,{method:'POST',body:JSON.stringify({request_id:requestId.value,amount:amount.value})})
    success.value = '支付已完成，订单与钱包流水已更新'
    await load()
  } catch (reason) { error.value = reason instanceof Error ? reason.message : '支付未完成' }
  finally { busy.value = false }
}
onMounted(load)
</script>

<template>
  <section class="panel" v-loading="busy">
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <el-alert v-if="success" :title="success" type="success" :closable="false" show-icon />
    <template v-if="result">
      <div class="panel-heading"><h1>订单 {{ result.order.order_id }}</h1><el-tag>{{ displayCell(result.order.status,'status') }}</el-tag></div>
      <el-descriptions :column="2">
        <el-descriptions-item label="充电枪">{{ result.order.gun_id }}</el-descriptions-item>
        <el-descriptions-item label="充电电量">{{ result.order.energy_kwh }} kWh</el-descriptions-item>
        <el-descriptions-item label="开始时间">{{ displayCell(result.order.start_time,'start_time') }}</el-descriptions-item>
        <el-descriptions-item label="结束时间">{{ displayCell(result.order.end_time,'end_time') }}</el-descriptions-item>
        <el-descriptions-item label="核价金额">{{ result.order.priced_at ? result.order.gross_amount + ' 元' : '等待核价' }}</el-descriptions-item>
        <el-descriptions-item label="待付金额">{{ remainder }} 元</el-descriptions-item>
        <el-descriptions-item label="起步金额补差">{{ result.order.minimum_adjustment }} 元</el-descriptions-item>
        <el-descriptions-item label="优惠金额">{{ result.order.discount_amount }} 元</el-descriptions-item>
      </el-descriptions>
      <h3>分时费用</h3>
      <el-table :data="result.segments" :empty-text="result.order.priced_at ? '暂无费用分段' : '充电结束后生成费用明细'">
        <el-table-column prop="period_type" label="时段" /><el-table-column prop="segment_start" label="开始时间" min-width="170" />
        <el-table-column prop="segment_end" label="结束时间" min-width="170" /><el-table-column prop="segment_energy_kwh" label="电量 / kWh" />
        <el-table-column prop="electricity_amount" label="电费 / 元" min-width="100"><template #default="{ row }">{{ Number(row.electricity_amount).toFixed(2) }}</template></el-table-column>
        <el-table-column prop="service_amount_after_free" label="服务费 / 元" min-width="110"><template #default="{ row }">{{ Number(row.service_amount_after_free).toFixed(2) }}</template></el-table-column>
      </el-table>
      <form v-if="result.order.status === 'PENDING_PAYMENT' && result.order.priced_at && auth.hasPermission('PAYMENT_EXECUTE')" class="filter-bar payment-form" @submit.prevent="pay">
        <label for="pay-amount">余额支付金额</label><el-input id="pay-amount" v-model="amount" inputmode="decimal" class="status-select" />
        <el-button type="primary" native-type="submit" :loading="busy">支付</el-button>
        <router-link to="/driver/wallet" class="text-link">查看钱包余额与流水</router-link>
      </form>
    </template>
  </section>
</template>
