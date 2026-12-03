<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElDatePicker, ElOption, ElMessage } from 'element-plus'
import { request } from '../api'
import { useAuthStore } from '../stores/auth'
import { marketingState, operationRequests, type MarketingOptions } from '../marketing'
import { walletTime } from '../wallet'

type Row = { promotion_id: string; title: string; staff_name: string; promotion_name: string | null; status: string | null; review_result: string | null; pending_review: boolean; issued_quantity: number; issue_quantity: number | null; redeemed_quantity: number; effective_from: string; effective_to: string | null }
const auth = useAuthStore(), route = useRoute(), router = useRouter(), requests = operationRequests()
const assignmentMode = computed(() => route.path.endsWith('/marketing-tasks'))
const title = computed(() => assignmentMode.value ? '营销任务分派' : auth.user?.role_code === 'R01' ? '活动审核' : route.path.endsWith('/marketing-issuance') ? '定向发券' : '营销活动')
const rows = ref<Row[]>([]), total = ref(0), page = ref(1), busy = ref(false), error = ref(''), opened = ref(false), saving = ref(false), formError = ref(''), options = ref<MarketingOptions | null>(null)
const form = reactive({ title: '', account_id: '', start: '', end: '' })
let sequence = 0
async function load(p = 1) {
  const ticket = ++sequence; busy.value = true; error.value = ''
  try { const result = await request<{ items: Row[]; total: number; page: number }>(`/api/marketing/tasks?page=${p}`); if (ticket === sequence) { rows.value = result.items; total.value = result.total; page.value = result.page } }
  catch (e) { if (ticket === sequence) { rows.value = []; error.value = e instanceof Error ? e.message : '任务加载失败' } }
  finally { if (ticket === sequence) busy.value = false }
}
async function startAssignment() {
  opened.value = true; formError.value = ''
  try { options.value = await request<MarketingOptions>('/api/marketing/options') }
  catch (e) { formError.value = e instanceof Error ? e.message : '经办人加载失败' }
}
async function assign() {
  formError.value = ''
  if (!form.title.trim() || !form.account_id) { formError.value = '请填写任务名称并选择经办客服'; return }
  if (form.end && form.start && form.end <= form.start) { formError.value = '分派结束须晚于开始时间'; return }
  saving.value = true
  try {
    await request('/api/admin/marketing/tasks', { method: 'POST', body: JSON.stringify(requests.body('assign', { title: form.title.trim(), account_id: form.account_id, start: form.start || null, end: form.end || null })) })
    requests.clear('assign'); Object.assign(form, { title: '', account_id: '', start: '', end: '' }); opened.value = false; ElMessage.success('任务已分派'); await load()
  } catch (e) { formError.value = e instanceof Error ? e.message : '分派失败，请重试' }
  finally { saving.value = false }
}
function open(row: Row) { void router.push(`${auth.user?.role_code === 'R01' ? '/admin' : '/service'}/${assignmentMode.value ? 'marketing-tasks' : route.path.endsWith('/marketing-issuance') ? 'marketing-issuance' : 'marketing-activities'}/${row.promotion_id}`) }
onMounted(() => load())
</script>
<template>
  <div class="marketing-page">
    <header class="page-header"><h1>{{ title }}</h1><div><el-button :disabled="busy" @click="load(page)">刷新</el-button><el-button v-if="assignmentMode" type="primary" @click="startAssignment">新增任务</el-button></div></header>
    <section v-if="assignmentMode && opened" class="panel assignment-panel">
      <header class="section-header"><h2>新增营销任务</h2><el-button link :disabled="saving" @click="opened = false">收起</el-button></header>
      <div class="form-grid"><label>任务名称<el-input v-model="form.title" maxlength="100" placeholder="例如：园区夜间充电优惠" :disabled="saving" /></label><label>经办客服<el-select v-model="form.account_id" placeholder="选择经办客服" :disabled="saving || !options" filterable><el-option v-for="item in options?.staff" :key="item.account_id" :value="item.account_id" :label="item.staff_name" /></el-select></label><label>生效时间<el-date-picker v-model="form.start" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" placeholder="立即生效" :disabled="saving" /></label><label>结束时间（选填）<el-date-picker v-model="form.end" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" placeholder="不设结束时间" :disabled="saving" /></label></div>
      <el-alert v-if="formError" :title="formError" type="error" :closable="false" show-icon />
      <footer class="action-footer"><el-button :disabled="saving" @click="opened = false">取消</el-button><el-button type="primary" :loading="saving" :disabled="!options" @click="assign">确认分派</el-button></footer>
    </section>
    <section class="panel" v-loading="busy">
      <header class="section-header"><h2>{{ assignmentMode ? '任务记录' : '活动列表' }}</h2><span v-if="!busy && !error">共 {{ total }} 项</span></header>
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
      <el-table v-else :data="rows" empty-text="暂无营销任务" stripe>
        <el-table-column label="活动 / 任务" min-width="210"><template #default="{ row }"><strong class="activity-name">{{ row.promotion_name || row.title }}</strong><span v-if="assignmentMode" class="row-subtext">{{ walletTime(row.effective_from) }} 起</span></template></el-table-column>
        <el-table-column v-if="auth.user?.role_code === 'R01'" prop="staff_name" label="经办人" width="100" />
        <el-table-column label="状态" width="110"><template #default="{ row }"><el-tag :type="row.pending_review ? 'warning' : row.status === 'ACTIVE' ? 'success' : 'info'">{{ marketingState(row) }}</el-tag></template></el-table-column>
        <el-table-column label="已发 / 总量" min-width="110" align="right"><template #default="{ row }">{{ row.issued_quantity }} / {{ row.issue_quantity ?? '—' }}</template></el-table-column>
        <el-table-column label="已核销" min-width="90" align="right"><template #default="{ row }">{{ row.redeemed_quantity }}</template></el-table-column>
        <el-table-column label="核销率" min-width="100" align="right"><template #default="{ row }">{{ row.issued_quantity ? `${(row.redeemed_quantity / row.issued_quantity * 100).toFixed(1)}%` : '—' }}</template></el-table-column>
        <el-table-column label="操作" width="120" align="right"><template #default="{ row }"><el-button link type="primary" @click="open(row)">{{ row.pending_review && auth.user?.role_code === 'R01' ? '审核方案' : '查看办理' }} →</el-button></template></el-table-column>
      </el-table>
      <footer v-if="total > 20 && !error" class="action-footer"><el-pagination :total="total" :page-size="20" :current-page="page" layout="prev,pager,next" @current-change="load" /></footer>
    </section>
  </div>
