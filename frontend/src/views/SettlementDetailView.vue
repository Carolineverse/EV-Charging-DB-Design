<script setup lang="ts">
import {onMounted,ref,watch} from 'vue'
import {useRoute} from 'vue-router'
import {ElTabs,ElTabPane,ElDrawer} from 'element-plus'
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
 orders:[['order_id','订单'],['energy_snapshot','快照电量 / kWh'],['electricity_base','电费基数 / 元'],['service_base','服务费基数 / 元'],['minimum_adjustment','最低补差 / 元']],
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
  <header class="detail-header"><div><router-link class="back-link" :to="`/${portalBase(auth.user!.role_code)}/settlements`">← 结算台账</router-link><h1>结算单详情</h1></div><el-button :disabled="busy" @click="load()">刷新数据</el-button></header>
  <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
  <section v-if="data" class="bill-card">
   <div class="bill-identity"><div><div class="station-heading"><h2>{{data.summary.station_name}}</h2><el-tag :type="settlementStatus(data.summary.status).type">{{settlementStatus(data.summary.status).label}}</el-tag></div><p>{{data.summary.operator_name}}</p><div class="bill-meta"><span>账期 <b>{{month(data.summary.period_month)}}</b></span><span>结算单 <b>#{{data.summary.settlement_id}}</b></span><span>订单 <b>{{data.summary.detail_count}} 笔</b></span></div></div><div class="payable"><span>应结金额（元）</span><strong><small>¥</small>{{data.summary.payable_amount}}</strong></div></div>
   <div class="amount-breakdown"><div v-for="[key,label] in [['gross_amount','结算基数'],['platform_fee','减：平台服务费'],['adjustment_amount','加：本单调整'],['carryover_amount','加：已计入跨期调整']]" :key="key"><span>{{label}}</span><strong>¥ {{data.summary[key]}}</strong></div></div>
  </section>
  <section class="records-card">
   <el-tabs v-model="section" @tab-change="load()"><el-tab-pane label="订单明细" name="orders"/><el-tab-pane label="对账差异" name="differences"/><el-tab-pane label="跨期调整" name="carryovers"/></el-tabs>
   <div class="records-heading"><div><h3>{{section==='orders'?'订单与费用':section==='differences'?'已登记差异':'跨期调整记录'}}</h3><p>{{section==='orders'?'以结算生成时的记录为准，对比当前来源。':section==='differences'?'查看已登记的差异与处理结果。':'仅“已计入”的调整参与本单金额计算。'}}</p></div><span v-if="data">共 {{data.total}} {{section==='orders'?'笔订单':'条记录'}}</span></div>
   <template v-if="data">
    <el-table :data="data.items" empty-text="暂无相关记录" class="records-table" stripe>
     <el-table-column v-for="[key,label] in columns[section]" :key="key" :label="label" :align="['energy_snapshot','electricity_base','service_base','minimum_adjustment','difference_amount','adjustment_amount'].includes(key)?'right':'left'" min-width="130" show-overflow-tooltip><template #default="{row}">{{format(row,key)}}</template></el-table-column>
     <el-table-column v-if="section==='orders'" label="来源核对" min-width="150"><template #default="{row}"><el-tag :type="checks(row).length?'warning':'success'" size="small">{{checks(row).length?'需核实':'未发现变化'}}</el-tag></template></el-table-column>
     <el-table-column v-if="section==='orders'" label="操作" width="120" fixed="right"><template #default="{row}"><el-button type="primary" link @click="selected=row">查看对比 →</el-button></template></el-table-column>
    </el-table>
    <div class="table-footer"><span>只读核对 · 不修改历史结算</span><el-pagination v-if="data.total>20" :current-page="data.page" :page-size="20" :total="data.total" :disabled="busy" layout="prev,pager,next" @current-change="load"/></div>
   </template>
   <el-empty v-else-if="!busy" :description="error?'数据暂不可用，请重试':'暂无数据'"/>
  </section>
  <el-drawer :model-value="!!selected" title="订单来源对比" size="min(640px, 100vw)" @close="selected=null">
   <template v-if="selected"><div class="comparison-heading"><h3>订单 #{{selected.order_id}}</h3><el-tag :type="checks(selected).length?'warning':'success'">{{checks(selected).length?'需核实':'未发现变化'}}</el-tag></div><el-alert v-for="issue in checks(selected)" :key="issue" :title="issue" type="warning" :closable="false"/>
   <table class="comparison-table"><thead><tr><th>核对项</th><th>结算时</th><th>当前来源</th></tr></thead><tbody><tr v-for="[before,now,label] in compareFields" :key="before"><th>{{label}}</th><td>{{sourceValue(selected[before],before)}}</td><td :class="{changed:canonical(selected[before])!==canonical(selected[now])}">{{sourceValue(selected[now],now)}}</td></tr></tbody></table>
   <section class="refund-facts"><h4>当前退款</h4><p><span>成功退款</span><b>¥ {{selected.successful_refund_amount??'未知'}}</b></p><p><span>处理中</span><b>¥ {{selected.processing_refund_amount??'未知'}}</b></p></section><p class="drawer-note">来源变化需结合退款及后续处理核实，不自动调整本单。</p></template>
  </el-drawer>
 </div>
