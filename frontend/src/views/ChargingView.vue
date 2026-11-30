<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import { request } from '../api'
import { displayCell } from '../status'
import { useAuthStore } from '../stores/auth'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const error = ref('')
const busy = ref(false)
const guns = ref<{ gun_id:string; status:string; station_name:string; minimum_amount:string }[]>([])
const tariffs = ref<Record<string,string>[]>([])
const selected = ref('')
const startKey = ref(crypto.randomUUID())
const progress = ref<{order:{order_id:string;gun_id:string;status:string;energy_kwh:string;gross_amount:string};samples:{sample_id:string;collected_at:string;cumulative_kwh:string;sample_type:string}[]} | null>(null)
const recent = ref<{order_id:string;gun_id:string;status:string}[]>([])
const isStart = computed(() => route.path.endsWith('/start'))
watch(selected, () => { startKey.value = crypto.randomUUID() })

async function load() {
  error.value = ''
  busy.value = true
  try {
    if (isStart.value) {
      const data = await request<{guns:typeof guns.value;tariffs:typeof tariffs.value}>('/api/charging/available')
      guns.value = data.guns
      tariffs.value = data.tariffs
      if (!selected.value) selected.value = data.guns.find(gun => gun.gun_id === route.query.gun && gun.status === 'IDLE')?.gun_id
        ?? data.guns.find(gun => gun.status === 'IDLE')?.gun_id ?? ''
    } else if (route.params.id === 'current') {
      recent.value = (await request<{items:typeof recent.value}>('/api/charging')).items
      const active = recent.value.find(order => order.status === 'CHARGING')
      if (active) await router.replace(`/driver/charging/${active.order_id}`)
    } else {
      progress.value = await request(`/api/charging/${route.params.id}`)
    }
  } catch (reason) { error.value = reason instanceof Error ? reason.message : '充电信息加载失败' }
  finally { busy.value = false }
}
async function start() {
  if (!selected.value || busy.value) return
  try { await ElMessageBox.confirm('将启动软件充电桩，并创建真实的课设订单、设备指令和采样记录。','开始课程模拟',{confirmButtonText:'确认启动',cancelButtonText:'取消'}) }
  catch { return }
  busy.value = true
  error.value = ''
  try {
    const result = await request<{order_id:string}>('/api/charging',{method:'POST',body:JSON.stringify({gun_id:selected.value,request_id:startKey.value})})
    await router.push(`/driver/charging/${result.order_id}`)
  } catch (reason) { error.value = reason instanceof Error ? reason.message : '启动失败' }
  finally { busy.value = false }
}
async function advance() {
  const sample = progress.value?.samples.at(-1)
  if (!sample || busy.value) return
  busy.value = true
  try {
    await request(`/api/charging/${route.params.id}/advance`,{method:'POST',body:JSON.stringify({last_sample_id:sample.sample_id})})
    await load()
  } catch (reason) { error.value = reason instanceof Error ? reason.message : '采样失败' }
  finally { busy.value = false }
}
async function stop() {
  if (busy.value) return
  try { await ElMessageBox.confirm('停止软件充电桩，按已产生的电量采样结算费用。至少记录 1 分钟充电。','停止并核价',{confirmButtonText:'确认停止',cancelButtonText:'继续充电'}) }
  catch { return }
  busy.value = true
  try {
    await request(`/api/charging/${route.params.id}/stop`,{method:'POST'})
    await load()
  } catch (reason) { error.value = reason instanceof Error ? reason.message : '停止失败' }
  finally { busy.value = false }
}
onMounted(load)
</script>

<template>
  <div v-loading="busy">
    <el-alert title="课程设备模拟模式 · 仅用于独立测试库" description="模拟时钟从服务器时间前一天开始，每次推进 1 分钟，按 30 kW 产生 0.5 kWh 采样。单次最多推进 12 小时，停止后调用数据库计费过程，钱包支付会更新测试余额。" type="warning" :closable="false" show-icon />
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <section v-if="isStart" class="panel charging-panel">
      <h1>选择充电枪</h1>
      <el-radio-group v-model="selected">
        <el-radio v-for="gun in guns" :key="gun.gun_id" :value="gun.gun_id" :disabled="gun.status !== 'IDLE'">{{ gun.gun_id }} · {{ displayCell(gun.status,'status') }}</el-radio>
      </el-radio-group>
      <h3>分时价格</h3>
      <el-table :data="tariffs"><el-table-column prop="period_type" label="时段" /><el-table-column prop="period_start_time" label="开始" /><el-table-column prop="period_end_time" label="结束" /><el-table-column prop="electricity_price" label="电价 / 元·kWh" /><el-table-column prop="service_price" label="服务费 / 元·kWh" /></el-table>
      <p>起步金额 {{ guns.find(gun => gun.gun_id === selected)?.minimum_amount ?? '—' }} 元，按启动时冻结的费率版本计费。</p>
      <el-button type="primary" :disabled="!selected || busy" @click="start">确认价格并开始模拟充电</el-button>
    </section>
    <section v-else-if="progress" class="panel charging-panel">
      <div class="panel-heading"><h1>充电订单 {{ progress.order.order_id }}</h1><el-tag>{{ displayCell(progress.order.status,'status') }}</el-tag></div>
      <p>{{ progress.order.gun_id }}</p>
      <div class="charging-energy">{{ progress.order.energy_kwh }} <small>kWh</small></div>
      <div class="filter-bar">
        <el-button v-if="progress.order.status === 'CHARGING' && auth.hasPermission('CHARGING_START')" type="primary" :disabled="busy" @click="advance">模拟推进 1 分钟</el-button>
        <el-button v-if="progress.order.status === 'CHARGING' && auth.hasPermission('CHARGING_STOP')" :disabled="busy" @click="stop">停止并核价</el-button>
        <router-link v-if="progress.order.status !== 'CHARGING'" :to="`/driver/orders/${progress.order.order_id}`" class="text-link">查看账单并支付</router-link>
        <el-button :disabled="busy" @click="load">刷新</el-button>
      </div>
      <el-table :data="progress.samples"><el-table-column prop="collected_at" label="模拟采样时间" /><el-table-column prop="sample_type" label="采样阶段" /><el-table-column prop="cumulative_kwh" label="累计读数 / kWh" /></el-table>
    </section>
    <section v-else class="panel charging-panel">
      <h1>我的模拟充电记录</h1>
      <p v-for="order in recent" :key="order.order_id"><router-link :to="`/driver/charging/${order.order_id}`" class="text-link">{{ order.order_id }} · {{ order.gun_id }} · {{ displayCell(order.status,'status') }}</router-link></p>
      <el-empty v-if="!recent.length" description="暂无模拟充电记录" />
      <router-link to="/driver/charging/start" class="text-link">开始一次模拟充电</router-link>
    </section>
  </div>
</template>
