<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {ElDrawer,ElSelect,ElOption,ElDatePicker,ElMessage} from 'element-plus'
import {useAuthStore} from '../stores/auth'
import {request} from '../api'
import {displayCell} from '../status'
import {personalInvoiceStates,personalInvoiceEvents,type InvoiceApplication,type InvoicePage,type InvoiceDetail} from '../personalInvoice'
import '../personalInvoice.css'
const auth=useAuthStore(),admin=computed(()=>auth.user?.role_code==='R01')
const endpoint=computed(()=>admin.value?'/api/admin/personal-invoice-assignments':'/api/service/personal-invoices')
const data=ref<InvoicePage<InvoiceApplication>|null>(null),busy=ref(false),saving=ref(false),error=ref(''),state=ref('PENDING')
const opened=ref(false),detailBusy=ref(false),detail=ref<InvoiceDetail|null>(null),detailError=ref(''),step=ref(1)
const options=ref<{server_time:string;staff:{account_id:string;staff_name:string}[]}|null>(null),assignee=ref(''),start=ref(''),end=ref(''),decision=ref('PROCESS'),reason=ref('')
let requestId=crypto.randomUUID(),generation=0
watch([assignee,start,end,decision,reason,()=>detail.value?.handling_hash,()=>detail.value?.application_hash],()=>{requestId=crypto.randomUUID()},{flush:'sync'})
async function load(page=1){
 const current=++generation;busy.value=true;error.value=''
 try{const result=await request<InvoicePage<InvoiceApplication>>(`${endpoint.value}?${new URLSearchParams({page:String(page),...(state.value?{state:state.value}:{})})}`);if(current===generation)data.value=result}
 catch(e){if(current===generation){data.value=null;error.value=e instanceof Error?e.message:'读取失败'}}finally{if(current===generation)busy.value=false}
}
async function inspect(key:string){
 opened.value=true;detailBusy.value=true;detail.value=null;detailError.value='';step.value=1;assignee.value='';end.value='';reason.value='';decision.value='PROCESS'
 try{
  detail.value=await request<InvoiceDetail>(`${endpoint.value}/${encodeURIComponent(key)}`)
  if(!admin.value&&!detail.value.can_process)decision.value='REJECT'
  if(admin.value){options.value=await request('/api/admin/personal-invoice-assignments/options');start.value=options.value!.server_time.slice(0,19)}
 }catch(e){detailError.value=e instanceof Error?e.message:'详情读取失败'}finally{detailBusy.value=false}
}
async function recheck(){
 if(!detail.value||saving.value)return
 detailBusy.value=true;detailError.value=''
 try{detail.value=await request<InvoiceDetail>(`${endpoint.value}/${encodeURIComponent(detail.value.application.invoice_application_id)}`);step.value=1;if(!admin.value&&!detail.value.can_process)decision.value='REJECT';ElMessage.success('内容已更新，请重新核对')}
 catch(e){detailError.value=e instanceof Error?e.message:'重新核对失败'}finally{detailBusy.value=false}
}
function next(){
 detailError.value=''
 if(admin.value&&(!assignee.value||!start.value)){detailError.value='请选择办理专员和生效时间';return}
 if(admin.value&&end.value&&end.value<=start.value){detailError.value='结束时间须晚于生效时间';return}
 if(!admin.value&&decision.value==='REJECT'&&!reason.value.trim()){detailError.value='请填写拒绝原因';return}
 if(!admin.value&&decision.value==='PROCESS'&&!detail.value?.can_process){detailError.value=detail.value?.problem||'当前不能受理';return}
 step.value=2
}
async function submit(){
 const current=detail.value
 if(!current||saving.value)return
 saving.value=true;detailError.value=''
 const key=current.application.invoice_application_id
 try{
  await request(`${endpoint.value}/${encodeURIComponent(key)}${admin.value?'':'/decision'}`,{method:'POST',body:JSON.stringify(admin.value?{request_id:requestId,application_hash:current.application_hash,account_id:assignee.value,start:start.value,end:end.value||null}:{request_id:requestId,handling_hash:current.handling_hash,decision:decision.value,reason:decision.value==='REJECT'?reason.value:''})})
  opened.value=false;assignee.value='';start.value='';end.value='';reason.value='';step.value=1;ElMessage.success(admin.value?'分派已保存':'处理结果已保存');await load(data.value?.page??1)
 }catch(e){detailError.value=e instanceof Error?e.message:'保存失败'}finally{saving.value=false}
}
onMounted(()=>load())
</script>
<template><div class="personal-invoice" v-loading="busy"><header><h1>{{admin?'个人发票分派':'个人发票办理'}}</h1><el-button :disabled="busy||saving" @click="load(data?.page??1)">刷新</el-button></header><el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
 <section class="panel pi-panel"><div class="pi-filter"><span>申请状态</span><el-select v-model="state" aria-label="发票申请状态" style="width:180px" :disabled="busy" @change="load()"><el-option label="全部" value=""/><el-option v-for="(label,value) in personalInvoiceStates" :key="value" :label="label" :value="value"/></el-select></div></section>
 <section v-if="data" class="panel pi-panel"><el-table :data="data.items" stripe :empty-text="admin?'暂无此类申请':'暂无有效获派的此类申请'"><el-table-column prop="invoice_application_id" label="申请编号" min-width="210"/><el-table-column prop="order_id" label="订单" width="100"/><el-table-column prop="invoice_amount" label="申请金额 / 元" align="right" min-width="140"/><el-table-column label="状态" width="130"><template #default="{row}"><el-tag :type="row.status==='REJECTED'?'warning':'info'">{{personalInvoiceStates[row.status]??'待核实'}}</el-tag></template></el-table-column><el-table-column label="申请时间" min-width="180"><template #default="{row}">{{displayCell(row.applied_at,'applied_at')}}</template></el-table-column><el-table-column label="操作" width="120"><template #default="{row}"><el-button type="primary" link @click="inspect(row.invoice_application_id)">{{admin?'查看分派':'核对办理'}}</el-button></template></el-table-column></el-table><el-pagination v-if="data.total>20" :current-page="data.page" :page-size="20" :total="data.total" layout="prev,pager,next" @current-change="load"/></section>
 <el-drawer v-model="opened" :title="admin?'申请分派':'申请核对'" size="min(720px, 94vw)" class="pi-drawer" :close-on-click-modal="!saving" :close-on-press-escape="!saving" :show-close="!saving"><div v-loading="detailBusy||saving"><el-alert v-if="detailError" :title="detailError" type="error" :closable="false" show-icon/>
  <template v-if="detail"><div class="pi-heading"><span></span><el-button :disabled="saving||detailBusy" @click="recheck">重新核对</el-button></div><dl class="pi-facts"><dt>申请编号</dt><dd>{{detail.application.invoice_application_id}}</dd><dt>充电订单</dt><dd>{{detail.application.order_id}}</dd><dt>申请金额</dt><dd class="pi-amount">¥{{detail.application.invoice_amount}}</dd><dt>状态</dt><dd>{{personalInvoiceStates[detail.application.status]}}</dd><template v-if="!admin"><dt>发票抬头</dt><dd>{{detail.application.invoice_title}}</dd><dt>收票邮箱</dt><dd>{{detail.application.recipient_email}}</dd><dt>当前核对金额</dt><dd>{{detail.current_net_amount??'待核实'}}</dd></template></dl>
   <el-alert v-if="detail.problem" :title="detail.problem" type="warning" :closable="false"/>
   <template v-if="admin"><h3>分派记录</h3><p v-for="r in detail.assignments" :key="r.case_assignment_id">{{r.staff_name}} · {{displayCell(r.effective_from,'effective_from')}} 至 {{r.effective_to?displayCell(r.effective_to,'effective_to'):'未设置结束时间'}}</p><p v-if="!detail.assignments?.length" class="pi-muted">暂无分派</p></template>
   <template v-else><p v-if="detail.application.reject_reason">拒绝原因：{{detail.application.reject_reason}}</p><h3>办理记录</h3><p v-for="(event,i) in detail.events" :key="i">{{displayCell(event.occurred_at,'occurred_at')}} · {{personalInvoiceEvents[event.action_code]??'处理记录'}}</p><p v-if="!detail.events?.length" class="pi-muted">暂无本入口办理记录</p></template>
   <template v-if="detail.enabled&&['PENDING','PROCESSING'].includes(detail.application.status)&&(admin||detail.can_process||detail.can_reject)">
    <form v-if="step===1" class="pi-form" @submit.prevent="next"><template v-if="admin"><label class="pi-wide">办理专员<el-select v-model="assignee" aria-label="个人发票办理专员" placeholder="选择办理专员"><el-option v-for="s in options?.staff" :key="s.account_id" :value="s.account_id" :label="s.staff_name"/></el-select></label><label>生效时间<el-date-picker v-model="start" aria-label="个人发票分派生效时间" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" :editable="false"/></label><label>结束时间（选填）<el-date-picker v-model="end" aria-label="个人发票分派结束时间" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" :editable="false" placeholder="选择结束时间"/></label></template>
     <template v-else><label class="pi-wide">处理方式<el-select v-model="decision" aria-label="个人发票处理方式"><el-option label="受理申请，进入办理" value="PROCESS" :disabled="!detail.can_process"/><el-option label="拒绝申请并说明原因" value="REJECT" :disabled="!detail.can_reject"/></el-select></label><label v-if="decision==='REJECT'" class="pi-wide">拒绝原因<el-input v-model="reason" aria-label="发票拒绝原因" type="textarea" :rows="3" maxlength="300" show-word-limit/></label></template><footer class="pi-actions pi-wide"><el-button type="primary" native-type="submit">下一步</el-button></footer></form>
    <template v-else><h3>核对{{admin?'分派':'处理结果'}}</h3><p v-if="admin">分派给 {{options?.staff.find(s=>s.account_id===assignee)?.staff_name}}，{{start.replace('T',' ')}} 起生效{{end?'，结束于 '+end.replace('T',' '):''}}。</p><template v-else><p>{{decision==='PROCESS'?'受理后进入处理中，尚未开票。':'拒绝本次申请，并向车主显示原因。'}}</p><p v-if="decision==='REJECT'">{{reason}}</p></template><footer class="pi-actions"><el-button :disabled="saving" @click="step=1">上一步</el-button><el-button type="primary" :loading="saving" @click="submit">{{admin?'确认分派':decision==='PROCESS'?'确认受理':'确认拒绝'}}</el-button></footer></template>
   </template>
  </template>
 </div></el-drawer>
</div></template>
