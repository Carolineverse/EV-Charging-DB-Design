<script setup lang="ts">
import {computed,onMounted,ref} from 'vue'
import {ElSelect,ElOption,ElTooltip,ElMessageBox} from 'element-plus'
import {request} from '../api'
import {useRouter} from 'vue-router'
import {displayCell} from '../status'
type Choice={station_id:string;station_name:string;period_month:string}
type Result={generation_enabled?:boolean;preview_hash?:string;station_name:string;period_month:string;checked_at:string;counts:Record<string,number>;platform_rate:string|null;gross_amount:string|null;platform_fee:string|null;estimated_payable:string|null;blockers:string[];existing_settlement_id:string|null;items:Record<string,unknown>[];total:number;page:number;size:number}
const choices=ref<Choice[]>([]),choice=ref(''),category=ref('ALL'),data=ref<Result|null>(null),busy=ref(false),error=ref('')
const router=useRouter(),requestId=ref(crypto.randomUUID())
const alreadyGenerated=computed(()=>data.value?.blockers.includes('该场站账期已生成结算单，不可重复生成')??false)
const warnings=computed(()=>data.value?.blockers.filter(v=>!['该场站账期已生成结算单，不可重复生成','当前没有符合条件且未入单的订单'].includes(v))??[])
const filters=[['ALL','全部'],['ELIGIBLE','待纳入'],['INCLUDED','已入单'],['EXCLUDED','未满足条件']]
function month(v:string){return `${v.slice(0,4)}年${v.slice(4)}月`}
function reset(){data.value=null;category.value='ALL';error.value=''}
onMounted(async()=>{busy.value=true;try{choices.value=(await request<{items:Choice[]}>('/api/settlement-generation/options')).items}catch(e){error.value=e instanceof Error?e.message:'读取失败'}finally{busy.value=false}})
async function load(page=1){
 const pair=choices.value.find(c=>c.station_id+'|'+c.period_month===choice.value)
 if(!pair||busy.value)return
 busy.value=true;error.value='';data.value=null
 try{const query=new URLSearchParams({station_id:pair.station_id,period_month:pair.period_month,category:category.value,page:String(page),size:'20'});data.value=await request<Result>('/api/settlement-generation/preview?'+query);requestId.value=crypto.randomUUID()}
 catch(e){error.value=e instanceof Error?e.message:'查询失败'}finally{busy.value=false}
}
function filter(key:string){category.value=key;void load()}
async function generate(){
 const value=data.value,pair=choices.value.find(c=>c.station_id+'|'+c.period_month===choice.value)
 if(busy.value||!value?.preview_hash||!value.generation_enabled||value.blockers.length||!pair)return
 busy.value=true;error.value=''
 try{
  try{await ElMessageBox.confirm(`${value.station_name} · ${month(value.period_month)}，纳入 ${value.counts.ELIGIBLE} 笔订单，应结 ${value.estimated_payable} 元。确认生成？`,'生成结算单',{confirmButtonText:'确认生成',cancelButtonText:'取消'})}catch{return}
  const result=await request<{settlement_id:string}>('/api/settlement-generation/generate',{method:'POST',body:JSON.stringify({station_id:pair.station_id,period_month:pair.period_month,preview_hash:value.preview_hash,request_id:requestId.value})})
  await router.push(`/service/settlements/${result.settlement_id}`)
 }catch(e){error.value=e instanceof Error?e.message:'生成结果未确认，请刷新核对或重试'}finally{busy.value=false}
}
</script>
<template>
 <div class="preview-page" v-loading="busy">
  <header class="preview-header"><h1>结算生成预览</h1><el-button @click="$router.push('/service/settlements')">返回台账</el-button></header>
  <el-alert v-if="error" :title="error" type="error" :closable="false"/>
  <section class="panel selection-panel"><h2>选择场站与账期</h2><div class="selection"><el-select v-model="choice" :disabled="busy" filterable placeholder="选择获派场站与账期" aria-label="获派场站与账期" @change="reset"><el-option v-for="item in choices" :key="item.station_id+'|'+item.period_month" :value="item.station_id+'|'+item.period_month" :label="item.station_name+' · '+month(item.period_month)"/></el-select><el-button type="primary" :disabled="!choice||busy" @click="load()">查询预览</el-button></div><el-empty v-if="!busy&&!choices.length&&!error" description="暂无有效的场站账期分派"/></section>
  <template v-if="data">
   <section class="panel"><div class="summary-title"><h2>{{data.station_name}} · {{month(data.period_month)}}</h2><el-tooltip content="仅统计本账期已结束、符合条件且未入单的订单；预估不含人工和跨期调整。" trigger="click"><button class="scope-help" aria-label="查看试算范围">试算范围 ⓘ</button></el-tooltip></div><div class="amounts"><div v-for="[key,label] in [['gross_amount','本次待纳入 / 元'],['platform_fee','预估平台费 / 元'],['estimated_payable','本次预估应结 / 元']]" :key="key"><span>{{label}}</span><strong>{{data[key as keyof Result]??'无法计算'}}</strong></div></div><div v-if="alreadyGenerated" class="statement-status"><span><b>本账期已生成结算单</b></span><el-button v-if="data.existing_settlement_id" type="primary" plain size="small" @click="$router.push(`/service/settlements/${data.existing_settlement_id}`)">查看结算单</el-button></div><p v-else-if="data.counts.ELIGIBLE===0" class="empty-candidate">暂无待纳入订单</p><div v-if="data.generation_enabled" class="generation-actions"><el-button type="primary" :disabled="busy||!!data.blockers.length||!data.preview_hash" @click="generate">生成结算单</el-button></div><el-alert v-for="issue in warnings" :key="issue" :title="issue" type="warning" :closable="false"/></section>
   <section class="panel"><nav class="filters" aria-label="订单纳入情况"><button v-for="[key,label] in filters" :key="key" :class="{active:category===key}" :disabled="busy" :aria-pressed="category===key" @click="filter(key)">{{label}} <b>{{key==='ALL'?Object.values(data.counts).reduce((a,b)=>a+b,0):data.counts[key]}}</b></button></nav><el-table :data="data.items" empty-text="暂无相关订单"><el-table-column prop="order_id" label="订单" width="100"/><el-table-column prop="energy_kwh" label="电量 / kWh" min-width="110"/><el-table-column label="结束时间" min-width="165"><template #default="{row}">{{displayCell(row.ended_at,'')}}</template></el-table-column><el-table-column label="结清时间" min-width="165"><template #default="{row}">{{displayCell(row.settled_at,'')}}</template></el-table-column><el-table-column label="纳入情况" min-width="140"><template #default="{row}"><el-tag :type="row.category==='ELIGIBLE'?'success':row.category==='INCLUDED'?'info':'warning'">{{filters.find(f=>f[0]===row.category)?.[1]}}</el-tag></template></el-table-column><el-table-column label="排除原因" min-width="240"><template #default="{row}">{{row.category==='EXCLUDED'?row.reason:'—'}}</template></el-table-column></el-table><footer><span>核对时间 {{displayCell(data.checked_at,'').split('.')[0]}}</span><el-pagination v-if="data.total>20" :current-page="data.page" :page-size="20" :total="data.total" :disabled="busy" layout="prev,pager,next" @current-change="load"/></footer></section>
  </template>
 </div>