</template>
<style scoped>
.marketing-page{display:grid;gap:22px;max-width:1040px;margin:auto;min-width:0}.page-header,.section-header{display:flex;align-items:center;justify-content:space-between;gap:16px}.page-header h1{font-size:28px;margin:0}.section-header{margin-bottom:22px}.section-header h2{font-size:18px;margin:0}.section-header>span{font-size:13px;color:#58707b}.marketing-page .panel{border:1px solid #b9cdd2;border-radius:12px;background:#fff;box-shadow:0 3px 12px #23454f0a;padding:24px;min-width:0}.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:22px 24px;margin-bottom:20px}.form-grid label{display:grid;gap:10px;font-size:14px;font-weight:500}.form-grid :deep(.el-input__wrapper),.form-grid :deep(.el-select__wrapper){background:#edf3f8;box-shadow:0 0 0 1px #91acbe inset;min-height:40px}.form-grid :deep(.el-input),.form-grid :deep(.el-select){width:100%}.action-footer{display:flex;justify-content:flex-end;gap:8px;margin-top:22px;padding-top:20px;border-top:1px solid #cfdee5}.activity-name{display:block;font-size:14px;font-weight:600}.row-subtext{display:block;font-size:12px;color:#657c86;margin-top:6px}.marketing-page :deep(.el-table){--el-table-header-bg-color:#e7eff5;--el-table-header-text-color:#40596a;--el-table-border-color:#cedde5;--el-fill-color-lighter:#f5f8fa;font-size:14px}.marketing-page :deep(.el-table .cell){padding:6px 10px}@media(max-width:800px){.form-grid{grid-template-columns:1fr}}
</style>
