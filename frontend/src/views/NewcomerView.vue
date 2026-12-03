<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { request } from '../api'
import { useAuthStore } from '../stores/auth'

type Material = { vehicle_id: string; identity_ref: string; vehicle_ref: string }
type Review = { identity: string; vehicle: string; note: string }
type Item = Material & { submission_id: string; user_id: string }
const route = useRoute()
const auth = useAuthStore()
const admin = computed(() => route.path.startsWith('/admin/'))
const state = ref<{ submission: Material | null; decision: Review | null; eligible: boolean }>()
const queue = ref<Item[]>([])
const vehicles = ref<{vehicle_id: string; vehicle_model: string; status: string}[]>([])
const form = reactive({ vehicle_id: '', identity_ref: '', vehicle_ref: '' })
const selected = ref<Item>()
const decision = reactive({ identity: '', vehicle: '', note: '' })
const busy = ref(false)
const error = ref('')
const notice = ref('')

async function run(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try { await action() } catch (e) {
    error.value = e instanceof Error ? e.message : '办理失败'
  } finally { busy.value = false }
}

async function load() {
  if (admin.value) {
    queue.value = (await request<{items: Item[]}>('/api/admin/newcomer')).items
  } else {
    state.value = await request('/api/driver/newcomer')
    vehicles.value = (await request<{items: typeof vehicles.value}>('/api/driver/vehicles')).items
      .filter(vehicle => vehicle.status === 'ACTIVE')
  }
}

function post<T>(path: string, data: unknown = {}) {
  return request<T>(path, { method: 'POST', body: JSON.stringify(data) })
}
function choose(item: Item) {
  selected.value = item
  Object.assign(decision, { identity: '', vehicle: '', note: '' })
}
function submit() {
  return run(async () => { await post('/api/driver/newcomer', form); await load() })
}
function review() {
  return run(async () => {
    if (!selected.value) return
    await post('/api/admin/newcomer', { submission_id: selected.value.submission_id, ...decision })
    selected.value = undefined
    await load()
    notice.value = '核验结论已保存'
  })
}
function claim() {
  return run(async () => {
    const result = await post<{received: string[]}>('/api/driver/newcomer/claim')
    notice.value = result.received.length ? `已领取 ${result.received.length} 张新人券` : '当前没有可领取的新人券'
  })
}
onMounted(() => run(load))
</script>

<template>
  <section class="panel" v-loading="busy">
    <div class="panel-heading">
      <h1>{{ admin ? '新人资格核验' : '新人券包' }}</h1>
      <el-button @click="run(load)">刷新</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert v-if="notice" :title="notice" type="success" :closable="false" />
    <template v-if="admin">
      <el-table :data="queue" empty-text="暂无待核验材料">
        <el-table-column prop="user_id" label="车主编号" />
        <el-table-column prop="vehicle_id" label="车辆编号" />
        <el-table-column prop="identity_ref" label="身份材料编号" />
        <el-table-column prop="vehicle_ref" label="车辆材料编号" />
        <el-table-column label="操作">
          <template #default="{ row }"><el-button link type="primary" @click="choose(row)">核验</el-button></template>
        </el-table-column>
      </el-table>
      <form v-if="selected" class="filter-bar" @submit.prevent="review">
        <p>车主 {{ selected.user_id }} · 车辆 {{ selected.vehicle_id }}</p>
        <label>身份结论<select v-model="decision.identity" required><option value="">请选择</option><option value="APPROVED">通过</option><option value="REJECTED">未通过</option></select></label>
        <label>车辆结论<select v-model="decision.vehicle" required><option value="">请选择</option><option value="APPROVED">通过</option><option value="REJECTED">未通过</option></select></label>
        <label>核验依据 <input v-model.trim="decision.note" required maxlength="300" /></label>
        <el-button type="primary" native-type="submit" :disabled="busy">保存结论</el-button>
      </form>
    </template>
    <template v-else-if="state">
      <p v-if="state.submission && !state.decision">材料待核验</p>
      <p v-if="state.decision">身份：{{ state.decision.identity === 'APPROVED' ? '通过' : '未通过' }} · 车辆：{{ state.decision.vehicle === 'APPROVED' ? '通过' : '未通过' }} · {{ state.decision.note }}</p>
      <template v-if="state.eligible">
        <el-button v-if="auth.hasPermission('COUPON_VIEW_SELF')" type="primary" @click="claim">领取新人券</el-button>
        <RouterLink to="/driver/coupons">查看我的优惠券</RouterLink>
      </template>
      <form v-else-if="!state.submission || state.decision" class="filter-bar" @submit.prevent="submit">
        <label>车辆<select v-model="form.vehicle_id" required><option value="">请选择</option><option v-for="v in vehicles" :key="v.vehicle_id" :value="v.vehicle_id">{{ v.vehicle_model }} · {{ v.vehicle_id }}</option></select></label>
        <label>测试身份材料 <input v-model.trim="form.identity_ref" required pattern="TEST-[A-Za-z0-9_\-]{1,50}" placeholder="TEST-ID01" /></label>
        <label>测试车辆材料 <input v-model.trim="form.vehicle_ref" required pattern="TEST-[A-Za-z0-9_\-]{1,50}" placeholder="TEST-CAR01" /></label>
        <el-button type="primary" native-type="submit" :disabled="busy || !vehicles.length">提交核验</el-button>
        <p v-if="!vehicles.length">暂无可核验的本人车辆</p>
      </form>
    </template>
  </section>
</template>
