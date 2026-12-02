<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import {ElDrawer,ElSelect,ElOption} from 'element-plus'
import {request} from '../api'
import {invoiceMonth,invoiceState,type InvoiceBill,type InvoiceRecord,type InvoiceDetail} from '../invoice'
import InvoiceActionForm from '../components/InvoiceActionForm.vue'
import {settlementStatus,displayCell} from '../status'
type Bill=InvoiceBill
type Invoice=InvoiceRecord
type Detail=InvoiceDetail
const route=useRoute(),router=useRouter()
const list=ref<{items:Bill[];total:number;page:number}|null>(null),detail=ref<Detail|null>(null)
const state=ref('ALL'),keyword=ref(''),busy=ref(false),error=ref(''),selected=ref<Invoice|null>(null),tab=ref('ALL')
const showDrawer=ref(false),isDetail=computed(()=>Boolean(route.params.id))
const mode=ref<'blue'|'request'|'decision'|null>(null),acting=ref<Invoice|null>(null),writing=ref(false)
const filtered=computed(()=>detail.value?.items.filter(r=>tab.value==='ALL'||(tab.value==='BLUE'?r.original_invoice_id===null:r.original_invoice_id!==null))??[])
const choices=[['ALL','全部账单'],['NEEDS_INVOICE','待补票'],['INVOICED','已完成'],['RED_PENDING','红冲待审批'],['CHECK','金额待核实']]
const when=(s:string|null)=>s?displayCell(s,'').replace(/\.\d+$/,''):'—'
const original=computed(()=>detail.value?.items.find(r=>r.invoice_id===selected.value?.original_invoice_id))
let generation=0
async function load(page=1){
 if(writing.value)return
 const current=++generation;busy.value=true;error.value='';list.value=null;detail.value=null;selected.value=null;showDrawer.value=false
 mode.value=null;acting.value=null
 try{
  if(isDetail.value){
   const result=await request<Detail>(`/api/settlement-invoices/${route.params.id}`)
   if(current===generation)detail.value=result
  }else{
   const query=new URLSearchParams({state:state.value,keyword:keyword.value.trim(),page:String(page),size:'20'})
   const result=await request<NonNullable<typeof list.value>>(`/api/settlement-invoices?${query}`)
   if(current===generation)list.value=result
  }
 }catch(e){if(current===generation)error.value=e instanceof Error?e.message:'票据查询失败'}
 finally{if(current===generation)busy.value=false}
}
function open(row:Invoice){selected.value=row;showDrawer.value=true}
function act(value:'blue'|'request'|'decision',row:Invoice|null=null){mode.value=value;acting.value=row;showDrawer.value=false}
async function saved(){writing.value=false;mode.value=null;await load()}
const eventName:Record<string,string>={WEB_INVOICE_BLUE:'登记蓝票',WEB_INVOICE_RED_REQUEST:'申请整张红冲',WEB_INVOICE_RED_DECIDE:'红冲核验结论'}
watch(()=>route.params.id,()=>{tab.value='ALL';load()},{immediate:true})
</script>
<template>
 <div class="invoice-desk" v-loading="busy">
  <header class="desk-header"><div><h1>{{isDetail?'结算票据核对':'运营商票据'}}</h1><p>运营商向平台开具的结算票据</p></div><el-button v-if="isDetail" :disabled="busy||writing" @click="router.push({path:route.path.replace(/\/\d+$/,'')})">返回列表</el-button><el-button v-else :disabled="busy" @click="load(list?.page??1)">刷新</el-button></header>
  <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
  <template v-if="!isDetail">
   <section class="panel desk-panel">
    <form class="filter-bar" @submit.prevent="load()"><el-input v-model="keyword" aria-label="场站、运营商或结算单号" placeholder="场站、运营商或结算单号" clearable :disabled="busy"/><el-select v-model="state" aria-label="票据办理状态" :disabled="busy" @change="load()"><el-option v-for="[value,label] in choices" :key="value" :value="value" :label="label"/></el-select><el-button type="primary" native-type="submit" :disabled="busy">查询</el-button><span v-if="list" class="count">共 {{list.total}} 张账单</span></form>
    <el-table v-if="list" :data="list.items" stripe empty-text="暂无符合条件的结算单">
     <el-table-column prop="settlement_id" label="结算单" width="92"/>
     <el-table-column prop="station_name" label="场站" min-width="180" show-overflow-tooltip/>
     <el-table-column label="账期" width="135"><template #default="{row}">{{invoiceMonth(row.period_month)}}</template></el-table-column>
     <el-table-column prop="payable_amount" label="应结 / 元" min-width="110" align="right"/>
     <el-table-column prop="effective_amount" label="票据净额 / 元" min-width="130" align="right"/>
     <el-table-column prop="invoice_balance" label="待补票 / 元" min-width="115" align="right"/>
     <el-table-column label="结算状态" min-width="145"><template #default="{row}"><el-tag :type="settlementStatus(row.status).type">{{settlementStatus(row.status).label}}</el-tag></template></el-table-column>
     <el-table-column label="红冲待审" width="100" align="center"><template #default="{row}"><el-tag v-if="row.pending_red_count" type="warning">{{row.pending_red_count}} 笔</el-tag><span v-else>—</span></template></el-table-column>
     <el-table-column label="操作" width="110" fixed="right"><template #default="{row}"><el-button type="primary" link @click="router.push(`${route.path}/${row.settlement_id}`)">核对票据 →</el-button></template></el-table-column>
    </el-table>
    <el-pagination v-if="list&&list.total>20" :current-page="list.page" :total="list.total" :page-size="20" layout="prev,pager,next" :disabled="busy" @current-change="load"/>
    <el-empty v-if="!list&&!busy" description="票据数据暂不可用"/>
   </section>
  </template>
  <template v-else-if="detail">
   <section class="panel desk-panel">
    <header class="bill-heading"><div><h2>{{detail.summary.station_name}}</h2><p>#{{detail.summary.settlement_id}}　{{invoiceMonth(detail.summary.period_month)}}</p></div><div class="bill-actions"><el-tag :type="settlementStatus(detail.summary.status).type">{{settlementStatus(detail.summary.status).label}}</el-tag><el-button v-if="detail.can_register_blue&&!mode" type="primary" @click="act('blue')">登记蓝票</el-button></div></header>
    <p class="operator"><span>运营商</span><strong>{{detail.summary.operator_name}}</strong></p>
    <div class="amounts"><div><span>应结金额 / 元</span><strong>{{detail.summary.payable_amount}}</strong></div><div><span>有效票据净额 / 元</span><strong>{{detail.effective_amount}}</strong></div><div class="balance"><span>待补票余额 / 元</span><strong>{{detail.invoice_balance}}</strong></div></div>
    <el-alert v-for="issue in detail.issues" :key="issue" :title="issue" type="warning" :closable="false" show-icon class="issue"/>
    <p v-if="detail.writes_enabled&&detail.write_blockers.length&&!detail.issues.length" class="write-note">{{detail.write_blockers[0]}}</p>
   </section>
   <InvoiceActionForm v-if="mode" :key="`${detail.summary.settlement_id}:${acting?.invoice_id??'new'}:${mode}`" :mode="mode" :detail="detail" :invoice="acting" @busy="writing=$event" @saved="saved" @cancel="load()"/>
   <section v-else class="panel desk-panel">
    <header class="records-heading"><h2>票据明细</h2><span class="count">{{detail.items.length}} 条记录</span></header>
    <nav class="record-tabs" aria-label="票据类型"><button v-for="[value,label] in [['ALL','全部'],['BLUE','蓝票'],['RED','红冲记录']]" :key="value" :class="{active:tab===value}" :aria-pressed="tab===value" @click="tab=value">{{label}}</button></nav>
    <el-table :data="filtered" stripe empty-text="暂无相关票据">
     <el-table-column prop="invoice_no" label="票号" min-width="180" show-overflow-tooltip><template #default="{row}">{{row.invoice_no||'尚无票号'}}</template></el-table-column>
     <el-table-column prop="invoice_title" label="购方抬头" min-width="200" show-overflow-tooltip/>
     <el-table-column prop="amount" label="金额 / 元" min-width="120" align="right"/>
     <el-table-column label="票据状态" min-width="150"><template #default="{row}"><el-tag :type="invoiceState(row.status).type">{{invoiceState(row.status).label}}</el-tag></template></el-table-column>
     <el-table-column label="开具时间" min-width="180"><template #default="{row}">{{when(row.issued_at)}}</template></el-table-column>
     <el-table-column label="操作" width="220" fixed="right"><template #default="{row}"><el-button type="primary" link @click="open(row)">查看详情 →</el-button><el-button v-if="row.can_request_red" type="primary" link @click="act('request',row)">申请红冲</el-button><el-button v-if="row.can_review" type="primary" link @click="act('decision',row)">核验红票</el-button></template></el-table-column>
    </el-table>
    <footer class="records-footer"><span>红冲待审批：{{detail.pending_red_count}} 笔</span><el-button :disabled="busy" @click="load()">刷新核对</el-button></footer>
   </section>
   <section v-if="!mode&&detail.history.length" class="panel desk-panel"><h2 class="history-title">办理记录</h2><ol class="invoice-history"><li v-for="event in detail.history" :key="event.log_id"><header><strong>{{eventName[event.action_code]||'票据办理'}}<template v-if="event.data.request.decision"> · {{event.data.request.decision==='APPROVED'?'核验登记成功':'已驳回'}}</template></strong><span>{{when(event.occurred_at)}} · {{event.actor_name}}</span></header><p>{{event.data.request.evidence}}</p><p v-if="event.data.request.opinion">{{event.data.request.opinion}}</p></li></ol></section>
  </template>
  <el-empty v-else-if="!busy" description="账单数据暂不可用"/>
  <el-drawer v-model="showDrawer" title="票据详情" size="min(560px, 100%)" destroy-on-close>
   <template v-if="selected"><el-tag :type="invoiceState(selected.status).type">{{invoiceState(selected.status).label}}</el-tag><dl class="invoice-facts"><dt>票号</dt><dd>{{selected.invoice_no||'尚无票号'}}</dd><dt>购方抬头</dt><dd>{{selected.invoice_title}}</dd><dt>购方税号</dt><dd>{{selected.tax_number}}</dd><dt>金额</dt><dd>¥ {{selected.amount}}</dd><dt>开具时间</dt><dd>{{when(selected.issued_at)}}</dd><dt>登记时间</dt><dd>{{when(selected.created_at)}}</dd><template v-if="selected.original_invoice_id"><dt>原蓝票</dt><dd>{{original?.invoice_no||'原票关联待核实'}}</dd><dt>红冲原因</dt><dd>{{selected.red_reason||'—'}}</dd><dt>审批时间</dt><dd>{{when(selected.approved_at)}}</dd></template></dl></template>
  </el-drawer>
 </div>
