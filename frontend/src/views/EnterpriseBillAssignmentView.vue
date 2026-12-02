<script setup lang="ts">
import {onMounted,ref,watch} from 'vue'
import {ElSelect,ElOption,ElDatePicker,ElMessage} from 'element-plus'
import {request} from '../api'
import {displayCell} from '../status'
type Options={server_time:string;enabled:boolean;enterprises:{enterprise_id:string;enterprise_name:string}[];staff:{account_id:string;staff_name:string}[]}
type Row={case_assignment_id:string;enterprise_name:string;period_month:string;staff_name:string;start:string;end:string|null;state:string}
const options=ref<Options|null>(null),records=ref<{items:Row[];total:number;page:number}|null>(null),busy=ref(false),saving=ref(false),error=ref('')
const enterprise=ref(''),month=ref(''),assignee=ref(''),start=ref(''),end=ref(''),step=ref(1),requestId=ref(crypto.randomUUID())
const names:Record<string,string>={ACTIVE:'生效中',SCHEDULED:'待生效',EXPIRED:'已结束'}
watch([enterprise,month,assignee,start,end],()=>{requestId.value=crypto.randomUUID()},{flush:'sync'})
function disabledMonth(value:Date){return `${value.getFullYear()}${String(value.getMonth()+1).padStart(2,'0')}`>(options.value?.server_time.slice(0,7).replace('-','')??'')}
async function load(page=1){
 busy.value=true;error.value=''
 try{
  const [a,b]=await Promise.all([request<Options>('/api/admin/enterprise-bill-assignments/options'),request<NonNullable<typeof records.value>>(`/api/admin/enterprise-bill-assignments?page=${page}`)])
  options.value=a;records.value=b;if(!start.value)start.value=a.server_time.slice(0,19);if(!month.value)month.value=a.server_time.slice(0,7).replace('-','')
 }catch(e){error.value=e instanceof Error?e.message:'加载失败'}finally{busy.value=false}
}
function next(){
 error.value=''
 if(!enterprise.value||!month.value||!assignee.value||!start.value){error.value='请选择企业、账期、专员和生效时间';return}
 if(month.value>(options.value?.server_time.slice(0,7).replace('-','')??'')){error.value='请选择当月或历史账期';return}
 if(end.value&&end.value<=start.value){error.value='结束时间须晚于生效时间';return}
 step.value=2
}
async function submit(){
 if(saving.value)return
 saving.value=true;error.value=''
 try{
  await request('/api/admin/enterprise-bill-assignments',{method:'POST',body:JSON.stringify({enterprise_id:enterprise.value,period_month:month.value,account_id:assignee.value,start:start.value,end:end.value||null,request_id:requestId.value})})
  enterprise.value='';assignee.value='';end.value='';start.value='';step.value=1;requestId.value=crypto.randomUUID();ElMessage.success('分派已保存');await load()
 }catch(e){error.value=e instanceof Error?e.message:'分派未保存'}finally{saving.value=false}
}
onMounted(()=>load())
</script>
<template><div class="bill-assign" v-loading="busy"><header><h1>企业月结分派</h1><el-button :disabled="busy||saving" @click="load(records?.page??1)">刷新</el-button></header><el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
<section class="panel assign-panel" v-if="options"><h2>{{step===1?'新增分派':'核对分派'}}</h2><form v-if="step===1" @submit.prevent="next"><div class="assign-grid"><div><label>企业</label><el-select v-model="enterprise" aria-label="分派企业" placeholder="选择企业" filterable :disabled="saving"><el-option v-for="e in options.enterprises" :key="e.enterprise_id" :value="e.enterprise_id" :label="e.enterprise_name"/></el-select></div><div><label>账期</label><el-date-picker v-model="month" aria-label="分派账期" type="month" :disabled-date="disabledMonth" format="YYYY年MM月" value-format="YYYYMM" :editable="false" :disabled="saving"/></div><div><label>办理专员</label><el-select v-model="assignee" aria-label="办理专员" placeholder="选择办理专员" :disabled="saving"><el-option v-for="s in options.staff" :key="s.account_id" :value="s.account_id" :label="s.staff_name"/></el-select></div><div><label>生效时间</label><el-date-picker v-model="start" aria-label="分派生效时间" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" :editable="false" :disabled="saving"/></div><div><label>结束时间（选填）</label><el-date-picker v-model="end" aria-label="分派结束时间" placeholder="选择结束时间" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" :editable="false" :disabled="saving"/></div></div><footer><span>专员只办理获派企业的指定账期。</span><el-button type="primary" native-type="submit" :disabled="!options.enabled">下一步</el-button></footer></form>
<template v-else><dl><dt>企业</dt><dd>{{options.enterprises.find(e=>e.enterprise_id===enterprise)?.enterprise_name}}</dd><dt>账期</dt><dd>{{month.slice(0,4)}}年{{month.slice(4)}}月</dd><dt>专员</dt><dd>{{options.staff.find(s=>s.account_id===assignee)?.staff_name}}</dd><dt>生效时间</dt><dd>{{start.replace('T',' ')}}</dd><dt>结束时间</dt><dd>{{end?end.replace('T',' '):'未设置'}}</dd></dl><footer><el-button :disabled="saving" @click="step=1">上一步</el-button><el-button type="primary" :loading="saving" @click="submit">确认分派</el-button></footer></template></section>
<section class="panel assign-panel" v-if="records"><h2>分派记录</h2><el-table :data="records.items" stripe empty-text="暂无企业月结分派"><el-table-column prop="enterprise_name" label="企业" min-width="200"/><el-table-column label="账期" width="140"><template #default="{row}">{{row.period_month.slice(0,4)}}年{{row.period_month.slice(4)}}月</template></el-table-column><el-table-column prop="staff_name" label="专员" width="120"/><el-table-column label="生效时间" min-width="180"><template #default="{row}">{{displayCell(row.start,'')}}</template></el-table-column><el-table-column label="结束时间" min-width="180"><template #default="{row}">{{displayCell(row.end,'')}}</template></el-table-column><el-table-column label="状态" width="100"><template #default="{row}"><el-tag :type="row.state==='ACTIVE'?'success':'info'">{{names[row.state]??'待核实'}}</el-tag></template></el-table-column></el-table><el-pagination v-if="records.total>20" :current-page="records.page" :page-size="20" :total="records.total" layout="prev,pager,next" @current-change="load"/></section></div></template>
<style scoped>.bill-assign{display:grid;gap:22px;min-width:0}.bill-assign>header{display:flex;justify-content:space-between;align-items:center}.bill-assign h1{font-size:28px;margin:0}.assign-panel{border:1px solid #adc4ce;background:#fff;min-width:0}.assign-panel :deep(.el-button--primary){--el-button-bg-color:#147d70;--el-button-border-color:#147d70;--el-button-hover-bg-color:#0b6c60;--el-button-hover-border-color:#0b6c60}.assign-panel h2{font-size:20px;margin:0 0 24px}.assign-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:22px}.assign-grid>div{display:grid;gap:10px;min-width:0;font-size:14px}.assign-panel :deep(.el-select),.assign-panel :deep(.el-date-editor){width:100%}.assign-panel :deep(.el-input__wrapper),.assign-panel :deep(.el-select__wrapper){background:#eaf2f8;box-shadow:0 0 0 1px #92aeba inset;min-height:40px}.assign-panel :deep(th.el-table__cell){background:#e0edf6;color:#335666}footer{border-top:1px solid #c3d5e2;display:flex;justify-content:flex-end;align-items:center;gap:14px;padding-top:20px;margin-top:25px}footer span{color:#526b78;font-size:13px;margin-right:auto}dl{display:grid;grid-template-columns:120px 1fr;gap:18px;font-size:14px}dt{color:#526b78}dd{margin:0}.el-pagination{margin-top:24px;justify-content:flex-end}@media(max-width:700px){.assign-grid{grid-template-columns:1fr}.assign-panel{padding:20px}}</style>
