<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox, ElCheckbox } from 'element-plus'
import { request } from '../api'
import { displayCell } from '../status'
import { useAuthStore } from '../stores/auth'
import { stageCopy, durationText } from '../charging'
import { walletMoney } from '../wallet'

type Gun = { gun_id:string; label:string; status:string; station_name:string; max_output_power_kw:string; minimum_amount:string; free_minutes:number; rule_version_id:string; tariffs:Record<string,string>[] }
type Progress = {
  coupon_checkout:boolean
  order:{order_id:string; gun_id:string; gun_label:string; status:string; energy_kwh:string; gross_amount:string; payable_amount:string; start_time:string|null; end_time:string|null; priced_at:string|null}
  samples:{sample_id:string; collected_at:string; cumulative_kwh:string; sample_type:string}[]
  commands:{command_type:string; status:string; last_error:string|null}[]
  stage:string; server_time:string
}
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const error = ref('')
const busy = ref(false)
const loading = ref(false)
const guns = ref<Gun[]>([])
const selected = ref('')
const couponEnabled = ref(false), couponCheckout = ref(false)
const offer = computed(() => guns.value.find(gun => gun.gun_id === selected.value))
const startKey = ref(crypto.randomUUID())
const progress = ref<Progress|null>(null)
const recent = ref<{order_id:string;gun_id:string;status:string}[]>([])
const isStart = computed(() => route.path.endsWith('/start'))
const copy = computed(() => progress.value?.coupon_checkout && progress.value.stage === 'PRICING' ? {title:'充电已结束，待确认优惠结算',description:'设备已确认停止。请核对费用并选择优惠券。'} : stageCopy(progress.value?.stage ?? 'STARTING'))
const duration = computed(() => durationText(progress.value?.order.start_time, progress.value?.order.end_time ?? progress.value?.server_time))
const deviceError = computed(() => [...(progress.value?.commands ?? [])].reverse().find(command => command.status === 'FAILED')?.last_error)
const canStop = computed(() => progress.value && ['CHARGING','ATTENTION'].includes(progress.value.stage) && !!progress.value.order.start_time && !progress.value.order.end_time && auth.hasPermission('CHARGING_STOP'))
let timer:ReturnType<typeof setTimeout>|undefined
let disposed = false
watch(() => [selected.value, offer.value?.rule_version_id, couponCheckout.value], () => { startKey.value = crypto.randomUUID() })

async function load(initial = false) {
  if (busy.value || loading.value) return
  loading.value = true
  try {
    if (isStart.value) {
      const data = await request<{guns:Gun[];coupon_checkout_enabled:boolean}>('/api/charging/available')
      guns.value = data.guns
      couponEnabled.value = data.coupon_checkout_enabled
      if (!selected.value) selected.value = data.guns.find(gun => gun.gun_id === route.query.gun)?.gun_id
        ?? data.guns.find(gun => gun.status === 'IDLE')?.gun_id ?? ''
    } else if (route.params.id === 'current') {
      recent.value = (await request<{items:typeof recent.value}>('/api/charging')).items
      const active = recent.value.find(order => ['CREATED','CHARGING','ABNORMAL'].includes(order.status))
      if (initial && active) await router.replace(`/driver/charging/${active.order_id}`)
    } else {
      progress.value = await request(`/api/charging/${route.params.id}`)
    }
    error.value = ''
  } catch (reason) { error.value = reason instanceof Error ? reason.message : '充电信息加载失败，请重试' }
  finally { loading.value = false }
}
async function poll() {
  await load()
  if (!disposed) timer = setTimeout(poll, isStart.value ? 15000 : 2000)
}
async function start() {
  const gun = offer.value
  if (!gun || gun.status !== 'IDLE' || busy.value) return
  try { await ElMessageBox.confirm(`请确认已插好 ${gun.label}，并同意页面展示的分时价格和起步金额 ${gun.minimum_amount} 元。`, '确认开始充电', {confirmButtonText:'确认并启动',cancelButtonText:'再看看'}) }
  catch { return }
  busy.value = true
  error.value = ''
  try {
    const result = await request<{order_id:string}>('/api/charging', {method:'POST',body:JSON.stringify({gun_id:gun.gun_id,request_id:startKey.value,rule_version_id:gun.rule_version_id,coupon_checkout:couponEnabled.value && couponCheckout.value})})
    await router.push(`/driver/charging/${result.order_id}`)
  } catch (reason) { error.value = reason instanceof Error ? reason.message : '启动请求失败，请重试' }
  finally { busy.value = false }
}
async function stop() {
  if (!canStop.value || busy.value) return
  try { await ElMessageBox.confirm('确认后将向设备发送停止指令。请等待设备确认停止后再拔枪，费用按结束电表读数结算。', '结束本次充电', {confirmButtonText:'确认结束',cancelButtonText:'继续充电'}) }
  catch { return }
  busy.value = true
  try {
    await request(`/api/charging/${route.params.id}/stop`, {method:'POST'})
  } catch (reason) { error.value = reason instanceof Error ? reason.message : '停止请求失败，请重试'; return }
  finally { busy.value = false }
  await load()
}
onMounted(async () => { await load(true); if (!disposed) timer = setTimeout(poll, 2000) })
onUnmounted(() => { disposed = true; clearTimeout(timer) })
</script>

