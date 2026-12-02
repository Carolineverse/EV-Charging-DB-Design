<script setup lang="ts">
import {onMounted,ref,watch} from 'vue'
import {useRoute} from 'vue-router'
import {request} from '../api'
import {displayCell,settlementStatus} from '../status'
import {useAuthStore} from '../stores/auth'
import {portalBase} from '../access'
const route=useRoute(),auth=useAuthStore()
type Section='orders'|'differences'|'carryovers'
type Row=Record<string,unknown>
type Result={summary:Row;items:Row[];total:number;page:number;size:number;notice:string}
const section=ref<Section>('orders'),data=ref<Result|null>(null),busy=ref(false),error=ref('')
const selected=ref<Row|null>(null)
function month(value:unknown){const s=String(value??'');return /^\d{6}$/.test(s)?`${s.slice(0,4)}年${s.slice(4)}月`:s}
const compareFields=[['energy_snapshot','current_energy','电量 / kWh'],['electricity_base','current_electricity','电费 / 元'],['service_base','current_service','服务费 / 元'],['minimum_adjustment','current_minimum','最低补差 / 元'],['ended_at_snapshot','current_ended_at','充电结束'],['settled_at_snapshot','current_settled_at','结清时间']]
function canonical(value:unknown){return String(value).replace(/(\.\d*?[1-9])0+$|\.0+$/,'$1')}
function sourceValue(value:unknown,key:string){
 if(value==null)return '—'
 if(['energy_snapshot','current_energy'].includes(key))return Number(value).toFixed(3)
 if(['electricity_base','current_electricity','service_base','current_service','minimum_adjustment','current_minimum'].includes(key))return Number(value).toFixed(2)
 return displayCell(value,'')
}
const differenceStates:Record<string,string>={'0':'待处理','1':'处理中','2':'已关闭','3':'已驳回'}
const differenceTypes:Record<string,string>={'1':'电量不符','2':'价格不符','3':'支付失败','4':'退款调整'}
const columns={
 orders:[['order_id','订单'],['energy_snapshot','结算电量 / kWh'],['electricity_base','电费基数 / 元'],['service_base','服务费基数 / 元'],['minimum_adjustment','最低补差 / 元']],
 differences:[['difference_id','差异编号'],['order_id','订单'],['difference_type','类型'],['difference_amount','差异金额 / 元'],['status','状态'],['resolution','处理说明'],['refund_id','关联退款']],
 carryovers:[['carryover_adjustment_id','调整编号'],['direction','关联方向'],['target_period_month','目标账期'],['adjustment_amount','调整金额 / 元'],['status','状态'],['refund_id','关联退款']],
}
function format(row:Row,key:string){
 const v=row[key]
 if(section.value==='differences' && key==='status')return differenceStates[String(v)]??displayCell(v,key)
 if(key==='difference_type')return differenceTypes[String(v)]??displayCell(v,key)
 if(key==='direction')return v==='OUTGOING'?'本单退款转出至后续账期':'计入本单'
 if(section.value==='carryovers' && key==='status')return ({PENDING:'待审批',APPROVED:'已批准',REJECTED:'已驳回',APPLIED:'已计入'} as Record<string,string>)[String(v)]??displayCell(v,key)
 return displayCell(v,key)
}
function checks(row:Row){return row.checks as string[]}
let generation=0
async function load(page=1){
 const current=++generation,id=String(route.params.id)
 busy.value=true;error.value='';data.value=null;selected.value=null
 try{const result=await request<Result>(`/api/settlements/${encodeURIComponent(id)}?section=${section.value}&page=${page}&size=20`);if(current===generation)data.value=result}
 catch(e){if(current===generation)error.value=e instanceof Error?e.message:'加载失败，请重试'}
 finally{if(current===generation)busy.value=false}
}
onMounted(()=>load());watch(()=>route.params.id,()=>{section.value='orders';void load()})
</script>
<template>
 <div class="settlement-detail" v-loading="busy">
  <header class="plan-header"><div><h1>{{selected?'订单来源对比':'结算核对'}}</h1></div><div><el-button v-if="data&&!selected" type="primary" @click="$router.push(`/${portalBase(auth.user!.role_code)}/settlements/${route.params.id}/confirmation`)">终审核对</el-button><el-button @click="selected?selected=null:$router.push(`/${portalBase(auth.user!.role_code)}/settlements`)">{{selected?'返回明细':'返回台账'}}</el-button></div></header>
  <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
  <section v-if="data && !selected" class="panel summary-panel">
   <header class="summary-heading"><h2>{{data.summary.station_name}}</h2><el-tag :type="settlementStatus(data.summary.status).type">{{settlementStatus(data.summary.status).label}}</el-tag></header>
   <div class="review-facts"><p><span>运营商</span><strong>{{data.summary.operator_name}}</strong></p><p><span>结算单 / 账期</span><strong>#{{data.summary.settlement_id}} · {{month(data.summary.period_month)}}</strong></p></div>
   <div class="amount-breakdown"><div v-for="[key,label] in [['gross_amount','本期订单基数'],['platform_fee','平台扣费'],['adjustment_amount','本单调整'],['carryover_amount','跨期调整']]" :key="key"><span>{{label}}</span><strong>¥ {{data.summary[key]}}</strong></div><div v-if="Number(data.summary.supplement_count)>0"><span>迟到补结</span><strong>¥ {{data.summary.supplement_amount}}</strong></div><div class="payable"><span>应结金额</span><strong>¥ {{data.summary.payable_amount}}</strong></div></div>
  </section>
  <nav v-if="!selected" class="plan-steps" aria-label="结算核对内容"><button v-for="(item,index) in [{key:'orders',label:'订单核对'},{key:'differences',label:'对账差异'},{key:'carryovers',label:'跨期调整'}]" :key="item.key" :class="{active:section===item.key}" :aria-current="section===item.key?'page':undefined" :disabled="busy" @click="section=item.key as Section;load()"><b>{{index+1}}</b><span>{{item.label}}</span></button></nav>
  <section v-if="!selected" class="panel records-card">
   <div class="records-heading"><div><h3>{{section==='orders'?'结算费用':section==='differences'?'已登记差异':'跨期调整记录'}}</h3></div><span v-if="data">共 {{data.total}} {{section==='orders'?'笔订单':'条记录'}}</span></div>
   <template v-if="data">
    <el-table :data="data.items" empty-text="暂无相关记录" class="records-table" stripe>
     <el-table-column v-for="[key,label] in columns[section]" :key="key" :label="label" :align="['energy_snapshot','electricity_base','service_base','minimum_adjustment','difference_amount','adjustment_amount'].includes(key)?'right':'left'" min-width="130" show-overflow-tooltip><template #default="{row}">{{format(row,key)}}</template></el-table-column>
     <el-table-column v-if="section==='orders'&&Number(data.summary.supplement_count)>0" label="纳入方式" min-width="180"><template #default="{row}">{{row.supplement_id?`迟到补结 · ${month(row.source_period_month)}`:'本期订单'}}</template></el-table-column>
     <el-table-column v-if="section==='orders'" label="来源核对" min-width="150"><template #default="{row}"><el-tag :type="checks(row).length?'warning':'success'" size="small">{{checks(row).length?'需核实':'未发现变化'}}</el-tag></template></el-table-column>
     <el-table-column v-if="section==='orders'" label="操作" width="190" fixed="right"><template #default="{row}"><el-button type="primary" link @click="selected=row">查看对比 →</el-button><el-button v-if="auth.hasPermission('RECONCILIATION_HANDLE') && data.summary.status===0" type="primary" link @click="$router.push(`/service/settlement-differences/new?settlement_id=${data.summary.settlement_id}&order_id=${row.order_id}`)">登记差异</el-button></template></el-table-column>
    </el-table>
    <div class="table-footer"><el-button :disabled="busy" @click="load()">刷新核对</el-button><el-pagination v-if="data.total>20" :current-page="data.page" :page-size="20" :total="data.total" :disabled="busy" layout="prev,pager,next" @current-change="load"/></div>
   </template>
   <el-empty v-else-if="!busy" :description="error?'数据暂不可用，请重试':'暂无数据'"/>
  </section>
  <section v-if="selected" class="panel comparison-panel">
   <template v-if="selected"><div class="comparison-heading"><h3>订单 #{{selected.order_id}}</h3><el-tag :type="checks(selected).length?'warning':'success'">{{checks(selected).length?'需核实':'未发现变化'}}</el-tag></div><el-alert v-for="issue in checks(selected)" :key="issue" :title="issue" type="warning" :closable="false"/>
   <table class="comparison-table"><thead><tr><th>核对项</th><th>结算时</th><th>当前来源</th></tr></thead><tbody><tr v-for="[before,now,label] in compareFields" :key="before"><th>{{label}}</th><td>{{sourceValue(selected[before],before)}}</td><td :class="{changed:canonical(selected[before])!==canonical(selected[now])}">{{sourceValue(selected[now],now)}}</td></tr></tbody></table>
   <section class="refund-facts"><h4>当前退款</h4><p><span>成功退款</span><b>¥ {{selected.successful_refund_amount??'未知'}}</b></p><p><span>处理中</span><b>¥ {{selected.processing_refund_amount??'未知'}}</b></p></section></template>
   <footer class="plan-actions"><el-button type="primary" @click="selected=null">返回订单明细</el-button></footer>
  </section>
 </div>
