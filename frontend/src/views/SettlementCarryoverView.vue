<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import {ElSelect,ElOption,ElMessage,ElMessageBox} from 'element-plus'
import {request} from '../api'
import {useAuthStore} from '../stores/auth'
import {portalBase} from '../access'
import {cents,formatMoney} from '../money'
import {displayCell} from '../status'
type Row=Record<string,unknown>
type Event={log_id:string;actor_account_id:string;actor_name:string;occurred_at:string;action_code:string;data:Row}
type Context={origin:Row;refund:Row;income:string;remaining:string;record:Row|null;history:Event[];targets:Row[];issues:string[];context_hash:string;revision_id:string|null;can_register:boolean;can_revise:boolean;can_review:boolean;can_apply:boolean;approval_current:boolean;enabled:boolean}
const route=useRoute(),router=useRouter(),auth=useAuthStore()
const admin=computed(()=>auth.user?.role_code==='R01'),prefix=computed(()=>portalBase(auth.user!.role_code))
const data=ref<{items:Row[];total:number;page:number}>({items:[],total:0,page:1}),detail=ref<Context|null>(null)
const state=ref(admin.value?'PENDING':'NEW'),busy=ref(false),prompting=ref(false),error=ref(''),editing=ref(false),step=ref(1)
const amount=ref(''),evidence=ref(''),reason=ref(''),reviewEvidence=ref(''),opinion=ref(''),target=ref(''),requestId=ref(crypto.randomUUID()),applyId=ref(crypto.randomUUID())
const choices=[['NEW','待核定'],['PENDING','待审核'],['APPROVED','已批准待扣回'],['APPLIED','已扣回'],['REJECTED','已驳回'],['ALL','全部']]
const labels:Record<string,string>=Object.fromEntries(choices)
const selected=computed(()=>detail.value?.targets.find(t=>String(t.settlement_id)===target.value))
const afterAmount=computed(()=>detail.value?.record&&selected.value?formatMoney(cents(selected.value.payable_amount)+cents(detail.value.record.adjustment_amount)):'—')
const formVisible=computed(()=>detail.value?.can_register||editing.value)
const month=(v:unknown)=>{const s=String(v??'');return /^\d{6}$/.test(s)?`${s.slice(0,4)}年${s.slice(4)}月`:'—'}
const time=(v:unknown)=>displayCell(v,'').replace(/\.\d{3,7}$/,'')
const eventNames:Record<string,string>={WEB_CARRY_PROPOSE:'提交核定',WEB_CARRY_REVISE:'修订重提',WEB_CARRY_DECIDE:'核定审批',WEB_CARRY_APPLY:'实际扣回'}
const eventAfter=(e:Event)=>(e.data.after??{}) as Row
const eventRequest=(e:Event)=>(e.data.request??{}) as Row
let generation=0
async function load(page=1){
 const current=++generation;busy.value=true;error.value='';detail.value=null;data.value={items:[],total:0,page:1};editing.value=false;step.value=1
 try{
  if(route.params.id){const value=await request<Context>(`/api/settlement-carryovers/refunds/${route.params.id}`);if(current===generation){detail.value=value;target.value='';requestId.value=crypto.randomUUID();applyId.value=crypto.randomUUID()}}
  else{const value=await request<typeof data.value>(`/api/settlement-carryovers?state=${state.value}&page=${page}`);if(current===generation)data.value=value}
 }catch(e){if(current===generation)error.value=e instanceof Error?e.message:'读取失败，请重试'}finally{if(current===generation)busy.value=false}
}
function edit(){
 if(!detail.value?.can_revise)return
 const record=detail.value.record!;amount.value=formatMoney(-cents(record.adjustment_amount));evidence.value=String(record.assessment_evidence);reason.value='';editing.value=true;step.value=1;requestId.value=crypto.randomUUID()
}
function next(){
 if(!detail.value||busy.value)return
 if(!/^\d+(\.\d{1,2})?$/.test(amount.value)||cents(amount.value)<=0n){ElMessage.warning('请填写大于0、最多两位小数的核定金额');return}
 if(cents(amount.value)>cents(detail.value.remaining)){ElMessage.warning('核定金额超过原订单剩余可冲回收益');return}
 if(!evidence.value.trim()){ElMessage.warning('请填写双方核定依据');return}
 if(editing.value&&!reason.value.trim()){ElMessage.warning('请填写修订原因');return}
 if(!editing.value&&!selected.value){ElMessage.warning('请选择计划承接账单');return}
 step.value=2
}
async function submit(){
 if(!detail.value||busy.value)return
 const current=generation,captured=detail.value,revision=editing.value
 busy.value=true;error.value=''
 try{
  const path=revision?`/api/settlement-carryovers/${captured.record!.carryover_adjustment_id}/revise`:`/api/settlement-carryovers/refunds/${route.params.id}`
  await request(path,{method:'POST',body:JSON.stringify({amount:amount.value,evidence:evidence.value.trim(),context_hash:captured.context_hash,request_id:requestId.value,...(revision?{reason:reason.value.trim()}:{target_settlement_id:target.value})})})
  if(current!==generation)return
  amount.value='';evidence.value='';reason.value='';ElMessage.success('核定已提交，等待审核');await load()
 }catch(e){if(current===generation)error.value=e instanceof Error?e.message:'提交失败'}finally{if(current===generation)busy.value=false}
}
async function decision(result:'APPROVED'|'REJECTED'){
 if(!detail.value?.can_review||busy.value||prompting.value)return
 if(!reviewEvidence.value.trim()||!opinion.value.trim()){ElMessage.warning('请填写审批依据和结论');return}
 const current=generation,captured=detail.value
 try{prompting.value=true;await ElMessageBox.confirm(result==='APPROVED'?'批准本笔承担金额。批准后仍须专员选择账单并实际扣回。':'驳回核定，不改变任何账单金额。','确认审批',{confirmButtonText:result==='APPROVED'?'批准核定':'确认驳回',cancelButtonText:'返回',type:'warning'})}catch{return}finally{prompting.value=false}
 if(current!==generation)return
 busy.value=true;error.value=''
 try{
  await request(`/api/settlement-carryovers/${captured.record!.carryover_adjustment_id}/decision`,{method:'POST',body:JSON.stringify({decision:result,evidence:reviewEvidence.value.trim(),opinion:opinion.value.trim(),context_hash:captured.context_hash})})
  if(current!==generation)return
  reviewEvidence.value='';opinion.value='';ElMessage.success(result==='APPROVED'?'已批准，等待实际扣回':'已驳回');await load()
 }catch(e){if(current===generation)error.value=e instanceof Error?e.message:'审批失败'}finally{if(current===generation)busy.value=false}
}
async function collect(){
 if(!detail.value?.can_apply||busy.value||prompting.value)return
 if(!selected.value){ElMessage.warning('请选择实际承接账单');return}
 if(cents(selected.value.payable_amount)+cents(detail.value.record!.adjustment_amount)<0n){ElMessage.warning('该账单金额不足，核定仍保留待扣回，请改选或稍后办理');return}
 const current=generation,captured=detail.value,chosen=selected.value
 try{prompting.value=true;await ElMessageBox.confirm(`从${month(chosen.period_month)}账单 #${chosen.settlement_id} 扣回，扣后应结 ¥${afterAmount.value}。原账单金额保持不变。`,'确认实际扣回',{confirmButtonText:'确认扣回',cancelButtonText:'返回核对',type:'warning'})}catch{return}finally{prompting.value=false}
 if(current!==generation)return
 busy.value=true;error.value=''
 try{
  await request(`/api/settlement-carryovers/${captured.record!.carryover_adjustment_id}/apply`,{method:'POST',body:JSON.stringify({target_settlement_id:String(chosen.settlement_id),context_hash:captured.context_hash,request_id:applyId.value})})
  if(current!==generation)return
  ElMessage.success('已实际扣回');await load()
 }catch(e){if(current===generation)error.value=e instanceof Error?e.message:'扣回失败'}finally{if(current===generation)busy.value=false}
}
function reset(){amount.value='';evidence.value='';reason.value='';reviewEvidence.value='';opinion.value='';void load()}
onMounted(load);watch(()=>route.params.id,reset)
</script>

