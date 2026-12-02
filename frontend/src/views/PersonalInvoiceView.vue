<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {ElDrawer,ElMessage} from 'element-plus'
import {useAuthStore} from '../stores/auth'
import {request} from '../api'
import {displayCell} from '../status'
import {personalInvoiceStates,personalInvoiceEvents,type InvoiceOrder,type InvoiceApplication,type InvoicePage,type InvoiceDetail} from '../personalInvoice'
import PersonalInvoiceDeskView from './PersonalInvoiceDeskView.vue'
import '../personalInvoice.css'
const auth=useAuthStore(),staff=computed(()=>auth.user?.role_code==='R03')
const tab=ref('orders'),orders=ref<InvoicePage<InvoiceOrder>|null>(null),applications=ref<InvoicePage<InvoiceApplication>|null>(null)
const busy=ref(false),saving=ref(false),error=ref(''),selected=ref<InvoiceOrder|null>(null),step=ref(1),title=ref(''),email=ref('')
const opened=ref(false),detail=ref<InvoiceDetail|null>(null),detailBusy=ref(false),detailError=ref('')
let requestId=crypto.randomUUID(),generation=0
watch([title,email,()=>selected.value?.eligibility_hash],()=>{requestId=crypto.randomUUID()},{flush:'sync'})
async function load(page=1){
 const current=++generation;busy.value=true;error.value=''
 try{
  if(tab.value==='orders'){const r=await request<InvoicePage<InvoiceOrder>>(`/api/personal-invoices/orders?page=${page}`);if(current===generation)orders.value=r}
  else{const r=await request<InvoicePage<InvoiceApplication>>(`/api/personal-invoices/applications?page=${page}`);if(current===generation)applications.value=r}
 }catch(e){if(current===generation){orders.value=null;applications.value=null;error.value=e instanceof Error?e.message:'查询失败'}}finally{if(current===generation)busy.value=false}
}
function choose(row:InvoiceOrder){selected.value=row;step.value=2;error.value='';title.value='';email.value=''}
function cancel(){selected.value=null;step.value=1;title.value='';email.value='';error.value=''}
function next(){
 error.value=''
 if(!title.value.trim()||!email.value.trim()||!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.value.trim())){error.value='请填写发票抬头和有效的收票邮箱';return}
 step.value=3
}
async function recheck(){
 if(!selected.value)return
 busy.value=true;error.value=''
 try{selected.value=await request<InvoiceOrder>(`/api/personal-invoices/orders/${selected.value.order_id}`);step.value=2;if(!selected.value.can_apply)error.value=selected.value.reason;else ElMessage.success('金额已更新，请再次核对')}
 catch(e){error.value=e instanceof Error?e.message:'重新核对失败'}finally{busy.value=false}
}
async function submit(){
 const row=selected.value
 if(!row?.can_apply||saving.value)return
 saving.value=true;error.value=''
 try{
  await request('/api/personal-invoices/applications',{method:'POST',body:JSON.stringify({request_id:requestId,order_id:row.order_id,eligibility_hash:row.eligibility_hash,invoice_title:title.value,recipient_email:email.value})})
  cancel();tab.value='applications';ElMessage.success('申请已提交，等待受理');await load()
 }catch(e){error.value=e instanceof Error?e.message:'提交失败'}finally{saving.value=false}
}
async function inspect(key:string){
 opened.value=true;detail.value=null;detailError.value='';detailBusy.value=true
 try{detail.value=await request<InvoiceDetail>(`/api/personal-invoices/applications/${encodeURIComponent(key)}`)}
 catch(e){detailError.value=e instanceof Error?e.message:'详情读取失败'}finally{detailBusy.value=false}
}
onMounted(()=>{if(!staff.value)void load()})
</script>
<template>
 <PersonalInvoiceDeskView v-if="staff"/>
 <div v-else class="personal-invoice" v-loading="busy||saving">
  <header><h1>发票服务</h1><el-button v-if="!selected" :disabled="busy" @click="load()">刷新</el-button><el-button v-else :disabled="saving" @click="cancel">取消申请</el-button></header>
  <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
  <template v-if="selected">
   <section class="panel pi-panel"><nav class="pi-steps" aria-label="申请步骤"><span>1 选择订单</span><b v-if="step===2">2 填写资料</b><span v-else>2 填写资料</span><b v-if="step===3">3 核对提交</b><span v-else>3 核对提交</span></nav></section>
   <section class="panel pi-panel"><h2>{{step===2?'填写申请资料':'核对申请'}}</h2><dl class="pi-facts"><dt>充电订单</dt><dd>{{selected.order_id}} · {{selected.station_name}}</dd><dt>申请金额</dt><dd class="pi-amount">¥{{selected.net_amount??'—'}}</dd></dl>
    <form v-if="step===2" class="pi-form" @submit.prevent="next"><label>发票抬头<el-input v-model="title" aria-label="发票抬头" maxlength="100" placeholder="填写个人发票抬头"/></label><label>收票邮箱<el-input v-model="email" aria-label="收票邮箱" maxlength="254" placeholder="例如 name@example.com"/></label><div class="pi-actions pi-wide"><el-button :disabled="busy" @click="recheck">重新核对金额</el-button><el-button type="primary" native-type="submit" :disabled="!selected.can_apply">下一步</el-button></div></form>
    <template v-else><dl class="pi-facts"><dt>发票抬头</dt><dd>{{title}}</dd><dt>收票邮箱</dt><dd>{{email}}</dd></dl><p class="pi-muted">提交申请后等待平台受理。</p><footer class="pi-actions"><el-button :disabled="saving" @click="step=2">上一步</el-button><el-button type="primary" :loading="saving" @click="submit">确认提交申请</el-button></footer></template>
   </section>
  </template>
  <template v-else><nav class="pi-tabs" aria-label="发票服务分类"><button :class="{active:tab==='orders'}" @click="tab='orders';load()">申请发票</button><button :class="{active:tab==='applications'}" @click="tab='applications';load()">申请记录</button></nav>
   <section v-if="tab==='orders'&&orders" class="panel pi-panel"><el-table :data="orders.items" stripe empty-text="暂无个人充电订单"><el-table-column prop="order_id" label="订单" width="90"/><el-table-column prop="station_name" label="充电站" min-width="180"/><el-table-column label="结束时间" min-width="170"><template #default="{row}">{{displayCell(row.end_time,'end_time')}}</template></el-table-column><el-table-column label="可申请金额 / 元" min-width="140" align="right"><template #default="{row}">{{row.net_amount??'待核实'}}</template></el-table-column><el-table-column prop="reason" label="申请情况" min-width="230"/><el-table-column label="操作" width="125"><template #default="{row}"><el-button v-if="row.can_apply" type="primary" link :disabled="!orders.enabled" @click="choose(row)">申请发票</el-button><el-button v-else-if="row.invoice_application_id" type="primary" link @click="inspect(row.invoice_application_id)">查看申请</el-button></template></el-table-column></el-table><el-pagination v-if="orders.total>20" :current-page="orders.page" :page-size="20" :total="orders.total" layout="prev,pager,next" @current-change="load"/></section>
   <section v-if="tab==='applications'&&applications" class="panel pi-panel"><el-table :data="applications.items" stripe empty-text="暂无发票申请"><el-table-column prop="invoice_application_id" label="申请编号" min-width="210"/><el-table-column prop="order_id" label="订单" width="90"/><el-table-column prop="invoice_amount" label="申请金额 / 元" min-width="130" align="right"/><el-table-column label="状态" width="125"><template #default="{row}"><el-tag :type="row.status==='REJECTED'?'warning':'info'">{{personalInvoiceStates[row.status]??'待核实'}}</el-tag></template></el-table-column><el-table-column label="申请时间" min-width="170"><template #default="{row}">{{displayCell(row.applied_at,'applied_at')}}</template></el-table-column><el-table-column label="操作" width="110"><template #default="{row}"><el-button type="primary" link @click="inspect(row.invoice_application_id)">查看进度</el-button></template></el-table-column></el-table><el-pagination v-if="applications.total>20" :current-page="applications.page" :page-size="20" :total="applications.total" layout="prev,pager,next" @current-change="load"/></section>
  </template>
  <el-drawer v-model="opened" title="发票申请进度" size="min(680px, 94vw)" class="pi-drawer"><div v-loading="detailBusy"><el-alert v-if="detailError" :title="detailError" type="error" :closable="false"/><template v-if="detail"><dl class="pi-facts"><dt>申请编号</dt><dd>{{detail.application.invoice_application_id}}</dd><dt>办理状态</dt><dd>{{personalInvoiceStates[detail.application.status]}}</dd><dt>申请金额</dt><dd>¥{{detail.application.invoice_amount}}</dd><dt>发票抬头</dt><dd>{{detail.application.invoice_title}}</dd><dt>收票邮箱</dt><dd>{{detail.application.recipient_email}}</dd><dt>申请时间</dt><dd>{{displayCell(detail.application.applied_at,'applied_at')}}</dd></dl><el-alert v-if="detail.problem" :title="detail.problem" type="warning" :closable="false"/><p v-if="detail.application.reject_reason">拒绝原因：{{detail.application.reject_reason}}</p><p v-if="detail.application.invoice_number">已有票号：{{detail.application.invoice_number}}</p><h3>办理记录</h3><p v-for="(event,i) in detail.events" :key="i">{{displayCell(event.occurred_at,'occurred_at')}} · {{personalInvoiceEvents[event.action_code]??'处理记录'}}</p><p v-if="!detail.events?.length" class="pi-muted">暂无本入口办理记录</p></template></div></el-drawer>
 </div>
</template>
