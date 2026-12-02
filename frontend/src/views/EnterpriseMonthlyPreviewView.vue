<script setup lang="ts">
import {computed,onBeforeUnmount,onMounted,ref} from 'vue'
import {ElDatePicker,ElSelect,ElOption,ElDialog} from 'element-plus'
import {useAuthStore} from '../stores/auth'
import {request} from '../api'
import {displayCell} from '../status'
type Category='ALL'|'UNBILLED'|'INCLUDED'|'REVIEW'|'ONGOING'
type Bill={enterprise_settlement_id:string;total_amount:string;total_order_count:number}
type Row={order_id:string;member_no:string|null;vehicle_model:string;end_time:string|null;energy_kwh:string;priced_amount:string|null;category:Category;reason:string;linked_bill_id:string|null}
type Preview={period_month:string;is_closed_month:boolean;counts:Record<Exclude<Category,'ALL'>,number>;review_amount:string;review_energy:string;hidden_count:number;existing_bill:Bill|null;items:Row[];total:number;page:number;size:number;generation_enabled:false;can_open_bill?:boolean}
const auth=useAuthStore(),staff=computed(()=>auth.user?.role_code==='R03')
const assignments=ref<{enterprise_id:string;enterprise_name:string;period_month:string}[]>([]),selectedCase=ref('')
const month=ref(''),category=ref<Category>('ALL'),busy=ref(false),error=ref(''),currentMonth=ref(''),data=ref<Preview|null>(null)
const choices:[Category,string][]=[['ALL','全部'],['UNBILLED','未入账待核对'],['INCLUDED','已入账'],['REVIEW','需核实'],['ONGOING','未结束']]
const categoryNames=Object.fromEntries(choices)
const total=computed(()=>data.value?Object.values(data.value.counts).reduce((a,b)=>a+b,0):0)
type GenerationCheck={enterprise_id:string;period_month:string;order_count:number;total_amount:string;total_energy_kwh:string;preview_hash:string;blockers:string[];issues:string[];enabled:boolean;can_generate:boolean;existing_bill:Bill|null}
const generationCheck=ref<GenerationCheck|null>(null),generationDialog=ref(false),checking=ref(false),generating=ref(false),generationError=ref(''),savedBill=ref('')
let generationRequestId=crypto.randomUUID()
async function prepareGeneration(){
 if(checking.value||generating.value||!selectedCase.value)return
 generationDialog.value=true;checking.value=true;generationCheck.value=null;generationError.value='';generationRequestId=crypto.randomUUID()
 try{generationCheck.value=await request<GenerationCheck>(`/api/service/enterprise-monthly-preview/generation-check?${new URLSearchParams({enterprise_id:selectedCase.value.split('|')[0]!,period_month:month.value})}`)}
 catch(e){generationError.value=e instanceof Error?e.message:'生成检查失败'}finally{checking.value=false}
}
async function generateBill(){
 const check=generationCheck.value
 if(!check?.can_generate||generating.value)return
 generating.value=true;generationError.value=''
 try{
  const result=await request<{enterprise_settlement_id:string}>('/api/service/enterprise-monthly-preview/generate',{method:'POST',body:JSON.stringify({enterprise_id:check.enterprise_id,period_month:check.period_month,preview_hash:check.preview_hash,request_id:generationRequestId})})
  savedBill.value=result.enterprise_settlement_id;generationDialog.value=false;await load()
 }catch(e){generationError.value=e instanceof Error?e.message:'生成未完成'}finally{generating.value=false}
}
let generation=0
onBeforeUnmount(()=>{generation++})
function disabledMonth(value:Date){return `${value.getFullYear()}${String(value.getMonth()+1).padStart(2,'0')}`>currentMonth.value}
async function load(page=1){
 if(!month.value){error.value='请选择需要核对的月份';return}
 const current=++generation;busy.value=true;error.value='';data.value=null;generationCheck.value=null
 try{
  const query=new URLSearchParams({period_month:month.value,category:category.value,page:String(page),size:'20'})
  if(staff.value)query.set('enterprise_id',selectedCase.value.split('|')[0]??'')
  const result=await request<Preview>(`${staff.value?'/api/service/enterprise-monthly-preview':'/api/enterprise/monthly-preview'}?${query}`)
  if(current===generation)data.value=result
 }catch(e){if(current===generation)error.value=e instanceof Error?e.message:'月结预览查询失败'}
 finally{if(current===generation)busy.value=false}
}
async function select(value:Category){category.value=value;await load()}
async function selectAssignment(){savedBill.value='';month.value=selectedCase.value.split('|')[1]??'';category.value='ALL';if(month.value)await load()}
async function initialize(){
 const current=++generation;busy.value=true;error.value='';data.value=null;selectedCase.value=''
 try{
  if(staff.value){
   const result=await request<{items:typeof assignments.value}>('/api/service/enterprise-monthly-preview/options')
   if(current!==generation)return
   assignments.value=result.items
   if(!result.items.length){busy.value=false;return}
   selectedCase.value=`${result.items[0]!.enterprise_id}|${result.items[0]!.period_month}`
   await selectAssignment();return
  }
  const options=await request<{default_month:string;current_month:string}>('/api/enterprise/monthly-preview/options')
  if(current!==generation)return
  currentMonth.value=options.current_month;month.value=options.default_month;await load()
 }catch(e){if(current===generation){error.value=e instanceof Error?e.message:'月份信息暂不可用';busy.value=false}}
}
onMounted(initialize)
</script>
<template>
 <div class="monthly-preview" v-loading="busy||generating">
  <header class="preview-heading"><div><h1>{{staff?'企业月结办理':'月结核对预览'}}</h1><p>{{staff?'按获派企业与账期核对订单':'按充电结束月份核对本企业订单'}}</p></div><el-tag v-if="!staff" type="info">仅供核对</el-tag></header>
  <section v-if="!staff" class="panel preview-panel">
   <form class="month-filter" @submit.prevent="category='ALL';load()"><label for="monthly-preview-month">账期</label><el-date-picker id="monthly-preview-month" v-model="month" aria-label="核对月份" type="month" format="YYYY年MM月" value-format="YYYYMM" :disabled-date="disabledMonth" :editable="false" :clearable="false" :disabled="busy||!currentMonth"/><el-button type="primary" native-type="submit" :disabled="busy||!currentMonth">查询</el-button><el-button :disabled="busy||!month" @click="load(data?.page??1)">刷新</el-button></form>
  </section>
  <section v-else class="panel preview-panel"><div class="month-filter"><span>获派事项</span><el-select v-model="selectedCase" aria-label="获派企业和账期" placeholder="选择获派企业及账期" :disabled="busy||generating||!assignments.length" style="width: min(100%, 500px)" @change="selectAssignment"><el-option v-for="item in assignments" :key="`${item.enterprise_id}|${item.period_month}`" :value="`${item.enterprise_id}|${item.period_month}`" :label="`${item.enterprise_name} · ${item.period_month.slice(0,4)}年${item.period_month.slice(4)}月`"/></el-select><el-button :disabled="busy||generating" @click="initialize">刷新分派</el-button><el-button type="primary" :disabled="!data||busy||generating" :loading="checking" @click="prepareGeneration">生成前核对</el-button></div></section>
  <el-alert v-if="savedBill" :title="`账单 ${savedBill} 已生成，待企业确认；订单尚未结清`" type="success" :closable="false" show-icon/>
  <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
  <el-button v-if="!currentMonth&&error" :disabled="busy" @click="initialize">重新获取事项</el-button>
  <template v-if="data">
   <section class="panel preview-panel">
    <div class="month-heading"><h2>{{data.period_month.slice(0,4)}}年{{data.period_month.slice(4)}}月</h2><el-tag v-if="!data.is_closed_month" type="info">账期尚未结束</el-tag></div>
    <div v-if="data.existing_bill" class="existing-bill"><div><strong>本月已有账单</strong><span>{{data.existing_bill.enterprise_settlement_id}} · ¥{{data.existing_bill.total_amount}}</span></div><el-button v-if="data.can_open_bill!==false" type="primary" link @click="$router.push(`/enterprise/monthly-bills/${encodeURIComponent(data!.existing_bill!.enterprise_settlement_id)}`)">查看账单 →</el-button></div>
    <div class="amounts"><div><span>未入账待核对 / 笔</span><strong>{{data.counts.UNBILLED}}</strong></div><div><span>待核对电量 / kWh</span><strong>{{data.review_energy}}</strong></div><div class="primary"><span>待核对金额 / 元</span><strong>{{data.review_amount}}</strong></div></div>
    <p v-if="!staff" class="preview-note">预览不生成账单。<template v-if="data.existing_bill&&data.counts.UNBILLED">未入账订单须另行核对。</template></p>
    <el-alert v-if="data.hidden_count" :title="`${data.hidden_count}条记录归属不一致，已隐藏，请联系业务人员核对`" type="warning" :closable="false" show-icon/>
   </section>
   <section class="panel preview-panel">
    <nav class="category-tabs" aria-label="月结核对分类"><button v-for="[key,label] in choices" :key="key" :class="{active:category===key}" :disabled="busy" :aria-pressed="category===key" @click="select(key)">{{label}} <b>{{key==='ALL'?total:data.counts[key]}}</b></button></nav>
    <el-table :data="data.items" stripe empty-text="本月暂无此类订单">
     <el-table-column prop="order_id" label="订单" width="90"/>
     <el-table-column label="成员编号" min-width="135" show-overflow-tooltip><template #default="{row}">{{row.member_no||'未填写'}}</template></el-table-column>
     <el-table-column prop="vehicle_model" label="车辆" min-width="145" show-overflow-tooltip/>
     <el-table-column label="结束时间" min-width="170"><template #default="{row}">{{displayCell(row.end_time,'end_time')}}</template></el-table-column>
     <el-table-column prop="energy_kwh" label="电量 / kWh" min-width="120" align="right"/>
     <el-table-column label="核价金额 / 元" min-width="130" align="right"><template #default="{row}">{{row.priced_amount??'—'}}</template></el-table-column>
     <el-table-column label="核对情况" min-width="165"><template #default="{row}"><el-tag :type="row.category==='REVIEW'?'warning':row.category==='INCLUDED'?'success':'info'">{{categoryNames[row.category]}}</el-tag></template></el-table-column>
     <el-table-column prop="reason" label="核对说明" min-width="265"/>
     <el-table-column v-if="!staff" label="账单" width="115" fixed="right"><template #default="{row}"><el-button v-if="row.linked_bill_id" type="primary" link @click="$router.push(`/enterprise/monthly-bills/${encodeURIComponent(row.linked_bill_id)}`)">查看账单 →</el-button><span v-else>—</span></template></el-table-column>
    </el-table>
    <el-pagination v-if="data.total>20" :current-page="data.page" :page-size="20" :total="data.total" layout="prev,pager,next" :disabled="busy" @current-change="load"/>
   </section>
  </template>
  <el-empty v-else-if="!busy" :description="staff&&!assignments.length&&!error?'暂无有效获派的企业月结事项':'预览数据暂不可用'"/>
  <el-dialog v-model="generationDialog" title="生成企业月结账单" class="enterprise-generation-dialog" width="min(640px, 94vw)" :close-on-click-modal="false" :close-on-press-escape="!generating" :show-close="!generating" append-to-body>
   <div v-loading="checking" class="generation-review">
    <el-alert v-if="generationError" :title="generationError" type="error" :closable="false"/>
    <template v-if="generationCheck"><p>{{assignments.find(x=>x.enterprise_id===generationCheck!.enterprise_id)?.enterprise_name}} · {{generationCheck.period_month.slice(0,4)}}年{{generationCheck.period_month.slice(4)}}月</p><p v-if="generationCheck.existing_bill">已有账单 {{generationCheck.existing_bill.enterprise_settlement_id}} · ¥{{generationCheck.existing_bill.total_amount}}</p><div v-else class="generation-facts"><span>通过核对 / 笔<strong>{{generationCheck.order_count}}</strong></span><span>电量<strong>{{generationCheck.total_energy_kwh}} kWh</strong></span><span>已核对金额<strong>¥{{generationCheck.total_amount}}</strong></span></div>
     <template v-if="generationCheck.blockers.length"><h3>暂不能生成</h3><ul><li v-for="reason in generationCheck.blockers" :key="reason">{{reason}}</li></ul><ul v-if="generationCheck.issues.length"><li v-for="reason in generationCheck.issues" :key="reason">{{reason}}</li></ul></template>
     <p v-else>生成后由企业确认并申报付款，足额核验收款后再结清订单。</p><p v-if="!generationCheck.enabled">当前未开放账单生成。</p>
    </template>
   </div><template #footer><el-button :disabled="generating" @click="generationDialog=false">返回核对</el-button><el-button v-if="generationError&&!generationCheck" :loading="checking" @click="prepareGeneration">重新检查</el-button><el-button type="primary" :disabled="!generationCheck?.can_generate||checking" :loading="generating" @click="generateBill">确认生成账单</el-button></template>
  </el-dialog>
 </div>
