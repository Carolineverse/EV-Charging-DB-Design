<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import { request } from '../api'
import { useAuthStore } from '../stores/auth'
import { displayCell } from '../status'
import RepairPartsEditor from '../components/RepairPartsEditor.vue'
type Part={name:string;specification:string;quantity:number;reason:string;replaced_at:string}
type Packet={submission_id:string;payload_hash:string;submitted_at:string;result_snapshot:string;parts:Part[]}
const route=useRoute()
const router=useRouter()
const auth=useAuthStore()
type WorkOrder={work_order_id:string;status:string;station_name:string;address:string;pile_id:string;pile_status:string;gun_id:string|null;alarm_name:string;alarm_description:string;alarm_status:string;engineer_name:string;engineer_staff_id:string;assigned_at:string;accepted_at:string|null;arrival_at:string|null;repaired_at:string|null;result:string|null;parts_replaced:string|null;accept_deadline:string;arrival_deadline:string|null}
const data=ref<{server_time:string;repair_materials:{enabled:boolean;current:Packet|null;history:Packet[]};response:{phase:'ACCEPT'|'ARRIVAL'|null;state:string;deadline:string|null;urged_at:string|null;grace_deadline:string|null};workorder:WorkOrder;events:{action_code:string;occurred_at:string;reason?:string|null}[];reviews:{submission_hash?:string|null;decision:string;review_evidence:string;device_recovery_evidence:string|null;reviewed_at:string;reviewer_name:string}[]}|null>(null)
const error=ref('')
const success=ref('')
const activeTab=ref<'details'|'materials'|'history'>('details')
const busy=ref(false)
const urgeKey=ref(crypto.randomUUID())
const result=ref('')
const parts=ref('')
const partItems=ref<Part[]>([]),repairKey=ref(crypto.randomUUID())
const reassignOpen=ref(false)
const reassignCandidates=ref<{staff_id:string;staff_name:string}[]>([])
const newEngineer=ref('')
const oldEngineer=ref('')
const reassignReason=ref('')
const reassignKey=ref(crypto.randomUUID())
watch([newEngineer,reassignReason],()=>{reassignKey.value=crypto.randomUUID()})
const reviewEvidence=ref('')
const deviceEvidence=ref('')
const reviewKey=ref(crypto.randomUUID())
watch([reviewEvidence,deviceEvidence],()=>{reviewKey.value=crypto.randomUUID()})
const states:Record<string,string>={PENDING_ACCEPT:'待接单',PENDING_ARRIVAL:'待到场',PROCESSING:'维修中',PENDING_REVIEW:'待复核',COMPLETED:'已完成',TERMINATED:'已终止'}
const events:Record<string,string>={PARTS_SUBMIT:'保存维修材料',URGE_ACCEPT:'催办接单',URGE_ARRIVAL:'催办到场',ESCALATE_ACCEPT:'接单超时升级',ESCALATE_ARRIVAL:'到场超时升级',REASSIGN:'转派工单',REVIEW_APPROVED:'复核通过',REVIEW_RETURNED:'退回维修',ACCEPTANCE_FIXTURE_CREATE:'建立工单',ACCEPT:'工程师接单',ARRIVAL:'登记到场',REPAIR_SUBMIT:'提交维修结果'}
const editable=computed(()=>auth.user?.role_code==='R02' && auth.hasPermission('WORKORDER_UPDATE'))
const stateTones:Record<string,'warning'|'primary'|'success'|'info'>={PENDING_ACCEPT:'warning',PENDING_ARRIVAL:'warning',PROCESSING:'primary',PENDING_REVIEW:'warning',COMPLETED:'success',TERMINATED:'info'}
const stateTone=computed(()=>stateTones[data.value?.workorder.status??'']??'info')
function formatStamp(value:string|null|undefined){
  if(!value)return '—'
  return value.replace('T',' ').replace(/(\d{2}:\d{2}:\d{2})\.\d+/, '$1')
}
const milestones=computed(()=>{
  const w=data.value?.workorder
  if(!w)return []
  return [
    {label:'派单',at:w.assigned_at,deadline:null,current:false},
    {label:'接单',at:w.accepted_at,deadline:w.accept_deadline,current:w.status==='PENDING_ACCEPT'},
    {label:'到场',at:w.arrival_at,deadline:w.arrival_deadline,current:w.status==='PENDING_ARRIVAL'},
    {label:'提交维修',at:w.repaired_at,deadline:null,current:w.status==='PROCESSING'},
  ]
})
async function load(){
  data.value=await request(`/api/workorders/${route.params.id}`)
  result.value=data.value?.workorder.result??''
  parts.value=data.value?.workorder.parts_replaced??''
  partItems.value=data.value?.repair_materials.current?.parts.map(p=>({...p,replaced_at:p.replaced_at.slice(0,19)}))??[]
  repairKey.value=crypto.randomUUID()
}
async function refresh(){
  if(busy.value)return
  busy.value=true
  try{await load();error.value=''}catch(e){error.value=e instanceof Error?e.message:'加载失败'}finally{busy.value=false}
}
async function act(action:'accept'|'arrival'|'repair'){
  if(busy.value)return
  if(action==='repair'&&!result.value.trim()){error.value='请填写故障原因、处理过程及验证结果';return}
  if(action==='repair'&&data.value?.repair_materials.enabled&&partItems.value.some(p=>!p.name.trim()||!p.specification.trim()||!p.reason.trim()||!p.replaced_at||!Number.isInteger(p.quantity)||p.quantity<=0)){error.value='请补齐每项备件的名称、规格、正整数数量、更换时间和原因';return}
  const title={accept:'确认接单',arrival:'确认已到场',repair:'提交维修结果'}[action]
  const message=action==='repair'?'提交后将进入待复核，维修记录不能直接覆盖。请核对处理结果和备件信息。':action==='arrival'?'请确认你已到达工单对应场站，系统将记录当前时间。':'接单后请按时前往场站处理。'
  try{await ElMessageBox.confirm(message,title,{confirmButtonText:'确认',cancelButtonText:'取消'})}catch{return}
  busy.value=true;error.value='';success.value=''
  try{
    if(action==='repair'&&data.value?.repair_materials.enabled){
      await request(`/api/workorders/${route.params.id}/repair-materials`,{method:'POST',body:JSON.stringify({request_id:repairKey.value,result:result.value.trim(),parts:partItems.value})})
    }else{await request(`/api/workorders/${route.params.id}/${action}`,{method:'POST',...(action==='repair'?{body:JSON.stringify({result:result.value.trim(),parts_replaced:parts.value.trim()})}:{})})}
    success.value={accept:'已接单，请前往场站',arrival:'已登记到场，可以开始维修',repair:'维修结果已提交，等待复核'}[action]
    await load()
  }catch(e){error.value=e instanceof Error?e.message:'操作失败'}finally{busy.value=false}
}
async function review(decision:'APPROVED'|'RETURNED'){
  if(busy.value)return
  if(!reviewEvidence.value.trim() || (decision==='APPROVED'&&!deviceEvidence.value.trim())){error.value='请填写复核依据；通过时还须填写设备恢复核验依据';return}
  try{await ElMessageBox.confirm(decision==='APPROVED'?'确认维修结果和设备恢复核验依据。存在其他阻断告警、离线或占用时，系统将保留设备状态。':'退回后工程师可以补充维修结果，原提交和复核记录会保留。','确认复核',{confirmButtonText:'确认',cancelButtonText:'取消'})}catch{return}
  busy.value=true;error.value=''
  try{await request(`/api/workorders/${route.params.id}/review`,{method:'POST',body:JSON.stringify({request_id:reviewKey.value,submission_hash:data.value?.repair_materials.current?.payload_hash??null,decision,review_evidence:reviewEvidence.value,device_recovery_evidence:deviceEvidence.value})});success.value=decision==='APPROVED'?'复核完成，请核对设备当前状态':'已退回工程师处理';await load()}catch(e){error.value=e instanceof Error?e.message:'复核失败'}finally{busy.value=false}
}
async function prepareReassign(){
  if(busy.value||!data.value)return
  busy.value=true;error.value=''
  try{const response=await request<{items:typeof reassignCandidates.value}>(`/api/workorders/${route.params.id}/reassign-candidates`);reassignCandidates.value=response.items;oldEngineer.value=data.value.workorder.engineer_staff_id;newEngineer.value='';reassignReason.value='';reassignKey.value=crypto.randomUUID();reassignOpen.value=true}catch(e){error.value=e instanceof Error?e.message:'无法读取可转派工程师'}finally{busy.value=false}
}
async function reassign(){
  if(busy.value||!newEngineer.value||!reassignReason.value.trim())return
  const name=reassignCandidates.value.find(x=>x.staff_id===newEngineer.value)?.staff_name??''
  try{await ElMessageBox.confirm(`确认将此工单转派给 ${name}？新负责人需要重新接单，原处理记录会保留。`,'确认转派',{confirmButtonText:'确认转派',cancelButtonText:'取消'})}catch{return}
  busy.value=true;error.value=''
  try{await request(`/api/workorders/${route.params.id}/reassign`,{method:'POST',body:JSON.stringify({request_id:reassignKey.value,engineer_staff_id:newEngineer.value,expected_engineer_staff_id:oldEngineer.value,reason:reassignReason.value.trim()})});success.value='工单已转派，等待新工程师接单';reassignOpen.value=false;await load()}catch(e){error.value=e instanceof Error?e.message:'转派失败'}finally{busy.value=false}
}
async function urge(){
  if(busy.value||!data.value||data.value.response.state!=='OVERDUE')return
  const snapshot=data.value
  try{await ElMessageBox.confirm('将向当前工程师发送站内催办通知，保留原截止时间。重复催办不会延长时限。','确认催办',{confirmButtonText:'确认催办',cancelButtonText:'取消'})}catch{return}
  busy.value=true;error.value=''
  try{const r=await request<{is_idempotent:boolean}>(`/api/workorders/${route.params.id}/urge`,{method:'POST',body:JSON.stringify({request_id:urgeKey.value,phase:snapshot.response.phase,engineer_staff_id:snapshot.workorder.engineer_staff_id,assigned_at:snapshot.workorder.assigned_at})});success.value=r.is_idempotent?'该阶段已催办，原截止时间保持不变':'已记录催办并发送站内通知';await load()}catch(e){error.value=e instanceof Error?e.message:'催办失败'}finally{busy.value=false}
}
onMounted(refresh)
</script>
<template>
  <div class="maintenance-page" v-loading="busy">
    <div class="plan-header"><div><h1>维修工单 <span>#{{ route.params.id }}</span></h1></div><div class="header-actions"><el-button @click="refresh" :disabled="busy">刷新</el-button><el-button @click="router.push(route.path.slice(0,route.path.lastIndexOf('/')))" :disabled="busy">返回列表</el-button></div></div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
    <el-alert v-if="success" :title="success" type="success" :closable="false" show-icon/>
    <template v-if="data">
      <section class="panel maintenance-section workorder-overview" aria-label="工单概况">
        <header class="overview-heading"><div><h2>{{ data.workorder.station_name }}</h2><p class="station-address">{{ data.workorder.address }}</p></div><el-tag :type="stateTone">{{ states[data.workorder.status] || '状态待核实' }}</el-tag></header>
        <dl class="review-facts">
          <div><dt>告警名称</dt><dd>{{ data.workorder.alarm_name }}</dd></div>
          <div><dt>负责工程师</dt><dd>{{ data.workorder.engineer_name || '—' }}</dd></div>
          <div><dt>设备编号</dt><dd>{{ data.workorder.pile_id }}<span v-if="data.workorder.gun_id"> / {{ data.workorder.gun_id }}</span></dd></div>
          <div><dt>设备状态</dt><dd><el-tag :type="['FAULT','OFFLINE'].includes(data.workorder.pile_status)?'danger':data.workorder.pile_status==='IDLE'?'success':'info'" size="small">{{ displayCell(data.workorder.pile_status,'status') }}</el-tag></dd></div>
        </dl>
        <el-alert v-if="data.response?.state==='OVERDUE'" :title="data.response.phase==='ACCEPT'?'该工单已超过接单截止时间':'该工单已超过到场截止时间'" type="warning" :closable="false" show-icon/>
        <el-alert v-if="data.response?.state==='UNKNOWN'" title="缺少当前阶段截止时间，请核对原记录" type="info" :closable="false" show-icon/>
        <p v-if="data.response?.urged_at" class="muted">本阶段已于 {{ formatStamp(data.response.urged_at) }} 催办，原截止时间保持不变。</p>
      </section>
      <nav class="plan-tabs" aria-label="工单详情分区">
        <button v-for="tab in [{key:'details',label:'工单信息'},{key:'materials',label:'维修与备件'},{key:'history',label:'办理记录'}] as const" :key="tab.key" type="button" :class="{active:activeTab===tab.key}" :aria-pressed="activeTab===tab.key" @click="activeTab=tab.key">{{tab.label}}</button>
      </nav>
      <section v-show="activeTab==='details'" class="panel maintenance-section">
        <div class="section-heading"><h2>处理进度</h2></div>
        <div class="table-scroll"><table class="progress-table"><thead><tr><th>办理节点</th><th>实际时间</th><th>截止时间</th><th>记录状态</th></tr></thead><tbody><tr v-for="step in milestones" :key="step.label"><th>{{step.label}}</th><td>{{formatStamp(step.at)}}</td><td>{{formatStamp(step.deadline)}}</td><td><el-tag :type="step.at?'success':step.current?'warning':'info'" size="small">{{step.at?'已记录':step.current?'待办理':'未记录'}}</el-tag></td></tr></tbody></table></div>
        <details v-if="data.workorder.alarm_description" class="alarm-description"><summary>报障描述</summary><p>{{ data.workorder.alarm_description }}</p></details>
        <footer class="plan-actions">
          <div class="action-group">
            <el-button v-if="data.workorder.status==='PENDING_ACCEPT' && auth.hasPermission('WORKORDER_ACCEPT')" type="primary" @click="act('accept')">接收工单</el-button>
            <el-button v-if="data.workorder.status==='PENDING_ARRIVAL' && editable" type="primary" @click="act('arrival')">登记已到场</el-button>
            <el-button v-if="data.response?.state==='OVERDUE' && auth.hasPermission('WORKORDER_URGE')" :disabled="busy || !!data.response.urged_at" @click="urge">{{ data.response.urged_at ? '本阶段已催办' : '催办处理' }}</el-button>
            <el-button v-if="['PENDING_ACCEPT','PENDING_ARRIVAL'].includes(data.workorder.status) && !data.workorder.arrival_at && auth.hasPermission('WORKORDER_REASSIGN')" @click="prepareReassign" :disabled="busy">转派工单</el-button>
          </div>
          <el-button type="primary" @click="activeTab='materials'">{{data.workorder.status==='PROCESSING'&&editable?'填写维修记录':data.workorder.status==='PENDING_REVIEW'&&auth.hasPermission('WORKORDER_REVIEW')?'核对维修材料':'查看维修材料'}}</el-button>
        </footer>
      </section>
      <section v-show="activeTab==='details'" v-if="reassignOpen" class="panel maintenance-section"><h2>转派工单</h2><div class="maintenance-form"><label>新负责人<el-select v-model="newEngineer" placeholder="选择工程师"><el-option v-for="item in reassignCandidates" :key="item.staff_id" :label="item.staff_name" :value="item.staff_id"/></el-select></label><label for="reassign-reason">转派原因</label><el-input id="reassign-reason" v-model="reassignReason" type="textarea" :rows="3" maxlength="500" placeholder="填写转派原因"/><div><el-button type="primary" @click="reassign" :disabled="busy || !newEngineer || !reassignReason.trim()">确认转派</el-button><el-button @click="reassignOpen=false">取消</el-button></div></div><el-empty v-if="!reassignCandidates.length" description="当前没有符合条件的其他工程师，请先核对值班和场站分配"/></section>
      <section v-show="activeTab==='materials'" class="panel maintenance-section">
        <h2>维修记录</h2>
        <el-alert v-if="data.workorder.status==='PROCESSING' && !data.workorder.arrival_at" title="缺少到场记录，请先联系运营人员核实" type="warning" :closable="false" show-icon/>
        <form v-if="data.workorder.status==='PROCESSING' && !!data.workorder.arrival_at && editable" @submit.prevent="act('repair')" class="maintenance-form">
          <label for="repair-result">维修说明</label><el-input id="repair-result" v-model="result" type="textarea" :rows="5" maxlength="1000" show-word-limit placeholder="填写故障原因、处理措施及复测结果"/>
          <RepairPartsEditor v-if="data.repair_materials.enabled" v-model="partItems" :disabled="busy||!auth.hasPermission('PARTS_REPLACEMENT_RECORD')" :server-time="data.server_time"/><template v-else><label for="repair-parts">更换备件（选填）</label><el-input id="repair-parts" v-model="parts" type="textarea" :rows="2" maxlength="300" show-word-limit placeholder="填写备件名称、规格及数量；未更换可留空"/></template>
          <footer class="plan-actions"><el-button @click="activeTab='details'">返回工单信息</el-button><el-button type="primary" native-type="submit" :disabled="busy || !result.trim()">提交维修结果</el-button></footer>
        </form>
        <template v-else><p class="maintenance-copy">{{ data.workorder.result || '尚未提交维修记录' }}</p><p v-if="!data.repair_materials.history.length" class="muted">更换备件：{{ data.workorder.parts_replaced || '无记录' }}</p></template>
        <el-alert v-if="data.workorder.status==='PENDING_REVIEW'" title="维修材料待复核" type="info" :closable="false" show-icon/>
      </section>
      <section v-show="activeTab==='materials'" v-if="data.workorder.status==='PENDING_REVIEW' && auth.hasPermission('WORKORDER_REVIEW')" class="panel maintenance-section">
        <h2>独立复核</h2><div class="maintenance-form"><label for="review-evidence">复核依据</label><el-input id="review-evidence" v-model="reviewEvidence" type="textarea" :rows="3" maxlength="1000" placeholder="填写维修结果核对情况或退回原因"/><label for="device-evidence">设备恢复核验依据（通过时必填）</label><el-input id="device-evidence" v-model="deviceEvidence" type="textarea" :rows="3" maxlength="1000" placeholder="填写现场复测结果、核验时间与证据编号"/><div><el-button type="primary" @click="review('APPROVED')" :disabled="busy">复核通过</el-button><el-button @click="review('RETURNED')" :disabled="busy">退回维修</el-button></div></div>
      </section>
      <section v-show="activeTab==='materials'" v-if="data.repair_materials.history.length" class="panel maintenance-section"><h2>维修提交材料</h2><details v-for="(packet,index) in data.repair_materials.history" :key="packet.submission_id" class="packet" :open="index===data.repair_materials.history.length-1"><summary><strong>提交记录 {{index+1}}</strong><span>{{formatStamp(packet.submitted_at)}}</span></summary><p class="maintenance-copy">{{packet.result_snapshot}}</p><el-table :data="packet.parts" empty-text="本次未更换备件" stripe><el-table-column prop="name" label="名称" min-width="120"/><el-table-column prop="specification" label="规格" min-width="140"/><el-table-column prop="quantity" label="数量" width="80"/><el-table-column label="实际更换时间" min-width="180"><template #default="{row}">{{formatStamp(row.replaced_at)}}</template></el-table-column><el-table-column prop="reason" label="原因" min-width="180"/></el-table></details></section>
      <section v-show="activeTab==='history'" v-if="data.reviews?.length" class="panel maintenance-section"><h2>复核历史</h2><article v-for="(item,index) in data.reviews" :key="index"><p>{{ item.decision==='APPROVED'?'通过':'退回' }} · {{ item.reviewer_name }} · {{ formatStamp(item.reviewed_at) }}</p><p v-if="item.submission_hash" class="muted">对应提交记录 {{data.repair_materials.history.findIndex(p=>p.payload_hash===item.submission_hash)+1}}</p><p class="maintenance-copy">{{ item.review_evidence }}</p><p v-if="item.device_recovery_evidence" class="maintenance-copy">恢复核验依据：{{ item.device_recovery_evidence }}</p></article></section>
      <section v-show="activeTab==='history'" class="panel maintenance-section"><h2>处理记录</h2><div v-for="(event,index) in data.events" :key="index" class="charge-command"><span>{{ events[event.action_code] || event.action_code }}{{ event.reason ? ' · '+event.reason : '' }}</span><span>{{ formatStamp(event.occurred_at) }}</span></div><el-empty v-if="!data.events.length" description="暂无处理记录"/></section>
    </template>
  </div>
