<script setup lang="ts">
import {onMounted,ref,watch} from 'vue'
import {useRoute} from 'vue-router'
import {request} from '../api'
import {displayCell} from '../status'
import {useAuthStore} from '../stores/auth'
import {portalBase} from '../access'
const route=useRoute(),auth=useAuthStore()
type Section='orders'|'differences'|'carryovers'
type Row=Record<string,unknown>
type Result={summary:Row;items:Row[];total:number;page:number;size:number;notice:string}
const section=ref<Section>('orders'),data=ref<Result|null>(null),busy=ref(false),error=ref('')
const states:Record<string,string>={'0':'待对账','1':'已确认待补票','2':'已完成','3':'已作废（预留）'}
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
 busy.value=true;error.value='';data.value=null
 try{const result=await request<Result>(`/api/settlements/${encodeURIComponent(id)}?section=${section.value}&page=${page}&size=20`);if(current===generation)data.value=result}
 catch(e){if(current===generation)error.value=e instanceof Error?e.message:'加载失败，请重试'}
 finally{if(current===generation)busy.value=false}
}
onMounted(()=>load());watch(()=>route.params.id,()=>{section.value='orders';void load()})
</script>
<template>
 <div class="settlement-detail" v-loading="busy">
  <header class="page-intro"><div><h1>结算核对</h1><p class="muted">查看生成时快照与当前来源，保留历史金额。</p></div><div><el-button :disabled="busy" @click="load()">刷新</el-button> <router-link :to="`/${portalBase(auth.user!.role_code)}/settlements`">返回台账</router-link></div></header>
  <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
  <section v-if="data" class="panel">
   <div class="summary-title"><h2>{{data.summary.station_name}} · {{data.summary.period_month}}</h2><el-tag>{{states[String(data.summary.status)]??'未知状态'}}</el-tag></div>
   <p class="muted">结算单 {{data.summary.settlement_id}} · {{data.summary.operator_name}}</p>
   <dl class="amounts"><div v-for="[key,label] in [['gross_amount','结算基数'],['platform_fee','平台服务费'],['adjustment_amount','本单调整'],['carryover_amount','已计入跨期调整'],['payable_amount','应结金额']]" :key="key"><dt>{{label}} / 元</dt><dd>{{data.summary[key]}}</dd></div></dl>
   <p class="muted">应结金额 = 结算基数 − 平台服务费 + 本单调整 + 已计入跨期调整。</p>
  </section>
  <section class="panel">
   <el-tabs v-model="section" @tab-change="load()"><el-tab-pane label="逐单来源核对" name="orders"/><el-tab-pane label="已登记差异" name="differences"/><el-tab-pane label="跨期调整" name="carryovers"/></el-tabs>
   <template v-if="data">
    <el-table :data="data.items" empty-text="当前结算单暂无相关记录">
     <el-table-column v-for="[key,label] in columns[section]" :key="key" :label="label" min-width="130" show-overflow-tooltip><template #default="{row}">{{format(row,key)}}</template></el-table-column>
     <el-table-column v-if="section==='orders'" label="当前核对" min-width="240"><template #default="{row}"><el-tag :type="checks(row).length?'warning':'success'">{{checks(row).length?'需核实':'未发现变化'}}</el-tag><p v-for="issue in checks(row)" :key="issue">{{issue}}</p></template></el-table-column>
     <el-table-column v-if="section==='orders'" type="expand"><template #default="{row}"><div class="source-detail"><p>生成时：结束 {{displayCell(row.ended_at_snapshot,'')}}；结清 {{displayCell(row.settled_at_snapshot,'')}}。</p><p>当前来源：电量 {{row.current_energy??'缺失'}} kWh；电费 {{row.current_electricity??'缺失'}} 元；服务费 {{row.current_service??'缺失'}} 元；最低补差 {{row.current_minimum??'缺失'}} 元。</p><p>当前成功退款 {{row.successful_refund_amount??'未知'}} 元；处理中退款 {{row.processing_refund_amount??'未知'}} 元。</p></div></template></el-table-column>
    </el-table>
    <el-pagination v-if="data.total" :current-page="data.page" :page-size="20" :total="data.total" :disabled="busy" layout="total,prev,pager,next" @current-change="load"/>
    <p class="muted">{{data.notice}}</p>
   </template>
   <el-empty v-else-if="!busy" :description="error?'数据暂不可用，请重试':'暂无数据'"/>
  </section>
 </div>
</template>
<style scoped>.settlement-detail{display:grid;gap:20px}.summary-title{display:flex;align-items:center;justify-content:space-between;gap:16px}.summary-title h2{margin:0}.amounts{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:20px;margin:24px 0}.amounts dt{color:#526774;font-size:13px}.amounts dd{font-size:24px;font-weight:600;margin:10px 0 0}.source-detail{padding:10px 24px;background:#f5f8fa;line-height:1.8}.settlement-detail p{font-size:14px;line-height:1.8}</style>
