<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRouter } from 'vue-router'
import type {Comparison} from '../tariffs'
import TariffPriceTable from '../components/TariffPriceTable.vue'
import { ElSelectV2, ElMessage, ElMessageBox, ElTooltip, ElConfigProvider, ElForm, ElFormItem, ElDatePicker, ElTimePicker, ElInputNumber, ElOption } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { request } from '../api'
import { coverageError } from '../tariffCoverage'
const stations = ref<{station_id:string;station_name:string;status:string}[]>([])
const serverTime = ref('')
const error = ref('')
const validationError=ref('')
function showValidation(message:string) {
  error.value='';validationError.value=message
  ElMessage.warning({message,duration:4500,showClose:true})
}
const busy = ref(false)
const step = ref(1)
const storageEnabled = ref(false)
const reviewEnabled=ref(false)
const reviewLabels:Record<string,string>={DRAFT:'草稿',PENDING:'待审核',APPROVED:'已通过 · 未发布',PUBLISHED:'已发布',REJECTED:'已驳回',STALE:'需重新提交'}
const router=useRouter()
const editing = ref(true)
const draftId = ref<string>(crypto.randomUUID())
const revision = ref<string|null>(null)
const baseline = ref('')
const page = ref(1)
const total = ref(0)
const savedMessage = ref('')
const comparisonData=ref<Comparison|null>(null)
async function loadComparison(id:string) {
  error.value='';busy.value=true
  try { comparisonData.value=await request<Comparison>(`/api/admin/tariffs/drafts/${id}/comparison`) }
  catch(e) { comparisonData.value=null;error.value=e instanceof Error?e.message:'价格对比加载失败' }
  finally { busy.value=false }
}
async function submitReview() {
  if(busy.value || !comparisonData.value)return
  try { await ElMessageBox.confirm('提交后由另一位管理员审核。内容修改后须重新提交。','提交价格审核',{confirmButtonText:'提交',cancelButtonText:'取消'}) } catch { return }
  busy.value=true;error.value=''
  try {
    const data=await request<{request_id:string}>(`/api/admin/tariffs/drafts/${comparisonData.value.draft_id}/submit-review`,{method:'POST',body:JSON.stringify({revision:comparisonData.value.revision,comparison_hash:comparisonData.value.baseline_hash})})
    await router.push(`/admin/price-reviews/${data.request_id}`)
  }catch(e){error.value=e instanceof Error?e.message:'提交失败，请刷新对比后重试'}finally{busy.value=false}
}
const items = ref<{draft_id:string;station_name:string;effective_from:string;start_date:string|null;end_date:string|null;updated_by:string;updated_at:string}[]>([])
const stepNames = ['适用场站', '分时价格', '核对方案']
const result = ref<{errors:string[];validation_passed:boolean;notice:string;currently_charging_orders:number;replacing_versions:Record<string,unknown>[];scheduled_versions:Record<string,unknown>[]} | null>(null)
const draft = reactive({station_id:'',effective_from:'',start_date:'',end_date:null as string|null,free_minutes:0,minimum_amount:'0.00',reason:'',periods:[
  {start:'00:00:00',end:'12:00:00',electricity:'',service:'',period_type:''},
  {start:'12:00:00',end:'24:00:00',electricity:'',service:'',period_type:''},
]})
const legacyTime=ref('')
const endTimes=Array.from({length:1441},(_,minute)=>({value:minute===1440?'24:00:00':`${String(Math.floor(minute/60)).padStart(2,'0')}:${String(minute%60).padStart(2,'0')}:00`,label:minute===1440?'24:00（当天结束）':`${String(Math.floor(minute/60)).padStart(2,'0')}:${String(minute%60).padStart(2,'0')}`}))
function endOptions(value:string) { return endTimes.some(o=>o.value===value)||!value ? endTimes : [{value,label:value},...endTimes] }
const dateLabel=computed(()=>draft.start_date ? `${draft.start_date} — ${draft.end_date??'请选择结束日期'}` : '请重新选择日期')
function requestDraft() {
  return {...draft,effective_from:draft.start_date+'T00:00:00',periods:draft.periods.map(p=>({start:p.start,end:p.end,electricity:p.electricity,service:p.service,period_type:p.period_type||null}))}
}
function validateEditor() {
  if(!draft.start_date || !draft.end_date)return '请选择适用日期'
  if(draft.end_date && draft.end_date<draft.start_date)return '结束日期不能早于开始日期'
  return coverageError(draft.periods)
}
baseline.value=JSON.stringify(draft)
const dirty=computed(()=>editing.value && JSON.stringify(draft)!==baseline.value)
async function canDiscard() {
  if(!dirty.value)return true
  try { await ElMessageBox.confirm('当前修改尚未保存，是否离开？','未保存的修改',{confirmButtonText:'离开',cancelButtonText:'继续编辑',type:'warning'});return true } catch { return false }
}
onBeforeRouteLeave(()=>canDiscard())
function beforeUnload(event:BeforeUnloadEvent) { if(dirty.value) { event.preventDefault();event.returnValue='' } }
onMounted(()=>window.addEventListener('beforeunload',beforeUnload))
onUnmounted(()=>window.removeEventListener('beforeunload',beforeUnload))
async function loadList() {
  try { const data=await request<{items:typeof items.value;total:number}>(`/api/admin/tariffs/drafts?page=${page.value}`);items.value=data.items;total.value=data.total }
  catch(e) { error.value=e instanceof Error?e.message:'草稿加载失败' }
}
async function backToList() {
  if(!await canDiscard())return
  editing.value=false;comparisonData.value=null;error.value='';validationError.value='';await loadList()
}
function newDraft() {
  Object.assign(draft,{station_id:'',effective_from:'',start_date:'',end_date:null as string|null,free_minutes:0,minimum_amount:'0.00',reason:'',periods:[{start:'00:00:00',end:'12:00:00',electricity:'',service:'',period_type:''},{start:'12:00:00',end:'24:00:00',electricity:'',service:'',period_type:''}]})
  legacyTime.value='';baseline.value=JSON.stringify(draft);draftId.value=crypto.randomUUID();revision.value=null;step.value=1;error.value='';validationError.value='';savedMessage.value='';editing.value=true
}
async function openDraft(id:string) {
  error.value='';validationError.value='';busy.value=true
  try { const data=await request<{draft:typeof draft;revision:string}>(`/api/admin/tariffs/drafts/${id}`);Object.assign(draft,{...data.draft,start_date:data.draft.start_date??'',end_date:data.draft.end_date??null,periods:data.draft.periods.map(p=>({...p,period_type:p.period_type??'',end:('end_of_day' in p && p.end_of_day)?'24:00:00':p.end}))});legacyTime.value=data.draft.start_date?'':data.draft.effective_from;baseline.value=JSON.stringify(draft);draftId.value=id;revision.value=data.revision;step.value=1;editing.value=true;comparisonData.value=null;savedMessage.value='' }
  catch(e) { error.value=e instanceof Error?e.message:'草稿加载失败' }
  finally { busy.value=false }
}
async function saveDraft() {
  if(busy.value)return
  const invalid=validateEditor();if(invalid){showValidation(invalid);return}
  if(!draft.reason.trim()) { showValidation('请填写调整原因后保存。');return }
  busy.value=true;error.value=''
  try {
    await request(`/api/admin/tariffs/drafts/${draftId.value}`,{method:'POST',body:JSON.stringify({draft:requestDraft(),revision:revision.value})})
    baseline.value=JSON.stringify(draft);editing.value=false;savedMessage.value='草稿已保存，尚未发布';page.value=1;await loadList()
  } catch(e) { error.value=e instanceof Error?e.message:'保存失败，填写内容已保留' }
  finally { busy.value=false }
}
watch(draft, () => { result.value=null;validationError.value='' })
const stationName = computed(() => stations.value.find(s=>s.station_id===draft.station_id)?.station_name ?? '尚未选择')
function totalPrice(e:string,s:string) {
  if(!/^\d+(\.\d{1,4})?$/.test(e) || !/^\d+(\.\d{1,4})?$/.test(s)) return '待填写'
  return (Number(e)+Number(s)).toFixed(4).replace(/0+$/,'').replace(/\.$/,'')+' 元/度'
}
function next() {
  error.value='';validationError.value=''
  if(step.value===1 && (!draft.station_id || !draft.start_date || !draft.end_date)) {showValidation('请选择场站、开始日期和结束日期');return}
  if(step.value===1 && draft.end_date && draft.end_date<draft.start_date){showValidation('结束日期不能早于开始日期');return}
  if(step.value===2 && draft.periods.some(p=>!p.period_type)){showValidation('请为每个时段选择峰、平或谷');return}
  if(step.value===2){const invalid=coverageError(draft.periods);if(invalid){showValidation(invalid);return}}
  if(step.value===2 && draft.periods.some(p=>!p.start||!p.end||!/^\d+(\.\d{1,4})?$/.test(p.electricity)||!/^\d+(\.\d{1,4})?$/.test(p.service))) { showValidation('请为每个时段选择起止时间，并填写电费、服务费。金额须非负，最多四位小数。');return }
  step.value=Math.min(3,step.value+1)
}
onMounted(async () => {
  try { const data=await request<{stations:typeof stations.value;server_time:string;draft_storage_enabled:boolean;review_enabled:boolean}>('/api/admin/tariffs/options'); stations.value=data.stations;serverTime.value=data.server_time;storageEnabled.value=data.draft_storage_enabled;reviewEnabled.value=data.review_enabled;if(storageEnabled.value){editing.value=false;await loadList()} }
  catch(e) { error.value=e instanceof Error ? e.message : '加载失败' }
})
async function preview() {
  if(busy.value)return
  const invalid=validateEditor();if(invalid){showValidation(invalid);return}
  if(!draft.reason.trim()) { showValidation('请填写本次价格调整的原因。');return }
  busy.value=true;error.value='';result.value=null
  try { result.value=await request('/api/admin/tariffs/preview',{method:'POST',body:JSON.stringify(requestDraft())}) }
  catch(e) { error.value=e instanceof Error ? e.message : '预览失败' }
  finally { busy.value=false }
}
</script>
<template>
  <el-config-provider :locale="zhCn">
  <div class="tariff-page">
    <header class="plan-header"><div><h1>{{comparisonData?'价格对比':editing?'设置充电价格':'价格草稿'}}</h1><p v-if="editing" class="plan-draft-note">{{storageEnabled?(dirty?'有未保存的修改':'编辑后可保存草稿'):'临时方案，离开后不保留'}}</p></div><el-button v-if="!editing && !comparisonData" type="primary" :disabled="busy" @click="newDraft">新建草稿</el-button><el-button v-else-if="storageEnabled" :disabled="busy" @click="backToList">返回列表</el-button><span v-else class="plan-badge">未发布</span></header>
    <el-alert v-if="savedMessage && !editing && !comparisonData" :title="savedMessage" type="success" :closable="false"/>
    <section v-if="!editing && !comparisonData" class="panel">
      <el-table :data="items" v-loading="busy" empty-text="暂无价格草稿，点击“新建草稿”开始">
        <el-table-column prop="station_name" label="场站" min-width="180"/>
        <el-table-column label="适用日期" min-width="210"><template #default="{row}">{{row.start_date ? `${row.start_date} — ${row.end_date??'待补结束日期'}` : `旧时刻：${row.effective_from.replace('T',' ')}`}}</template></el-table-column>
        <el-table-column prop="updated_by" label="修改人" min-width="130"/>
        <el-table-column v-if="reviewEnabled" label="审核状态" min-width="150"><template #default="{row}">{{reviewLabels[row.review_state]??'草稿'}}</template></el-table-column>
        <el-table-column label="修改时间" min-width="170"><template #default="{row}">{{row.updated_at.replace('T',' ').split('.')[0]}}</template></el-table-column>
        <el-table-column label="操作" width="190"><template #default="{row}"><el-button link type="primary" :disabled="busy" @click="openDraft(row.draft_id)">继续编辑</el-button><el-button link type="primary" :disabled="busy" @click="loadComparison(row.draft_id)">价格对比</el-button></template></el-table-column>
      </el-table>
      <el-pagination v-if="total>20" v-model:current-page="page" :page-size="20" :total="total" layout="prev,pager,next" @current-change="loadList"/>
    </section>
    <section v-if="comparisonData" class="panel comparison-panel" v-loading="busy">
      <h2>{{comparisonData.station_name}}</h2>
      <p class="tariff-hint">{{comparisonData.start_date}} — {{comparisonData.end_date}} · 仅比较已保存内容，尚未审核或发布</p>
      <p class="tariff-hint">原价基准：开始日全天适用的公共版本。后续日期的价格计划仍须单独检查。</p>
      <TariffPriceTable :value="comparisonData"/>
      <details class="result-details"><summary>检查结果{{comparisonData.errors.length?`（${comparisonData.errors.length}项待处理）`:''}}</summary><p v-if="!comparisonData.errors.length">检查通过，尚未审核或发布。</p><p v-for="message in comparisonData.errors" :key="message">{{message}}</p><p>调整原因：{{comparisonData.reason}}</p><p>基准版本：{{comparisonData.baseline_version??'无法确定'}} · 查询时间：{{comparisonData.checked_at.replace('T',' ').split('.')[0]}}</p></details>
      <footer class="plan-actions"><el-button :disabled="busy" @click="loadComparison(comparisonData.draft_id)">刷新对比</el-button><div><el-button :disabled="busy" @click="openDraft(comparisonData.draft_id)">继续编辑</el-button><el-button v-if="reviewEnabled" type="primary" :disabled="busy || comparisonData.errors.some(e=>!(comparisonData?.publication_warnings??[]).includes(e))" @click="submitReview">提交审核</el-button></div></footer>
    </section>

    <nav v-if="editing" class="plan-steps" aria-label="价格方案步骤"><div v-for="(name,index) in stepNames" :key="name" :class="{active:step===index+1,done:step>index+1}" :aria-current="step===index+1?'step':undefined"><b>{{index+1}}</b><span>{{name}}</span></div></nav>
    <el-alert v-if="error" :title="error" type="error" :closable="false"/>
    <div v-if="editing" class="plan-layout">
    <section class="panel plan-editor">
      <el-form label-position="top" :disabled="busy">
      <div v-if="step===1">
        <h2>适用场站</h2>
        <el-form-item label="场站"><el-select v-model="draft.station_id" filterable placeholder="搜索并选择营业中的场站"><el-option v-for="s in stations" :key="s.station_id" :value="s.station_id" :label="`${s.station_name} · ${s.station_id}`" :disabled="s.status!=='OPERATING'"/></el-select></el-form-item>
        <el-alert v-if="legacyTime" :title="`旧草稿生效时刻：${legacyTime.replace('T',' ')}。请重新选择日期，原记录不会自动改写。`" type="warning" :closable="false"/>
        <div class="tariff-fields">
          <el-form-item label="开始日期"><el-date-picker v-model="draft.start_date" type="date" :editable="false" value-format="YYYY-MM-DD" placeholder="选择开始日期"/></el-form-item>
          <el-form-item label="结束日期"><el-date-picker v-model="draft.end_date" type="date" :editable="false" value-format="YYYY-MM-DD" placeholder="选择结束日期"/></el-form-item>
        </div>
        <p class="tariff-hint">包含开始日和结束日；每天使用下一步设置的分时价格。</p>
      </div>
      <div v-if="step===2">
        <h2>分时价格</h2><p class="plan-intro">每天重复，时段需覆盖全天且不能重叠。</p>
        <article v-for="(period,index) in draft.periods" :key="index" class="price-period">
          <header><strong><span class="period-dot"/>时段 {{index+1}}</strong><el-button link :disabled="draft.periods.length<=1" @click="draft.periods.splice(index,1)">删除</el-button></header>
          <el-form-item label="时段类型"><el-select v-model="period.period_type" placeholder="选择峰、平或谷" :aria-label="`第${index+1}段类型`"><el-option v-for="kind in ['峰','平','谷']" :key="kind" :label="kind" :value="kind"/></el-select></el-form-item>
          <div class="tariff-fields period-times">
            <el-form-item label="开始时间"><el-time-picker v-model="period.start" :editable="false" :clearable="false" value-format="HH:mm:ss" format="HH:mm:ss" placeholder="选择开始时间" :aria-label="`第${index+1}段开始时间`"/></el-form-item>
            <el-form-item label="结束时间"><el-select-v2 v-model="period.end" :options="endOptions(period.end)" filterable placeholder="选择结束时间" :aria-label="`第${index+1}段结束时间`"/></el-form-item>
          </div>
          <span v-if="period.start && period.end && period.end!=='24:00:00' && period.end<period.start" class="overnight-note">结束时间为次日 {{period.end.slice(0,5)}}</span>
          <div class="price-equation"><el-form-item label="电费 / 元每度"><el-input v-model="period.electricity" placeholder="例如 0.85" :aria-label="`第${index+1}段电费`"/></el-form-item><span>＋</span><el-form-item label="服务费 / 元每度"><el-input v-model="period.service" placeholder="例如 0.30" :aria-label="`第${index+1}段服务费`"/></el-form-item><span>＝</span><div class="price-total"><small>合计</small><strong>{{totalPrice(period.electricity,period.service)}}</strong></div></div>
        </article>
        <el-button plain :disabled="draft.periods.length>=48" @click="draft.periods.push({start:'',end:'',electricity:'',service:'',period_type:''})">＋ 添加时段</el-button>
        <details class="optional-fees"><summary>其他收费设置</summary><div class="tariff-fields">
          <el-form-item label="免费服务时长 / 分钟"><template #label>免费服务时长 / 分钟 <el-tooltip content="0表示不免。仅免服务费，电费仍按实际电量收取。" trigger="click"><button type="button" class="field-help" aria-label="查看免费服务时长说明">?</button></el-tooltip></template><el-input-number v-model="draft.free_minutes" :min="0" :max="1440" :precision="0"/></el-form-item>
          <el-form-item label="最低收费 / 元"><template #label>最低收费 / 元 <el-tooltip content="0表示不设最低收费。有电量才适用，不足时补差，并非另外加收。" trigger="click"><button type="button" class="field-help" aria-label="查看最低收费说明">?</button></el-tooltip></template><el-input v-model="draft.minimum_amount"/></el-form-item>
        </div></details>
      </div>
      <div v-if="step===3">
        <h2>核对方案</h2>
        <div class="review-facts"><p><span>适用场站</span><strong>{{stationName}}</strong></p><p><span>适用日期</span><strong>{{dateLabel}}</strong></p><p><span>免费服务时长 / 最低收费</span><strong>{{draft.free_minutes}} 分钟 / {{draft.minimum_amount}} 元</strong></p></div>
        <div v-for="(period,index) in draft.periods" :key="index" class="review-period"><span>{{period.period_type||'待补类型'}} · {{period.start.slice(0,5)}} — {{period.end.slice(0,5)}}{{period.end!=='24:00:00' && period.end<period.start?'（次日）':''}}</span><strong>{{totalPrice(period.electricity,period.service)}}</strong></div>
        <el-form-item label="调整原因"><el-input v-model="draft.reason" type="textarea" :rows="3" maxlength="1000" show-word-limit placeholder="填写本次调价原因"/></el-form-item>
        <el-button :loading="busy" @click="preview">检查方案</el-button><el-button v-if="storageEnabled" type="primary" :loading="busy" @click="saveDraft">保存草稿</el-button>
        <section v-if="result" class="plan-result" aria-live="polite">
          <h3>{{result.validation_passed?'✓ 检查通过 · 尚未发布':'请处理以下问题'}}</h3>
          <el-alert v-for="message in result.errors" :key="message" :title="message" type="warning" :closable="false"/>
          <details class="result-details"><summary>查看详情</summary><p>新价格生效后，新订单及在充订单的后续费用段使用新单价；免费时长和最低收费沿用启动规则。</p><p>当前充电：{{result.currently_charging_orders}} 笔（本次查询快照）</p><p>需衔接旧版本：{{result.replacing_versions.length}} 个；后续计划：{{result.scheduled_versions.length}} 个。</p><p v-for="v in result.replacing_versions" :key="String(v.rule_version_id)">旧版本 {{v.rule_version_id}}：{{String(v.effective_from).replace('T',' ')}} 起</p><p v-for="v in result.scheduled_versions" :key="String(v.rule_version_id)">已有计划 {{v.rule_version_id}}：{{String(v.effective_from).replace('T',' ')}} 起</p></details>
        </section>
      </div>
      <el-alert v-if="validationError" class="validation-feedback" :title="validationError" type="warning" :closable="false" show-icon aria-live="assertive"/>
      <footer class="plan-actions"><el-button v-if="step>1" :disabled="busy" @click="step--;error='';validationError=''">{{step===3?'返回修改':'上一步'}}</el-button><span v-else/><el-button v-if="step<3" type="primary" @click="next">下一步</el-button></footer>
      </el-form>
    </section>

    </div>
  </div>
  </el-config-provider>
