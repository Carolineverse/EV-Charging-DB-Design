<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { request } from '../api'
import { displayCell } from '../status'
type Row={case_assignment_id:string;case_type:string;order_id:string;account_id:string;staff_name:string;start:string;end:string|null}
const data=ref<{items:Row[];total:number;page:number}>({items:[],total:0,page:1})
const staff=ref<{account_id:string;staff_name:string}[]>([])
const d=new Date();d.setMinutes(d.getMinutes()-d.getTimezoneOffset())
const form=reactive({case_type:'ORDER_EXCEPTION',order_id:'',account_id:'',start:d.toISOString().slice(0,16),end:''})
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
 <div v-loading="busy" class="service-page">
  <el-button type="primary" @click="$router.push('/admin/settlement-assignments')">结算生成分派</el-button>
  <div class="panel-heading"><div><p class="eyebrow">SERVICE OPERATIONS</p><h1>业务事项分派</h1><p class="muted">将每笔订单的异常处理与余额退款分别交给指定客服。</p></div><el-button :disabled="busy" @click="refresh(data.page)">刷新</el-button></div>
  <el-alert v-if="error" :title="error" type="error" :closable="false"/><el-alert v-if="success" :title="success" type="success" :closable="false"/>
  <section class="panel section"><h2>新增分派</h2><form class="assignment-form" @submit.prevent="submit">
   <label>事项类型<el-select v-model="form.case_type"><el-option label="订单异常处理" value="ORDER_EXCEPTION"/><el-option label="余额退款" value="REFUND"/></el-select></label>
   <label>订单号<el-input v-model="form.order_id" placeholder="输入完整订单号" maxlength="19"/></label>
   <label>处理客服<el-select v-model="form.account_id" placeholder="选择客服" filterable><el-option v-for="s in staff" :key="s.account_id" :value="s.account_id" :label="s.staff_name"/></el-select></label>
   <label>生效时间<input v-model="form.start" type="datetime-local" required/></label>
   <label>结束时间（选填）<input v-model="form.end" type="datetime-local"/></label>
   <el-button type="primary" native-type="submit" :disabled="busy">确认分派</el-button>
  </form><p class="muted">按服务器本地时间生效。结束时间留空表示长期有效，同一事项不可重复分派给时间重叠的处理人。历史分派记录保留。</p></section>
  <section class="panel section"><h2>分派记录</h2><el-table :data="data.items" empty-text="暂无订单异常或退款分派"><el-table-column prop="order_id" label="订单号"/><el-table-column label="事项类型" min-width="150"><template #default="{row}">{{ label(row.case_type) }}</template></el-table-column><el-table-column prop="staff_name" label="客服"/><el-table-column label="生效时间" min-width="175"><template #default="{row}">{{ displayCell(row.start,'start_time') }}</template></el-table-column><el-table-column label="结束时间" min-width="175"><template #default="{row}">{{ row.end?displayCell(row.end,'end_time'):'长期有效' }}</template></el-table-column></el-table><el-pagination v-if="data.total" layout="total,prev,pager,next" :total="data.total" :current-page="data.page" :page-size="20" @current-change="refresh"/></section>
 </div>
</template>
<style scoped>
.service-page{max-width:1250px;margin:auto}.section{padding:28px;margin-top:24px}.section h2{font-size:19px;margin-top:0}.assignment-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}.assignment-form label{display:grid;gap:10px}.assignment-form input{font:inherit;border:1px solid #dce3e7;border-radius:5px;padding:8px 12px;min-width:0}.assignment-form>.el-button{align-self:end;justify-self:start}.muted{line-height:1.8}@media(max-width:700px){.assignment-form{grid-template-columns:1fr}.section{padding:18px}}
</style>