</template>
<style scoped>
.settlement-detail{display:grid;gap:22px;min-width:0}.settlement-detail>*{min-width:0}.plan-header{display:flex;justify-content:space-between;align-items:center;gap:20px}.plan-header h1{font-size:28px;margin:0 0 8px}.plan-header p{font-size:13px;color:#61727b;margin:0}.summary-heading{display:flex;justify-content:space-between;align-items:center;gap:16px;margin-bottom:22px}.summary-heading h2{font-size:19px;margin:0}.review-facts{background:#f3f7f8;padding:16px;border-radius:8px;margin-bottom:18px}.review-facts p{display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px;font-size:14px;margin:0 0 12px}.review-facts p:last-child{margin:0}.review-facts span{color:#526774}.review-facts strong{font-weight:500}.amount-breakdown{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:18px;align-items:center;padding-top:6px}.amount-breakdown>div{padding:12px}.amount-breakdown span{display:block;font-size:12px;color:#536b73}.amount-breakdown strong{display:block;margin-top:8px;font-size:18px;font-weight:600;font-variant-numeric:tabular-nums}.payable{background:#eaf5f1;border-radius:8px}.payable strong{color:#126d60}.plan-steps{display:flex;padding:20px;background:#fff;border:1px solid #dce5e9;border-radius:12px;gap:20px}.plan-steps button{flex:1;display:flex;align-items:center;gap:10px;color:#657881;border:0;background:transparent;cursor:pointer;font:inherit;text-align:left;padding:4px}.plan-steps b{display:grid;place-items:center;flex-shrink:0;width:30px;height:30px;border-radius:50%;background:#edf1f3}.plan-steps .active{color:#0c7060;font-weight:700}.plan-steps .active b{background:#147d70;color:#fff}.plan-steps button:focus-visible{outline:2px solid #147d70;outline-offset:5px;border-radius:4px}.records-heading{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:22px}.records-heading h3{font-size:19px;margin:0 0 8px}.records-heading p{font-size:13px;color:#536b73;margin:0;line-height:1.7}.records-heading>span{font-size:12px;color:#657884;white-space:nowrap}.records-table{font-variant-numeric:tabular-nums}.table-footer,.plan-actions{display:flex;justify-content:space-between;align-items:center;gap:15px;border-top:1px solid #dce5e9;margin-top:30px;padding-top:22px}.plan-actions span{font-size:12px;color:#526774}.comparison-heading{display:flex;align-items:center;justify-content:space-between;margin-bottom:22px}.comparison-heading h3{font-size:19px;margin:0}.comparison-table{width:100%;border-collapse:collapse;margin:20px 0;font-size:14px}.comparison-table td,.comparison-table th{text-align:left;padding:16px 12px;border-bottom:1px solid #dce5e9;overflow-wrap:anywhere}.comparison-table th{font-weight:500;color:#526774}.comparison-table thead{background:#f3f7f8}.changed{color:#94641b;background:#fff8eb}.refund-facts{background:#f3f7f8;padding:16px;border-radius:8px}.refund-facts h4{font-size:14px;margin:0 0 16px}.refund-facts p{display:flex;justify-content:space-between;font-size:14px}.drawer-note{font-size:13px;color:#526774;line-height:1.7}@media(max-width:850px){.amount-breakdown{grid-template-columns:repeat(2,minmax(0,1fr))}.payable{grid-column:1/-1}}@media(max-width:650px){.plan-header{align-items:flex-start}.plan-steps{gap:8px;padding:12px}.plan-steps button{flex-direction:column;align-items:flex-start;font-size:12px;gap:8px}.review-facts p{flex-direction:column}.records-heading{align-items:flex-start}.comparison-table td,.comparison-table th{padding:12px 6px;font-size:12px}}

/* Contrast hierarchy: bordered cards, tinted information fields, distinct selection. */
.settlement-detail .panel{border:1px solid #b9cdd2;background:#fff;box-shadow:0 3px 12px #23454f0a}
.plan-header h1{margin:0}
.review-facts{background:#eaf2f8;border:1px solid #c3d5e2;padding:16px 20px}
.review-facts span{color:#405a6b}
.amount-breakdown{grid-template-columns:repeat(auto-fit,minmax(145px,1fr))}
.amount-breakdown>div{background:#f0f4f7;border:1px solid #cad7df;border-radius:9px;padding:16px}
.amount-breakdown>.payable{background:#147d70;border-color:#147d70}
.amount-breakdown>.payable span,.amount-breakdown>.payable strong{color:#fff}
.plan-steps{background:#e3ecee;border-color:#b9cdd2;padding:12px;gap:12px}
.plan-steps button{padding:14px 18px;background:#fff;border:1px solid #becfd4;border-radius:9px;color:#405b65;transition:background .15s,border-color .15s}
.plan-steps button:hover:not(:disabled){background:#f0f8f5;border-color:#147d70}
.plan-steps button.active{background:#d8eee5;border-color:#147d70;color:#0b5f50}
.plan-steps b{background:#e2e9ed;color:#526774}
.records-heading{margin-bottom:18px}.records-heading h3{margin:0}
.records-table :deep(th.el-table__cell){background:#eaf1f5;color:#405966}
.records-table :deep(td.el-table__cell){border-bottom-color:#d5e0e5}
.table-footer,.plan-actions{margin-top:20px;padding-top:18px}.plan-actions{justify-content:flex-end}
.comparison-table thead{background:#eaf2f8}.refund-facts{background:#eaf2f8;border:1px solid #c3d5e2}
@media(max-width:650px){.plan-steps{gap:8px;padding:10px}.plan-steps button{padding:12px 8px}.amount-breakdown>div{padding:14px}}
</style>
