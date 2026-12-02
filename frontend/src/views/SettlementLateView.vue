<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import {ElDatePicker,ElOption,ElSelect} from 'element-plus'
import {request} from '../api'
import {feedbackTime} from '../feedback'
import {useAuthStore} from '../stores/auth'

type Row={original_settlement_id:string;station_name:string;source_period_month:string;order_id:string;
 ended_at:string;settled_at:string;confirmed_at:string;energy_kwh:string;electricity_base:string;service_base:string;
 minimum_adjustment:string;platform_rate:string;payment_amount:string;paid_amount:string;successful_refund_amount:string;
 gross_amount:string|null;service_total:string|null;platform_fee:string|null;estimated_income:string|null;category:'READY'|'BLOCKED';issues:string[]}
type Target={settlement_id:string;period_month:string;payable_amount:string}
type Case={review_case_id:string;status:string;resolution:string|null}
type Listing={items:Row[];total:number;page:number;counts:{READY:number;BLOCKED:number}}
type Detail={order:Row;targets:Target[];cases:Case[];writes_enabled:boolean}
const route=useRoute(),router=useRouter(),auth=useAuthStore()
const base=computed(()=>`/${auth.user?.role_code==='R01'?'admin':'service'}/settlement-late-orders`)
const detailMode=computed(()=>Boolean(route.params.orderId))
const busy=ref(false),error=ref(''),monthFilter=ref<string|null>(null),category=ref('ALL')
const list=ref<Listing>({items:[],total:0,page:1,counts:{READY:0,BLOCKED:0}}),detail=ref<Detail|null>(null)
let generation=0
function month(value:string){return `${value.slice(0,4)}年${value.slice(4)}月`}
function time(value:string){return feedbackTime(value)}
function percentage(value:string){return `${Number(value)*100}%`}
async function load(page=1){
 const current=++generation;busy.value=true;error.value='';detail.value=null
 try{
  if(detailMode.value){
   const value=await request<Detail>(`/api/settlement-late-orders/${route.params.settlementId}/${route.params.orderId}`)
   if(current===generation)detail.value=value
  }else{
   list.value={items:[],total:0,page:1,counts:{READY:0,BLOCKED:0}}
   const query=new URLSearchParams({category:category.value,page:String(page)})
   if(monthFilter.value)query.set('period_month',monthFilter.value)
   const value=await request<Listing>('/api/settlement-late-orders?'+query)
   if(current===generation)list.value=value
  }
 }catch(e){if(current===generation)error.value=e instanceof Error?e.message:'读取失败，请重试'}finally{if(current===generation)busy.value=false}
}
onMounted(()=>load());watch(()=>route.fullPath,()=>load())
</script>
<template>
 <div class="late-page" v-loading="busy">
  <header><h1>{{detailMode?'迟到订单核对':'迟到入账核对'}}</h1><el-button :disabled="busy" @click="detailMode?router.push(base):load(list.page)">{{detailMode?'返回列表':'刷新'}}</el-button></header>
  <el-alert v-if="error" type="error" :title="error" :closable="false"/>
  <template v-if="!detailMode">
   <section class="panel late-panel">
    <div class="late-heading"><h2>待核对订单</h2><el-button type="primary" plain @click="router.push(`${base}/records`)">补结记录</el-button></div>
    <form class="late-filters" @submit.prevent="load()"><label>原消费月<el-date-picker v-model="monthFilter" type="month" format="YYYY年MM月" value-format="YYYYMM" placeholder="全部账期" :disabled="busy" @change="load()"/></label><label>核对情况<el-select v-model="category" :disabled="busy" @change="load()"><el-option label="全部" value="ALL"/><el-option label="待核实" value="READY"/><el-option label="需先处理" value="BLOCKED"/></el-select></label><div class="late-counts"><span>待核实 <b>{{list.counts.READY}}</b></span><span>需先处理 <b>{{list.counts.BLOCKED}}</b></span></div></form>
    <el-table :data="list.items" empty-text="暂无原账单锁定后付清、且尚未入单的订单" stripe>
     <el-table-column prop="order_id" label="订单" width="100"/>
     <el-table-column prop="station_name" label="充电站" min-width="180" show-overflow-tooltip/>
     <el-table-column label="原消费月" width="140"><template #default="{row}">{{month(row.source_period_month)}}</template></el-table-column>
     <el-table-column label="付清时间" min-width="180"><template #default="{row}">{{time(row.settled_at)}}</template></el-table-column>
     <el-table-column label="预计收益（元）" width="145" align="right"><template #default="{row}">{{row.estimated_income??'待核实'}}</template></el-table-column>
     <el-table-column label="核对情况" width="120"><template #default="{row}"><el-tag :type="row.category==='READY'?'info':'warning'">{{row.category==='READY'?'待核实':'需先处理'}}</el-tag></template></el-table-column>
     <el-table-column label="操作" fixed="right" width="110"><template #default="{row}"><el-button type="primary" link @click="router.push(`${base}/${row.original_settlement_id}/${row.order_id}`)">核对资料</el-button></template></el-table-column>
    </el-table>
    <el-pagination v-if="list.total>20" :current-page="list.page" :total="list.total" :page-size="20" layout="prev,pager,next" :disabled="busy" @current-change="load"/>
   </section>
  </template>
  <template v-else-if="detail">
   <section class="panel late-panel">
    <div class="late-heading"><div><h2>{{detail.order.station_name}}</h2><span>订单 #{{detail.order.order_id}} · 原账单 #{{detail.order.original_settlement_id}}</span></div><el-tag :type="detail.order.category==='READY'?'info':'warning'">{{detail.order.category==='READY'?'待核实':'需先处理'}}</el-tag></div>
    <div class="late-timeline"><div><span>充电结束</span><strong>{{time(detail.order.ended_at)}}</strong></div><div><span>{{month(detail.order.source_period_month)}}账单锁定</span><strong>{{time(detail.order.confirmed_at)}}</strong></div><div><span>订单付清</span><strong>{{time(detail.order.settled_at)}}</strong></div></div>
    <ul v-if="detail.order.issues.length" class="late-issues"><li v-for="issue in detail.order.issues" :key="issue">{{issue}}</li></ul>
    <footer v-if="detail.writes_enabled&&auth.user?.role_code==='R03'"><el-button type="primary" :disabled="detail.order.category==='BLOCKED'" @click="router.push(`/service/settlement-supplements/new?original_settlement_id=${detail.order.original_settlement_id}&order_id=${detail.order.order_id}`)">登记补结</el-button></footer>
   </section>
   <section class="panel late-panel"><div class="late-heading"><h2>收益核对</h2><span>原账单分成费率 {{percentage(detail.order.platform_rate)}}</span></div>
    <div class="late-money"><div><span>电费基数</span><strong>¥ {{detail.order.electricity_base}}</strong></div><div><span>服务费及起步补差</span><strong>¥ {{detail.order.service_total??'—'}}</strong></div><div><span>扣除平台费</span><strong>¥ {{detail.order.platform_fee??'—'}}</strong></div><div class="late-total"><span>预计补结收益</span><strong>¥ {{detail.order.estimated_income??'—'}}</strong></div></div>
    <dl class="late-facts"><dt>订单电量</dt><dd>{{detail.order.energy_kwh}} kWh</dd><dt>已收金额</dt><dd>¥ {{detail.order.paid_amount}}</dd><dt>成功退款</dt><dd>¥ {{detail.order.successful_refund_amount}}</dd></dl>
   </section>
   <section class="panel late-panel"><h2>后期账单</h2><el-table :data="detail.targets" empty-text="暂无本人权限范围内可承接的后期账单" stripe><el-table-column prop="settlement_id" label="账单编号"/><el-table-column label="账期"><template #default="{row}">{{month(row.period_month)}}</template></el-table-column><el-table-column label="当前应结（元）" prop="payable_amount" align="right"/></el-table></section>
   <section v-if="detail.cases.length" class="panel late-panel"><h2>核对记录</h2><el-table :data="detail.cases"><el-table-column prop="review_case_id" label="记录编号"/><el-table-column label="状态"><template #default="{row}">{{row.status==='PENDING'?'待复核':'已结案'}}</template></el-table-column><el-table-column prop="resolution" label="处理结论" min-width="230"/></el-table></section>
  </template>
 </div>