</template>
<style scoped>
.monthly-preview{display:grid;gap:22px;min-width:0}.monthly-preview>*{min-width:0}.preview-heading,.month-heading{display:flex;align-items:center;justify-content:space-between;gap:16px}.preview-heading h1{font-size:28px;margin:0}.preview-heading p{font-size:13px;color:#526b78;margin:8px 0 0}.preview-panel{background:#fff;border:1px solid #adc4ce;box-shadow:0 3px 12px #24465409}.month-filter{display:flex;gap:14px;align-items:center;flex-wrap:wrap}.month-filter label{font-size:14px;color:#345866}.month-heading h2{font-size:20px;margin:0 0 22px}.amounts{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px}.amounts>div{background:#e4eef6;border:1px solid #bacfdc;border-radius:10px;padding:20px}.amounts span{font-size:13px}.amounts strong{display:block;margin-top:12px;font-size:27px;font-variant-numeric:tabular-nums}.amounts .primary{background:#147d70;border-color:#147d70;color:#fff}.existing-bill{display:flex;justify-content:space-between;align-items:center;gap:16px;background:#eaf2f8;border:1px solid #c3d5e2;border-radius:9px;padding:16px 18px;margin-bottom:22px}.existing-bill>div{display:grid;gap:8px;font-size:14px}.existing-bill span,.preview-note{color:#526b78;font-size:13px}.preview-note{margin:20px 0 0}.category-tabs{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:24px}.category-tabs button{background:#edf3f7;border:1px solid #b5cbd4;border-radius:8px;color:#345a6b;padding:10px 16px;cursor:pointer;font:inherit;font-size:14px}.category-tabs b{margin-left:8px}.category-tabs .active{background:#d9eee7;border-color:#147d70;color:#086e60}.category-tabs button:focus-visible{outline:2px solid #147d70;outline-offset:3px}.el-pagination{justify-content:flex-end;margin-top:24px}.monthly-preview :deep(.el-input__wrapper),.monthly-preview :deep(.el-select__wrapper){background:#eaf2f8;box-shadow:0 0 0 1px #92aeba inset;min-height:40px}.monthly-preview :deep(.el-table th.el-table__cell){background:#e0edf6;color:#335666}.monthly-preview :deep(.el-table){--el-table-border-color:#cbd9e1;--el-table-row-hover-bg-color:#e9f4f0}.monthly-preview :deep(.el-table__row--striped td.el-table__cell){background:#f1f6fa}@media(max-width:760px){.amounts{grid-template-columns:1fr}.existing-bill{align-items:flex-start;flex-direction:column}.preview-panel{padding:20px}}
.generation-review{min-height:120px;font-size:14px;color:#244654}.generation-review p{line-height:1.7}.generation-facts{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:22px 0}.generation-facts>span{background:#e4eef6;border:1px solid #adc4ce;border-radius:8px;padding:16px;font-size:13px}.generation-facts strong{display:block;font-size:19px;margin-top:10px;color:#126f63}.generation-review h3{font-size:16px}.generation-review li{line-height:1.8}.monthly-preview :deep(.el-button--primary){--el-button-bg-color:#147d70;--el-button-border-color:#147d70;--el-button-hover-bg-color:#0b6c60;--el-button-hover-border-color:#0b6c60}@media(max-width:540px){.generation-facts{grid-template-columns:1fr}}:global(.enterprise-generation-dialog .el-button--primary){--el-button-bg-color:#147d70;--el-button-border-color:#147d70;--el-button-hover-bg-color:#0b6c60;--el-button-hover-border-color:#0b6c60}</style>