<template>
  <div class="charge-page">
    <div class="charge-heading"><div><p class="eyebrow">QINGHE ENERGY</p><h1>{{ isStart ? '准备好，开启下一程' : '本次充电' }}</h1><p>{{ isStart ? '选择枪位，确认价格，即可开始充电。' : '设备状态与计量读数自动更新。' }}</p></div><router-link to="/driver/stations" class="text-link">查找充电站 →</router-link></div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <template v-if="isStart">
      <div class="charge-start-grid" v-loading="loading && !guns.length">
        <section class="panel charge-select"><p class="section-kicker">01 / 选择枪位</p><h2>可用充电枪</h2>
          <div class="charge-guns"><button v-for="gun in guns" :key="gun.gun_id" class="charge-gun" :class="{selected:selected === gun.gun_id}" :aria-pressed="selected === gun.gun_id" :disabled="gun.status !== 'IDLE' || busy" @click="selected=gun.gun_id"><span class="charge-gun-icon">ϟ</span><span><strong>{{ gun.label }}</strong><small>{{ gun.station_name }}</small><small>直流快充 · 最高 {{ gun.max_output_power_kw }} kW</small></span><span class="charge-gun-state">{{ displayCell(gun.status,'status') }}</span></button></div>
          <el-empty v-if="!guns.length && !loading" description="暂无可远程启动的充电枪" />
          <p class="muted">请将充电枪插入车辆，并确认连接稳固后启动。</p>
        </section>
        <section class="panel charge-price"><p class="section-kicker">02 / 确认价格</p><h2>分时计费，明白充电</h2>
          <template v-if="offer"><p>{{ offer.station_name }} · {{ offer.label }}</p><el-table :data="offer.tariffs"><el-table-column prop="period_type" label="时段" width="65"/><el-table-column label="时间" min-width="135"><template #default="{row}">{{ row.period_start_time.slice(0,5) }}–{{ row.period_end_time.slice(0,5) }}</template></el-table-column><el-table-column prop="electricity_price" label="电价"/><el-table-column prop="service_price" label="服务费"/></el-table>
            <p class="charge-price-note">电价及服务费单位为元/kWh，按充电期间各时段生效的价格分段计算。<br>起步金额 <strong>{{ offer.minimum_amount }} 元</strong>，免费服务时长 <strong>{{ offer.free_minutes }} 分钟</strong>，两项均沿用启动时确认的规则。</p>
            <div v-if="couponEnabled" class="coupon-choice"><el-checkbox v-model="couponCheckout" :disabled="busy">结束后选择优惠券</el-checkbox></div>
            <el-button type="primary" size="large" :loading="busy" :disabled="offer.status !== 'IDLE' || loading" @click="start">确认价格并开始充电</el-button>
          </template><el-empty v-else description="请先选择充电枪" />
        </section>
      </div>
    </template>
    <template v-else-if="progress">
      <section class="panel charge-session"><div class="panel-heading"><span>{{ progress.order.gun_label }}</span><span class="muted">订单 {{ progress.order.order_id }}</span></div>
        <div class="charge-state" :class="`stage-${progress.stage.toLowerCase()}`"><span class="charge-state-dot"/><span>{{ copy.title }}</span></div><p class="charge-state-copy">{{ copy.description }}</p>
        <el-alert v-if="deviceError && progress.stage === 'ATTENTION'" :title="deviceError" type="warning" :closable="false" show-icon />
        <div class="charge-stats"><article><strong>{{ progress.order.energy_kwh }}<small> kWh</small></strong><span>已充电量</span></article><article><strong>{{ duration }}</strong><span>充电时长</span></article><article><strong>{{ progress.order.priced_at ? walletMoney(progress.order.payable_amount) : '—' }}<small v-if="progress.order.priced_at"> 元</small></strong><span>{{ progress.order.priced_at ? '应付金额' : '结束后核定费用' }}</span></article></div>
        <div class="charge-actions"><el-button v-if="canStop" type="primary" size="large" :loading="busy" @click="stop">{{ progress.stage === 'ATTENTION' ? '重试停止充电' : '结束充电' }}</el-button><router-link v-if="progress.coupon_checkout && progress.stage==='PRICING' && auth.hasPermission('PAYMENT_EXECUTE')" :to="`/driver/charging/${progress.order.order_id}/checkout`" class="charge-pay">核对优惠并结算 →</router-link><router-link v-if="['PAYABLE','PAID'].includes(progress.stage)" :to="`/driver/orders/${progress.order.order_id}`" class="charge-pay">{{ progress.stage === 'PAID' ? '查看已支付账单' : '查看账单并支付' }} →</router-link><el-button :disabled="loading || busy" @click="load()">刷新状态</el-button></div>
        <p class="muted">{{ progress.samples.length ? `最近计量时间 ${progress.samples.at(-1)?.collected_at.replace('T',' ')}` : '正在等待设备首条计量数据' }}</p>
      </section>
      <section class="panel charge-events"><h3>充电记录</h3><div class="charge-command" v-for="command in progress.commands" :key="command.command_type"><span>{{ command.command_type === 'START' ? '启动指令' : '停止指令' }}</span><strong>{{ ({PENDING:'等待下发',SENT:'已下发，等待设备确认',CONFIRMED:'设备已确认',FAILED:'处理异常'} as Record<string,string>)[command.status] }}</strong></div>
        <details><summary>查看电表读数 · {{ progress.samples.length }} 条</summary><el-table :data="progress.samples.slice(-60)"><el-table-column prop="collected_at" label="采样时间"/><el-table-column label="阶段"><template #default="{row}">{{ ({START:'启动读数',PERIODIC:'充电采样',END:'结束读数'} as Record<string,string>)[row.sample_type] }}</template></el-table-column><el-table-column prop="cumulative_kwh" label="累计读数 / kWh"/></el-table><p class="muted">展示最近 60 条有效读数。</p></details>
      </section>
    </template>
    <section v-else class="panel charge-records" v-loading="loading"><h2>近期充电</h2><p v-for="order in recent" :key="order.order_id"><router-link :to="`/driver/charging/${order.order_id}`" class="text-link">{{ order.order_id }} · {{ displayCell(order.status,'status') }} →</router-link></p><el-empty v-if="!recent.length && !loading" description="还没有充电记录"/><router-link to="/driver/charging/start" class="text-link">开始充电 →</router-link></section>
  </div>
</template>