</template>
<style scoped>
.settlement-detail{display:grid;gap:22px;max-width:1440px;margin:0 auto}.detail-header{display:flex;align-items:center;justify-content:space-between;gap:20px}.detail-header h1{font-size:26px;margin:10px 0 0}.back-link{color:#526774;font-size:13px;text-decoration:none}.back-link:hover{color:#137e72}.bill-card,.records-card{background:#fff;border:1px solid #dfe7eb;border-radius:14px;overflow:hidden}.bill-identity{display:flex;justify-content:space-between;align-items:center;gap:28px;padding:28px 30px}.station-heading{display:flex;align-items:center;gap:14px;flex-wrap:wrap}.station-heading h2{font-size:21px;margin:0}.bill-identity p{font-size:13px;color:#526774;margin:10px 0 18px}.bill-meta{display:flex;flex-wrap:wrap;gap:24px;color:#657884;font-size:13px}.bill-meta b{font-weight:500;color:#263e49;margin-left:8px}.payable{flex-shrink:0;min-width:180px;text-align:right;padding-left:24px;border-left:1px solid #e3e9ed}.payable>span{font-size:13px;color:#526774}.payable strong{display:block;color:#117f70;font-size:38px;line-height:1.3;margin-top:8px;font-variant-numeric:tabular-nums}.payable small{font-size:21px;margin-right:6px}.amount-breakdown{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));background:#f7f9fb;border-top:1px solid #e7edf0;padding:20px 30px;gap:18px}.amount-breakdown span{display:block;color:#61737e;font-size:12px}.amount-breakdown strong{display:block;margin-top:8px;font-size:19px;font-weight:600;font-variant-numeric:tabular-nums}.records-card{padding:0 26px}.records-card :deep(.el-tabs__header){margin:0}.records-card :deep(.el-tabs__item){height:56px;font-size:14px;font-weight:600}.records-heading{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:20px 0}.records-heading h3{font-size:16px;margin:0}.records-heading p{font-size:12px;color:#657884;margin:8px 0 0}.records-heading>span{font-size:12px;color:#657884;white-space:nowrap}.records-table{font-variant-numeric:tabular-nums}.records-table :deep(th.el-table__cell){background:#f6f8fa;color:#526774;font-size:12px}.records-table :deep(td.el-table__cell){padding:16px 0}.table-footer{display:flex;align-items:center;justify-content:space-between;gap:16px;min-height:64px}.table-footer>span,.drawer-note{font-size:12px;color:#758791}.comparison-heading{display:flex;justify-content:space-between;align-items:center;margin-bottom:20px}.comparison-heading h3{margin:0;font-size:18px}.comparison-table{width:100%;border-collapse:collapse;margin:24px 0;font-size:13px}.comparison-table th,.comparison-table td{text-align:left;padding:16px 10px;border-bottom:1px solid #e5ebef;overflow-wrap:anywhere}.comparison-table thead{background:#f5f8fa;color:#526774}.comparison-table tbody th{font-weight:500}.changed{color:#9c6418;background:#fff9ed}.refund-facts{padding:18px;background:#f5f8fa;border-radius:10px}.refund-facts h4{margin:0 0 16px}.refund-facts p{display:flex;justify-content:space-between;font-size:13px;margin:12px 0 0}.drawer-note{line-height:1.8;margin-top:20px}@media(max-width:760px){.bill-identity{align-items:flex-start;flex-direction:column;padding:22px}.payable{border-left:0;border-top:1px solid #e3e9ed;text-align:left;padding:16px 0 0;width:100%}.amount-breakdown{grid-template-columns:repeat(2,minmax(0,1fr));padding:20px;gap:22px}.records-card{padding:0 16px}.bill-meta{gap:12px}.records-heading{align-items:flex-start}.station-heading h2{font-size:19px}.table-footer{flex-wrap:wrap;padding:12px 0}}
</style>
