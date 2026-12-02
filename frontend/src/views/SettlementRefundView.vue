<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import {ElSelect,ElOption,ElMessage,ElMessageBox} from 'element-plus'
import {request} from '../api'
import {useAuthStore} from '../stores/auth'
import {portalBase} from '../access'
import {displayCell,settlementStatus} from '../status'
import {cents,formatMoney} from '../money'

type Row=Record<string,unknown>
type Context={summary:Row;order:Row;refund:Row;income:string;deducted:string;pending:string;carryover_reserved:string;registration_limit:string;review_limit:string;proposed_payable:string|null;issues:string[];context_hash:string;history:Row[];can_register:boolean;can_review:boolean;enabled:boolean}
const route=useRoute(),router=useRouter(),auth=useAuthStore()
const admin=computed(()=>auth.user?.role_code==='R01'),prefix=computed(()=>portalBase(auth.user!.role_code))
const data=ref<{items:Row[];total:number;page:number}>({items:[],total:0,page:1}),detail=ref<Context|null>(null)
const busy=ref(false),prompting=ref(false),error=ref(''),step=ref(1),amount=ref(''),assessment=ref(''),evidence=ref(''),opinion=ref('')
const state=ref(admin.value?'PENDING':'UNRESOLVED'),requestId=ref(crypto.randomUUID())
const states=[['UNRESOLVED','待核定'],['PENDING','待审核'],['HANDLED','已计入'],['ALL','全部']]
const resultLabels:Record<string,string>={'0':'待审核','1':'处理中','2':'已计入','3':'已驳回'}
const refundLabels:Record<string,string>={SUCCESS:'已退款',PROCESSING:'退款中',FAILED:'退款失败',CANCELLED:'已取消'}
const latest=computed(()=>detail.value?.history.at(-1))
const time=(value:unknown)=>displayCell(value,'').replace(/\.\d{3,7}$/,'')
const month=(value:unknown)=>{const text=String(value??'');return `${text.slice(0,4)}年${text.slice(4)}月`}
const previewPayable=computed(()=>detail.value&&/^\d+(\.\d{1,2})?$/.test(amount.value)?formatMoney(cents(detail.value.summary.payable_amount)-cents(amount.value)):'—')
const canApprove=computed(()=>detail.value?.can_review&&!detail.value.issues.length&&latest.value&&-cents(latest.value.difference_amount)<=cents(detail.value.review_limit))
let generation=0
async function load(page=1){
 const current=++generation;busy.value=true;error.value='';detail.value=null;data.value={items:[],total:0,page:1};step.value=1
 try{
  if(route.params.id){const value=await request<Context>(`/api/settlement-refunds/${route.params.id}`);if(current===generation){detail.value=value;requestId.value=crypto.randomUUID()}}
  else{const value=await request<typeof data.value>(`/api/settlement-refunds?state=${state.value}&page=${page}`);if(current===generation)data.value=value}
 }catch(e){if(current===generation)error.value=e instanceof Error?e.message:'读取失败，请重试'}finally{if(current===generation)busy.value=false}
}
function next(){
 if(!detail.value?.can_register||busy.value)return
 if(!/^\d+(\.\d{1,2})?$/.test(amount.value)||cents(amount.value)<=0n){ElMessage.warning('请填写大于0、最多两位小数的核定金额');return}
 if(cents(amount.value)>cents(detail.value.registration_limit)){ElMessage.warning('核定金额超过当前可扣金额');return}
 if(!assessment.value.trim()){ElMessage.warning('请填写双方核定依据');return}
 step.value=2
}
async function submit(){
 if(!detail.value?.can_register||busy.value||prompting.value)return
 const current=generation,id=String(route.params.id),captured=detail.value
 busy.value=true;error.value=''
 try{
  await request(`/api/settlement-refunds/${id}/adjustments`,{method:'POST',body:JSON.stringify({amount:amount.value,assessment:assessment.value.trim(),context_hash:captured.context_hash,request_id:requestId.value})})
  if(current!==generation)return
  amount.value='';assessment.value='';ElMessage.success('已提交核定，等待审核');await load()
 }catch(e){if(current===generation)error.value=e instanceof Error?e.message:'提交失败'}finally{if(current===generation)busy.value=false}
}
async function decide(decision:'APPROVED'|'REJECTED'){
 if(!detail.value?.can_review||!latest.value||busy.value||prompting.value)return
 if(!evidence.value.trim()||!opinion.value.trim()){ElMessage.warning('请填写确认依据和审核结论');return}
 const current=generation,captured=detail.value,id=latest.value.difference_id
 try{prompting.value=true;await ElMessageBox.confirm(decision==='APPROVED'?`批准后本单应结为 ¥${captured.proposed_payable}。`:'驳回后不改变结算金额。','确认审核',{confirmButtonText:decision==='APPROVED'?'批准并计入':'确认驳回',cancelButtonText:'返回',type:'warning'})}catch{return}finally{prompting.value=false}
 if(current!==generation)return
 busy.value=true;error.value=''
 try{
  await request(`/api/settlement-refund-adjustments/${id}/decision`,{method:'POST',body:JSON.stringify({decision,evidence:evidence.value.trim(),opinion:opinion.value.trim(),context_hash:captured.context_hash})})
  if(current!==generation)return
  evidence.value='';opinion.value='';ElMessage.success(decision==='APPROVED'?'已审核并计入':'已驳回');await load()
 }catch(e){if(current===generation)error.value=e instanceof Error?e.message:'审核失败'}finally{if(current===generation)busy.value=false}
}
function reset(){amount.value='';assessment.value='';evidence.value='';opinion.value='';void load()}
onMounted(load);watch(()=>route.params.id,reset)
</script>