</template>
<style scoped>.preview-page{display:grid;gap:22px;min-width:0}.preview-page>*{min-width:0}.preview-header,.summary-title{display:flex;justify-content:space-between;align-items:center;gap:16px}.preview-header h1{font-size:28px;margin:0}.preview-page .panel{border-color:#b9cdd2}.preview-page h2{font-size:19px;margin:0 0 22px}.summary-title h2{margin:0}.selection{display:flex;gap:16px;align-items:center}.selection .el-select{flex:1;min-width:0}.selection :deep(.el-select__wrapper){background:#edf4f8;box-shadow:0 0 0 1px #8baab7 inset;min-height:42px}.amounts{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;margin-top:24px}.amounts>div{background:#edf3f7;border:1px solid #c5d5df;border-radius:9px;padding:18px}.amounts>div:last-child{background:#147d70;color:#fff;border-color:#147d70}.amounts span{display:block;font-size:13px}.amounts strong{display:block;margin-top:10px;font-size:24px}.scope-note,footer{font-size:12px;color:#526774}.scope-note{line-height:1.7;margin:18px 0}.preview-page .el-alert{margin-top:10px}.existing-link{display:inline-block;color:#116d60;margin-top:16px;font-size:14px}.filters{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:22px}.filters button{border:1px solid #b9cdd2;border-radius:8px;background:#f0f4f7;color:#405b65;padding:12px 16px;font:inherit;font-size:14px;cursor:pointer}.filters button.active{background:#d8eee5;border-color:#147d70;color:#0b5f50}.filters b{margin-left:8px}footer{display:flex;justify-content:space-between;gap:12px;border-top:1px solid #dce5e9;margin-top:24px;padding-top:18px}@media(max-width:650px){.selection{flex-direction:column;align-items:stretch}.amounts{grid-template-columns:1fr}.preview-header h1{font-size:24px}}
.preview-page .panel{border:1px solid #9fb9c3;box-shadow:0 3px 12px #23454f0a}
.selection-panel{background:#e5eff5}
.selection :deep(.el-select__wrapper){background:#fff;box-shadow:0 0 0 1px #7195a4 inset}
.amounts>div{background:#dfeaf2;border-color:#9fb9ca}.amounts span{color:#354f60}.amounts>div:last-child span{color:#fff}
.scope-help{border:0;background:transparent;color:#405f6c;font:inherit;font-size:12px;cursor:pointer;white-space:nowrap}
.scope-help:focus-visible{outline:2px solid #147d70;outline-offset:4px}
.statement-status{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-top:20px;padding:14px 18px;border:1px solid #b4c9da;border-radius:8px;background:#eaf2f8;color:#36586e;font-size:14px}.statement-status b{font-weight:500}
.empty-candidate{font-size:13px;color:#526774;margin:18px 0 0}
.filters{padding:10px;background:#e0e9ed;border:1px solid #b1c6cf;border-radius:10px;gap:10px}
.filters button{background:#fff;border-color:#a9c0ca;color:#365460}
.filters button.active{background:#147d70;border-color:#147d70;color:#fff}
.filters button:hover:not(:disabled){border-color:#147d70}.filters button:focus-visible{outline:2px solid #147d70;outline-offset:3px}
.preview-page :deep(th.el-table__cell){background:#e4eef4;color:#365160}
@media(max-width:650px){.summary-title{align-items:flex-start}.scope-help{white-space:normal}.statement-status{align-items:flex-start;flex-wrap:wrap}}
.generation-actions{display:flex;justify-content:flex-end;border-top:1px solid #c8d9df;margin-top:20px;padding-top:18px}</style>