</template>
<style scoped>
.invoice-desk{display:grid;gap:22px;min-width:0}.invoice-desk>*{min-width:0}.desk-header,.bill-heading,.records-heading{display:flex;align-items:center;justify-content:space-between;gap:18px}.desk-header h1{margin:0;font-size:28px}.desk-header p{color:#526b78;font-size:13px;margin:8px 0 0}.desk-panel{border:1px solid #adc4ce;background:#fff;box-shadow:0 3px 12px #24465409}.filter-bar{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:24px}.filter-bar .el-input{max-width:320px}.filter-bar .el-select{width:175px}.count{color:#526b78;font-size:13px}.filter-bar .count{margin-left:auto}.bill-heading h2,.records-heading h2{font-size:20px;margin:0}.bill-heading p{font-size:13px;color:#526b78;margin:9px 0 0}.operator{display:flex;justify-content:space-between;gap:18px;background:#eaf2f8;border:1px solid #c3d5e2;border-radius:9px;padding:16px 18px;margin:24px 0}.operator span{color:#526b78}.operator strong{font-weight:500;text-align:right}.amounts{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px}.amounts>div{padding:20px;background:#e4eef6;border:1px solid #bacfdc;border-radius:10px}.amounts span{font-size:13px}.amounts strong{display:block;margin-top:12px;font-size:27px;font-variant-numeric:tabular-nums}.amounts .balance{background:#147d70;color:white;border-color:#147d70}.record-tabs{display:flex;gap:10px;margin:22px 0}.record-tabs button{background:#edf3f7;border:1px solid #b5cbd4;border-radius:8px;color:#345a6b;padding:10px 20px;cursor:pointer;font:inherit}.record-tabs button.active{background:#d9eee7;border-color:#147d70;color:#086e60;font-weight:600}.record-tabs button:focus-visible{outline:2px solid #147d70;outline-offset:3px}.records-footer{border-top:1px solid #c3d5e2;margin-top:24px;padding-top:20px;display:flex;justify-content:space-between;align-items:center;color:#526b78;font-size:13px}.issue{margin-top:16px}.el-pagination{justify-content:flex-end;margin-top:24px}.invoice-facts{font-size:14px;line-height:1.7}.invoice-facts dt{color:#526b78;margin-top:22px}.invoice-facts dd{margin:6px 0 0;overflow-wrap:anywhere}.invoice-desk :deep(.el-input__wrapper),.invoice-desk :deep(.el-select__wrapper){background:#eaf2f8;box-shadow:0 0 0 1px #92aeba inset;min-height:40px}.invoice-desk :deep(.el-table th.el-table__cell){background:#e0edf6;color:#335666}.invoice-desk :deep(.el-table){--el-table-border-color:#cbd9e1;--el-table-row-hover-bg-color:#e9f4f0}.invoice-desk :deep(.el-table__row--striped td.el-table__cell){background:#f1f6fa}@media(max-width:760px){.amounts{grid-template-columns:1fr}.desk-header{align-items:flex-start}.operator{flex-direction:column}.operator strong{text-align:left}.filter-bar .count{margin-left:0}.desk-panel{padding:20px}.record-tabs button{padding:10px 14px}}
</style>
<style scoped>
.bill-actions{display:flex;align-items:center;gap:16px;flex-wrap:wrap}.write-note{font-size:13px;color:#526b78;margin:20px 0 0}.history-title{font-size:20px;margin:0 0 24px}.invoice-history{list-style:none;padding:0;margin:0}.invoice-history li{border-left:3px solid #93beb1;padding:0 0 20px 18px;margin:0 0 16px}.invoice-history header{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;font-size:14px}.invoice-history header span{color:#526b78;font-size:12px}.invoice-history p{font-size:14px;white-space:pre-wrap;overflow-wrap:anywhere;color:#345866;line-height:1.8;margin:12px 0 0}
</style>
