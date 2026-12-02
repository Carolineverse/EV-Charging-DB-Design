<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import { request } from '../api'
import { useAuthStore } from '../stores/auth'
import { displayCell } from '../status'
import RepairPartsEditor from '../components/RepairPartsEditor.vue'
type Part={name:string;specification:string;quantity:number;reason:string;replaced_at:string}
type Packet={submission_id:string;payload_hash:string;submitted_at:string;result_snapshot:string;parts:Part[]}
const route=useRoute()
const auth=useAuthStore()
type WorkOrder={work_order_id:string;status:string;station_name:string;address:string;pile_id:string;pile_status:string;gun_id:string|null;alarm_name:string;alarm_description:string;alarm_status:string;engineer_name:string;engineer_staff_id:string;assigned_at:string;accepted_at:string|null;arrival_at:string|null;repaired_at:string|null;result:string|null;parts_replaced:string|null;accept_deadline:string;arrival_deadline:string|null}
const data=ref<{server_time:string;repair_materials:{enabled:boolean;current:Packet|null;history:Packet[]};response:{phase:'ACCEPT'|'ARRIVAL'|null;state:string;deadline:string|null;urged_at:string|null;grace_deadline:string|null};workorder:WorkOrder;events:{action_code:string;occurred_at:string;reason?:string|null}[];reviews:{submission_hash?:string|null;decision:string;review_evidence:string;device_recovery_evidence:string|null;reviewed_at:string;reviewer_name:string}[]}|null>(null)
const error=ref('')
const success=ref('')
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
    <div class="panel-heading"><div><p class="eyebrow">MAINTENANCE</p><h1>维修工单 {{ route.params.id }}</h1></div><el-button @click="refresh" :disabled="busy">刷新</el-button></div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
    <el-alert v-if="success" :title="success" type="success" :closable="false" show-icon/>
    <template v-if="data">
      <section class="panel maintenance-section">
        <div class="panel-heading"><h2>{{ data.workorder.alarm_name }}</h2><el-tag>{{ states[data.workorder.status] }}</el-tag></div>
        <p>{{ data.workorder.station_name }} · {{ data.workorder.address }}</p>
        <p class="muted">{{ data.workorder.alarm_description }}</p>
        <el-alert v-if="data.response?.state==='OVERDUE'" :title="data.response.phase==='ACCEPT'?'该工单已超过接单截止时间':'该工单已超过到场截止时间'" type="warning" :closable="false" show-icon/>
        <el-alert v-if="data.response?.state==='UNKNOWN'" title="该历史工单缺少当前阶段的截止时间，需核对原记录；系统未自动补写。" type="info" :closable="false" show-icon/>
        <p v-if="data.response?.urged_at" class="muted">本阶段已于 {{ displayCell(data.response.urged_at,'urged_at') }} 催办，原截止时间保持不变。</p>
        <el-descriptions :column="2">
          <el-descriptions-item label="设备">{{ data.workorder.pile_id }}{{ data.workorder.gun_id ? ' / '+data.workorder.gun_id : '' }}</el-descriptions-item>
          <el-descriptions-item label="当前设备状态">{{ displayCell(data.workorder.pile_status,'status') }}</el-descriptions-item>
          <el-descriptions-item label="负责工程师">{{ data.workorder.engineer_name }}</el-descriptions-item>
          <el-descriptions-item label="派单时间">{{ displayCell(data.workorder.assigned_at,'assigned_at') }}</el-descriptions-item>
          <el-descriptions-item label="接单截止">{{ displayCell(data.workorder.accept_deadline,'accept_deadline') }}</el-descriptions-item>
          <el-descriptions-item label="接单时间">{{ displayCell(data.workorder.accepted_at,'accepted_at') }}</el-descriptions-item>
          <el-descriptions-item label="到场截止">{{ displayCell(data.workorder.arrival_deadline,'arrival_deadline') }}</el-descriptions-item>
          <el-descriptions-item label="到场时间">{{ displayCell(data.workorder.arrival_at,'arrival_at') }}</el-descriptions-item>
          <el-descriptions-item label="维修提交时间">{{ displayCell(data.workorder.repaired_at,'repaired_at') }}</el-descriptions-item>
        </el-descriptions>
        <el-button v-if="data.workorder.status==='PENDING_ACCEPT' && auth.hasPermission('WORKORDER_ACCEPT')" type="primary" @click="act('accept')">接收工单</el-button>
        <el-button v-if="data.workorder.status==='PENDING_ARRIVAL' && editable" type="primary" @click="act('arrival')">登记已到场</el-button>
        <el-button v-if="data.response?.state==='OVERDUE' && auth.hasPermission('WORKORDER_URGE')" type="primary" :disabled="busy || !!data.response.urged_at" @click="urge">{{ data.response.urged_at ? '本阶段已催办' : '催办处理' }}</el-button>
        <el-button v-if="['PENDING_ACCEPT','PENDING_ARRIVAL'].includes(data.workorder.status) && !data.workorder.arrival_at && auth.hasPermission('WORKORDER_REASSIGN')" @click="prepareReassign" :disabled="busy">转派工单</el-button>
      </section>
      <section v-if="reassignOpen" class="panel maintenance-section"><h2>转派工单</h2><p>仅显示在岗、可接单且负责该场站的其他工程师。</p><div class="maintenance-form"><label>新负责人<el-select v-model="newEngineer" placeholder="选择工程师"><el-option v-for="item in reassignCandidates" :key="item.staff_id" :label="item.staff_name" :value="item.staff_id"/></el-select></label><label for="reassign-reason">转派原因</label><el-input id="reassign-reason" v-model="reassignReason" type="textarea" :rows="3" maxlength="500" placeholder="例如原负责人临时无法到场，请说明原因"/><div><el-button type="primary" @click="reassign" :disabled="busy || !newEngineer || !reassignReason.trim()">确认转派</el-button><el-button @click="reassignOpen=false">取消</el-button></div></div><el-empty v-if="!reassignCandidates.length" description="当前没有符合条件的其他工程师，请先核对值班和场站分配"/></section>
      <section class="panel maintenance-section">
        <h2>维修记录</h2>
        <el-alert v-if="data.workorder.status==='PROCESSING' && !data.workorder.arrival_at" title="此历史工单缺少到场时间，请联系运营人员核对记录后再处理。" type="warning" :closable="false" show-icon/>
        <form v-if="data.workorder.status==='PROCESSING' && !!data.workorder.arrival_at && editable" @submit.prevent="act('repair')" class="maintenance-form">
          <label for="repair-result">故障原因、处理过程与验证结果</label><el-input id="repair-result" v-model="result" type="textarea" :rows="5" maxlength="1000" show-word-limit placeholder="填写实际检查情况、维修措施和验证结果"/>
          <RepairPartsEditor v-if="data.repair_materials.enabled" v-model="partItems" :disabled="busy||!auth.hasPermission('PARTS_REPLACEMENT_RECORD')" :server-time="data.server_time"/><template v-else><label for="repair-parts">更换备件（选填）</label><el-input id="repair-parts" v-model="parts" type="textarea" :rows="2" maxlength="300" show-word-limit placeholder="填写备件名称、规格及数量；未更换可留空"/></template>
          <el-button type="primary" native-type="submit" :disabled="busy || !result.trim()">提交维修结果</el-button>
        </form>
        <template v-else><p class="maintenance-copy">{{ data.workorder.result || '尚未提交维修记录' }}</p><p class="muted">更换备件：{{ data.workorder.parts_replaced || '无记录' }}</p></template>
        <el-alert v-if="data.workorder.status==='PENDING_REVIEW'" title="维修记录已提交，等待复核。设备是否恢复以核验结果为准。" type="info" :closable="false" show-icon/>
      </section>
      <section v-if="data.workorder.status==='PENDING_REVIEW' && auth.hasPermission('WORKORDER_REVIEW')" class="panel maintenance-section">
        <h2>独立复核</h2><div class="maintenance-form"><label for="review-evidence">复核依据</label><el-input id="review-evidence" v-model="reviewEvidence" type="textarea" :rows="3" maxlength="1000" placeholder="填写维修结果核对情况或退回原因"/><label for="device-evidence">设备恢复核验依据（通过时必填）</label><el-input id="device-evidence" v-model="deviceEvidence" type="textarea" :rows="3" maxlength="1000" placeholder="填写现场复测结果、核验时间与证据编号"/><div><el-button type="primary" @click="review('APPROVED')" :disabled="busy">复核通过</el-button><el-button @click="review('RETURNED')" :disabled="busy">退回维修</el-button></div></div>
      </section>
      <section v-if="data.repair_materials.history.length" class="panel maintenance-section"><h2>维修提交材料</h2><article v-for="(packet,index) in data.repair_materials.history" :key="packet.submission_id" class="packet"><h3>提交记录 {{index+1}} · {{displayCell(packet.submitted_at,'submitted_at')}}</h3><p class="maintenance-copy">{{packet.result_snapshot}}</p><el-table :data="packet.parts" empty-text="本次未更换备件" stripe><el-table-column prop="name" label="名称" min-width="120"/><el-table-column prop="specification" label="规格" min-width="140"/><el-table-column prop="quantity" label="数量" width="80"/><el-table-column label="实际更换时间" min-width="180"><template #default="{row}">{{displayCell(row.replaced_at,'replaced_at')}}</template></el-table-column><el-table-column prop="reason" label="原因" min-width="180"/></el-table></article></section>
      <section v-if="data.reviews?.length" class="panel maintenance-section"><h2>复核历史</h2><article v-for="(item,index) in data.reviews" :key="index"><p>{{ item.decision==='APPROVED'?'通过':'退回' }} · {{ item.reviewer_name }} · {{ displayCell(item.reviewed_at,'reviewed_at') }}</p><p v-if="item.submission_hash" class="muted">对应提交记录 {{data.repair_materials.history.findIndex(p=>p.payload_hash===item.submission_hash)+1}}</p><p class="maintenance-copy">{{ item.review_evidence }}</p><p v-if="item.device_recovery_evidence" class="maintenance-copy">恢复核验依据：{{ item.device_recovery_evidence }}</p></article></section>
      <section class="panel maintenance-section"><h2>处理记录</h2><div v-for="(event,index) in data.events" :key="index" class="charge-command"><span>{{ events[event.action_code] || event.action_code }}{{ event.reason ? ' · '+event.reason : '' }}</span><span>{{ displayCell(event.occurred_at,'occurred_at') }}</span></div><el-empty v-if="!data.events.length" description="暂无处理记录"/></section>
    </template>
  </div>
</template>
<style scoped>
.maintenance-page .panel{border:1px solid #9bb5c3}.maintenance-page :deep(.el-input__wrapper),.maintenance-page :deep(.el-textarea__inner){background:#e8f1f7;box-shadow:0 0 0 1px #91afc2 inset}.packet{border:1px solid #b1c7d5;background:#f1f6fa;border-radius:8px;padding:18px;margin-top:18px}.packet h3{font-size:14px;margin:0 0 14px}.packet :deep(th.el-table__cell){background:#dfeaf3;color:#365364}

.maintenance-page{max-width:1100px;margin:auto}.maintenance-section{margin-top:24px;padding:28px}.maintenance-section h2{font-size:18px;margin:0 0 22px}.maintenance-section>p{line-height:1.8;font-size:14px}.maintenance-form{display:grid;gap:16px;max-width:760px}.maintenance-form label{font-size:14px}.maintenance-form .el-button{justify-self:start}.maintenance-copy{white-space:pre-wrap}.maintenance-section .el-descriptions{margin:24px 0}
@media(max-width:650px){.maintenance-section{padding:20px}}
</style>
