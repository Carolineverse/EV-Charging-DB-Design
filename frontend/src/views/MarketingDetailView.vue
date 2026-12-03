<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { ElDatePicker, ElInputNumber, ElOption, ElRadioGroup, ElRadioButton, ElMessage, ElMessageBox } from 'element-plus'
import { request } from '../api'
import { useAuthStore } from '../stores/auth'
import { emptyMarketingDraft, marketingErrors, marketingState, operationRequests, type MarketingDraft, type MarketingDetail, type MarketingOptions } from '../marketing'
import { walletTime } from '../wallet'

const route = useRoute(), router = useRouter(), auth = useAuthStore(), requests = operationRequests()
const key = computed(() => String(route.params.id)), detail = ref<MarketingDetail | null>(null), options = ref<MarketingOptions | null>(null)
const form = reactive<MarketingDraft>(emptyMarketingDraft()), step = ref(0), busy = ref(false), acting = ref(false), error = ref(''), issues = ref<string[]>([]), opinion = ref(''), username = ref('')
type IssuePreview = { username: string; already_received: number; remaining: number; face_value: string; min_spend: string; valid_start_at: string; valid_end_at: string }
const issuePreview = ref<IssuePreview | null>(null), issuePayload = ref<ReturnType<ReturnType<typeof operationRequests>['body']> | null>(null)
const editable = computed(() => auth.user?.role_code === 'R03' && auth.hasPermission('PROMOTION_CREATE') && detail.value?.issued_quantity === 0 && (!detail.value.status || ['DRAFT', 'PAUSED'].includes(detail.value.status)))
const canReview = computed(() => auth.user?.role_code === 'R01' && auth.hasPermission('PROMOTION_REVIEW') && detail.value?.pending_review)
const canIssue = computed(() => auth.user?.role_code === 'R03' && auth.hasPermission('PROMOTION_ISSUE') && detail.value?.status === 'ACTIVE' && detail.value?.draft?.promotion_type === 'GENERAL')
let savedForm = '', sequence = 0
const dirty = computed(() => savedForm !== JSON.stringify(form))
const issueWindow = computed({ get: () => form.issue_start_at && form.issue_end_at ? [form.issue_start_at, form.issue_end_at] : [], set: (value: string[] | null) => { form.issue_start_at = value?.[0] ?? ''; form.issue_end_at = value?.[1] ?? '' } })
const validWindow = computed({ get: () => form.valid_start_at && form.valid_end_at ? [form.valid_start_at, form.valid_end_at] : [], set: (value: string[] | null) => { form.valid_start_at = value?.[0] ?? ''; form.valid_end_at = value?.[1] ?? '' } })
const stationNames = computed(() => form.station_ids.map(id => options.value?.stations.find(s => s.station_id === id)?.station_name ?? id).join('、'))
const memberNames = computed(() => form.member_level_scope === 'ALL' ? '全部用户' : form.member_level_ids.map(id => options.value?.levels.find(l => l.member_level_id === id)?.level_name ?? id).join('、'))
const steps = ['活动内容', '适用范围', '核对方案']
const records = computed(() => (detail.value?.history ?? []).map(item => ({ ...item, draft: item.result.draft as MarketingDraft | undefined })))
function historicalStations(draft: MarketingDraft) { return draft.station_ids.map(id => options.value?.stations.find(s => s.station_id === id)?.station_name ?? id).join('、') }
const actions: Record<string, string> = { PROMOTION_TASK_CREATE: '任务分派', PROMOTION_SAVE: '保存草稿', PROMOTION_SUBMIT: '提交审核', PROMOTION_REVIEW: '活动审核', PROMOTION_STATUS: '调整发放状态', PROMOTION_ISSUE: '定向发券' }
watch(username, () => { issuePreview.value = null; issuePayload.value = null })