<template>
 <main class="carry-page" v-loading="busy"><header class="heading"><h1>{{route.params.id?'跨期核定详情':admin?'跨期核定审批':'退款跨期扣回'}}</h1><el-button v-if="route.params.id" @click="router.push(`/${prefix}/settlement-carryovers`)">返回列表</el-button><el-button v-else :disabled="busy" @click="load(data.page)">刷新</el-button></header>
 <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
 <section v-if="!route.params.id" class="panel"><div class="filters"><el-select v-model="state" aria-label="跨期状态" @change="load()"><el-option v-for="[key,label] in choices" :key="key" :value="key" :label="label"/></el-select><span>共 {{data.total}} 笔</span></div><el-table :data="data.items" empty-text="暂无符合条件的跨期核对"><el-table-column prop="order_id" label="原订单" width="95"/><el-table-column prop="station_name" label="场站" min-width="165"/><el-table-column label="原账期" min-width="130"><template #default="{row}">{{month(row.period_month)}}</template></el-table-column><el-table-column prop="adjustment_amount" label="核定调整 / 元" min-width="140"/><el-table-column label="状态" min-width="160"><template #default="{row}"><el-tag :type="row.status==='APPLIED'?'success':row.status==='PENDING'?'warning':row.status==='APPROVED'?'primary':'info'">{{labels[row.status??'NEW']}}</el-tag></template></el-table-column><el-table-column label="操作" width="110"><template #default="{row}"><el-button type="primary" link @click="router.push(`/${prefix}/settlement-carryovers/refunds/${row.refund_id}`)">核对详情</el-button></template></el-table-column></el-table><el-pagination v-if="data.total>20" :total="data.total" :current-page="data.page" :page-size="20" layout="prev,pager,next" @current-change="load"/></section>
 <template v-if="detail">
  <section class="panel overview"><header><div><h2>{{detail.origin.station_name}}</h2><p>原账期 {{month(detail.origin.period_month)}}　原账单 #{{detail.origin.settlement_id}}　订单 #{{detail.origin.order_id}}</p></div><el-tag :type="detail.record?.status==='APPLIED'?'success':detail.record?.status==='APPROVED'?'primary':'warning'">{{labels[String(detail.record?.status??'NEW')]}}</el-tag></header><div class="money"><div><span>原账单应结 / 元</span><strong>{{detail.origin.payable_amount}}</strong></div><div><span>退款金额 / 元</span><strong>{{detail.refund.refund_amount}}</strong></div><div><span>原订单收益 / 元</span><strong>{{detail.income}}</strong></div><div class="emphasis"><span>可冲回上限 / 元</span><strong>{{detail.remaining}}</strong></div></div><div class="facts"><span>原单确认 {{time(detail.origin.confirmed_at)}}</span><span>退款成功 {{time(detail.refund.refunded_at)}}</span></div></section>
  <section v-if="detail.issues.length" class="panel issues"><h2>待核实事项</h2><p v-for="issue in detail.issues" :key="issue">{{issue}}</p></section>
  <template v-if="formVisible">
   <nav class="steps"><div :class="{active:step===1}"><b>1</b>{{editing?'修订核定':'核定承担额'}}</div><div :class="{active:step===2}"><b>2</b>核对送审</div></nav>
   <section v-if="step===1" class="panel"><h2>{{editing?'修订并重新送审':'登记跨期核定'}}</h2><form @submit.prevent="next"><label>核定承担金额 / 元<el-input v-model="amount" maxlength="19" placeholder="按双方核定依据填写"/></label><label>双方核定依据<el-input v-model="evidence" type="textarea" :rows="3" maxlength="500" show-word-limit/></label><label v-if="editing">修订原因<el-input v-model="reason" type="textarea" :rows="2" maxlength="500" show-word-limit/></label><label v-else>参考承接账单<el-select v-model="target" placeholder="选择本人负责的同站后期账单"><el-option v-for="item in detail.targets" :key="String(item.settlement_id)" :value="String(item.settlement_id)" :label="`${month(item.period_month)} · #${item.settlement_id} · 应结 ¥${item.payable_amount}`"/></el-select></label><footer><el-button v-if="editing" @click="editing=false">取消修订</el-button><el-button type="primary" native-type="submit">下一步</el-button></footer></form></section>
   <section v-else class="panel"><h2>核对送审</h2><dl><dt>核定承担额</dt><dd>¥ {{amount}}</dd><dt>核定依据</dt><dd>{{evidence}}</dd><template v-if="editing"><dt>修订原因</dt><dd>{{reason}}</dd></template></dl><p class="note">送审不扣款。实际扣回时再选择承接账单。</p><footer><el-button :disabled="busy" @click="step=1">上一步</el-button><el-button type="primary" :disabled="busy" @click="submit">提交核定</el-button></footer></section>
  </template>
  <section v-if="detail.record&&!formVisible" class="panel"><header><h2>当前核定</h2><el-button v-if="detail.can_revise" :disabled="busy" @click="edit">修订并重提</el-button></header><div class="liability"><span>核定调整 / 元</span><strong>{{detail.record.adjustment_amount}}</strong></div><p class="evidence">{{detail.record.assessment_evidence}}</p><p v-if="!detail.revision_id" class="note">历史记录仅供查询，本入口不改写旧核定。</p></section>
  <section v-if="detail.can_review&&!editing" class="panel"><h2>审批承担核定</h2><form @submit.prevent="decision('APPROVED')"><label>审批确认依据<el-input v-model="reviewEvidence" type="textarea" :rows="2" maxlength="500" show-word-limit :disabled="busy||prompting"/></label><label>审批结论<el-input v-model="opinion" type="textarea" :rows="2" maxlength="500" show-word-limit :disabled="busy||prompting"/></label><footer><el-button :disabled="busy||prompting" @click="decision('REJECTED')">驳回</el-button><el-button type="primary" native-type="submit" :disabled="busy||prompting||!!detail.issues.length">批准核定</el-button></footer></form></section>
  <section v-if="detail.can_apply&&!editing" class="panel"><h2>选择实际承接账单</h2><label>同站后期待对账单<el-select v-model="target" placeholder="选择本人负责的账单"><el-option v-for="item in detail.targets" :key="String(item.settlement_id)" :value="String(item.settlement_id)" :label="`${month(item.period_month)} · #${item.settlement_id} · 应结 ¥${item.payable_amount}`"/></el-select></label><div v-if="selected" class="collection"><span>当前应结 ¥ {{selected.payable_amount}}</span><strong>扣回后应结 ¥ {{afterAmount}}</strong></div><footer><el-button :disabled="busy" @click="load()">刷新核对</el-button><el-button type="primary" :disabled="busy||prompting" @click="collect">确认实际扣回</el-button></footer></section>
  <section v-if="!admin&&!detail.targets.length&&!detail.issues.length&&detail.record?.status!=='APPLIED'" class="panel"><h2>等待承接账单</h2><p class="note">暂无本人负责的同站后期待对账单，保留当前办理状态。</p></section>
  <section v-if="detail.history.length" class="panel"><h2>办理历史</h2><article v-for="event in detail.history.slice().reverse()" :key="event.log_id"><header><strong>{{eventNames[event.action_code]}} · {{event.actor_name}}</strong><span>{{time(event.occurred_at)}}</span></header><p>核定调整 ¥ {{eventAfter(event).adjustment_amount}}　{{event.action_code==='WEB_CARRY_APPLY'?'实际承接':'参考账期'}} {{month(eventAfter(event).target_period_month)}}</p><p>{{event.action_code==='WEB_CARRY_DECIDE'?'审批依据':'核定依据'}}：{{event.action_code==='WEB_CARRY_DECIDE'?eventRequest(event).evidence:eventAfter(event).assessment_evidence}}</p><p v-if="eventRequest(event).reason">修订原因：{{eventRequest(event).reason}}</p><p v-if="eventRequest(event).opinion">{{eventRequest(event).decision==='APPROVED'?'批准':'驳回'}}：{{eventRequest(event).opinion}}</p><p v-if="event.action_code==='WEB_CARRY_APPLY'">账单 #{{eventAfter(event).target_settlement_id}}　应结 {{event.data.target_before}} → {{event.data.target_after}}</p></article></section>
 </template></main>