</template>
<style scoped>
/* Match the tariff editor and settlement workspace: same width, spacing and surfaces. */
.maintenance-page { display:grid; gap:20px; max-width:1040px; margin:auto; min-width:0; }
.maintenance-page>* { min-width:0; }
.maintenance-page .panel { padding:24px; border:1px solid #b9cdd2; border-radius:12px; background:#fff; box-shadow:0 3px 12px #23454f0a; }
.plan-header,.overview-heading,.section-heading { display:flex; align-items:center; justify-content:space-between; gap:20px; }
.header-actions { display:flex; gap:10px; flex-shrink:0; }.header-actions .el-button+.el-button { margin-left:0; }
.plan-header h1 { font-size:28px; margin:0; }.plan-header h1 span { font-size:20px; font-weight:500; color:#61727b; }
.overview-heading { align-items:flex-start; margin-bottom:20px; }.overview-heading h2,.maintenance-section h2 { font-size:19px; margin:0 0 20px; }
.overview-heading h2 { margin:0 0 8px; }.overview-heading>.el-tag { flex-shrink:0; }
.station-address { color:#61727b; font-size:13px; line-height:1.7; margin:0; }
.review-facts { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:0 28px; margin:0; background:#eaf2f8; border:1px solid #c3d5e2; padding:4px 20px; border-radius:8px; }
.review-facts>div { display:flex; align-items:center; justify-content:space-between; gap:16px; padding:14px 0; min-width:0; border-bottom:1px solid #cfdee8; }
.review-facts>div:nth-last-child(-n+2) { border-bottom:0; }.review-facts dt { flex-shrink:0; color:#405a6b; font-size:13px; }.review-facts dd { margin:0; font-size:14px; text-align:right; overflow-wrap:anywhere; color:#223d48; }
.plan-tabs { display:flex; gap:12px; padding:12px; border:1px solid #b9cdd2; border-radius:12px; background:#e3ecee; }
.plan-tabs button { flex:1; padding:14px 18px; border:1px solid #becfd4; border-radius:9px; background:#fff; color:#405b65; font:inherit; font-size:14px; font-weight:500; cursor:pointer; }
.plan-tabs button:hover { background:#f0f8f5; border-color:#147d70; }.plan-tabs button.active { background:#d8eee5; border-color:#147d70; color:#0b5f50; font-weight:600; }
.plan-tabs button:focus-visible,.alarm-description summary:focus-visible,.packet summary:focus-visible { outline:2px solid #147d70; outline-offset:3px; }
.section-heading { margin-bottom:20px; }.section-heading h2 { margin:0; }.table-scroll { overflow-x:auto; }
.progress-table { width:100%; border-collapse:collapse; font-size:14px; font-variant-numeric:tabular-nums; }
.progress-table th,.progress-table td { text-align:left; padding:15px 14px; border-bottom:1px solid #d5e0e5; white-space:nowrap; }.progress-table th { font-weight:500; color:#405966; }.progress-table thead { background:#eaf1f5; }.progress-table tbody th { color:#223d48; }
.plan-actions { display:flex; justify-content:space-between; gap:15px; align-items:center; border-top:1px solid #dce5e9; margin-top:20px; padding-top:18px; }.action-group { display:flex; flex-wrap:wrap; gap:10px; }.action-group .el-button+.el-button { margin-left:0; }
.alarm-description { margin-top:20px; font-size:13px; }.alarm-description summary { cursor:pointer; color:#376b63; width:fit-content; }.alarm-description p { margin:12px 0 0; padding:14px 16px; background:#f3f7f8; border:1px solid #d5e0e5; border-radius:8px; line-height:1.8; white-space:pre-wrap; }
.workorder-overview>.el-alert { margin-top:16px; }.workorder-overview>.muted { font-size:13px; margin:12px 0 0; }
.maintenance-form { display:grid; gap:14px; }.maintenance-form label { font-size:14px; font-weight:600; color:#223d48; }.maintenance-form>.el-button { justify-self:start; }
.maintenance-page :deep(.el-input__wrapper),.maintenance-page :deep(.el-select__wrapper) { min-height:44px; border-radius:8px; background:#f7fafc; box-shadow:0 0 0 1px #95aab7 inset; }
.maintenance-page :deep(.el-input__wrapper:hover),.maintenance-page :deep(.el-select__wrapper:hover) { background:#f0f8f7; box-shadow:0 0 0 1px #477b83 inset; }
.maintenance-page :deep(.el-input__wrapper.is-focus),.maintenance-page :deep(.el-select__wrapper.is-focused) { background:#fff; box-shadow:0 0 0 2px #147d70 inset; }
.maintenance-page :deep(.el-textarea__inner) { background:#f7fafc; box-shadow:0 0 0 1px #95aab7 inset; border-radius:8px; padding:12px; }.maintenance-page :deep(.el-textarea__inner:focus) { box-shadow:0 0 0 2px #147d70 inset; }.maintenance-page :deep(.el-select) { width:100%; }
.maintenance-page :deep(th.el-table__cell) { background:#eaf1f5; color:#284654; height:48px; }.maintenance-copy { white-space:pre-wrap; font-size:14px; line-height:1.8; }.maintenance-section>.muted { font-size:13px; }
.packet { border:1px solid #bacdd1; border-radius:12px; padding:18px; margin-top:16px; background:#fff; }.packet summary { display:flex; justify-content:space-between; gap:14px; cursor:pointer; font-size:14px; color:#223d48; }.packet summary:before { content:'＋'; color:#147d70; }.packet[open] summary:before { content:'−'; }.packet summary strong { margin-right:auto; }.packet summary span { font-size:12px; color:#61727b; }.packet[open] summary { margin-bottom:16px; }
.maintenance-section>article { padding:16px 0; border-bottom:1px solid #dce5e9; font-size:14px; line-height:1.8; }.maintenance-section>article:last-child { border-bottom:0; }.charge-command { border-bottom:1px solid #d5e0e5; padding:14px 0; gap:16px; font-size:14px; }.charge-command span:last-child { font-size:12px; color:#61727b; white-space:nowrap; }
@media(max-width:760px) { .review-facts { grid-template-columns:1fr; }.review-facts>div:nth-last-child(2) { border-bottom:1px solid #cfdee8; } }
@media(max-width:650px) { .plan-header { flex-wrap:wrap; gap:12px; }.header-actions { margin-left:auto; }.maintenance-page .panel { padding:18px; }.plan-header h1 { font-size:24px; }.plan-header h1 span { font-size:18px; }.plan-tabs { gap:8px; padding:10px; }.plan-tabs button { padding:12px 6px; font-size:13px; }.plan-actions { flex-wrap:wrap; }.packet { padding:14px; }.packet summary { flex-wrap:wrap; gap:8px; }.charge-command { flex-wrap:wrap; }.review-facts { padding:4px 14px; } }
</style>
