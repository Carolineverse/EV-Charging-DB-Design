<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import {ElMessage,ElMessageBox} from 'element-plus'
import {request} from '../api'
import {useAuthStore} from '../stores/auth'
import {portalBase} from '../access'
import {settlementStatus,displayCell} from '../status'

type Row=Record<string,unknown>
type Issue={code:string;message:string;order_id:string|null;refund_id:string|null;difference_id:string|null}
type Review={summary:Row;order_count:number;pending_difference_count:number;refunds:Row[];blockers:Issue[];review_hash:string;confirmation_enabled:boolean;can_confirm:boolean}
const route=useRoute(),router=useRouter(),auth=useAuthStore()
const data=ref<Review|null>(null),busy=ref(false),prompting=ref(false),error=ref(''),step=ref(1),evidence=ref(''),requestId=ref(crypto.randomUUID())
const prefix=computed(()=>portalBase(auth.user!.role_code))
const allowed=computed(()=>auth.user?.role_code==='R01'&&auth.hasPermission('SETTLEMENT_CONFIRM'))
const refundStatus:Record<string,string>={PROCESSING:'处理中',SUCCESS:'已退款',FAILED:'已失败',CANCELLED:'已取消'}
const month=computed(()=>{const value=String(data.value?.summary.period_month??'');return `${value.slice(0,4)}年${value.slice(4)}月`})
let generation=0
async function load(){
 const current=++generation;busy.value=true;error.value='';data.value=null;step.value=1
 try{const value=await request<Review>(`/api/settlements/${route.params.id}/confirmation`);if(current===generation){data.value=value;requestId.value=crypto.randomUUID()}}
 catch(e){if(current===generation)error.value=e instanceof Error?e.message:'读取失败，请重试'}
 finally{if(current===generation)busy.value=false}
}
function next(){
 if(!data.value||busy.value)return
 if(data.value.blockers.length){ElMessage.warning('请先处理下方列出的待核对事项');document.getElementById('review-issues')?.scrollIntoView({behavior:'smooth',block:'center'});return}
 if(!data.value.confirmation_enabled){ElMessage.info('终审暂未开放');return}
 if(!data.value.can_confirm){ElMessage.warning('当前账号不能终审这张账单');return}
 step.value=2
}
function handle(issue:Issue){
 if(issue.refund_id&&(auth.hasPermission('RECONCILIATION_HANDLE')||auth.hasPermission('SETTLEMENT_ADJUST_APPROVE')))router.push(`/${prefix.value}/settlement-refunds/${issue.refund_id}`)
 else if(issue.code==='PENDING_DIFFERENCE')router.push(`/${prefix.value}/settlement-differences${issue.difference_id?'/'+issue.difference_id:''}`)
 else router.push(`/${prefix.value}/settlements/${route.params.id}`)
}
async function confirm(){
 if(!data.value?.can_confirm||busy.value||prompting.value)return
 if(!evidence.value.trim()){ElMessage.warning('请填写运营商确认依据');return}
 const captured=data.value, id=String(route.params.id),current=generation
 try{prompting.value=true;await ElMessageBox.confirm(`锁定${captured.summary.station_name}${month.value}账单，应结金额 ¥${captured.summary.payable_amount}。确认后本单不能继续调整。`,'确认结算',{confirmButtonText:'确认锁定',cancelButtonText:'返回核对',type:'warning'})}catch{return}finally{prompting.value=false}
 if(current!==generation||id!==String(route.params.id))return
 busy.value=true;error.value=''
 try{
  await request(`/api/settlements/${id}/confirmation`,{method:'POST',body:JSON.stringify({evidence:evidence.value.trim(),review_hash:captured.review_hash,request_id:requestId.value})})
  if(current!==generation)return
  evidence.value='';ElMessage.success('账单已确认');await load()
 }catch(e){if(current===generation)error.value=e instanceof Error?e.message:'确认失败，请刷新核对后重试'}
 finally{if(current===generation)busy.value=false}
}
onMounted(load)
watch(()=>route.params.id,()=>{evidence.value='';void load()})
</script>