async function load() {
  const ticket = ++sequence; busy.value = true; error.value = ''
  try {
    const [result, choices] = await Promise.all([request<MarketingDetail>(`/api/marketing/activities/${key.value}`), request<MarketingOptions>('/api/marketing/options')])
    if (ticket !== sequence) return
    detail.value = result; options.value = choices
    const draft = emptyMarketingDraft()
    if (result.draft) for (const field of Object.keys(draft) as (keyof MarketingDraft)[]) Object.assign(draft, { [field]: result.draft[field] })
    Object.assign(form, draft); savedForm = JSON.stringify(form); issuePreview.value = null; issuePayload.value = null
  } catch (e) { if (ticket === sequence) { detail.value = null; error.value = e instanceof Error ? e.message : '活动加载失败' } }
  finally { if (ticket === sequence) busy.value = false }
}
async function next() {
  issues.value = marketingErrors(form, step.value)
  if (issues.value.length) return
  if (step.value === 1) {
    acting.value = true
    try { const result = await request<{ valid: boolean; issues: string[] }>(`/api/service/marketing/activities/${key.value}/validate`, { method: 'POST', body: JSON.stringify(form) }); if (!result.valid) { issues.value = result.issues; return } }
    catch (e) { issues.value = [e instanceof Error ? e.message : '方案校验失败']; return }
    finally { acting.value = false }
  }
  step.value++
}
async function saveDraft(submit = false) {
  issues.value = marketingErrors(form, 2)
  if (issues.value.length || !detail.value) return
  acting.value = true
  try {
    let contentHash = detail.value.content_hash
    if (dirty.value || !detail.value.draft) {
      const saved = await request<{ content_hash: string }>(`/api/service/marketing/activities/${key.value}/save`, { method: 'POST', body: JSON.stringify(requests.body('save', { baseline_hash: contentHash, draft: form })) })
      contentHash = saved.content_hash; detail.value.content_hash = contentHash; savedForm = JSON.stringify(form)
      detail.value.draft = { ...JSON.parse(JSON.stringify(form)), target_audience: form.member_level_scope === 'ALL' ? 'ALL' : 'MEMBER' }
    }
    if (submit) await request(`/api/service/marketing/activities/${key.value}/submit`, { method: 'POST', body: JSON.stringify(requests.body('submit', { content_hash: contentHash })) })
    requests.clear('save'); requests.clear('submit'); await load(); ElMessage.success(submit ? '已提交审核' : '草稿已保存')
  } catch (e) { issues.value = [e instanceof Error ? e.message : '保存失败，请重试'] }
  finally { acting.value = false }
}
async function review(decision: 'APPROVED' | 'REJECTED') {
  issues.value = []
  if (!opinion.value.trim()) { issues.value = ['请填写审核意见']; return }
  if (!detail.value?.submission_id) return
  try { await ElMessageBox.confirm(decision === 'APPROVED' ? '通过后，客服可在发放时间内定向发券。确认通过？' : '确认驳回此方案？', '审核活动', { confirmButtonText: decision === 'APPROVED' ? '通过并启用' : '确认驳回', cancelButtonText: '返回核对', type: 'warning' }) } catch { return }
  acting.value = true
  try {
    await request(`/api/admin/marketing/activities/${key.value}/review`, { method: 'POST', body: JSON.stringify(requests.body('review', { submission_id: detail.value.submission_id, content_hash: detail.value.content_hash, decision, opinion: opinion.value.trim() })) })
    requests.clear('review'); opinion.value = ''; await load(); ElMessage.success(decision === 'APPROVED' ? '活动已通过审核' : '活动已驳回')
  } catch (e) { issues.value = [e instanceof Error ? e.message : '审核失败，请重试'] }
  finally { acting.value = false }
}
async function previewIssue() {
  issues.value = []
  if (!/^[A-Za-z0-9_-]{1,50}$/.test(username.value.trim())) { issues.value = ['请填写完整的平台车主账号']; return }
  if (!detail.value) return
  acting.value = true
  try {
    const payload = requests.body('issue', { username: username.value.trim(), content_hash: detail.value.content_hash })
    issuePreview.value = await request<IssuePreview>(`/api/service/marketing/activities/${key.value}/issue-preview`, { method: 'POST', body: JSON.stringify(payload) }); issuePayload.value = payload
  } catch (e) { issuePreview.value = null; issues.value = [e instanceof Error ? e.message : '发放资格核对失败'] }
  finally { acting.value = false }
}
async function issue() {
  if (!issuePayload.value || !issuePreview.value) return
  acting.value = true; issues.value = []
  try {
    await request(`/api/service/marketing/activities/${key.value}/issue`, { method: 'POST', body: JSON.stringify(issuePayload.value) })
    requests.clear('issue'); username.value = ''; issuePayload.value = null; issuePreview.value = null; await load(); ElMessage.success('优惠券已发放')
  } catch (e) { issues.value = [e instanceof Error ? e.message : '发放失败，请重试'] }
  finally { acting.value = false }
}
async function changeStatus(status: 'ACTIVE' | 'PAUSED' | 'ENDED') {
  if (!detail.value) return
  let reason: string
  try { const answer = await ElMessageBox.prompt(status === 'ENDED' ? '结束后不能恢复发放，已发券保留。请填写原因。' : '请填写调整原因。已发券的使用条件保持不变。', status === 'ACTIVE' ? '恢复发放' : status === 'PAUSED' ? '暂停发放' : '结束活动', { inputValidator: value => !!value?.trim() && value.trim().length <= 300 || '请填写300字以内的原因', confirmButtonText: '确认', cancelButtonText: '取消' }); reason = answer.value.trim() } catch { return }
  acting.value = true; issues.value = []
  try { await request(`/api/service/marketing/activities/${key.value}/status`, { method: 'POST', body: JSON.stringify(requests.body('status', { content_hash: detail.value.content_hash, status, reason })) }); requests.clear('status'); await load(); ElMessage.success('发放状态已更新') }
  catch (e) { issues.value = [e instanceof Error ? e.message : '状态调整失败'] }
  finally { acting.value = false }
}
onBeforeRouteLeave(async () => {
  if (acting.value && auth.token) return false
  if (!editable.value || !dirty.value) return true
  try { await ElMessageBox.confirm('离开后将丢失尚未保存的修改。', '离开编辑', { confirmButtonText: '离开', cancelButtonText: '继续编辑' }); return true } catch { return false }
})
onMounted(load)
</script>
<template>
  <div class="marketing-detail" v-loading="busy">
    <header class="page-header"><h1>{{ detail?.draft?.promotion_name || detail?.title || '营销活动' }}</h1><el-button :disabled="acting" @click="router.back()">返回列表</el-button></header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <template v-if="detail">
      <section class="panel activity-header"><div><span class="label">活动状态</span><el-tag :type="detail.pending_review ? 'warning' : detail.status === 'ACTIVE' ? 'success' : 'info'">{{ marketingState(detail) }}</el-tag></div><div><span class="label">发放数量</span><strong>{{ detail.issued_quantity }} / {{ detail.draft?.issue_quantity ?? '—' }}</strong></div><div v-if="auth.user?.role_code === 'R03' && auth.hasPermission('PROMOTION_CREATE') && detail.review_result === 'APPROVED' && detail.status !== 'ENDED'" class="status-actions"><el-button v-if="detail.status === 'ACTIVE'" :disabled="acting" @click="changeStatus('PAUSED')">暂停发放</el-button><el-button v-else :disabled="acting" @click="changeStatus('ACTIVE')">恢复发放</el-button><el-button :disabled="acting" @click="changeStatus('ENDED')">结束活动</el-button></div></section>
      <nav v-if="editable" class="edit-steps" aria-label="活动编辑步骤"><div v-for="(label, index) in steps" :key="label" :class="{ active: step === index, done: step > index }"><b>{{ index + 1 }}</b>{{ label }}</div></nav>
      <el-alert v-if="issues.length" type="error" :closable="false" show-icon><ul class="issue-list"><li v-for="item in issues" :key="item">{{ item }}</li></ul></el-alert>
      <section v-if="editable" class="panel form-panel">
        <h2>{{ steps[step] }}</h2>
        <div v-show="step === 0" class="form-grid">
          <label class="full">活动名称<el-input v-model="form.promotion_name" maxlength="100" placeholder="填写活动名称" :disabled="acting" /></label>
          <label>活动类型<select v-model="form.promotion_type" :disabled="acting"><option value="GENERAL">普通活动</option><option value="NEW_USER">新人券</option></select></label>
          <label>券面额（元）<el-input v-model="form.face_value" inputmode="decimal" placeholder="0.00" :disabled="acting" /></label><label>服务费使用门槛（元）<el-input v-model="form.min_spend" inputmode="decimal" placeholder="0.00" :disabled="acting" /></label>
          <label class="full">发放时间<el-date-picker v-model="issueWindow" type="datetimerange" value-format="YYYY-MM-DDTHH:mm:ss" range-separator="至" start-placeholder="开始发放" end-placeholder="结束发放" :disabled="acting" /></label>
          <label class="full">使用有效期<el-date-picker v-model="validWindow" type="datetimerange" value-format="YYYY-MM-DDTHH:mm:ss" range-separator="至" start-placeholder="开始使用" end-placeholder="截止使用" :disabled="acting" /></label>
          <label>发行总量（张）<el-input-number v-model="form.issue_quantity" :min="1" :max="2147483647" :precision="0" :disabled="acting" /></label>
        </div>
        <div v-show="step === 1" class="form-grid">
          <label class="full">适用场站<el-select v-model="form.station_ids" multiple filterable placeholder="选择适用场站" :disabled="acting"><el-option v-for="station in options?.stations" :key="station.station_id" :value="station.station_id" :label="station.station_name" /></el-select></label>
          <label class="full">适用用户<el-radio-group v-model="form.member_level_scope" :disabled="acting" @change="form.member_level_ids = []"><el-radio-button value="ALL">全部用户</el-radio-button><el-radio-button value="SPECIFIED">指定会员等级</el-radio-button></el-radio-group></label>
          <label v-if="form.member_level_scope === 'SPECIFIED'" class="full">会员等级<el-select v-model="form.member_level_ids" multiple filterable placeholder="选择会员等级" :disabled="acting"><el-option v-for="level in options?.levels" :key="level.member_level_id" :value="level.member_level_id" :label="level.level_name" /></el-select></label>
          <label class="full">使用说明<el-input v-model="form.redemption_rule" type="textarea" :rows="3" maxlength="500" show-word-limit placeholder="填写适用条件与使用说明" :disabled="acting" /></label>
        </div>
        <div v-if="step === 2" class="proposal-summary"><div class="offer"><strong>¥ {{ form.face_value }}</strong><span>服务费满 {{ form.min_spend }} 元 · 总量 {{ form.issue_quantity }} 张</span></div><dl class="facts"><div><dt>发放时间</dt><dd>{{ walletTime(form.issue_start_at) }} 至 {{ walletTime(form.issue_end_at) }}</dd></div><div><dt>使用有效期</dt><dd>{{ walletTime(form.valid_start_at) }} 至 {{ walletTime(form.valid_end_at) }}</dd></div><div><dt>适用场站</dt><dd>{{ stationNames }}</dd></div><div><dt>适用用户</dt><dd>{{ memberNames }}</dd></div><div><dt>使用说明</dt><dd>{{ form.redemption_rule }}</dd></div></dl></div>
        <footer class="action-footer"><el-button v-if="step > 0" :disabled="acting" @click="step--; issues = []">上一步</el-button><span class="save-state">{{ dirty ? '有未保存修改' : detail.draft ? '已保存' : '' }}</span><el-button v-if="step < 2" type="primary" :loading="acting" @click="next">下一步</el-button><template v-else><el-button :loading="acting" @click="saveDraft(false)">保存草稿</el-button><el-button type="primary" :loading="acting" @click="saveDraft(true)">保存并提交审核</el-button></template></footer>
      </section>
      <section v-else-if="detail.draft" class="panel"><header class="section-header"><h2>活动方案</h2></header><div class="offer"><strong>¥ {{ form.face_value }}</strong><span>服务费满 {{ form.min_spend }} 元 · 总量 {{ form.issue_quantity }} 张</span></div><dl class="facts"><div><dt>发放时间</dt><dd>{{ walletTime(form.issue_start_at) }} 至 {{ walletTime(form.issue_end_at) }}</dd></div><div><dt>使用有效期</dt><dd>{{ walletTime(form.valid_start_at) }} 至 {{ walletTime(form.valid_end_at) }}</dd></div><div><dt>适用场站</dt><dd>{{ stationNames }}</dd></div><div><dt>适用用户</dt><dd>{{ memberNames }}</dd></div><div><dt>使用说明</dt><dd>{{ form.redemption_rule }}</dd></div></dl></section>
      <section v-if="canReview" class="panel form-panel"><h2>审核意见</h2><el-input v-model="opinion" type="textarea" :rows="3" maxlength="500" show-word-limit placeholder="填写核对结论与意见" :disabled="acting" /><footer class="action-footer"><el-button :disabled="acting" @click="review('REJECTED')">驳回</el-button><el-button type="primary" :loading="acting" @click="review('APPROVED')">通过并启用</el-button></footer></section>
      <section v-if="canIssue" class="panel form-panel"><h2>定向发券</h2><div class="issue-target"><label>平台车主账号<el-input v-model="username" maxlength="50" placeholder="输入完整账号" :disabled="acting" /></label><el-button :loading="acting" @click="previewIssue">核对发放</el-button></div><template v-if="issuePreview"><dl class="facts issue-preview"><div><dt>接收账号</dt><dd>{{ issuePreview.username }}</dd></div><div><dt>本活动已获券</dt><dd>{{ issuePreview.already_received }} 张</dd></div><div><dt>本次发放</dt><dd>1 张 · ¥ {{ issuePreview.face_value }}</dd></div><div><dt>剩余发行名额</dt><dd>{{ issuePreview.remaining }} 张</dd></div></dl><footer class="action-footer"><el-button :disabled="acting" @click="issuePreview = null">返回修改</el-button><el-button type="primary" :loading="acting" @click="issue">确认发放一张</el-button></footer></template></section>
      <section class="panel"><header class="section-header"><h2>办理记录</h2></header><ol class="history"><li v-for="(item, index) in records" :key="index"><div><strong>{{ actions[item.action] ?? '业务办理' }}</strong><span>{{ item.staff_name }} · {{ walletTime(item.at) }}</span></div><p v-if="item.result.opinion || item.result.reason">{{ item.result.opinion || item.result.reason }}</p><p v-if="item.action === 'PROMOTION_REVIEW'">{{ item.result.decision === 'APPROVED' ? '审核通过' : '审核驳回' }}</p><p v-if="item.action === 'PROMOTION_ISSUE'">{{ item.result.username }} · 1 张 · ¥ {{ item.result.face_value }}</p><details v-if="item.draft"><summary>查看本次方案</summary><dl class="facts"><div><dt>活动名称</dt><dd>{{ item.draft.promotion_name }}</dd></div><div><dt>面额 / 门槛</dt><dd>¥ {{ item.draft.face_value }} / ¥ {{ item.draft.min_spend }}</dd></div><div><dt>发行总量</dt><dd>{{ item.draft.issue_quantity }} 张</dd></div><div><dt>发放时间</dt><dd>{{ walletTime(item.draft.issue_start_at) }} 至 {{ walletTime(item.draft.issue_end_at) }}</dd></div><div><dt>使用有效期</dt><dd>{{ walletTime(item.draft.valid_start_at) }} 至 {{ walletTime(item.draft.valid_end_at) }}</dd></div><div><dt>适用场站</dt><dd>{{ historicalStations(item.draft) }}</dd></div><div><dt>使用说明</dt><dd>{{ item.draft.redemption_rule }}</dd></div></dl></details></li></ol></section>
    </template>
  </div>