</template>

<style scoped>
.carry-page{display:grid;gap:22px;min-width:0}.carry-page>*{min-width:0}.carry-page .panel{border:1px solid #99b5c3}.carry-page header,.filters{display:flex;align-items:center;justify-content:space-between;gap:16px}.carry-page h1{margin:0;font-size:28px}.carry-page h2{margin:0 0 20px;font-size:20px}.overview h2{margin:0}.overview p{font-size:14px;color:#476573}.money{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;margin:24px 0}.money>div{background:#e4eef6;border:1px solid #acc3d2;border-radius:8px;padding:18px}.money span{font-size:13px}.money strong{display:block;font-size:26px;margin-top:12px}.money .emphasis{background:#147d70;border-color:#147d70;color:white}.facts{display:flex;gap:12px 24px;flex-wrap:wrap;color:#476573;font-size:13px}.filters{margin-bottom:22px;font-size:13px;color:#476573}.filters .el-select{width:190px}.carry-page label{display:grid;gap:10px;font-size:14px;margin-bottom:22px}.carry-page :deep(.el-input__wrapper),.carry-page :deep(.el-select__wrapper),.carry-page :deep(.el-textarea__inner){background:#eaf2f8;box-shadow:0 0 0 1px #8faebb inset;min-height:40px}.carry-page :deep(th.el-table__cell){background:#e4eef6;color:#365466}.carry-page :deep(.el-button--primary){--el-button-hover-bg-color:#0d6c61;--el-button-hover-border-color:#0d6c61}.steps{display:flex;gap:20px;padding:22px;background:#fff;border:1px solid #99b5c3;border-radius:12px}.steps>div{flex:1;display:flex;gap:14px;align-items:center;color:#526e7e}.steps b{display:grid;place-items:center;width:34px;height:34px;border-radius:50%;background:#e3edf4}.steps .active{color:#08786b;font-weight:600}.steps .active b{background:#147d70;color:#fff}.carry-page footer{display:flex;justify-content:flex-end;gap:12px;border-top:1px solid #bdcfd9;padding-top:22px;margin-top:24px}.carry-page dl{font-size:14px;line-height:1.7}.carry-page dt{color:#476573}.carry-page dd{margin:8px 0 18px;white-space:pre-wrap;overflow-wrap:anywhere}.note,.issues p{font-size:14px;color:#476573}.liability{background:#e4eef6;border:1px solid #acc3d2;border-radius:8px;padding:18px;display:flex;justify-content:space-between;gap:16px}.liability strong{color:#08786b;font-size:24px}.evidence{white-space:pre-wrap;font-size:14px;line-height:1.7}.collection{display:flex;gap:20px;justify-content:space-between;flex-wrap:wrap;padding:18px;background:#e4eef6;border:1px solid #acc3d2;border-radius:8px}.collection strong{color:#08786b}article{border-top:1px solid #bdcfd9;padding:20px 0;font-size:14px}article header span{color:#476573;font-size:13px}article p{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.7}@media(max-width:950px){.money{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:520px){.money{grid-template-columns:1fr}.carry-page h1{font-size:24px}.steps{padding:16px}.steps>div{gap:8px;font-size:14px}}
</style>
