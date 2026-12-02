<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessageBox,ElSelect,ElOption,ElDatePicker,ElConfigProvider } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { request } from '../api'
import { displayCell } from '../status'
type Row={case_assignment_id:string;case_type:string;order_id:string;account_id:string;staff_name:string;start:string;end:string|null}
const data=ref<{items:Row[];total:number;page:number}>({items:[],total:0,page:1})
const staff=ref<{account_id:string;staff_name:string}[]>([])
const d=new Date();d.setMinutes(d.getMinutes()-d.getTimezoneOffset())
const form=reactive({case_type:'ORDER_EXCEPTION',order_id:'',account_id:'',start:d.toISOString().slice(0,19),end:''})
const busy=ref(false),error=ref(''),success=ref('')
const label=(type:string)=>type==='REFUND'?'余额退款':'订单异常处理'
async function load(page=1){data.value=await request(`/api/admin/service-assignments?page=${page}`);staff.value=(await request<{staff:typeof staff.value}>('/api/admin/service-assignments/options')).staff}
async function refresh(page=1){busy.value=true;error.value='';try{await load(page)}catch(e){error.value=e instanceof Error?e.message:'读取失败'}finally{busy.value=false}}
async function submit(){
 if(busy.value)return
 if(!/^[1-9]\d*$/.test(form.order_id)||!form.account_id||!form.start||(form.end&&form.end<=form.start)){error.value='请填写有效订单号、客服和生效时间，结束时间须晚于开始时间';return}
 try{await ElMessageBox.confirm(`订单 ${form.order_id} 的${label(form.case_type)}交由 ${staff.value.find(s=>s.account_id===form.account_id)?.staff_name} 处理。${form.case_type==='REFUND'?'获派客服将可将该单余额支付款退回原车主钱包。':'此分派不会授予退款权限。'}`,'确认事项分派',{confirmButtonText:'确认分派',cancelButtonText:'取消'})}catch{return}
 busy.value=true;error.value='';success.value=''
 try{const r=await request<{is_idempotent:boolean}>('/api/admin/service-assignments',{method:'POST',body:JSON.stringify({...form,end:form.end||null})});success.value=r.is_idempotent?'相同分派已存在，未重复保存':'分派已保存';await load()}catch(e){error.value=e instanceof Error?e.message:'保存失败'}finally{busy.value=false}
}
onMounted(()=>refresh())
</script>
<template>
 <el-config-provider :locale="zhCn">
 <div v-loading="busy" class="service-page">
  <header class="service-header"><h1>业务事项分派</h1><div><el-button :disabled="busy" @click="refresh(data.page)">刷新</el-button><el-button type="primary" plain :disabled="busy" @click="$router.push('/admin/settlement-assignments')">结算生成分派</el-button></div></header>
  <el-alert v-if="error" :title="error" type="error" :closable="false"/><el-alert v-if="success" :title="success" type="success" :closable="false"/>
  <section class="panel section"><h2>新增分派</h2><form class="assignment-form" @submit.prevent="submit"><fieldset :disabled="busy">
   <label>事项类型<el-select v-model="form.case_type" :disabled="busy"><el-option label="订单异常处理" value="ORDER_EXCEPTION"/><el-option label="余额退款" value="REFUND"/></el-select></label>
   <label>订单号<el-input :disabled="busy" v-model="form.order_id" placeholder="输入完整订单号" maxlength="19"/></label>
   <label>处理客服<el-select :disabled="busy" v-model="form.account_id" placeholder="选择客服" filterable><el-option v-for="s in staff" :key="s.account_id" :value="s.account_id" :label="s.staff_name"/></el-select></label>
   <label>生效时间<el-date-picker v-model="form.start" type="datetime" format="YYYY-MM-DD HH:mm" value-format="YYYY-MM-DDTHH:mm:ss" :editable="false" :clearable="false" :disabled="busy" placeholder="选择生效时间"/></label>
   <label>结束时间（选填）<el-date-picker v-model="form.end" type="datetime" format="YYYY-MM-DD HH:mm" value-format="YYYY-MM-DDTHH:mm:ss" :editable="false" :disabled="busy" placeholder="不设置结束时间"/></label>
   <div class="form-actions"><el-button type="primary" native-type="submit" :disabled="busy">确认分派</el-button></div>
  </fieldset></form></section>
  <section class="panel section"><h2>分派记录</h2><el-table :data="data.items" empty-text="暂无分派记录"><el-table-column prop="order_id" label="订单号"/><el-table-column label="事项类型" min-width="150"><template #default="{row}">{{ label(row.case_type) }}</template></el-table-column><el-table-column prop="staff_name" label="客服"/><el-table-column label="生效时间" min-width="175"><template #default="{row}">{{ displayCell(row.start,'start_time') }}</template></el-table-column><el-table-column label="结束时间" min-width="175"><template #default="{row}">{{ row.end?displayCell(row.end,'end_time'):'未设置' }}</template></el-table-column></el-table><el-pagination v-if="data.total>20" layout="prev,pager,next" :total="data.total" :current-page="data.page" :page-size="20" @current-change="refresh"/></section>
 </div>
 </el-config-provider>
</template>
<style scoped>
.service-page{display:grid;gap:22px;min-width:0}.service-page>*{min-width:0}.service-header{display:flex;justify-content:space-between;align-items:center;gap:20px}.service-header h1{font-size:28px;margin:0}.service-header>div{display:flex;gap:10px;flex-wrap:wrap}.service-header .el-button+.el-button{margin-left:0}.section{padding:26px;border:1px solid #9fb9c3;box-shadow:0 3px 12px #23454f0a}.section h2{font-size:19px;margin:0 0 22px}.assignment-form fieldset{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:24px;border:0;margin:0;padding:0;min-width:0}.assignment-form label{display:grid;gap:10px;font-size:14px;color:#29434f;min-width:0}.assignment-form :deep(.el-date-editor){width:100%}.assignment-form :deep(.el-input__wrapper),.assignment-form :deep(.el-select__wrapper){background:#e3eef5;box-shadow:0 0 0 1px #8baab7 inset;min-height:42px;border-radius:7px}.assignment-form :deep(.el-input__wrapper:hover),.assignment-form :deep(.el-select__wrapper:hover){box-shadow:0 0 0 1px #147d70 inset}.assignment-form :deep(.el-input__inner::placeholder),.assignment-form :deep(.el-select__placeholder.is-transparent){color:#5e7887}.form-actions{display:flex;align-items:flex-end;justify-content:flex-end}.service-page :deep(th.el-table__cell){background:#e4eef4;color:#365160}.service-page :deep(td.el-table__cell){border-bottom-color:#d5e0e5}@media(max-width:700px){.assignment-form fieldset{grid-template-columns:1fr}.section{padding:20px}.service-header{align-items:flex-start;flex-direction:column}}
</style>
