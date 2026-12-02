<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {ElDrawer,ElMessage,ElOption,ElRate,ElTableColumn} from 'element-plus'
import {request} from '../api'
import {useAuthStore} from '../stores/auth'
import {feedbackTime as displayCell} from '../feedback'
import {feedbackKinds,feedbackEvents,feedbackStatus,feedbackFormError,type FeedbackKind,type FeedbackPage,type FeedbackDetail,type FeedbackOptions} from '../feedback'
import FeedbackDeskView from './FeedbackDeskView.vue'
import '../feedback.css'
const auth=useAuthStore(),service=computed(()=>auth.user?.role_code==='R03'),canSubmit=computed(()=>auth.user?.permissions.some(p=>['FAULT_REPORT','COMPLAINT_SUBMIT','SERVICE_REVIEW'].includes(p.permission_code)&&p.data_scope==='SELF'))
const rows=ref<FeedbackPage|null>(null),options=ref<FeedbackOptions|null>(null),busy=ref(false),saving=ref(false),error=ref(''),formError=ref('')
const state=ref(''),opened=ref(false),mode=ref<'new'|'detail'>('new'),step=ref(1),detail=ref<FeedbackDetail|null>(null),drawerBusy=ref(false)
const kind=ref<FeedbackKind>('FAULT_REPORT'),station=ref<string|null>(null),pile=ref<string|null>(null),gun=ref<string|null>(null),order=ref<string|null>(null),rating=ref(0),content=ref(''),orderQuery=ref('')
let requestId=crypto.randomUUID(),listGeneration=0,optionGeneration=0,detailGeneration=0
watch([kind,station,pile,gun,order,rating,content],()=>{requestId=crypto.randomUUID()},{flush:'sync'})
watch(opened,value=>{if(!value){optionGeneration++;detailGeneration++}})
async function load(page=1){const generation=++listGeneration;busy.value=true;error.value='';try{const data=await request<FeedbackPage>(`/api/feedback?page=${page}${state.value?'&state='+state.value:''}`);if(generation===listGeneration)rows.value=data}catch(e){if(generation===listGeneration){rows.value=null;error.value=e instanceof Error?e.message:'查询失败'}}finally{if(generation===listGeneration)busy.value=false}}
async function loadOptions(page=1){
 const generation=++optionGeneration;drawerBusy.value=true
 try{const params=new URLSearchParams({page:String(page),order_query:orderQuery.value});if(station.value)params.set('station_id',station.value);if(pile.value)params.set('pile_id',pile.value)
 const data=await request<FeedbackOptions>('/api/feedback/options?'+params);if(generation===optionGeneration){options.value=data;if(!data.types.includes(kind.value)&&data.types[0])kind.value=data.types[0]}}
 catch(e){if(generation===optionGeneration){options.value=null;formError.value=e instanceof Error?e.message:'选项读取失败'}}finally{if(generation===optionGeneration)drawerBusy.value=false}
}
function clear(){kind.value='FAULT_REPORT';station.value=null;pile.value=null;gun.value=null;order.value=null;rating.value=0;content.value='';orderQuery.value='';step.value=1;formError.value='';detail.value=null}
async function create(){clear();mode.value='new';opened.value=true;await loadOptions()}
async function searchOrders(query:string){orderQuery.value=query;await loadOptions()}
async function chooseOrder(value:string|undefined){
 const row=options.value?.orders.find(r=>r.order_id===value)
 if(!row){order.value=null;station.value=null;pile.value=null;gun.value=null;await loadOptions();return}
 order.value=row.order_id;station.value=row.station_id;pile.value=row.pile_id;gun.value=row.gun_id;await loadOptions()
}
async function changeStation(){pile.value=null;gun.value=null;await loadOptions()}
async function changePile(){gun.value=null;await loadOptions()}
function next(){
 formError.value=''
 if(step.value===1){if(kind.value==='REVIEW'&&!order.value)formError.value='请选择本人已结束的订单';else if(kind.value==='FAULT_REPORT'&&!pile.value)formError.value='请选择场站和充电桩'}
 else formError.value=feedbackFormError(kind.value,order.value,pile.value,content.value,rating.value)
 if(!formError.value)step.value++
 else ElMessage.warning(formError.value)
}
async function submit(){
 if(saving.value)return
 formError.value=feedbackFormError(kind.value,order.value,pile.value,content.value,rating.value);if(formError.value)return
 saving.value=true
 try{await request('/api/feedback',{method:'POST',body:JSON.stringify({request_id:requestId,feedback_type:kind.value,station_id:station.value,pile_id:pile.value,gun_id:gun.value,order_id:order.value,rating:kind.value==='REVIEW'?rating.value:null,content:content.value})});opened.value=false;clear();ElMessage.success('反馈已提交');await load()}
 catch(e){formError.value=e instanceof Error?e.message:'提交失败'}finally{saving.value=false}
}
async function inspect(key:string){mode.value='detail';detail.value=null;formError.value='';opened.value=true;drawerBusy.value=true;const generation=++detailGeneration
 try{const data=await request<FeedbackDetail>('/api/feedback/'+key);if(generation===detailGeneration)detail.value=data}catch(e){if(generation===detailGeneration)formError.value=e instanceof Error?e.message:'详情读取失败'}finally{if(generation===detailGeneration)drawerBusy.value=false}}