</template>
<style scoped>
.marketing-detail{display:grid;gap:22px;max-width:1040px;margin:auto;min-width:0}.page-header,.section-header{display:flex;align-items:center;justify-content:space-between;gap:16px}.page-header h1{margin:0;font-size:28px;overflow-wrap:anywhere}.marketing-detail h2{font-size:18px;margin:0 0 24px}.section-header h2{margin:0}.section-header{margin-bottom:22px}.marketing-detail .panel{border:1px solid #b9cdd2;border-radius:12px;background:#fff;padding:26px;box-shadow:0 3px 12px #23454f0a;min-width:0}.activity-header{display:flex;align-items:center;gap:36px}.activity-header>div{display:flex;align-items:center;gap:12px;font-size:14px}.label{color:#526977}.activity-header .status-actions{margin-left:auto;gap:0}.edit-steps{display:flex;justify-content:space-between;background:#e6eef2;border:1px solid #b2c8d1;border-radius:12px;padding:22px 28px;gap:20px}.edit-steps>div{display:flex;align-items:center;gap:12px;font-size:16px;color:#526977;flex:1}.edit-steps b{display:grid;place-items:center;border:1px solid #a9c0cd;background:#fff;width:36px;height:36px;border-radius:50%;font-weight:600}.edit-steps .active{color:#0d7365;font-weight:600}.edit-steps .active b{background:#137d70;border-color:#137d70;color:#fff}.edit-steps .done b{background:#d6ece5;border-color:#83b9ad;color:#0d7365}.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:24px}.form-grid label,.issue-target label{display:grid;gap:10px;font-size:14px;font-weight:500;min-width:0}.form-grid .full{grid-column:1/-1}.form-panel :deep(.el-input__wrapper),.form-panel :deep(.el-select__wrapper),.form-panel :deep(.el-textarea__inner){background:#edf3f8;box-shadow:0 0 0 1px #91acbe inset;min-height:42px}.form-panel :deep(.el-date-editor),.form-panel :deep(.el-select),.form-panel :deep(.el-input-number){width:100%}.form-panel :deep(.el-date-editor.el-range-editor){background:#edf3f8;box-shadow:0 0 0 1px #91acbe inset;min-height:42px}.form-panel :deep(.el-range-input){background:transparent}.action-footer{display:flex;align-items:center;justify-content:flex-end;gap:8px;border-top:1px solid #cedde5;padding-top:22px;margin-top:26px}.save-state{margin-right:auto;color:#657c86;font-size:12px}.offer{display:flex;align-items:center;gap:24px;background:#dcefe8;border:1px solid #9cc5b8;border-radius:10px;padding:20px 24px;margin-bottom:22px;color:#115f52}.offer strong{font-size:30px;font-variant-numeric:tabular-nums}.offer span{font-size:14px}.facts{margin:0;border:1px solid #c1d3df;border-radius:10px;background:#eaf2f8;padding:0 20px}.facts>div{display:flex;justify-content:space-between;gap:24px;border-bottom:1px solid #cbdce6;padding:16px 0;font-size:14px}.facts>div:last-child{border:0}.facts dt{color:#405b6b;white-space:nowrap;flex-shrink:0}.facts dd{margin:0;text-align:right;line-height:1.7;white-space:pre-wrap;overflow-wrap:anywhere}.issue-list{margin:0;padding-left:18px;line-height:1.8}.issue-target{display:flex;align-items:flex-end;gap:16px}.issue-target label{flex:1}.issue-target>.el-button{height:42px}.issue-preview{margin-top:22px}.history{list-style:none;padding:0;margin:0;border-left:2px solid #b5cdd4}.history li{padding:0 0 22px 22px;margin-bottom:20px;border-bottom:1px solid #d5e2e8;position:relative}.history li::before{content:'';position:absolute;left:-6px;top:4px;width:10px;height:10px;border-radius:50%;background:#137d70;border:2px solid #fff}.history li:last-child{margin:0;border:0;padding-bottom:0}.history li>div{display:flex;justify-content:space-between;gap:20px;font-size:14px}.history strong{font-weight:600}.history span,.history p{font-size:13px;color:#526977}.history p{line-height:1.7;white-space:pre-wrap;margin:12px 0 0}.history details{margin-top:12px;font-size:13px;color:#526977}.history summary{cursor:pointer;color:#0d7365}.history pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#edf3f7;border:1px solid #c1d3df;border-radius:8px;padding:16px;font:inherit}@media(max-width:800px){.activity-header{flex-wrap:wrap;gap:18px}.activity-header .status-actions{margin-left:0}.form-grid{grid-template-columns:1fr}.edit-steps{padding:18px;gap:12px}.edit-steps>div{font-size:14px;gap:8px}.offer{flex-wrap:wrap}.history li>div{flex-wrap:wrap;gap:8px}}
</style>
