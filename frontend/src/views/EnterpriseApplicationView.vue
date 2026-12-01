<script setup lang="ts">
import {onMounted,reactive,ref,watch} from 'vue'
import {ElMessageBox} from 'element-plus'
import {request} from '../api'
import {displayCell} from '../status'
import {useAuthStore} from '../stores/auth'
const auth=useAuthStore()
type Row=Record<string,string|null>
const data=ref<{items:Row[];total:number;page:number}>({items:[],total:0,page:1})
const opts=ref<{application_types:string[];stations:Row[]}>({application_types:[],stations:[]})
const form=reactive({application_type:'',station_id:'',request_details:''})
const busy=ref(false),error=ref(''),success=ref('');let requestId=crypto.randomUUID()
const types:Record<string,string>={CORPORATE:'对公月结申请',ENTERPRISE_PRICE:'场站专属价格申请'}
const states:Record<string,string>={PENDING:'待处理',APPROVED:'已批准',REJECTED:'已拒绝'}
watch(()=>JSON.stringify(form),()=>{requestId=crypto.randomUUID()},{flush:'sync'})
watch(()=>form.application_type,()=>{form.station_id=''})
async function load(page=1){data.value=await request(`/api/enterprise/service-applications?page=${page}`);opts.value=await request('/api/enterprise/service-applications/options');if(!opts.value.application_types.includes(form.application_type))form.application_type=opts.value.application_types[0]||''}
async function refresh(page=1){busy.value=true;error.value='';try{await load(page)}catch(e){error.value=e instanceof Error?e.message:'读取失败'}finally{busy.value=false}}
async function submit(){
 if(busy.value)return
 if(!opts.value.application_types.includes(form.application_type)||!form.request_details.trim()||(form.application_type==='ENTERPRISE_PRICE'&&!form.station_id)){error.value='请选择申请类型及所需场站，并填写申请说明';return}
 try{await ElMessageBox.confirm(`${types[form.application_type]}${form.station_id?' · '+opts.value.stations.find(s=>s.station_id===form.station_id)?.station_name:''}。提交后等待业务人员处理，不会立即改变月结条件或充电价格。`,'确认提交申请',{confirmButtonText:'提交',cancelButtonText:'取消'})}catch{return}
 busy.value=true;error.value='';success.value=''
 try{
  const result=await request<{application_id:string}>('/api/enterprise/service-applications',{method:'POST',body:JSON.stringify({...form,station_id:form.application_type==='ENTERPRISE_PRICE'?form.station_id:null,request_id:requestId})})
  form.station_id='';form.request_details='';requestId=crypto.randomUUID()
  success.value=`申请 ${result.application_id} 已保存，等待处理`
  try{await load()}catch{error.value='申请已保存，但列表刷新失败，请点击刷新查看记录，无需重复提交'}
 }catch(e){error.value=e instanceof Error?e.message:'提交失败'}finally{busy.value=false}
}
onMounted(()=>refresh())
</script>
<template><div v-loading="busy" class="application-page"><div class="panel-heading"><div><p class="eyebrow">ENTERPRISE SERVICES</p><h1>企业服务申请</h1><p class="muted">{{ auth.user?.display_name }}</p></div><el-button :disabled="busy" @click="refresh(data.page)">刷新</el-button></div><el-alert v-if="error" :title="error" type="error" :closable="false"/><el-alert v-if="success" :title="success" type="success" :closable="false"/>
<section class="panel section"><h2>提交新申请</h2><form @submit.prevent="submit"><label>申请类型<el-select v-model="form.application_type" placeholder="选择申请类型"><el-option v-for="t in opts.application_types" :key="t" :value="t" :label="types[t]"/></el-select></label><label v-if="form.application_type==='ENTERPRISE_PRICE'">申请场站<el-select v-model="form.station_id" filterable placeholder="选择营业中的场站"><el-option v-for="s in opts.stations" :key="String(s.station_id)" :value="String(s.station_id)" :label="String(s.station_name)"/></el-select></label><label class="wide">申请说明<el-input v-model="form.request_details" type="textarea" :rows="5" maxlength="1000" show-word-limit :placeholder="form.application_type==='ENTERPRISE_PRICE'?'请说明预计用电量、常用时段及期望价格条件。':'请说明车队规模、预计月用电量和期望结算条件。'"/></label><el-button type="primary" native-type="submit" :disabled="busy">提交申请</el-button></form><p class="muted">申请提交后不自动变更价格、结算条件或授信额度。业务人员会核实条件后处理。</p></section>
<section class="panel section"><h2>本企业申请记录</h2><el-table :data="data.items" empty-text="暂无申请记录"><el-table-column prop="application_id" label="申请编号" width="100"/><el-table-column label="类型" min-width="170"><template #default="{row}">{{ types[row.application_type] }}</template></el-table-column><el-table-column prop="station_name" label="场站" min-width="170"/><el-table-column prop="request_details" label="申请说明" min-width="240"/><el-table-column label="状态" width="110"><template #default="{row}">{{ states[row.status] }}</template></el-table-column><el-table-column label="申请时间" min-width="175"><template #default="{row}">{{ displayCell(row.created_at,'created_at') }}</template></el-table-column><el-table-column label="处理时间" min-width="175"><template #default="{row}">{{ displayCell(row.reviewed_at,'reviewed_at') }}</template></el-table-column><el-table-column prop="decision" label="处理意见" min-width="200"/></el-table><el-pagination v-if="data.total" layout="total,prev,pager,next" :total="data.total" :page-size="20" :current-page="data.page" @current-change="refresh"/></section></div></template>
<style scoped>.application-page{max-width:1350px;margin:auto}.section{padding:28px;margin-top:24px}.section h2{font-size:19px}.section form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}.section label{display:grid;gap:10px}.wide{grid-column:1/-1}.section form>.el-button{justify-self:start}.muted{line-height:1.8}@media(max-width:700px){.section form{grid-template-columns:1fr}.section{padding:18px}.panel-heading{flex-wrap:wrap}}</style>
