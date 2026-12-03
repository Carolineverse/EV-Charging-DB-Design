<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { useAuthStore } from '../stores/auth'
import { request } from '../api'

type AssetCase = {
  id: string
  pile_id: string
  station_name: string
  case_type: string
  status: string
  details: string
  decision: string | null
  acceptance_outcome: string | null
  acceptance_note: string | null
  source_station_id: string | null
  target_station_id: string | null
}
type Listing = {
  piles: { pile_id: string; station_name: string }[]
  items: AssetCase[]
  can_accept: boolean
  stations: { station_id: string; station_name: string }[]
}
const admin = useAuthStore().user?.role_code === 'R01'
const listing = ref<Listing>()
const selected = ref<AssetCase>()
const form = reactive({ pile_id: '', case_type: 'UPGRADE', details: '', target_station_id: '' })
const result = reactive({ outcome: '', note: '' })
const error = ref('')
const notice = ref('')
const busy = ref(false)
const types: Record<string, string> = { UPGRADE: '升级', MIGRATE: '迁移', RETIRE: '退役' }
const statuses: Record<string, string> = { SUBMITTED: '待审批', APPROVED: '待验收', REJECTED: '已驳回', COMPLETED: '已完成' }

async function run(action?: () => Promise<unknown>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    if (action) {
      await action()
      notice.value = '记录已保存'
    }
    listing.value = await request<Listing>('/api/asset-changes')
    selected.value = listing.value.items.find(row => row.id === selected.value?.id)
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '办理失败'
  } finally {
    busy.value = false
  }
}
function post(path: string, body: object) {
  return request(path, { method: 'POST', body: JSON.stringify(body) })
}
function select(row: AssetCase) {
  selected.value = row
  Object.assign(result, { outcome: '', note: '' })
}
function apply() {
  return run(async () => {
    await post('/api/asset-changes', { ...form, target_station_id: form.case_type === 'MIGRATE' ? form.target_station_id : null })
    form.details = ''
  })
}
function decide() {
  const key = selected.value?.id
  if (key) return run(() => post(`/api/asset-changes/${key}/${admin ? 'review' : 'acceptance'}`, result))
}
async function applyChange(row: AssetCase) {
  const retiring = row.case_type === 'RETIRE'
  try {
    await ElMessageBox.confirm(
      retiring ? `退役充电桩 ${row.pile_id} 后，所属充电枪将停止接单。`
        : `将充电桩 ${row.pile_id} 从 ${row.source_station_id} 迁至 ${row.target_station_id}。`,
      '确认更新设备档案',
      { confirmButtonText: retiring ? '确认退役' : '确认迁移', cancelButtonText: '取消', type: 'warning' },
    )
  } catch { return }
  await run(() => post(`/api/asset-changes/${row.id}/apply-${retiring ? 'retirement' : 'migration'}`, {}))
}
onMounted(() => run())
</script>

<template>
  <div class="asset-page" v-loading="busy">
    <header class="panel-heading">
      <h1>{{ admin ? '设备变更审批' : '设备变更申请' }}</h1>
      <el-button :disabled="busy" @click="run()">刷新</el-button>
    </header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert v-if="notice" :title="notice" type="success" :closable="false" />
    <form v-if="!admin && listing" class="asset-section" @submit.prevent="apply">
      <h2>新申请</h2>
      <div class="fields">
        <label>充电桩<select v-model="form.pile_id" required><option value="">请选择</option><option v-for="pile in listing.piles" :key="pile.pile_id" :value="pile.pile_id">{{ pile.station_name }} · {{ pile.pile_id }}</option></select></label>
        <label>变更类型<select v-model="form.case_type"><option v-for="(label, key) in types" :key="key" :value="key">{{ label }}</option></select></label>
        <label v-if="form.case_type === 'MIGRATE'">目标场站<select v-model="form.target_station_id" required><option value="">请选择</option><option v-for="station in listing.stations" :key="station.station_id" :value="station.station_id">{{ station.station_name }} · {{ station.station_id }}</option></select></label>
      </div>
      <label>变更内容<textarea v-model.trim="form.details" required maxlength="1000" rows="3" /></label>
      <el-button native-type="submit" type="primary" :disabled="busy">提交申请</el-button>
    </form>
    <section v-if="listing" class="asset-section">
      <h2>变更事项</h2>
      <el-table :data="listing.items" row-key="id" empty-text="暂无变更事项">
        <el-table-column prop="pile_id" label="充电桩" min-width="125" />
        <el-table-column prop="station_name" label="场站" min-width="155" />
        <el-table-column label="类型" width="90"><template #default="{row}">{{ types[row.case_type] }}</template></el-table-column>
        <el-table-column label="进度" min-width="175"><template #default="{row}">{{ row.status === 'COMPLETED' ? '已完成' : row.acceptance_outcome === 'PASS' ? '验收通过，待更新档案' : row.acceptance_outcome === 'FAIL' ? '验收未通过' : statuses[row.status] || row.status }}</template></el-table-column>
        <el-table-column label="操作" width="90"><template #default="{row}"><el-button link type="primary" @click="select(row)">查看</el-button></template></el-table-column>
      </el-table>
    </section>
    <section v-if="selected" class="asset-section">
      <h2>事项 {{ selected.id }}</h2>
      <dl v-if="selected.target_station_id"><dt>原场站</dt><dd>{{ selected.source_station_id }}</dd><dt>目标场站</dt><dd>{{ selected.target_station_id }}</dd></dl>
      <dl><dt>变更内容</dt><dd>{{ selected.details }}</dd><dt>审批意见</dt><dd>{{ selected.decision || '待审批' }}</dd><dt>现场验收</dt><dd>{{ selected.acceptance_note || '暂无验收记录' }}</dd></dl>
      <form v-if="admin ? selected.status === 'SUBMITTED' : listing?.can_accept && selected.status === 'APPROVED' && selected.acceptance_outcome !== 'PASS'" @submit.prevent="decide">
        <label>{{ admin ? '审批结论' : '验收结论' }}<select v-model="result.outcome" required><option value="">请选择</option><option value="PASS">通过</option><option value="FAIL">{{ admin ? '驳回' : '未通过' }}</option></select></label>
        <label>{{ admin ? '审批意见' : '现场结果' }}<textarea v-model.trim="result.note" required maxlength="450" rows="3" /></label>
        <el-button native-type="submit" type="primary" :disabled="busy">{{ admin ? '提交审批' : '登记验收' }}</el-button>
      </form>
      <el-button v-if="admin && selected.status === 'APPROVED' && selected.acceptance_outcome === 'PASS' && (selected.case_type === 'RETIRE' || selected.case_type === 'MIGRATE' && selected.target_station_id)"
        type="primary" :disabled="busy" @click="applyChange(selected)">{{ selected.case_type === 'RETIRE' ? '确认退役' : '更新设备档案' }}</el-button>
    </section>
  </div>
</template>

<style scoped>
.asset-page { display: grid; gap: 16px; min-width: 0; }
.asset-section { border-block: 1px solid #b9cdd2; background: var(--surface, white); padding: 18px; min-width: 0; }
.asset-section h2 { margin: 0 0 14px; font-size: 17px; }
.fields { display: grid; gap: 14px; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr)); }
label { display: grid; gap: 6px; margin-bottom: 12px; min-width: 0; }
select, textarea { width: 100%; border: 1px solid #91a9b3; border-radius: 5px; padding: 8px; font: inherit; background: #f4f8fa; }
dl { display: grid; grid-template-columns: auto 1fr; gap: 8px 14px; }
dd { margin: 0; overflow-wrap: anywhere; white-space: pre-wrap; }
</style>
