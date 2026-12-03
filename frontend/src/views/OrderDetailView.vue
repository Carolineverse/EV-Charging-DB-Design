<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessageBox, ElOption } from 'element-plus'
import { request } from '../api'
import { displayCell } from '../status'
import { useAuthStore } from '../stores/auth'

const route = useRoute()
const auth = useAuthStore()
type Row = Record<string,string | null>
type Coupon = {user_coupon_id:string; promotion_name:string; discount:string; payable:string; reason:string|null}
type Quote = {gross:string; electricity:string; service:string; minimum_adjustment:string; coupons:Coupon[]}
const result = ref<{order:Row;segments:Row[];checkout_required?:boolean} | null>(null)
const quote = ref<Quote|null>(null)
const selection = ref('')
const payable = computed(() => selection.value === 'none' ? quote.value?.gross :
  quote.value?.coupons.find(coupon => coupon.user_coupon_id === selection.value && !coupon.reason)?.payable)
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
    const detail = await request<{order:Row;segments:Row[];checkout_required?:boolean}>(`/api/orders/${route.params.id}`)
    result.value = detail
    quote.value = null
    selection.value = ''
    if (detail.checkout_required) quote.value = await request(`/api/orders/${route.params.id}/checkout`)
    amount.value = remainder.value
  } catch (reason) { error.value = reason instanceof Error ? reason.message : '账单加载失败' }
  finally { busy.value = false }
}
async function checkout() {
  if (busy.value || payable.value === undefined) return
  const expectedPayable = payable.value
  const couponId = selection.value === 'none' ? null : selection.value
  busy.value = true
  error.value = ''
  try {
    await request(`/api/orders/${route.params.id}/checkout`, {
      method:'POST', body:JSON.stringify({coupon_id:couponId,expected_payable:expectedPayable}),
    })
    await load()
  } catch (reason) {
    const message = reason instanceof Error ? reason.message : '核价失败，请重试'
    await load()
    error.value = message
  } finally { busy.value = false }
}
async function pay() {
  if (busy.value || !/^\d+(\.\d{1,2})?$/.test(amount.value) || Number(amount.value)<=0) {
    error.value = '请输入大于零且最多两位小数的金额'
    return
  }
  try { await ElMessageBox.confirm(`将从钱包余额支付 ${amount.value} 元，关联订单 ${route.params.id}。`,'确认余额支付',{confirmButtonText:'确认支付',cancelButtonText:'取消'}) }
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
        <el-descriptions-item label="待付金额">{{ result.order.priced_at ? remainder + ' 元' : '待核价' }}</el-descriptions-item>
        <el-descriptions-item label="起步金额补差">{{ result.order.minimum_adjustment }} 元</el-descriptions-item>
        <el-descriptions-item label="优惠金额">{{ result.order.discount_amount }} 元</el-descriptions-item>
      </el-descriptions>
      <section v-if="result.checkout_required">
        <h3>确认费用与优惠</h3>
        <template v-if="quote">
          <p>电费 {{ quote.electricity }} 元 · 服务费 {{ quote.service }} 元 · 起步补差 {{ quote.minimum_adjustment }} 元</p>
          <label for="checkout-coupon">优惠券</label>
          <el-select id="checkout-coupon" v-model="selection" placeholder="选择优惠券或不使用" class="status-select">
            <el-option value="none" label="不使用优惠券" />
            <el-option v-for="coupon in quote.coupons" :key="coupon.user_coupon_id" :value="coupon.user_coupon_id"
              :label="coupon.promotion_name + ' · ' + (coupon.reason || '抵扣 ' + coupon.discount + ' 元')" :disabled="!!coupon.reason" />
          </el-select>
          <p v-if="payable !== undefined">确认后应付 {{ payable }} 元</p>
          <el-button type="primary" :disabled="payable === undefined" :loading="busy" @click="checkout">确认费用</el-button>
        </template>
        <el-button v-else :disabled="busy" @click="load">重新核对费用</el-button>
      </section>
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
