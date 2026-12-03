<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import { request } from '../api'
import { displayCell } from '../status'
import { useAuthStore } from '../stores/auth'
import { stageCopy, durationText } from '../charging'
import { cents, formatMoney } from '../money'
import { walletTime } from '../wallet'

type Gun = { gun_id:string; label:string; status:string; station_name:string; max_output_power_kw:string; minimum_amount:string; free_minutes:number; rule_version_id:string; tariffs:Record<string,string>[] }
type Progress = {
  order:{order_id:string; gun_id:string; gun_label:string; status:string; energy_kwh:string; gross_amount:string; discount_amount:string; start_time:string|null; end_time:string|null; priced_at:string|null}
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
const offer = computed(() => guns.value.find(gun => gun.gun_id === selected.value))
const startKey = ref(crypto.randomUUID())
const progress = ref<Progress|null>(null)
const recent = ref<{order_id:string;gun_id:string;gun_label:string;status:string;start_time:string|null;device_released_at?:string|null;priced_at?:string|null;checkout_required?:number}[]>([])
const isStart = computed(() => route.path.endsWith('/start'))
const copy = computed(() => stageCopy(progress.value?.stage ?? 'STARTING'))
const billed = computed(() => {
  const order = progress.value?.order
  return order?.priced_at ? formatMoney(cents(order.gross_amount) - cents(order.discount_amount)) : '—'
})
const liveEnergy = computed(() => progress.value?.samples.at(-1)?.cumulative_kwh ?? progress.value?.order.energy_kwh ?? '—')
const duration = computed(() => durationText(progress.value?.order.start_time, progress.value?.order.end_time ?? progress.value?.server_time))
const deviceError = computed(() => [...(progress.value?.commands ?? [])].reverse().find(command => command.status === 'FAILED')?.last_error)
const canStop = computed(() => progress.value && ['CHARGING','ATTENTION'].includes(progress.value.stage) && !!progress.value.order.start_time && !progress.value.order.end_time && auth.hasPermission('CHARGING_STOP'))
let timer:ReturnType<typeof setTimeout>|undefined
let disposed = false
watch(() => [selected.value, offer.value?.rule_version_id], () => { startKey.value = crypto.randomUUID() })

async function load(initial = false) {
  if (busy.value || loading.value) return
  loading.value = true
  try {
    if (isStart.value) {
      const data = await request<{guns:Gun[]}>('/api/charging/available')
      guns.value = data.guns
      if (!selected.value) selected.value = data.guns.find(gun => gun.gun_id === route.query.gun)?.gun_id
        ?? data.guns.find(gun => gun.status === 'IDLE')?.gun_id ?? ''
    } else if (route.params.id === 'current') {
      recent.value = (await request<{items:typeof recent.value}>('/api/charging')).items
      const active = recent.value.find(order => ['CREATED','CHARGING'].includes(order.status)
        || (order.status === 'ABNORMAL' && order.device_released_at === null))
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
    const result = await request<{order_id:string}>('/api/charging', {method:'POST',body:JSON.stringify({gun_id:gun.gun_id,request_id:startKey.value,rule_version_id:gun.rule_version_id})})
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
    <div class="charge-heading"><h1>{{ isStart ? '开始充电' : progress ? '本次充电' : '充电进度' }}</h1><router-link v-if="isStart" to="/driver/stations" class="text-link">查找充电站 →</router-link><router-link v-else to="/driver/orders" class="text-link">全部订单 →</router-link></div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <template v-if="isStart">
      <div class="charge-start-grid" v-loading="loading && !guns.length">
        <section class="panel charge-select"><h2>选择充电枪</h2>
          <div class="charge-guns"><button v-for="gun in guns" :key="gun.gun_id" class="charge-gun" :class="{selected:selected === gun.gun_id}" :aria-pressed="selected === gun.gun_id" :disabled="gun.status !== 'IDLE' || busy" @click="selected=gun.gun_id"><span class="charge-gun-icon">ϟ</span><span><strong>{{ gun.label }}</strong><small>{{ gun.station_name }}</small><small>直流快充 · 最高 {{ gun.max_output_power_kw }} kW</small></span><span class="charge-gun-state">{{ displayCell(gun.status,'status') }}</span></button></div>
          <el-empty v-if="!guns.length && !loading" description="暂无可远程启动的充电枪" />
          <p class="muted">请将充电枪插入车辆，并确认连接稳固后启动。</p>
        </section>
        <section class="panel charge-price"><h2>分时价格</h2>
          <template v-if="offer"><p>{{ offer.station_name }} · {{ offer.label }}</p><el-table :data="offer.tariffs"><el-table-column prop="period_type" label="时段" width="65"/><el-table-column label="时间" min-width="135"><template #default="{row}">{{ row.period_start_time.slice(0,5) }}–{{ row.period_end_time.slice(0,5) }}</template></el-table-column><el-table-column prop="electricity_price" label="电价"/><el-table-column prop="service_price" label="服务费"/></el-table>
            <p class="charge-price-note">电价及服务费单位为元/kWh，按充电期间各时段生效的价格分段计算。<br>起步金额 <strong>{{ offer.minimum_amount }} 元</strong>，免费服务时长 <strong>{{ offer.free_minutes }} 分钟</strong>，两项均沿用启动时确认的规则。</p>
            <el-button type="primary" size="large" :loading="busy" :disabled="offer.status !== 'IDLE' || loading" @click="start">确认价格并开始充电</el-button>
          </template><el-empty v-else description="请先选择充电枪" />
        </section>
      </div>
    </template>
    <template v-else-if="progress">
      <section class="panel charge-session"><div class="panel-heading"><span>{{ progress.order.gun_label }}</span><span class="muted">订单 {{ progress.order.order_id }}</span></div>
        <div class="charge-state" :class="`stage-${progress.stage.toLowerCase()}`"><span class="charge-state-dot"/><span>{{ copy.title }}</span></div><p class="charge-state-copy">{{ copy.description }}</p>
        <el-alert v-if="deviceError && progress.stage === 'ATTENTION'" :title="deviceError" type="warning" :closable="false" show-icon />
        <div class="charge-stats"><article><strong>{{ liveEnergy }}<small> kWh</small></strong><span>已充电量</span></article><article><strong>{{ duration }}</strong><span>充电时长</span></article><article><strong>{{ billed }}<small v-if="progress.order.priced_at"> 元</small></strong><span>{{ progress.order.priced_at ? '优惠后应付' : '结束后核定费用' }}</span></article></div>
        <div class="charge-actions"><el-button v-if="canStop" type="primary" size="large" :loading="busy" @click="stop">{{ progress.stage === 'ATTENTION' ? '重试停止充电' : '结束充电' }}</el-button><router-link v-if="['CHECKOUT','PAYABLE','PAID'].includes(progress.stage)" :to="`/driver/orders/${progress.order.order_id}`" class="charge-pay">{{ progress.stage === 'PAID' ? '查看已结清账单' : progress.stage === 'CHECKOUT' ? '确认费用与优惠' : '查看账单并支付' }} →</router-link><el-button :disabled="loading || busy" @click="load()">刷新状态</el-button></div>
        <p class="muted">{{ progress.samples.length ? `最近计量时间 ${progress.samples.at(-1)?.collected_at.replace('T',' ')}` : '正在等待设备首条计量数据' }}</p>
      </section>
      <section class="panel charge-events"><h3>充电记录</h3><div class="charge-command" v-for="command in progress.commands" :key="command.command_type"><span>{{ command.command_type === 'START' ? '启动指令' : '停止指令' }}</span><strong>{{ ({PENDING:'等待下发',SENT:'已下发，等待设备确认',CONFIRMED:'设备已确认',FAILED:'处理异常'} as Record<string,string>)[command.status] }}</strong></div>
        <details><summary>查看电表读数 · {{ progress.samples.length }} 条</summary><el-table :data="progress.samples.slice(-60)"><el-table-column prop="collected_at" label="采样时间"/><el-table-column label="阶段"><template #default="{row}">{{ ({START:'启动读数',PERIODIC:'充电采样',END:'结束读数'} as Record<string,string>)[row.sample_type] }}</template></el-table-column><el-table-column prop="cumulative_kwh" label="累计读数 / kWh"/></el-table><p class="muted">展示最近 60 条有效读数。</p></details>
      </section>
    </template>
    <section v-else-if="route.params.id === 'current'" class="panel charge-records" v-loading="loading">
      <div class="panel-heading"><h2>近期充电</h2><router-link to="/driver/charging/start" class="text-link">开始充电 →</router-link></div>
      <el-table v-if="!error || recent.length" :data="recent" row-key="order_id" empty-text="暂无充电记录">
        <el-table-column prop="order_id" label="订单编号" min-width="110" />
        <el-table-column label="枪位" min-width="125"><template #default="{row}">{{ row.gun_label || row.gun_id }}</template></el-table-column>
        <el-table-column label="开始时间" min-width="175"><template #default="{row}">{{ walletTime(row.start_time) }}</template></el-table-column>
        <el-table-column label="状态" min-width="108"><template #default="{row}">{{ row.checkout_required ? '待确认费用' : row.status === 'PENDING_PAYMENT' && row.priced_at === null ? '待核价' : displayCell(row.status,'status') }}</template></el-table-column>
        <el-table-column label="操作" min-width="145"><template #default="{row}">
          <router-link v-if="row.checkout_required || row.status === 'PENDING_PAYMENT' && row.priced_at" :to="`/driver/orders/${row.order_id}`" class="text-link">{{ row.checkout_required ? '确认费用与优惠' : '查看账单并支付' }} →</router-link>
          <router-link v-else :to="`/driver/charging/${row.order_id}`" class="text-link">查看详情 →</router-link>
        </template></el-table-column>
      </el-table>
    </section>
  </div>
</template>