<template>
 <main class="confirmation-page" v-loading="busy">
  <header class="page-head"><h1>结算终审</h1><el-button @click="router.push(`/${prefix}/settlements/${route.params.id}`)">返回明细</el-button></header>
  <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
  <template v-if="data">
   <section class="panel overview"><header><div><h2>{{data.summary.station_name}}</h2><p>{{month}}　结算单 #{{data.summary.settlement_id}}</p></div><el-tag :type="settlementStatus(data.summary.status).type">{{settlementStatus(data.summary.status).label}}</el-tag></header>
    <div class="amounts"><div><span>本期订单基数 / 元</span><strong>{{data.summary.gross_amount}}</strong></div><div><span>平台扣费 / 元</span><strong>{{data.summary.platform_fee}}</strong></div><div><span>调整及跨期 / 元</span><strong>{{data.summary.total_adjustment}}</strong></div><div v-if="Number(data.summary.supplement_amount)>0"><span>迟到补结 / 元</span><strong>{{data.summary.supplement_amount}}</strong></div><div class="payable"><span>应结金额 / 元</span><strong>{{data.summary.payable_amount}}</strong></div></div>
   </section>
   <section v-if="Number(data.summary.status)!==0" class="panel history"><h2>确认记录</h2><dl><dt>确认时间</dt><dd>{{displayCell(data.summary.confirmed_at,'')}}</dd><dt>确认依据</dt><dd>{{data.summary.confirmation_evidence||'未记录'}}</dd></dl></section>
   <template v-else>
    <nav class="steps" aria-label="终审步骤"><div :class="{active:step===1}"><b>1</b>核对账单</div><div :class="{active:step===2}"><b>2</b>确认锁定</div></nav>
    <section v-if="step===1" class="panel review-panel">
     <header><h2>终审核对</h2><el-tag :type="data.blockers.length?'warning':'success'">{{data.blockers.length?`${data.blockers.length}项待处理`:'检查通过'}}</el-tag></header>
     <div class="checks"><span>订单 <b>{{data.order_count}}</b> 笔</span><span>待处理差异 <b>{{data.pending_difference_count}}</b> 笔</span><span>退款 <b>{{data.refunds.length}}</b> 笔</span></div>
     <div v-if="data.blockers.length" id="review-issues" class="issues"><el-table :data="data.blockers"><el-table-column prop="order_id" label="订单" width="100"/><el-table-column prop="message" label="待处理事项" min-width="240"/><el-table-column label="操作" width="110"><template #default="{row}"><el-button type="primary" link @click="handle(row)">{{row.refund_id?'核对退款':row.code==='PENDING_DIFFERENCE'?'查看差异':'查看明细'}}</el-button></template></el-table-column></el-table></div>
     <section v-if="data.refunds.length" class="refunds"><h3>退款去向</h3><el-table :data="data.refunds"><el-table-column prop="order_id" label="订单" width="100"/><el-table-column prop="refund_no" label="退款流水" min-width="170"/><el-table-column prop="refund_amount" label="退款 / 元" min-width="120"/><el-table-column label="退款状态" width="110"><template #default="{row}">{{refundStatus[row.status]??'待核实'}}</template></el-table-column><el-table-column label="结算扣回" min-width="140"><template #default="{row}"><el-tag :type="row.handled?'success':row.status==='SUCCESS'?'warning':'info'">{{row.handled?'已审核扣回':row.status==='SUCCESS'?'待核实扣回':'暂不计入'}}</el-tag></template></el-table-column></el-table></section>
     <footer><el-button :disabled="busy" @click="load">刷新核对</el-button><el-button v-if="allowed" type="primary" :disabled="busy" @click="next">下一步</el-button></footer>
    </section>
    <section v-else class="panel final-form"><h2>运营商确认依据</h2><form @submit.prevent="confirm"><el-input v-model="evidence" type="textarea" :rows="4" maxlength="500" show-word-limit placeholder="填写对账确认单编号及核对结论" :disabled="busy||prompting"/><p>确认后锁定本单，{{Number(data.summary.payable_amount)===0?'零元单完成内部办理':'进入待补票'}}。</p><footer><el-button :disabled="busy||prompting" @click="step=1">上一步</el-button><el-button type="primary" native-type="submit" :disabled="busy||prompting">确认锁定</el-button></footer></form></section>
   </template>
  </template>
 </main>
</template>

<style scoped>
.confirmation-page :deep(.el-button--primary){--el-button-hover-bg-color:#0d6c61;--el-button-hover-border-color:#0d6c61;--el-button-active-bg-color:#095d54;--el-button-active-border-color:#095d54}
.confirmation-page{display:grid;gap:22px;min-width:0}.confirmation-page>*{min-width:0}.page-head,.overview header,.review-panel>header{display:flex;justify-content:space-between;align-items:center;gap:16px}.confirmation-page h1{margin:0;font-size:28px}.confirmation-page h2{margin:0;font-size:20px}.overview p{margin:10px 0 0;color:#456372;font-size:14px}.confirmation-page .panel{border:1px solid #9bb5c3;box-shadow:0 3px 12px #143f4f08}.amounts{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:16px;margin-top:26px}.amounts>div{background:#e5eef6;border:1px solid #adc3d3;border-radius:9px;padding:20px}.amounts span{font-size:13px;color:#365466}.amounts strong{display:block;font-size:27px;margin-top:12px}.amounts .payable{background:#147d70;border-color:#147d70;color:white}.payable span{color:white}.steps{display:flex;gap:20px;border:1px solid #9bb5c3;background:#fff;border-radius:12px;padding:22px 28px}.steps>div{flex:1;display:flex;gap:14px;align-items:center;color:#546e7e}.steps b{display:grid;place-items:center;width:35px;height:35px;border-radius:50%;background:#dfebf2}.steps .active{color:#087668;font-weight:600}.steps .active b{background:#147d70;color:#fff}.checks{display:flex;gap:16px;flex-wrap:wrap;margin:24px 0}.checks span{border:1px solid #b5c9d6;background:#e5eef6;padding:12px 18px;border-radius:7px;font-size:14px}.checks b{margin:0 4px}.issues{border:1px solid #b5c9d6;border-radius:8px;overflow:hidden}.passed{background:#dfefe9;color:#155d50;border:1px solid #a4cabc;padding:18px;border-radius:8px}.refunds{margin-top:26px}.refunds h3{font-size:16px}.confirmation-page :deep(th.el-table__cell){background:#e5eef6;color:#365466}.confirmation-page :deep(.el-textarea__inner){background:#edf3f8;box-shadow:0 0 0 1px #8faebe inset;padding:14px}.confirmation-page footer{display:flex;justify-content:flex-end;gap:12px;border-top:1px solid #c2d3dd;margin-top:26px;padding-top:20px}.final-form h2{margin-bottom:20px}.final-form p{font-size:13px;color:#456372;margin-top:18px}.history dl{font-size:14px;line-height:1.8}.history dt{color:#456372}.history dd{margin:6px 0 18px;white-space:pre-wrap;overflow-wrap:anywhere}@media(max-width:850px){.amounts{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:520px){.amounts{grid-template-columns:1fr}.steps{padding:16px;gap:12px}.steps>div{font-size:14px;gap:8px}.page-head h1{font-size:24px}}
</style>