<template>
 <main class="refund-review" v-loading="busy">
  <header class="page-heading"><h1>{{route.params.id?'退款核对详情':admin?'退款扣回审批':'退款结算核对'}}</h1><el-button v-if="route.params.id" @click="router.push(`/${prefix}/settlement-refunds`)">返回列表</el-button><el-button v-else :disabled="busy" @click="load(data.page)">刷新</el-button></header>
  <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
  <section v-if="!route.params.id" class="panel"><div class="filters"><el-select v-model="state" aria-label="核对状态" :disabled="busy" @change="load()"><el-option v-for="[key,label] in states" :key="key" :value="key" :label="label"/></el-select><span>共 {{data.total}} 笔</span></div><el-table :data="data.items" :empty-text="state==='PENDING'?'暂无待审核核定':state==='UNRESOLVED'?'暂无待核定退款':'暂无符合条件的退款'"><el-table-column prop="order_id" label="订单" width="95"/><el-table-column prop="station_name" label="场站" min-width="160"/><el-table-column label="账期" min-width="130"><template #default="{row}">{{month(row.period_month)}}</template></el-table-column><el-table-column prop="refund_amount" label="退款 / 元" min-width="120"/><el-table-column label="处理状态" min-width="130"><template #default="{row}"><el-tag :type="row.adjustment_status===2?'success':row.adjustment_status===0||row.adjustment_status===1?'warning':'info'">{{row.adjustment_status!=null?resultLabels[String(row.adjustment_status)]:row.settlement_status!==0?'需跨期核对':row.refund_status!=='SUCCESS'?refundLabels[row.refund_status]:'待核定'}}</el-tag></template></el-table-column><el-table-column label="操作" width="110"><template #default="{row}"><el-button type="primary" link @click="router.push(`/${prefix}/settlement-refunds/${row.refund_id}`)">核对详情</el-button></template></el-table-column></el-table><el-pagination v-if="data.total>20" :current-page="data.page" :total="data.total" :page-size="20" layout="prev,pager,next" @current-change="load"/></section>
  <template v-if="detail">
   <section class="panel overview"><header><div><h2>{{detail.summary.station_name}}</h2><p>{{month(detail.summary.period_month)}}　结算单 #{{detail.summary.settlement_id}}　订单 #{{detail.order.order_id}}</p></div><el-tag :type="settlementStatus(detail.summary.settlement_status).type">{{settlementStatus(detail.summary.settlement_status).label}}</el-tag></header><div class="money-grid"><div><span>退款金额 / 元</span><strong>{{detail.refund.refund_amount}}</strong></div><div><span>原订单收益 / 元</span><strong>{{detail.income}}</strong></div><div><span>当前可登记 / 元</span><strong>{{detail.registration_limit}}</strong></div><div class="payable"><span>本单应结 / 元</span><strong>{{detail.summary.payable_amount}}</strong></div></div><div class="facts"><span>退款流水：{{detail.refund.refund_no}}</span><span>{{refundLabels[String(detail.refund.status)]}}　{{time(detail.refund.refunded_at)}}</span><span>已扣 ¥{{detail.deducted}}　待审 ¥{{detail.pending}}　跨期占用 ¥{{detail.carryover_reserved}}</span></div></section>
   <section v-if="detail.issues.length" class="panel issues"><h2>待核实事项</h2><p v-for="issue in detail.issues" :key="issue">{{issue}}</p><el-button type="primary" link @click="router.push(`/${prefix}/settlements/${detail.summary.settlement_id}`)">查看结算明细 →</el-button></section>
   <p v-if="admin&&!detail.history.length&&!detail.issues.length" class="note">待专员提交核定后可审核。</p>
   <template v-if="detail.can_register">
    <nav class="steps"><div :class="{active:step===1}"><b>1</b>核定承担额</div><div :class="{active:step===2}"><b>2</b>核对提交</div></nav>
    <section v-if="step===1" class="panel"><h2>运营商承担核定</h2><form @submit.prevent="next"><label>核定承担金额<el-input v-model="amount" maxlength="13" placeholder="请输入核定金额"><template #suffix>元</template></el-input></label><label>双方核定依据<el-input v-model="assessment" type="textarea" :rows="3" maxlength="500" show-word-limit placeholder="填写原费用、承担约定、计算公式及确认凭据"/></label><footer><el-button :disabled="busy" @click="load()">刷新核对</el-button><el-button type="primary" native-type="submit" :disabled="busy">下一步</el-button></footer></form></section>
    <section v-else class="panel"><h2>核对提交</h2><dl><dt>核定承担额</dt><dd>¥ {{amount}}</dd><dt>批准后本单应结</dt><dd>¥ {{previewPayable}}</dd><dt>核定依据</dt><dd>{{assessment}}</dd></dl><p class="note">提交后等待管理员审核，当前金额不变。</p><footer><el-button :disabled="busy" @click="step=1">上一步</el-button><el-button type="primary" :disabled="busy" @click="submit">提交核定</el-button></footer></section>
   </template>
   <section v-if="detail.can_review" class="panel"><header><h2>审核核定</h2><el-tag type="warning">待审核</el-tag></header><div class="decision-amount"><span>核定调整 ¥ {{latest?.difference_amount}}</span><strong>批准后应结 ¥ {{detail.proposed_payable}}</strong></div><form @submit.prevent="decide('APPROVED')"><label>运营商确认依据<el-input v-model="evidence" type="textarea" :rows="2" maxlength="500" show-word-limit :disabled="busy||prompting"/></label><label>审核结论<el-input v-model="opinion" type="textarea" :rows="2" maxlength="500" show-word-limit :disabled="busy||prompting"/></label><footer><el-button :disabled="busy||prompting" @click="decide('REJECTED')">驳回</el-button><el-button type="primary" native-type="submit" :disabled="busy||prompting||!canApprove">批准并计入</el-button></footer></form></section>
   <section v-if="detail.history.length" class="panel"><h2>核定记录</h2><article v-for="item in detail.history.slice().reverse()" :key="String(item.difference_id)" class="history-item"><header><strong>核定 #{{item.difference_id}}　¥ {{item.difference_amount}}</strong><el-tag :type="item.status===2?'success':item.status===3?'info':'warning'">{{resultLabels[String(item.status)]}}</el-tag></header><dl><dt>登记时间</dt><dd>{{time(item.created_at)}}</dd><dt>核定依据</dt><dd>{{item.assessment||'历史记录未留存核定说明'}}</dd><template v-if="item.reviewed_at"><dt>审核依据</dt><dd>{{item.operator_evidence}}</dd><dt>审核结论</dt><dd>{{item.resolution}}　{{time(item.reviewed_at)}}</dd></template></dl></article><el-button type="primary" link @click="router.push(`/${prefix}/settlements/${detail.summary.settlement_id}/confirmation`)">查看终审核对 →</el-button></section>
  </template>
 </main>
