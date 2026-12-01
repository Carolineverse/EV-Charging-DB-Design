<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import { request } from '../api'
import { displayCell } from '../status'
const props=defineProps<{kind:'exceptions'|'refunds'}>()
const route=useRoute(),router=useRouter()
type Row=Record<string,string|null>
type Context={order:Row;payments?:Row[];refunds?:Row[];commands?:Row[];samples?:Row[];notes?:Row[]}
const data=ref<{items:Row[];total:number;page:number}>({items:[],total:0,page:1}),context=ref<Context|null>(null)
const busy=ref(false),error=ref(''),success=ref('')
const isRefund=computed(()=>props.kind==='refunds'),id=computed(()=>String(route.params.id||''))
const title=computed(()=>isRefund.value?'余额退款':'订单异常处理')
const listPath=computed(()=>`/service/${isRefund.value?'refunds':'order-exceptions'}`)
const note=reactive({category:'OTHER',opinion:'',evidence:''}),refund=reactive({payment_id:'',amount:'',reason:''})
let requestId=crypto.randomUUID()
watch([()=>JSON.stringify(note),()=>JSON.stringify(refund)],()=>{requestId=crypto.randomUUID()},{flush:'sync'})
const categories:Record<string,string>={DEVICE_TIMEOUT:'设备响应超时',METERING_MISSING:'计量数据缺失',BILLING_QUESTION:'计费疑问',PAYMENT_QUESTION:'支付疑问',OTHER:'其他'}
const payment=computed(()=>context.value?.payments?.find(p=>p.payment_id===refund.payment_id))
const canRequest=computed(()=>context.value?.order.status==='PAID'&&context.value?.order.order_type==='PERSONAL'&&payment.value?.pay_channel==='BALANCE'&&Number(payment.value?.refundable_amount)>0)
const money=(v:unknown)=>Number(v??0).toFixed(2)
const cell=(v:unknown,k:string)=>displayCell(v,k)
const channel=(v:unknown)=>({BALANCE:'平台钱包',WECHAT:'微信',ALIPAY:'支付宝',OTHER:'其他渠道'}[String(v)]||String(v))
let loadVersion=0
async function load(page=1){
 const version=++loadVersion,target=id.value,kind=isRefund.value
 context.value=null
 if(target){const result=await request<Context>(`/api/orders/${target}/${kind?'refund-context':'exception-context'}`);if(version!==loadVersion)return;context.value=result;if(kind&&!result.payments?.some(p=>p.payment_id===refund.payment_id)){refund.payment_id=result.payments?.find(p=>p.pay_channel==='BALANCE')?.payment_id||''}}
 else {const result=await request<typeof data.value>(`/api/service/${kind?'refund-orders':'order-exceptions'}?page=${page}`);if(version===loadVersion)data.value=result}
}
async function refresh(page=1){if(busy.value)return;busy.value=true;error.value='';try{await load(page)}catch(e){error.value=e instanceof Error?e.message:'读取失败'}finally{busy.value=false}}
async function save(){
 if(busy.value)return
 if(isRefund.value){
  if(!canRequest.value||!/^\d+(\.\d{1,2})?$/.test(refund.amount)||Number(refund.amount)<=0||Number(refund.amount)>Number(payment.value?.refundable_amount)||!refund.reason.trim()){error.value='请选择钱包付款，填写不超过可退金额的正数（最多两位小数）及退款原因';return}
 }else if(!note.opinion.trim()){error.value='请填写处理意见';return}
 try{await ElMessageBox.confirm(isRefund.value?`登记订单 ${id.value} 的 ${money(refund.amount)} 元退款，原因：${refund.reason}。登记后需再次确认执行，才会退回原车主钱包。`:'保存本次处理意见和证据说明，形成可追溯记录。',isRefund.value?'确认登记退款':'确认保存意见',{confirmButtonText:'确认',cancelButtonText:'取消'})}catch{return}
 busy.value=true;error.value='';success.value=''
 try{const body=isRefund.value?{request_id:requestId,...refund}:{request_id:requestId,...note};const r=await request<{is_idempotent:boolean}>(`/api/orders/${id.value}/${isRefund.value?'refunds':'exception-actions'}`,{method:'POST',body:JSON.stringify(body)});success.value=r.is_idempotent?'该请求已处理，未重复写入':isRefund.value?'退款已登记，请在下方核对并执行':'处理意见已保存';await load()}catch(e){error.value=e instanceof Error?e.message:'保存失败'}finally{busy.value=false}
}
function executable(row:Row){return row.status==='PROCESSING'&&context.value?.payments?.some(p=>p.payment_id===row.payment_id&&p.pay_channel==='BALANCE')}
async function execute(row:Row){
 if(busy.value)return
 try{await ElMessageBox.confirm(`将订单 ${id.value} 的 ${money(row.refund_amount)} 元退回原付款车主的平台钱包。退款原因：${row.reason||'未填写'}。确认后会更新钱包、订单及退款流水。`,'确认执行钱包退款',{confirmButtonText:'确认退款',cancelButtonText:'取消',type:'warning'})}catch{return}
 busy.value=true;error.value='';success.value=''
 try{const r=await request<{is_idempotent:boolean}>(`/api/refunds/${row.refund_id}/execute`,{method:'POST'});success.value=r.is_idempotent?'该笔退款此前已完成，未重复入账':'退款已退回原车主钱包';await load()}catch(e){error.value=e instanceof Error?e.message:'退款失败'}finally{busy.value=false}
}
watch(()=>[props.kind,id.value],()=>{success.value='';context.value=null;Object.assign(note,{category:'OTHER',opinion:'',evidence:''});Object.assign(refund,{payment_id:'',amount:'',reason:''});requestId=crypto.randomUUID();busy.value=false;refresh()})
onMounted(()=>refresh())
</script>
<template>
 <div v-loading="busy" class="service-page">
  <div class="panel-heading"><div><p class="eyebrow">CUSTOMER SERVICE</p><h1>{{ title }}<span v-if="id"> · {{ id }}</span></h1><p class="muted">{{ isRefund?'仅办理独立分派给本人的订单，款项退回原车主钱包。':'核对订单、设备应答和计量证据，记录处理意见。' }}</p></div><div><el-button v-if="id" @click="router.push(listPath)">返回列表</el-button><el-button :disabled="busy" @click="refresh(data.page)">刷新</el-button></div></div>
  <el-alert v-if="error" :title="error" type="error" :closable="false"/><el-alert v-if="success" :title="success" type="success" :closable="false"/>
  <section v-if="!id" class="panel section"><h2>我负责的订单</h2><el-table :data="data.items" empty-text="暂无有效分派，请联系管理员按订单号分派事项"><el-table-column prop="order_id" label="订单号"/><el-table-column label="订单状态"><template #default="{row}">{{ cell(row.status,'status') }}</template></el-table-column><el-table-column v-if="isRefund" label="实付 / 元"><template #default="{row}">{{ money(row.paid_amount) }}</template></el-table-column><el-table-column v-if="isRefund" label="已退 / 元"><template #default="{row}">{{ money(row.refund_amount) }}</template></el-table-column><el-table-column v-else prop="gun_id" label="充电枪"/><el-table-column label="操作" width="110"><template #default="{row}"><el-button link type="primary" @click="router.push(`${listPath}/${row.order_id}`)">核对处理</el-button></template></el-table-column></el-table><el-pagination v-if="data.total" layout="total,prev,pager,next" :total="data.total" :current-page="data.page" :page-size="20" @current-change="refresh"/></section>
  <template v-if="context">
   <section class="panel section"><h2>订单核对</h2><div class="facts"><div>订单状态<strong>{{ cell(context.order.status,'status') }}</strong></div><div>应收金额<strong>¥ {{ money(context.order.gross_amount) }}</strong></div><div>实付金额<strong>¥ {{ money(context.order.paid_amount) }}</strong></div><div>已退金额<strong>¥ {{ money(context.order.refund_amount) }}</strong></div></div></section>
   <template v-if="isRefund">
    <section class="panel section"><h2>付款记录</h2><el-table :data="context.payments"><el-table-column prop="payment_id" label="支付编号"/><el-table-column label="支付渠道"><template #default="{row}">{{ channel(row.pay_channel) }}</template></el-table-column><el-table-column label="实付 / 元"><template #default="{row}">{{ money(row.pay_amount) }}</template></el-table-column><el-table-column label="已退 / 元"><template #default="{row}">{{ money(row.refund_amount) }}</template></el-table-column><el-table-column label="可退 / 元"><template #default="{row}">{{ money(row.refundable_amount) }}</template></el-table-column><el-table-column label="付款时间" min-width="175"><template #default="{row}">{{ cell(row.pay_time,'pay_time') }}</template></el-table-column></el-table><p class="muted">可退金额已扣除登记处理中金额。微信、支付宝等外部渠道尚未开放退款。</p></section>
    <section class="panel section"><h2>登记余额退款</h2><form class="case-form" @submit.prevent="save"><label>原钱包付款<el-select v-model="refund.payment_id" placeholder="选择付款"><el-option v-for="p in context.payments?.filter(p=>p.pay_channel==='BALANCE')" :key="String(p.payment_id)" :value="String(p.payment_id)" :label="`${p.payment_id} · 可退 ¥${money(p.refundable_amount)}`"/></el-select></label><label>退款金额 / 元<el-input v-model="refund.amount" placeholder="0.00" maxlength="13"/></label><label class="wide">退款原因<el-input v-model="refund.reason" type="textarea" maxlength="255" show-word-limit :rows="3"/></label><el-button native-type="submit" type="primary" :disabled="busy||!canRequest">登记退款</el-button></form></section>
    <section class="panel section"><h2>退款记录</h2><el-table :data="context.refunds" empty-text="暂无退款"><el-table-column prop="refund_id" label="退款编号"/><el-table-column label="金额 / 元"><template #default="{row}">{{ money(row.refund_amount) }}</template></el-table-column><el-table-column label="状态"><template #default="{row}">{{ ({PROCESSING:'待执行',SUCCESS:'已退款',FAILED:'失败',CANCELLED:'已取消'} as Record<string,string>)[row.status]||row.status }}</template></el-table-column><el-table-column prop="reason" label="原因" min-width="180"/><el-table-column label="退款时间" min-width="175"><template #default="{row}">{{ cell(row.refunded_at,'refunded_at') }}</template></el-table-column><el-table-column label="操作" width="130"><template #default="{row}"><el-button v-if="executable(row)" link type="primary" :disabled="busy" @click="execute(row)">执行钱包退款</el-button></template></el-table-column></el-table></section>
   </template>
   <template v-else>
    <section class="panel section"><h2>设备指令</h2><el-table :data="context.commands" empty-text="暂无设备指令"><el-table-column prop="command_type" label="指令"/><el-table-column prop="status" label="应答状态"/><el-table-column label="发送时间" min-width="175"><template #default="{row}">{{ cell(row.created_at,'created_at') }}</template></el-table-column><el-table-column label="确认时间" min-width="175"><template #default="{row}">{{ cell(row.confirmed_at,'confirmed_at') }}</template></el-table-column><el-table-column prop="last_error" label="错误说明" min-width="160"/></el-table></section>
    <section class="panel section"><h2>最近计量证据</h2><el-table :data="context.samples" empty-text="暂无计量数据"><el-table-column label="采集时间" min-width="175"><template #default="{row}">{{ cell(row.collected_at,'collected_at') }}</template></el-table-column><el-table-column prop="cumulative_kwh" label="累计读数 / kWh"/><el-table-column prop="sample_type" label="采样类型"/><el-table-column prop="validation_status" label="校验结果"/><el-table-column prop="invalid_reason" label="无效原因"/></el-table><p class="muted">展示最近 20 条采样。缺失数据须核实，不推算补填计量读数。</p></section>
    <section class="panel section"><h2>登记处理意见</h2><form class="case-form" @submit.prevent="save"><label>问题分类<el-select v-model="note.category"><el-option v-for="(v,k) in categories" :key="k" :value="k" :label="v"/></el-select></label><label class="wide">处理意见<el-input v-model="note.opinion" type="textarea" :rows="4" maxlength="1000" show-word-limit/></label><label class="wide">证据说明（选填）<el-input v-model="note.evidence" type="textarea" :rows="2" maxlength="500" show-word-limit/></label><el-button type="primary" native-type="submit" :disabled="busy">保存处理意见</el-button></form><p class="muted">保存意见形成处理记录；涉及退款的事项需由管理员另外分派。</p></section>
    <section class="panel section"><h2>处理记录</h2><el-table :data="context.notes" empty-text="暂无处理记录"><el-table-column label="时间" min-width="175"><template #default="{row}">{{ cell(row.at,'occurred_at') }}</template></el-table-column><el-table-column label="分类" min-width="120"><template #default="{row}">{{ categories[row.category] }}</template></el-table-column><el-table-column prop="staff_name" label="处理人" min-width="100"/><el-table-column prop="opinion" label="处理意见" min-width="220"/><el-table-column prop="evidence" label="证据说明" min-width="180"/></el-table></section>
   </template>
  </template>
 </div>
</template>
<style scoped>
.service-page{max-width:1300px;margin:auto}.section{padding:28px;margin-top:24px}.section h2{font-size:19px;margin-top:0}.case-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}.case-form label{display:grid;gap:10px}.wide{grid-column:1/-1}.case-form>.el-button{justify-self:start}.facts{display:grid;grid-template-columns:repeat(4,1fr);gap:20px}.facts>div{display:grid;gap:14px;color:#6b7a81}.facts strong{color:#183c39;font-size:22px}.muted{line-height:1.8}:deep(.el-table__empty-block){min-height:100px;height:auto!important}:deep(.el-table__empty-text){width:auto;max-width:90%;line-height:1.8;padding:20px 0}@media(max-width:700px){.facts{grid-template-columns:repeat(2,1fr)}.case-form{grid-template-columns:1fr}.section{padding:18px}.panel-heading{flex-wrap:wrap}}
</style>