</template>
<style scoped>
.late-page{display:grid;gap:22px;min-width:0}.late-page header,.late-heading{display:flex;justify-content:space-between;align-items:center;gap:18px}.late-page h1{font-size:28px;margin:0}.late-page h2{font-size:19px;margin:0}.late-panel{border:1px solid #9bb5c2;box-shadow:0 2px 7px #203c4e08;min-width:0}.late-panel>h2{margin-bottom:22px}.late-heading span{font-size:13px;color:#486372;display:inline-block;margin-top:10px}.late-filters{display:flex;align-items:end;flex-wrap:wrap;gap:20px;padding:18px;background:#e4eef5;border:1px solid #b4cbd8;border-radius:8px;margin-bottom:22px}.late-filters label{display:grid;gap:9px;font-size:14px}.late-filters .el-select,.late-filters :deep(.el-date-editor.el-input){width:180px}.late-counts{margin-left:auto;display:flex;gap:20px;font-size:14px;padding:12px 0;color:#365364}.late-counts b{padding-left:5px;color:#162e36}.late-page :deep(.el-input__wrapper),.late-page :deep(.el-select__wrapper){background:#f4f9fc;box-shadow:0 0 0 1px #8eacbc inset;min-height:40px}.late-page :deep(.el-table th.el-table__cell){background:#e4eef5;color:#354f60}.late-page :deep(.el-table .el-button.is-link){font-weight:600;color:#087e70}.late-page :deep(.el-pagination){justify-content:flex-end;margin-top:22px}.late-timeline{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));margin-top:24px;background:#e5eff6;border:1px solid #b3c9d7;border-radius:8px}.late-timeline>div{padding:20px;border-right:1px solid #b3c9d7}.late-timeline>div:last-child{border:0}.late-timeline span,.late-money span{display:block;color:#446070;font-size:13px}.late-timeline strong{display:block;font-size:15px;margin-top:10px}.late-money{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;margin-top:22px}.late-money>div{padding:20px;background:#e5eff6;border:1px solid #b3c9d7;border-radius:8px}.late-money strong{font-size:24px;display:block;margin-top:12px}.late-money>.late-total{background:#147d70;border-color:#147d70;color:white}.late-total span{color:white}.late-facts{display:flex;flex-wrap:wrap;gap:12px;margin:22px 0 0;border-top:1px solid #b9ceda;padding-top:20px;font-size:14px}.late-facts dt{color:#486372}.late-facts dd{margin:0 25px 0 0}.late-issues{border-left:3px solid #b87517;background:#fff4e2;padding:15px 22px 15px 35px;color:#714909;margin-bottom:0;font-size:14px;line-height:1.8}@media(max-width:900px){.late-money{grid-template-columns:repeat(2,minmax(0,1fr))}.late-timeline{grid-template-columns:1fr}.late-timeline>div{border-right:0;border-bottom:1px solid #b3c9d7}}@media(max-width:600px){.late-page h1{font-size:24px}.late-heading{align-items:start;flex-direction:column}.late-money{grid-template-columns:1fr}.late-counts{margin-left:0}}
</style>
