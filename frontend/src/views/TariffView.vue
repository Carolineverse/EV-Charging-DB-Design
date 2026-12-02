<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElConfigProvider, ElForm, ElFormItem, ElDatePicker, ElTimePicker, ElInputNumber, ElOption } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { request } from '../api'
const stations = ref<{station_id:string;station_name:string;status:string}[]>([])
const serverTime = ref('')
const error = ref('')
const busy = ref(false)
const step = ref(1)
const stepNames = ['选择场站与日期', '设置每天的价格', '检查价格方案']
const result = ref<{errors:string[];validation_passed:boolean;notice:string;currently_charging_orders:number;replacing_versions:Record<string,unknown>[];scheduled_versions:Record<string,unknown>[]} | null>(null)
const draft = reactive({station_id:'',effective_from:'',free_minutes:0,minimum_amount:'0.00',reason:'',periods:[
  {start:'00:00:00',end:'12:00:00',electricity:'',service:''},
  {start:'12:00:00',end:'00:00:00',electricity:'',service:''},
]})
watch(draft, () => { result.value=null })
const stationName = computed(() => stations.value.find(s=>s.station_id===draft.station_id)?.station_name ?? '尚未选择')
function totalPrice(e:string,s:string) {
  if(!/^\d+(\.\d{1,4})?$/.test(e) || !/^\d+(\.\d{1,4})?$/.test(s)) return '待填写'
  return (Number(e)+Number(s)).toFixed(4).replace(/0+$/,'').replace(/\.$/,'')+' 元/度'
}
function next() {
  error.value=''
  if(step.value===1 && (!draft.station_id || !draft.effective_from)) { error.value='请先选择场站和计划开始使用新价格的日期、时间。';return }
  if(step.value===2 && draft.periods.some(p=>!p.start||!p.end||!/^\d+(\.\d{1,4})?$/.test(p.electricity)||!/^\d+(\.\d{1,4})?$/.test(p.service))) { error.value='请为每个时段选择起止时间，并填写电费、服务费。金额须非负，最多四位小数。';return }
  step.value=Math.min(3,step.value+1)
}
onMounted(async () => {
  try { const data=await request<{stations:typeof stations.value;server_time:string}>('/api/admin/tariffs/options'); stations.value=data.stations;serverTime.value=data.server_time }
  catch(e) { error.value=e instanceof Error ? e.message : '加载失败' }
})
async function preview() {
  if(busy.value)return
  if(!draft.reason.trim()) { error.value='请填写本次价格调整的原因。';return }
  busy.value=true;error.value='';result.value=null
  try { result.value=await request('/api/admin/tariffs/preview',{method:'POST',body:JSON.stringify(draft)}) }
  catch(e) { error.value=e instanceof Error ? e.message : '预览失败' }
  finally { busy.value=false }
}
</script>
<template>
  <el-config-provider :locale="zhCn">
  <div class="tariff-page">
    <header class="plan-header"><div><p class="eyebrow">场站运营 / 计费规则</p><h1>制定充电价格方案</h1><p>为一个场站设置每天各时段的收费，再检查这份方案是否可用。</p></div><span class="plan-badge">未保存的试算方案</span></header>
    <div class="plan-status"><strong>当前价格不会改变</strong><span>这里仅用于编辑和检查方案，尚未开放保存、审核及发布。刷新或离开页面会清空填写内容。</span></div>
    <nav class="plan-steps" aria-label="价格方案步骤"><div v-for="(name,index) in stepNames" :key="name" :class="{active:step===index+1,done:step>index+1}" :aria-current="step===index+1?'step':undefined"><b>{{index+1}}</b><span>{{name}}</span></div></nav>
    <el-alert v-if="error" :title="error" type="error" :closable="false"/>
    <div class="plan-layout">
    <section class="panel plan-editor">
      <el-form label-position="top" :disabled="busy">
      <div v-if="step===1">
        <h2>这份价格用于哪里、从什么时候开始？</h2><p class="plan-intro">仅配置向普通车主开放的公共价格；企业协议价格另行办理。</p>
        <el-form-item label="选择充电站"><el-select v-model="draft.station_id" filterable placeholder="搜索并选择营业中的场站"><el-option v-for="s in stations" :key="s.station_id" :value="s.station_id" :label="`${s.station_name} · ${s.station_id}`" :disabled="s.status!=='OPERATING'"/></el-select></el-form-item>
        <el-form-item label="计划开始使用新价格的时间"><el-date-picker v-model="draft.effective_from" type="datetime" :editable="false" value-format="YYYY-MM-DDTHH:mm:ss" format="YYYY-MM-DD HH:mm:ss" placeholder="选择未来的日期和时间"/><span class="tariff-hint">这是计划时间，完成检查也不会自动生效。服务器当前时间：{{serverTime.replace('T',' ').split('.')[0]}}</span></el-form-item>
      </div>
      <div v-if="step===2">
        <h2>车主在一天中分别按多少钱充电？</h2><p class="plan-intro">每度合计 = 电费单价 + 服务费单价。以下时段每天重复，合起来须覆盖00:00至次日00:00。</p>
        <article v-for="(period,index) in draft.periods" :key="index" class="price-period">
          <header><strong><span class="period-dot"/>时段 {{index+1}}</strong><el-button link :disabled="draft.periods.length<=1" @click="draft.periods.splice(index,1)">删除此时段</el-button></header>
          <div class="tariff-fields period-times">
            <el-form-item label="从"><el-time-picker v-model="period.start" :editable="false" :clearable="false" value-format="HH:mm:ss" format="HH:mm:ss" placeholder="选择开始时间" :aria-label="`第${index+1}段开始时间`"/></el-form-item>
            <el-form-item label="到"><el-time-picker v-model="period.end" :editable="false" :clearable="false" value-format="HH:mm:ss" format="HH:mm:ss" placeholder="选择结束时间" :aria-label="`第${index+1}段结束时间`"/></el-form-item>
          </div>
          <span v-if="period.start && period.end && period.end<period.start" class="overnight-note">结束时间为次日 {{period.end.slice(0,5)}}</span>
          <div class="price-equation"><el-form-item label="电费 / 元每度"><el-input v-model="period.electricity" placeholder="例如 0.85" :aria-label="`第${index+1}段电费`"/></el-form-item><span>＋</span><el-form-item label="服务费 / 元每度"><el-input v-model="period.service" placeholder="例如 0.30" :aria-label="`第${index+1}段服务费`"/></el-form-item><span>＝</span><div class="price-total"><small>车主每度合计</small><strong>{{totalPrice(period.electricity,period.service)}}</strong></div></div>
        </article>
        <el-button plain :disabled="draft.periods.length>=48" @click="draft.periods.push({start:'',end:'',electricity:'',service:''})">＋ 增加一个价格时段</el-button>
        <details class="optional-fees"><summary>优惠与最低收费（可选，默认均不设置）</summary><div class="tariff-fields">
          <el-form-item label="前多少分钟免服务费"><el-input-number v-model="draft.free_minutes" :min="0" :max="1440" :precision="0"/><span class="tariff-hint">0表示不免。只免服务费，电费仍按实际电量收取。</span></el-form-item>
          <el-form-item label="每笔订单最低收费 / 元"><el-input v-model="draft.minimum_amount"/><span class="tariff-hint">0表示不设最低收费。有电量才适用；不足时补差，并非另外加收。</span></el-form-item>
        </div></details>
      </div>
      <div v-if="step===3">
        <h2>最后核对这份方案</h2><p class="plan-intro">确认时间和金额后，填写调整原因，再检查是否与现有价格计划冲突。</p>
        <div class="review-facts"><p><span>适用场站</span><strong>{{stationName}}</strong></p><p><span>计划开始时间</span><strong>{{draft.effective_from.replace('T',' ')}}</strong></p><p><span>免费服务时长 / 最低收费</span><strong>{{draft.free_minutes}} 分钟 / {{draft.minimum_amount}} 元</strong></p></div>
        <div v-for="(period,index) in draft.periods" :key="index" class="review-period"><span>{{period.start.slice(0,5)}} — {{period.end.slice(0,5)}}{{period.end<period.start?'（次日）':''}}</span><strong>{{totalPrice(period.electricity,period.service)}}</strong></div>
        <el-form-item label="为什么要调整价格？"><el-input v-model="draft.reason" type="textarea" :rows="3" maxlength="1000" show-word-limit placeholder="例如：电力采购成本调整，需要更新场站分时收费。"/></el-form-item>
        <el-button type="primary" :loading="busy" @click="preview">检查方案与影响</el-button>
        <section v-if="result" class="plan-result" aria-live="polite"><h3>{{result.validation_passed?'方案检查通过，价格尚未生效':'方案存在问题，请修改后重新检查'}}</h3><el-alert v-for="message in result.errors" :key="message" :title="message" type="warning" :closable="false"/><p>{{result.notice}}</p><p>当前正在充电：{{result.currently_charging_orders}} 笔。此数量仅反映本次查询。</p><p>需要衔接的旧价格版本：{{result.replacing_versions.length}} 个；已有后续计划：{{result.scheduled_versions.length}} 个。</p><p v-for="v in result.replacing_versions" :key="String(v.rule_version_id)">旧版本 {{v.rule_version_id}}：{{String(v.effective_from).replace('T',' ')}} 起。本次未修改其有效期。</p><p v-for="v in result.scheduled_versions" :key="String(v.rule_version_id)">已有计划 {{v.rule_version_id}}：{{String(v.effective_from).replace('T',' ')}} 开始。</p></section>
      </div>
      <footer class="plan-actions"><el-button v-if="step>1" :disabled="busy" @click="step--;error=''">上一步</el-button><span v-else>第1步，共3步</span><el-button v-if="step<3" type="primary" @click="next">{{step===1?'下一步：设置每天的价格':'下一步：核对方案'}}</el-button><span v-else>检查通过后仍需另行保存、审核及发布。</span></footer>
      </el-form>
    </section>
    <aside class="panel plan-help"><p class="eyebrow">填写提示</p><h3>{{step===1?'先确定适用范围':step===2?'按车主视角设置价格':'检查通过不等于调价成功'}}</h3><p>{{step===1?'一份方案对应一个场站，同一份日时段表每天重复使用。':step===2?'举例：电费0.85元/度、服务费0.30元/度，车主每充1度电的基础费用为1.15元。此例不代表本站价格。':'系统会检查全天时段是否完整、价格计划是否冲突。发现问题时，可返回前一步修改。'}}</p><hr/><strong>你正在编辑</strong><p>{{stationName}}</p><p>{{draft.effective_from ? draft.effective_from.replace('T',' ')+' 计划开始' : '尚未选择开始时间'}}</p><small>此页面只做试算；现有订单金额和已发布价格均不会改变。</small></aside>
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
</style>
