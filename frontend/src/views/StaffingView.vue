<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { request } from '../api'
import { displayCell } from '../status'
const props=defineProps<{kind:'assignments'|'duties'}>()
const endpoint=props.kind==='assignments'?'/api/admin/staff-stations':'/api/admin/duties'
const title=props.kind==='assignments'?'员工场站分配':'工程师值班管理'
type Row={id:string;staff_name:string;station_name?:string;start:string;end:string|null;state:string;accepting_status?:string}
const data=ref<{items:Row[];total:number;page:number;size:number}>({items:[],total:0,page:1,size:20})
const options=ref<{staff:{staff_id:string;staff_name:string;role_name:string}[];stations?:{station_id:string;station_name:string}[]}>({staff:[]})
function localTime(d:Date){const n=(x:number)=>String(x).padStart(2,'0');return `${d.getFullYear()}-${n(d.getMonth()+1)}-${n(d.getDate())}T${n(d.getHours())}:${n(d.getMinutes())}`}
const form=reactive({staff_id:'',station_id:'',start:localTime(new Date()),end:props.kind==='duties'?localTime(new Date(Date.now()+8*3600000)):'',accepting_status:'ACCEPTING'})
const busy=ref(false);const error=ref('');const success=ref('')
const states:Record<string,string>={ACTIVE:'有效',PLANNED:'尚未开始',ENDED:'已结束',CANCELLED:'已取消'}
async function load(page=1){
  data.value=await request(`${endpoint}?page=${page}&size=20`)
  options.value=await request(`${endpoint}/options`)
}
async function refresh(page=1){if(busy.value)return;busy.value=true;error.value='';try{await load(page)}catch(e){error.value=e instanceof Error?e.message:'读取失败'}finally{busy.value=false}}
async function submit(){
  if(busy.value)return
  if(!form.staff_id||!form.start||(props.kind==='assignments'&&!form.station_id)||(props.kind==='duties'&&!form.end)){error.value='请选择员工并填写完整的有效时间与场站信息';return}
  if(form.end&&form.end<=form.start){error.value='结束时间须晚于开始时间';return}
  const name=options.value.staff.find(s=>s.staff_id===form.staff_id)?.staff_name??form.staff_id
  const station=options.value.stations?.find(s=>s.station_id===form.station_id)?.station_name??''
  try{await ElMessageBox.confirm(`${name}${station?' · '+station:''}，${form.start.replace('T',' ')} 至 ${form.end.replace('T',' ')||'长期有效'}。请核对后确认。`,`确认${props.kind==='assignments'?'场站分配':'排班'}`,{confirmButtonText:'确认新增',cancelButtonText:'取消'})}catch{return}
  busy.value=true;error.value='';success.value=''
  try{const result=await request<{is_idempotent:boolean}>(endpoint,{method:'POST',body:JSON.stringify({staff_id:form.staff_id,start:form.start,end:form.end||null,...(props.kind==='assignments'?{station_id:form.station_id}:{accepting_status:form.accepting_status})})});success.value=result.is_idempotent?'相同记录已存在，未重复新增':'已保存';await load()}catch(e){error.value=e instanceof Error?e.message:'保存失败'}finally{busy.value=false}
}
async function toggle(row:Row){
  if(busy.value)return
  const next=row.accepting_status==='ACCEPTING'?'UNAVAILABLE':'ACCEPTING'
  try{await ElMessageBox.confirm(`${row.staff_name}：${next==='ACCEPTING'?'恢复':'暂停'}本班次接收新工单。已有工单继续由原工程师处理。`,'调整接单状态',{confirmButtonText:'确认',cancelButtonText:'取消'})}catch{return}
  busy.value=true;error.value=''
  try{await request(`${endpoint}/${row.id}/availability`,{method:'POST',body:JSON.stringify({accepting_status:next})});success.value='接单状态已更新';await load(data.value.page)}catch(e){error.value=e instanceof Error?e.message:'更新失败'}finally{busy.value=false}
}
onMounted(()=>refresh())
</script>
<template>
  <div v-loading="busy" class="staffing-page">
    <div class="panel-heading"><div><p class="eyebrow">OPERATIONS</p><h1>{{ title }}</h1><p class="muted">{{ kind==='assignments'?'按有效时间明确员工负责的场站。':'安排在岗时段，控制新工单接收状态。' }}</p></div><el-button @click="refresh(data.page)" :disabled="busy">刷新</el-button></div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/><el-alert v-if="success" :title="success" type="success" :closable="false" show-icon/>
    <section class="panel staffing-section"><h2>{{ kind==='assignments'?'新增场站分配':'新增班次' }}</h2>
      <form @submit.prevent="submit" class="staffing-form">
        <label>员工<el-select v-model="form.staff_id" placeholder="选择员工" filterable><el-option v-for="s in options.staff" :key="s.staff_id" :value="s.staff_id" :label="`${s.staff_name} · ${s.role_name}`"/></el-select></label>
        <label v-if="kind==='assignments'">负责场站<el-select v-model="form.station_id" placeholder="选择场站" filterable><el-option v-for="s in options.stations" :key="s.station_id" :value="s.station_id" :label="s.station_name"/></el-select></label>
        <label>开始时间<input v-model="form.start" type="datetime-local" required/></label>
        <label>{{ kind==='assignments'?'结束时间（选填）':'结束时间' }}<input v-model="form.end" type="datetime-local" :required="kind==='duties'"/></label>
        <label v-if="kind==='duties'">接单状态<el-select v-model="form.accepting_status"><el-option label="可接单" value="ACCEPTING"/><el-option label="暂停接单" value="UNAVAILABLE"/></el-select></label>
        <el-button type="primary" native-type="submit" :disabled="busy">{{ kind==='assignments'?'新增分配':'新增班次' }}</el-button>
      </form><p class="muted">{{ kind==='assignments'?'结束时间留空表示长期有效。同一员工与场站的有效时间不能重叠。':'同一工程师的有效班次不能重叠。暂停接单只影响新派单，已有任务继续保留。' }}</p>
    </section>
    <section class="panel staffing-section"><h2>{{ kind==='assignments'?'分配记录':'值班记录' }}</h2><el-table :data="data.items" empty-text="暂无记录"><el-table-column prop="staff_name" label="员工" min-width="100"/><el-table-column v-if="kind==='assignments'" prop="station_name" label="场站" min-width="160"/><el-table-column label="开始时间" min-width="170"><template #default="{row}">{{ displayCell(row.start,'start_time') }}</template></el-table-column><el-table-column label="结束时间" min-width="170"><template #default="{row}">{{ row.end?displayCell(row.end,'end_time'):'长期有效' }}</template></el-table-column><el-table-column label="时段状态" width="110"><template #default="{row}">{{ states[row.state] }}</template></el-table-column><el-table-column v-if="kind==='duties'" label="接单状态" width="110"><template #default="{row}">{{ row.accepting_status==='ACCEPTING'?'可接单':'暂停接单' }}</template></el-table-column><el-table-column v-if="kind==='duties'" label="操作" width="140"><template #default="{row}"><el-button v-if="['ACTIVE','PLANNED'].includes(row.state)" link type="primary" :disabled="busy" @click="toggle(row)">{{ row.accepting_status==='ACCEPTING'?'暂停接单':'恢复接单' }}</el-button></template></el-table-column></el-table><el-pagination v-if="data.total" layout="total,prev,pager,next" :total="data.total" :page-size="20" :current-page="data.page" @current-change="refresh"/></section>
  </div>
</template>
<style scoped>
.staffing-page{max-width:1250px;margin:auto}.staffing-section{margin-top:24px;padding:28px}.staffing-section h2{font-size:18px;margin:0 0 20px}.staffing-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}.staffing-form label{display:grid;gap:10px;font-size:14px}.staffing-form input{font:inherit;border:1px solid #dce3e7;border-radius:5px;padding:8px 12px;min-width:0;background:white;color:inherit}.staffing-form>.el-button{align-self:end;justify-self:start}.staffing-section>.muted{font-size:13px;line-height:1.8;margin-top:20px}@media(max-width:700px){.staffing-form{grid-template-columns:1fr}.staffing-section{padding:18px}}
</style>