</template>

<style scoped>
.refund-review{display:grid;gap:22px;min-width:0}.refund-review>*{min-width:0}.refund-review .panel{border:1px solid #99b5c3}.refund-review header,.filters{display:flex;justify-content:space-between;align-items:center;gap:16px}.refund-review h1{font-size:28px;margin:0}.refund-review h2{font-size:20px;margin:0 0 20px}.overview header h2{margin:0}.overview p{font-size:14px;color:#496574}.filters{margin-bottom:22px}.filters .el-select{width:160px}.filters>span{font-size:13px;color:#496574}.money-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;margin:24px 0}.money-grid>div{border:1px solid #adc4d3;background:#e4eef6;padding:18px;border-radius:8px}.money-grid span{font-size:13px}.money-grid strong{display:block;font-size:26px;margin-top:12px}.money-grid .payable{background:#147d70;color:#fff;border-color:#147d70}.facts{display:flex;flex-wrap:wrap;gap:10px 24px;font-size:13px;color:#405f70}.steps{display:flex;border:1px solid #99b5c3;background:#fff;border-radius:12px;padding:22px;gap:20px}.steps>div{flex:1;display:flex;align-items:center;gap:14px;color:#526e7e}.steps b{display:grid;place-items:center;border-radius:50%;width:34px;height:34px;background:#e3edf4}.steps .active{color:#08786b;font-weight:600}.steps .active b{background:#147d70;color:#fff}.refund-review form label{display:grid;gap:10px;font-size:14px;margin-bottom:22px}.refund-review :deep(.el-input__wrapper),.refund-review :deep(.el-select__wrapper),.refund-review :deep(.el-textarea__inner){background:#eaf2f8;box-shadow:0 0 0 1px #8faebb inset;min-height:40px}.refund-review :deep(.el-button--primary){--el-button-hover-bg-color:#0d6c61;--el-button-hover-border-color:#0d6c61}.refund-review :deep(th.el-table__cell){background:#e4eef6;color:#365466}.refund-review footer{display:flex;justify-content:flex-end;gap:12px;border-top:1px solid #bdcfd9;padding-top:22px;margin-top:24px}.refund-review dl{font-size:14px;line-height:1.7}.refund-review dt{color:#496574}.refund-review dd{margin:8px 0 18px;white-space:pre-wrap;overflow-wrap:anywhere}.history-item{border-top:1px solid #bdcfd9;padding-top:20px;margin-top:20px}.history-item header{font-size:14px}.decision-amount{display:flex;justify-content:space-between;gap:20px;padding:18px;background:#e4eef6;border:1px solid #adc4d3;border-radius:8px;margin-bottom:24px;flex-wrap:wrap}.decision-amount strong{color:#08786b}.note{font-size:13px;color:#496574}.issues p{font-size:14px}@media(max-width:950px){.money-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:520px){.money-grid{grid-template-columns:1fr}.steps{padding:16px;gap:12px}.steps>div{gap:8px;font-size:14px}.refund-review h1{font-size:24px}}
</style>
