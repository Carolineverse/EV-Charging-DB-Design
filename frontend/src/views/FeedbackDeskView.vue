<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {ElDrawer,ElMessage,ElMessageBox,ElOption,ElTableColumn} from 'element-plus'
import {request} from '../api'
import {useAuthStore} from '../stores/auth'
import {feedbackTime as displayCell} from '../feedback'
import {feedbackKinds,feedbackStatus,feedbackEvents,type FeedbackDetail,type FeedbackKind,type FeedbackPage} from '../feedback'
import '../feedback.css'
import ManualFeedbackAlarm from '../components/ManualFeedbackAlarm.vue'
interface AlarmOption {alarm_id:string;alarm_code:string;alarm_description:string;status:string}
const auth=useAuthStore(),admin=computed(()=>auth.user?.role_code==='R01'),base=computed(()=>admin.value?'/api/admin/feedback-assignments':'/api/service/feedback')
const rows=ref<FeedbackPage|null>(null),state=ref(admin.value?'SUBMITTED':''),busy=ref(false),error=ref(''),opened=ref(false),detail=ref<FeedbackDetail|null>(null),drawerBusy=ref(false),formError=ref(''),saving=ref(false)
const action=ref<'assign'|'link'|'reply'|''>(''),step=ref(1),assignee=ref(''),alarm=ref(''),reason=ref(''),reply=ref(''),alarms=ref<{items:AlarmOption[];total:number;page:number}|null>(null)
let requestId=crypto.randomUUID(),listGeneration=0,detailGeneration=0
watch([assignee,alarm,reason,reply,action,()=>detail.value?.feedback_hash,()=>detail.value?.evidence_hash],()=>{requestId=crypto.randomUUID()},{flush:'sync'})
watch(opened,value=>{if(!value)detailGeneration++})
async function load(page=1){const generation=++listGeneration;busy.value=true;error.value='';try{const data=await request<FeedbackPage>(base.value+`?page=${page}${state.value?'&state='+state.value:''}`);if(generation===listGeneration)rows.value=data}catch(e){if(generation===listGeneration){rows.value=null;error.value=e instanceof Error?e.message:'查询失败'}}finally{if(generation===listGeneration)busy.value=false}}
async function inspect(key:string,reset=true){
 opened.value=true;formError.value='';drawerBusy.value=true;const generation=++detailGeneration
 if(reset){detail.value=null;action.value='';step.value=1;assignee.value='';alarm.value='';reason.value='';reply.value='';alarms.value=null}
 try{const data=await request<FeedbackDetail>(base.value+'/'+key);if(generation===detailGeneration){detail.value=data;if(admin.value&&data.can_assign)action.value='assign'}}catch(e){if(generation===detailGeneration){detail.value=null;formError.value=e instanceof Error?e.message:'详情读取失败'}}finally{if(generation===detailGeneration)drawerBusy.value=false}
}
async function loadAlarms(page=1){if(!detail.value)return;const key=detail.value.feedback.feedback_id;drawerBusy.value=true;formError.value='';try{const data=await request<{items:AlarmOption[];total:number;page:number}>(base.value+'/'+key+'/alarm-options?page='+page);if(opened.value&&detail.value?.feedback.feedback_id===key)alarms.value=data}catch(e){formError.value=e instanceof Error?e.message:'告警读取失败'}finally{drawerBusy.value=false}}
async function choose(value:'link'|'reply'){action.value=value;step.value=1;formError.value='';if(value==='link')await loadAlarms()}
function next(){formError.value='';if(action.value==='assign'&&!assignee.value)formError.value='请选择处理客服';if(action.value==='link'&&(!alarm.value||!reason.value.trim()))formError.value='请选择告警并填写对应依据';if(action.value==='reply'&&!reply.value.trim())formError.value='请填写给车主的最终回复';if(!formError.value)step.value=2;else ElMessage.warning(formError.value)}
async function save(receive=false){
 if(!detail.value||saving.value)return
 const key=detail.value.feedback.feedback_id
 if(receive){try{await ElMessageBox.confirm('受理后进入处理中，车主可查看处理进度。','确认受理',{confirmButtonText:'确认受理',cancelButtonText:'取消',type:'info'})}catch{return}}
 saving.value=true;formError.value=''
 const payload:Record<string,unknown>={request_id:requestId,feedback_hash:detail.value.feedback_hash}
 let url=base.value+'/'+key
 if(receive)url+='/receive'
 else if(action.value==='assign')payload.staff_id=assignee.value
 else if(action.value==='link'){url+='/alarms';payload.alarm_id=alarm.value;payload.reason=reason.value}
 else if(action.value==='reply'){url+='/reply';payload.evidence_hash=detail.value.evidence_hash;payload.reply_content=reply.value}
 else{saving.value=false;return}
 try{await request(url,{method:'POST',body:JSON.stringify(payload)});ElMessage.success(receive?'已受理':action.value==='assign'?'已分派':action.value==='link'?'已关联告警':'已回复并结束');action.value='';step.value=1;assignee.value='';alarm.value='';reason.value='';reply.value='';await inspect(key,false);await load()}
 catch(e){formError.value=e instanceof Error?e.message:'保存失败'}finally{saving.value=false}
}
onMounted(()=>void load())
</script>
<template><div class="feedback-page" v-loading="busy"><header><h1>{{admin?'反馈分派':'客户反馈处理'}}</h1><el-button @click="load()">刷新</el-button></header><el-alert v-if="error" :title="error" type="error" :closable="false"/>
 <section class="panel fb-panel"><div class="fb-filter"><el-select v-model="state" aria-label="反馈办理状态筛选" placeholder="全部状态" :empty-values="[null, undefined]" @change="load()"><el-option label="全部状态" value=""/><el-option label="待分派" value="SUBMITTED"/><el-option label="待受理" value="ASSIGNED"/><el-option label="处理中" value="PROCESSING"/><el-option label="已结束" value="CLOSED"/></el-select></div><el-table :data="rows?.items??[]" stripe :empty-text="admin?'暂无待分派反馈':'暂无本人获派反馈'"><el-table-column prop="feedback_id" label="反馈编号" width="110"/><el-table-column label="类型" width="110"><template #default="{row}">{{feedbackKinds[row.feedback_type as FeedbackKind]}}</template></el-table-column><el-table-column label="场站 / 设备" min-width="230"><template #default="{row}">{{row.station_name??'平台服务'}}<div class="fb-muted">{{row.gun_id??row.pile_id??''}}</div></template></el-table-column><el-table-column v-if="!admin" prop="content" label="反馈内容" min-width="220" show-overflow-tooltip/><el-table-column label="状态" width="110"><template #default="{row}"><el-tag :type="row.status==='CLOSED'?'success':row.status==='PROCESSING'?'primary':'info'">{{feedbackStatus(row)}}</el-tag></template></el-table-column><el-table-column label="提交时间" min-width="170"><template #default="{row}">{{displayCell(row.created_at,'created_at')}}</template></el-table-column><el-table-column label="操作" width="110"><template #default="{row}"><el-button type="primary" link @click="inspect(row.feedback_id)">{{admin&&row.status==='SUBMITTED'?'分派客服':'查看详情'}}</el-button></template></el-table-column></el-table><el-pagination v-if="rows&&rows.total>20" :current-page="rows.page" :total="rows.total" :page-size="20" layout="prev,pager,next" @current-change="load"/></section>
 <el-drawer v-model="opened" :title="admin?'反馈分派':'反馈办理'" size="min(760px, 95vw)" class="fb-drawer" :close-on-click-modal="!saving" :close-on-press-escape="!saving" :show-close="!saving"><div v-loading="drawerBusy"><el-alert v-if="formError" :title="formError" type="error" :closable="false"/><template v-if="detail"><dl class="fb-facts"><dt>编号 / 类型</dt><dd>#{{detail.feedback.feedback_id}} · {{feedbackKinds[detail.feedback.feedback_type]}}</dd><dt>处理状态</dt><dd>{{feedbackStatus(detail.feedback)}}</dd><dt v-if="detail.feedback.pile_id">设备</dt><dd v-if="detail.feedback.pile_id">{{detail.feedback.gun_id??detail.feedback.pile_id}}</dd><dt v-if="!admin">反馈内容</dt><dd v-if="!admin">{{detail.feedback.content}}</dd><dt>提交时间</dt><dd>{{displayCell(detail.feedback.created_at,'created_at')}}</dd></dl>
  <el-alert v-if="detail.problem" :title="detail.problem" type="warning" :closable="false"/>
  <template v-if="!admin"><h3 v-if="detail.alarms?.length">关联告警</h3><div v-for="item in detail.alarms" :key="item.alarm_id" class="fb-alarm"><span>#{{item.alarm_id}}</span><span>{{item.problem??(item.resolution==='NO_FAULT'?'核查通过：未发现故障':'维修恢复复核通过')}}</span></div><div v-if="detail.feedback.reply_content" class="fb-reply"><b>最终回复</b><p>{{detail.feedback.reply_content}}</p></div><div v-if="!action" class="fb-choice"><el-button v-if="detail.can_receive" type="primary" :loading="saving" @click="save(true)">受理反馈</el-button><el-button v-if="detail.can_link" :disabled="saving" @click="choose('link')">关联告警</el-button><el-button v-if="detail.can_reply" type="primary" :disabled="saving" @click="choose('reply')">最终回复</el-button></div></template>
  <ManualFeedbackAlarm v-if="detail.can_link&&!action" :feedback-id="detail.feedback.feedback_id" :feedback-hash="detail.feedback_hash" @saved="inspect(detail.feedback.feedback_id,false)"/><template v-if="action"><nav class="fb-steps"><span :style="{color:step===1?'#087367':''}">1 {{action==='assign'?'选择客服':action==='link'?'核实关联':'填写回复'}}</span><span :style="{color:step===2?'#087367':''}">2 核对提交</span></nav>
   <form v-if="step===1" class="fb-form" @submit.prevent="next"><label v-if="action==='assign'" class="fb-wide">处理客服<el-select v-model="assignee" aria-label="反馈处理客服" placeholder="选择处理客服"><el-option v-for="s in detail.staff??[]" :key="s.staff_id" :value="s.staff_id" :label="s.staff_name+' · '+s.staff_id"/></el-select><span v-if="!detail.staff?.length" class="fb-muted">暂无符合条件的客服，请先核对人员权限和场站分配。</span></label>
    <template v-if="action==='link'"><label class="fb-wide">对应告警<el-select v-model="alarm" aria-label="反馈对应告警" placeholder="选择已核实的告警"><el-option v-for="a in alarms?.items??[]" :key="a.alarm_id" :value="a.alarm_id" :label="'#'+a.alarm_id+' · '+a.alarm_code+' · '+a.alarm_description"/></el-select><el-pagination v-if="alarms&&alarms.total>20" small :current-page="alarms.page" :total="alarms.total" :page-size="20" layout="prev,pager,next" @current-change="loadAlarms"/></label><label class="fb-wide">关联依据<el-input v-model="reason" aria-label="反馈告警关联依据" type="textarea" :rows="3" maxlength="500" show-word-limit placeholder="说明该告警与用户反馈的对应关系"/></label></template>
    <label v-if="action==='reply'" class="fb-wide">给车主的最终回复<el-input v-model="reply" aria-label="反馈最终回复" type="textarea" :rows="5" maxlength="1000" show-word-limit placeholder="说明核查结果和处理结论"/></label><footer class="fb-actions fb-wide"><el-button @click="action=''">取消</el-button><el-button type="primary" native-type="submit">下一步</el-button></footer></form>
   <template v-else><dl class="fb-facts"><dt>本次操作</dt><dd>{{action==='assign'?'分派客服':action==='link'?'追加告警关联':'最终回复并结束反馈'}}</dd><dt v-if="action==='assign'">处理客服</dt><dd v-if="action==='assign'">{{detail.staff?.find(s=>s.staff_id===assignee)?.staff_name}}</dd><dt v-if="action==='link'">告警 / 依据</dt><dd v-if="action==='link'">#{{alarm}}
{{reason}}</dd><dt v-if="action==='reply'">回复内容</dt><dd v-if="action==='reply'">{{reply}}</dd></dl><footer class="fb-actions"><el-button :disabled="saving" @click="step=1">上一步</el-button><el-button type="primary" :loading="saving" @click="save()">{{action==='assign'?'确认分派':action==='link'?'确认关联':'回复并结束'}}</el-button></footer></template>
  </template><h3 v-if="detail.events?.length">办理记录</h3><p v-for="(event,index) in detail.events" :key="index" class="fb-muted">{{displayCell(event.occurred_at,'occurred_at')}} · {{feedbackEvents[event.action_code]??'处理记录'}}</p><footer class="fb-actions"><el-button :disabled="saving" @click="inspect(detail.feedback.feedback_id,false)">刷新核对</el-button></footer>
 </template></div></el-drawer>
</div></template>