</template>

<style scoped>
.tariff-page { display: grid; gap: 22px; }
.tariff-page .page-intro { margin-bottom: 0; }
.tariff-section-heading { display: flex; align-items: flex-start; gap: 12px; margin-bottom: 22px; }
.tariff-section-heading h2 { font-size: 20px; margin: 0 0 6px; }
.tariff-section-heading p { margin: 0; color: #536b73; font-size: 14px; line-height: 1.6; }
.tariff-step { display: grid; place-items: center; flex: 0 0 34px; height: 34px; border-radius: 10px; background: #e0f2ec; color: #116d60; font-weight: 700; }
.tariff-fields { display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap: 0 28px; margin-bottom: 20px; padding-bottom: 12px; border-bottom: 1px solid #dce5e9; }
.tariff-hint { display: block; margin-top: 7px; color: #526774; font-size: 12px; line-height: 1.5; }
.tariff-page :deep(.el-form-item__label) { color: #223d48; font-weight: 600; padding-bottom: 9px; }
.tariff-page :deep(.el-select), .tariff-page :deep(.el-date-editor.el-input), .tariff-page :deep(.el-input-number) { width: 100%; }
.tariff-page :deep(.el-input__wrapper), .tariff-page :deep(.el-select__wrapper) { min-height: 44px; border-radius: 8px; background: #f7fafc; box-shadow: 0 0 0 1px #95aab7 inset; }
.tariff-page :deep(.el-input__wrapper:hover), .tariff-page :deep(.el-select__wrapper:hover) { box-shadow: 0 0 0 1px #477b83 inset; background: #f0f8f7; }
.tariff-page :deep(.el-input__wrapper.is-focus), .tariff-page :deep(.el-select__wrapper.is-focused) { box-shadow: 0 0 0 2px #147d70 inset; background: #fff; }
.tariff-page :deep(.el-input__inner), .tariff-page :deep(.el-select__selected-item) { color: #213d48; }
.tariff-page :deep(.el-input__inner::placeholder), .tariff-page :deep(.el-select__placeholder.is-transparent) { color: #617784; }
.tariff-page :deep(.el-input__prefix), .tariff-page :deep(.el-select__caret) { color: #316d78; font-size: 17px; }
.tariff-page :deep(.el-date-editor .el-input__inner) { cursor: pointer; }
.tariff-page :deep(.el-table th.el-table__cell) { background: #eaf1f5; color: #284654; height: 48px; }
.tariff-page :deep(.el-table .el-date-editor.el-input) { width: 100%; }
.tariff-page :deep(.el-table .el-cell) { padding: 12px 10px; }
.tariff-page :deep(.el-textarea__inner) { background: #f7fafc; box-shadow: 0 0 0 1px #95aab7 inset; border-radius: 8px; padding: 12px; }
.tariff-page :deep(.el-textarea__inner:focus) { box-shadow: 0 0 0 2px #147d70 inset; }
.tariff-period-footer { display: flex; flex-wrap: wrap; align-items: center; gap: 14px; margin: 16px 0; color: #526774; font-size: 13px; }
.tariff-guidance { background: #eef6f5; border-left: 3px solid #208476; border-radius: 4px; padding: 12px 16px; color: #365e61; line-height: 1.7; font-size: 13px; margin-bottom: 24px; }
@media(max-width: 760px) { .tariff-fields { grid-template-columns: 1fr; } }

.plan-header { display:flex; justify-content:space-between; align-items:flex-start; gap:20px; }
.plan-header h1 { font-size:28px; margin-bottom:10px; }.plan-header p:last-child { color:#536b73; line-height:1.7; margin:0; }
.plan-badge { flex-shrink:0; background:#fff2d9; color:#815719; padding:8px 14px; border-radius:20px; font-size:13px; }
.plan-status { display:flex; flex-wrap:wrap; gap:8px 20px; background:#eaf5f0; color:#28584d; padding:15px 20px; border-radius:10px; font-size:13px; line-height:1.7; }
.plan-steps { display:flex; padding:20px; background:white; border:1px solid #dce5e9; border-radius:12px; gap:20px; }.plan-steps>div { flex:1; display:flex; align-items:center; gap:10px; color:#657881; }.plan-steps b { display:grid; place-items:center; width:30px; height:30px; border-radius:50%; background:#edf1f3; }.plan-steps .active { color:#0c7060; font-weight:700; }.plan-steps .active b { background:#147d70; color:white; }.plan-steps .done b { background:#dcefe8; color:#147d70; }
.plan-layout { display:grid; grid-template-columns:minmax(0,1fr) 270px; gap:22px; align-items:start; }.plan-editor { min-width:0; }.plan-editor h2 { font-size:21px; line-height:1.5; }.plan-intro { color:#526774; font-size:14px; line-height:1.8; margin-bottom:26px; }.plan-help { font-size:14px; line-height:1.8; background:#f7faf9; }.plan-help hr { border:0; border-top:1px solid #dce5e9; margin:22px 0; }.plan-help small { color:#526774; }
.price-period { border:1px solid #bacdd1; border-radius:12px; margin-bottom:18px; padding:18px; }.price-period>header { display:flex; justify-content:space-between; align-items:center; margin-bottom:18px; }.period-dot { display:inline-block; width:9px; height:9px; background:#198578; border-radius:50%; margin-right:8px; }.period-times { padding:0; border:0; margin:0; }.price-equation { display:grid; grid-template-columns:minmax(0,1fr) auto minmax(0,1fr) auto minmax(110px,1fr); gap:10px; align-items:center; }.price-equation .el-form-item { margin:0; }.price-equation>span { margin-top:24px; color:#6c858b; }.price-total { align-self:end; padding:8px; background:#eaf5f1; border-radius:8px; }.price-total small { display:block; margin-bottom:5px; color:#536b73; }.price-total strong { color:#126d60; font-size:18px; }.overnight-note { display:block; font-size:12px; color:#39736d; margin-bottom:15px; }
.optional-fees { margin-top:26px; border-top:1px solid #dce5e9; padding-top:20px; }.optional-fees summary { cursor:pointer; color:#355a65; font-weight:600; margin-bottom:20px; }.optional-fees .tariff-fields { margin:0; border:0; }.plan-actions { display:flex; justify-content:space-between; gap:15px; align-items:center; border-top:1px solid #dce5e9; margin-top:30px; padding-top:22px; }.plan-actions span { font-size:12px; color:#526774; }.review-facts { background:#f3f7f8; padding:16px; border-radius:8px; margin-bottom:18px; }.review-facts p { display:flex; justify-content:space-between; flex-wrap:wrap; gap:10px; font-size:14px; }.review-facts p:last-child { margin:0; }.review-facts span { color:#526774; }.review-period { display:flex; justify-content:space-between; flex-wrap:wrap; gap:10px; padding:16px 0; border-bottom:1px solid #dce5e9; }.review-period:last-of-type { margin-bottom:22px; }.plan-result { margin-top:24px; padding:18px; background:#f0f7f4; border-radius:10px; font-size:14px; line-height:1.8; }
@media(max-width:1100px) { .plan-layout { grid-template-columns:1fr; }.plan-help { order:2; } }
@media(max-width:650px) { .plan-header { flex-direction:column; }.plan-steps { gap:8px; padding:12px; font-size:12px; }.plan-steps>div { flex-direction:column; align-items:flex-start; }.price-equation { grid-template-columns:1fr; }.price-equation>span { display:none; }.price-total { margin-top:10px; } }

/* Keep the action area focused; explanations are opt-in. */
.tariff-page { max-width:1040px; margin:auto; gap:20px; }
.plan-layout { display:block; }.plan-header { align-items:center; }.plan-header h1 { margin:0 0 8px; }
.plan-header .plan-draft-note { color:#61727b; font-size:13px; }
.plan-editor h2 { font-size:19px; margin-bottom:24px; }
.plan-actions:has(>span:only-child) { display:none; }
.field-help { display:inline-grid; place-items:center; width:18px; height:18px; margin-left:5px; border:1px solid #819da5; border-radius:50%; color:#476971; background:white; font-size:12px; cursor:pointer; }
.field-help:focus-visible { outline:2px solid #147d70; outline-offset:3px; }
.result-details { margin-top:12px; font-size:13px; }.result-details summary { cursor:pointer; color:#376b63; }.result-details p { margin:12px 0 0; }
.plan-result h3 { margin:0; font-size:16px; }.plan-result .el-alert { margin-top:10px; }

.tariff-page :deep(.el-select-v2) { width:100%; }
.tariff-page :deep(.el-select-v2__wrapper) { min-height:44px; background:#f7fafc; border-radius:8px; box-shadow:0 0 0 1px #95aab7 inset; }
.validation-feedback { margin-top:20px; }
.comparison-panel h2 { font-size:20px; }
.comparison-fees { margin-top:20px; }
.price-detail { margin:12px 20px; color:#526774; line-height:1.8; font-size:13px; }
</style>