onMounted(()=>{if(!service.value)void load()})
</script>
<template><FeedbackDeskView v-if="service"/><div v-else class="feedback-page" v-loading="busy">
 <header><h1>服务反馈</h1><el-button v-if="canSubmit" type="primary" :disabled="!rows?.enabled" @click="create">提交反馈</el-button></header>
 <el-alert v-if="error" :title="error" type="error" :closable="false"/>
 <section class="panel fb-panel"><div class="fb-filter"><el-select v-model="state" aria-label="反馈状态筛选" placeholder="全部状态" :empty-values="[null, undefined]" @change="load()"><el-option label="全部状态" value=""/><el-option label="待分派" value="SUBMITTED"/><el-option label="待受理" value="ASSIGNED"/><el-option label="处理中" value="PROCESSING"/><el-option label="已结束" value="CLOSED"/></el-select><el-button @click="load()">刷新</el-button></div>
 <el-table :data="rows?.items??[]" stripe empty-text="暂无反馈"><el-table-column label="类型" width="110"><template #default="{row}">{{feedbackKinds[row.feedback_type as FeedbackKind]}}</template></el-table-column><el-table-column label="场站 / 设备" min-width="220"><template #default="{row}">{{row.station_name??'平台服务'}}<div class="fb-muted">{{row.gun_id??row.pile_id??''}}</div></template></el-table-column><el-table-column prop="content" label="反馈内容" min-width="230" show-overflow-tooltip/><el-table-column label="状态" width="120"><template #default="{row}"><el-tag :type="row.status==='CLOSED'?'success':row.status==='PROCESSING'?'primary':'info'">{{feedbackStatus(row)}}</el-tag></template></el-table-column><el-table-column label="提交时间" min-width="170"><template #default="{row}">{{displayCell(row.created_at,'created_at')}}</template></el-table-column><el-table-column label="操作" width="110"><template #default="{row}"><el-button type="primary" link @click="inspect(row.feedback_id)">查看进度</el-button></template></el-table-column></el-table>
 <el-pagination v-if="rows&&rows.total>20" :current-page="rows.page" :total="rows.total" :page-size="20" layout="prev,pager,next" @current-change="load"/></section>
 <el-drawer v-model="opened" :title="mode==='new'?'提交反馈':'反馈进度'" size="min(740px, 95vw)" class="fb-drawer" :close-on-click-modal="!saving" :close-on-press-escape="!saving" :show-close="!saving"><div v-loading="drawerBusy">
  <el-alert v-if="formError" :title="formError" type="error" :closable="false" class="fb-error"/>
  <template v-if="mode==='new'"><nav class="fb-steps" aria-label="反馈提交步骤"><span :class="{active:step===1}"><b v-if="step===1">1 选择事项</b><template v-else>1 选择事项</template></span><span><b v-if="step===2">2 填写内容</b><template v-else>2 填写内容</template></span><span><b v-if="step===3">3 核对提交</b><template v-else>3 核对提交</template></span></nav>
   <form v-if="step===1" class="fb-form" @submit.prevent="next"><label class="fb-wide">反馈类型<el-select v-model="kind" aria-label="反馈类型"><el-option v-for="type in options?.types??[]" :key="type" :label="feedbackKinds[type]" :value="type"/></el-select></label>
    <label class="fb-wide">{{kind==='REVIEW'?'评价订单':'关联订单（选填）'}}<el-select v-model="order" aria-label="反馈关联订单" filterable remote clearable :remote-method="searchOrders" placeholder="选择订单，或输入完整订单号查找" @change="chooseOrder"><el-option v-for="item in options?.orders??[]" :key="item.order_id" :value="item.order_id" :label="'#'+item.order_id+' · '+item.station_name" :disabled="!!item.context_problem||(kind==='REVIEW'&&!!item.review_problem)"><span>#{{item.order_id}} · {{item.station_name}}</span><small v-if="item.context_problem||(kind==='REVIEW'&&item.review_problem)"> · {{item.context_problem??item.review_problem}}</small></el-option></el-select><el-pagination v-if="options&&options.total>20" small :current-page="options.page" :page-size="20" :total="options.total" layout="prev,pager,next" @current-change="loadOptions"/></label>
    <template v-if="kind!=='REVIEW'"><label class="fb-wide">{{kind==='FAULT_REPORT'?'场站':'场站（选填）'}}<el-select v-model="station" aria-label="反馈场站" :disabled="!!order" filterable clearable placeholder="选择场站" @change="changeStation"><el-option v-for="s in options?.stations??[]" :key="s.station_id" :value="s.station_id" :label="s.station_name"/></el-select></label><label>{{kind==='FAULT_REPORT'?'充电桩':'充电桩（选填）'}}<el-select v-model="pile" aria-label="反馈充电桩" :disabled="!!order||!station" clearable placeholder="选择充电桩" @change="changePile"><el-option v-for="p in options?.piles??[]" :key="p.pile_id" :value="p.pile_id" :label="p.pile_id"/></el-select></label><label>充电枪（选填）<el-select v-model="gun" aria-label="反馈充电枪" :disabled="!!order||!pile" clearable placeholder="选择充电枪"><el-option v-for="g in options?.guns??[]" :key="g.gun_id" :value="g.gun_id" :label="g.gun_sequence+'号枪 · '+g.gun_id"/></el-select></label></template><footer class="fb-actions fb-wide"><el-button type="primary" native-type="submit" :disabled="drawerBusy||!options?.enabled">下一步</el-button></footer></form>
   <form v-else-if="step===2" class="fb-form" @submit.prevent="next"><label v-if="kind==='REVIEW'" class="fb-wide">服务评分<el-rate v-model="rating" aria-label="服务评分" :texts="['很差','较差','一般','满意','很满意']" show-text/></label><label class="fb-wide">{{kind==='FAULT_REPORT'?'故障现象':kind==='COMPLAINT'?'投诉内容':'评价内容'}}<el-input v-model="content" aria-label="反馈内容" type="textarea" :rows="6" maxlength="1000" show-word-limit :placeholder="kind==='FAULT_REPORT'?'请描述遇到的问题，例如枪头破损、无法启动。':'请填写具体情况。'"/></label><footer class="fb-actions fb-wide"><el-button @click="step=1;formError=''">上一步</el-button><el-button type="primary" native-type="submit">下一步</el-button></footer></form>
   <template v-else><dl class="fb-facts"><dt>反馈类型</dt><dd>{{feedbackKinds[kind]}}</dd><dt v-if="order">关联订单</dt><dd v-if="order">#{{order}}</dd><dt v-if="station">场站</dt><dd v-if="station">{{options?.stations.find(s=>s.station_id===station)?.station_name??station}}</dd><dt v-if="pile">设备</dt><dd v-if="pile">{{gun??pile}}</dd><dt v-if="kind==='REVIEW'">评分</dt><dd v-if="kind==='REVIEW'">{{rating}} 星</dd><dt>内容</dt><dd>{{content}}</dd></dl><p v-if="kind==='REVIEW'" class="fb-muted">每笔订单可评价一次，提交后暂不支持修改。</p><footer class="fb-actions"><el-button :disabled="saving" @click="step=2;formError=''">上一步</el-button><el-button type="primary" :loading="saving" @click="submit">确认提交</el-button></footer></template>
  </template>
  <template v-else-if="detail"><dl class="fb-facts"><dt>反馈编号</dt><dd>#{{detail.feedback.feedback_id}}</dd><dt>类型 / 状态</dt><dd>{{feedbackKinds[detail.feedback.feedback_type]}} · {{feedbackStatus(detail.feedback)}}</dd><dt v-if="detail.feedback.order_id">关联订单</dt><dd v-if="detail.feedback.order_id">#{{detail.feedback.order_id}}</dd><dt v-if="detail.feedback.rating">服务评分</dt><dd v-if="detail.feedback.rating">{{detail.feedback.rating}} 星</dd><dt>反馈内容</dt><dd>{{detail.feedback.content}}</dd><dt>提交时间</dt><dd>{{displayCell(detail.feedback.created_at,'created_at')}}</dd></dl><el-alert v-if="detail.problem" :title="detail.problem" type="warning" :closable="false"/><div v-if="detail.feedback.reply_content" class="fb-reply"><b>客服回复</b><p>{{detail.feedback.reply_content}}</p><small>{{displayCell(detail.feedback.replied_at,'replied_at')}}</small></div><h3 v-if="detail.events?.length">处理进度</h3><p v-for="(event,index) in detail.events" :key="index" class="fb-muted">{{displayCell(event.occurred_at,'occurred_at')}} · {{feedbackEvents[event.action_code]??'处理记录'}}</p></template>
 </div></el-drawer>
</div></template>
