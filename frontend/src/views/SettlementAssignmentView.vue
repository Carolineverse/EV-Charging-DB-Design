<script setup lang="ts">
import {onMounted,reactive,ref} from 'vue'
import {ElSelect,ElOption,ElDatePicker,ElMessageBox,ElConfigProvider} from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import {request} from '../api'
import {displayCell} from '../status'
type Options={server_time:string;stations:{station_id:string;station_name:string}[];staff:{account_id:string;staff_name:string}[]}
const options=ref<Options>({server_time:'',stations:[],staff:[]}),data=ref<{items:Record<string,unknown>[];total:number;page:number}>({items:[],total:0,page:1})
const form=reactive({station_id:'',period_month:'',account_id:'',start:'',end:''})
const busy=ref(false),error=ref(''),success=ref('')
function disabledMonth(date:Date){return !options.value.server_time||date.getFullYear()*12+date.getMonth()>=Number(options.value.server_time.slice(0,4))*12+Number(options.value.server_time.slice(5,7))-1}
async function load(page=1){data.value=await request(`/api/admin/settlement-assignments?page=${page}`);options.value=await request('/api/admin/settlement-assignments/options');if(!form.start)form.start=options.value.server_time.split('.')[0]}
async function refresh(page=1){busy.value=true;error.value='';try{await load(page)}catch(e){error.value=e instanceof Error?e.message:'读取失败'}finally{busy.value=false}}
async function submit(){
 if(busy.value)return
 if(!form.station_id||!form.period_month||!form.account_id||!form.start){error.value='请选择场站、账期、专员和生效时间';return}
 busy.value=true;error.value='';success.value='';let saved=false
 try{
  try{await ElMessageBox.confirm(`${options.value.stations.find(s=>s.station_id===form.station_id)?.station_name} · ${form.period_month.slice(0,4)}年${form.period_month.slice(4)}月，分派给 ${options.value.staff.find(s=>s.account_id===form.account_id)?.staff_name}？`,'确认结算生成分派',{confirmButtonText:'确认分派',cancelButtonText:'取消'})}catch{return}
  await request('/api/admin/settlement-assignments',{method:'POST',body:JSON.stringify({...form,end:form.end||null})});saved=true;success.value='分派已保存'
  Object.assign(form,{station_id:'',period_month:'',account_id:'',start:'',end:''});await load()
 }catch(e){error.value=(saved?'已保存，列表刷新失败：':'')+(e instanceof Error?e.message:'保存失败')}
 finally{busy.value=false}
}
onMounted(()=>refresh())
</script>
<template>
 <el-config-provider :locale="zhCn">
 <div class="assignment-page" v-loading="busy"><header><h1>结算生成分派</h1><el-button @click="$router.push('/admin/service-assignments')">返回分派中心</el-button></header>
 <el-alert v-if="error" :title="error" type="error" :closable="false"/><el-alert v-if="success" :title="success" type="success" :closable="false"/>
 <section class="panel"><h2>新增分派</h2><form class="assignment-form" @submit.prevent="submit"><label>场站<el-select v-model="form.station_id" filterable placeholder="选择场站" :disabled="busy"><el-option v-for="s in options.stations" :key="s.station_id" :value="s.station_id" :label="s.station_name"/></el-select></label><label>账期<el-date-picker v-model="form.period_month" type="month" value-format="YYYYMM" format="YYYY年MM月" :editable="false" :disabled-date="disabledMonth" :disabled="busy" placeholder="选择已结束月份"/></label><label>结算专员<el-select v-model="form.account_id" filterable :disabled="busy" placeholder="选择专员"><el-option v-for="s in options.staff" :key="s.account_id" :value="s.account_id" :label="s.staff_name"/></el-select></label><label>生效时间<el-date-picker v-model="form.start" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" :editable="false" :disabled="busy" :clearable="false"/></label><label>结束时间（选填）<el-date-picker v-model="form.end" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" :editable="false" :disabled="busy" placeholder="不设置结束时间"/></label><div class="form-actions"><el-button type="primary" native-type="submit" :disabled="busy">确认分派</el-button></div></form></section>
 <section class="panel"><div class="records-heading"><h2>分派记录</h2><el-button :disabled="busy" @click="refresh(data.page)">刷新</el-button></div><el-table :data="data.items" empty-text="暂无结算生成分派"><el-table-column prop="station_name" label="场站" min-width="160"/><el-table-column prop="period_month" label="账期" width="110"/><el-table-column prop="staff_name" label="专员" width="110"/><el-table-column label="生效时间" min-width="180"><template #default="{row}">{{displayCell(row.start,'')}}</template></el-table-column><el-table-column label="结束时间" min-width="180"><template #default="{row}">{{row.end?displayCell(row.end,''):'未设置'}}</template></el-table-column></el-table><el-pagination v-if="data.total>20" :total="data.total" :current-page="data.page" :page-size="20" layout="prev,pager,next" :disabled="busy" @current-change="refresh"/></section></div>
 </el-config-provider>
</template>
<style scoped>.assignment-page{display:grid;gap:22px;min-width:0}.assignment-page>*{min-width:0}.assignment-page header,.records-heading{display:flex;justify-content:space-between;align-items:center;gap:16px}.assignment-page h1{margin:0;font-size:28px}.assignment-page h2{margin:0 0 22px;font-size:19px}.records-heading h2{margin:0}.records-heading{margin-bottom:22px}.assignment-page .panel{border:1px solid #9fb9c3}.assignment-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:24px}.assignment-form label{display:grid;gap:10px;font-size:14px}.assignment-form :deep(.el-date-editor){width:100%}.assignment-form :deep(.el-select__wrapper),.assignment-form :deep(.el-input__wrapper){background:#eaf2f8;box-shadow:0 0 0 1px #8baab7 inset;min-height:42px}.form-actions{display:flex;align-items:flex-end;justify-content:flex-end}.assignment-page :deep(th.el-table__cell){background:#e4eef4;color:#365160}@media(max-width:650px){.assignment-form{grid-template-columns:1fr}.assignment-page h1{font-size:24px}}</style>
