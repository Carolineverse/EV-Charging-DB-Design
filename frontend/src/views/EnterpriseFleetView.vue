<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { request } from '../api'
import { displayCell } from '../status'
import { useAuthStore } from '../stores/auth'
const auth=useAuthStore()
const props=defineProps<{kind:'members'|'bindings'|'quotas'}>()
type Row=Record<string,string|number|null>
type Page={items:Row[];total:number;page:number}
const data=ref<Page>({items:[],total:0,page:1})
const options=ref<{cards:Row[];vehicles:Row[];members:Row[];minimum_month?:string}>({cards:[],vehicles:[],members:[]})
const endpoint=computed(()=>`/api/enterprise/${({members:'fleet-members',bindings:'vehicle-bindings',quotas:'quotas'})[props.kind]}`)
const title=computed(()=>({members:'车队成员管理',bindings:'车辆绑定',quotas:'月度用车额度'})[props.kind])
const busy=ref(false),error=ref(''),success=ref('')
const month=new Date();month.setMinutes(month.getMinutes()-month.getTimezoneOffset())
const minimumMonth=ref(month.toISOString().slice(0,7))
const form=reactive({enterprise_card_id:'',vehicle_id:'',fleet_member_id:'',quota_month:month.toISOString().slice(0,7),quota_amount:''})
let requestId=crypto.randomUUID(),version=0
watch(()=>JSON.stringify(form),()=>{requestId=crypto.randomUUID()},{flush:'sync'})
const states:Record<string,string>={ACTIVE:'有效',LEFT:'已退队',PLANNED:'尚未生效',ENDED:'已结束'}
const money=(v:unknown)=>Number(v??0).toFixed(2)
const cell=(v:unknown,k:string)=>displayCell(v,k)
async function load(page=1){
 const v=++version,path=endpoint.value,kind=props.kind
 const rows=await request<Page>(`${path}?page=${page}`)
 const opts=kind==='members'?null:await request<Partial<typeof options.value>>(`${path}/options`)
 if(v!==version)return
 data.value=rows;options.value={cards:[],vehicles:[],members:[],...opts}
 if(opts?.minimum_month){minimumMonth.value=opts.minimum_month;if(form.quota_month<minimumMonth.value)form.quota_month=minimumMonth.value}
 if(!options.value.members.some(m=>m.fleet_member_id===form.fleet_member_id))form.fleet_member_id=''
}
async function refresh(page=1){if(busy.value)return;busy.value=true;error.value='';try{await load(page)}catch(e){error.value=e instanceof Error?e.message:'读取失败'}finally{busy.value=false}}
const amountValid=(v:string)=>/^\d+(\.\d{1,2})?$/.test(v)&&Number(v)>=0&&Number(v)<=9999999999.99
async function create(){
 if(busy.value)return
 if(props.kind==='quotas'&&form.quota_month<minimumMonth.value){error.value='只能设置当月及未来月份额度';return}
 if(!options.value.members.some(m=>m.fleet_member_id===form.fleet_member_id)){error.value='请选择当前企业的有效车队成员';return}
 if(!form.fleet_member_id||(props.kind==='bindings'&&(!form.enterprise_card_id||!form.vehicle_id))||(props.kind==='quotas'&&(!form.quota_month||!amountValid(form.quota_amount)))){error.value='请完整填写资料，金额须非负且最多两位小数';return}
 const kind=props.kind,path=endpoint.value,body=kind==='bindings'?{request_id:requestId,enterprise_card_id:form.enterprise_card_id,vehicle_id:form.vehicle_id,fleet_member_id:form.fleet_member_id}:{request_id:requestId,fleet_member_id:form.fleet_member_id,quota_month:form.quota_month+'-01',quota_amount:form.quota_amount}
 const name=options.value.members.find(x=>x.fleet_member_id===form.fleet_member_id)?.member_name||form.fleet_member_id
 try{await ElMessageBox.confirm(kind==='bindings'?`将车辆 ${form.vehicle_id}、企业卡 ${form.enterprise_card_id} 交由 ${name} 使用，确认后立即生效。`:`为 ${name} 设置 ${form.quota_month} 月额度 ¥${money(form.quota_amount)}。同一成员每月只能有一条额度记录。`,kind==='bindings'?'确认绑定车辆':'确认新建额度',{confirmButtonText:'确认保存',cancelButtonText:'取消'})}catch{return}
 if(kind!==props.kind)return
 busy.value=true;error.value='';success.value=''
 try{const r=await request<{is_idempotent:boolean}>(path,{method:'POST',body:JSON.stringify(body)});success.value=r.is_idempotent?'该请求已保存，未重复新增':kind==='bindings'?'车辆绑定已生效':'月度额度已保存';await load(data.value.page)}catch(e){error.value=e instanceof Error?e.message:'保存失败'}finally{busy.value=false}
}
// Retain the operation key after a failed/ambiguous response, until facts change.
const pending=new Map<string,{facts:string;id:string}>()
function keyFor(action:string,facts:unknown){const value=JSON.stringify(facts);const prior=pending.get(action);if(prior?.facts===value)return prior.id;const id=crypto.randomUUID();pending.set(action,{facts:value,id});return id}
async function mutate(row:Row,action:'profile'|'leave'|'end'|'adjust'){
 if(busy.value)return
 const kind=props.kind,path=endpoint.value
 const id=String(row.fleet_member_id),binding=String(row.binding_id),quota=String(row.enterprise_quota_id)
 let message='',body:Record<string,unknown>={},suffix=''
 try{
  if(action==='profile'){
   const r=await ElMessageBox.prompt('只修改本企业内部成员编号；车主身份和历史记录保留。留空可清除编号。','编辑成员编号',{inputValue:String(row.member_no||''),inputPattern:/^[A-Za-z0-9_-]{0,30}$/,inputErrorMessage:'最多30个字母、数字、下划线或短横线',confirmButtonText:'保存',cancelButtonText:'取消'})
   body={member_no:r.value||'',expected_member_no:row.member_no};suffix=`/${id}/profile`
  }else if(action==='adjust'){
   const r=await ElMessageBox.prompt(`当前额度 ¥${money(row.quota_amount)}；已结清 ¥${money(row.settled_amount)}，已有预占 ¥${money(row.reserved_amount)}。新额度不能低于两者之和。`,'调整月额度',{inputValue:String(row.quota_amount),inputValidator:(v:string)=>amountValid(v)||'请输入非负金额，最多两位小数',confirmButtonText:'确认调整',cancelButtonText:'取消'})
   body={quota_amount:r.value,expected_amount:String(row.quota_amount),expected_updated_at:row.updated_at};suffix=`/${quota}/adjust`
  }else{
   message=action==='end'?`解除车辆 ${row.vehicle_id} 与企业卡 ${row.card_no}、成员 ${row.member_name} 的当前绑定。存在未完成订单时无法解绑，历史记录保留。`:`将 ${row.member_name} 办理退队。有未完成订单或未解除的绑定时无法办理，过去的订单和账单保留。`
   await ElMessageBox.confirm(message,action==='end'?'确认解绑':'确认成员退队',{confirmButtonText:'确认',cancelButtonText:'取消',type:'warning'})
   suffix=action==='end'?`/${binding}/end`:`/${id}/leave`
  }
 }catch{return}
 if(kind!==props.kind)return
 body.request_id=keyFor(path+suffix,body)
 busy.value=true;error.value='';success.value=''
 try{const r=await request<{is_idempotent:boolean}>(path+suffix,{method:'POST',body:JSON.stringify(body)});success.value=r.is_idempotent?'该请求已处理，未重复写入':'操作已完成';await load(data.value.page)}catch(e){error.value=e instanceof Error?e.message:'操作失败'}finally{busy.value=false}
}
watch(()=>props.kind,()=>{busy.value=false;success.value='';error.value='';data.value={items:[],total:0,page:1};Object.assign(form,{enterprise_card_id:'',vehicle_id:'',fleet_member_id:'',quota_month:month.toISOString().slice(0,7),quota_amount:''});refresh()})
onMounted(()=>refresh())
</script>
<template>
 <div v-loading="busy" class="fleet-page">
  <div class="panel-heading"><div><p class="eyebrow">FLEET OPERATIONS</p><h1>{{ title }}</h1><p class="enterprise-name">{{ auth.user?.display_name }}</p><p class="muted">{{ kind==='members'?'管理本企业成员资料与退队记录。':kind==='bindings'?'明确车辆、企业卡和用车人的使用关系。':'按成员和月份设置额度，核对已结清与预占金额。' }}</p></div><el-button :disabled="busy" @click="refresh(data.page)">刷新</el-button></div>
  <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/><el-alert v-if="success" :title="success" type="success" :closable="false" show-icon/>
  <el-alert v-if="kind==='members'" title="新增成员请进入“成员邀请”，由司机本人确认加入；已有成员资料与退队在此管理。" type="info" :closable="false"/>
  <section v-if="kind!=='members'" class="panel section"><h2>{{ kind==='bindings'?'新增车辆绑定':'新建月度额度' }}</h2><form class="fleet-form" @submit.prevent="create">
   <label v-if="kind==='bindings'">企业卡<el-select v-model="form.enterprise_card_id" placeholder="选择本企业卡" filterable><el-option v-for="c in options.cards" :key="String(c.enterprise_card_id)" :value="String(c.enterprise_card_id)" :label="`${c.card_no} · ${c.enterprise_card_id}`"/></el-select></label>
   <label v-if="kind==='bindings'">车辆<el-select v-model="form.vehicle_id" placeholder="选择本企业车辆" filterable><el-option v-for="v in options.vehicles" :key="String(v.vehicle_id)" :value="String(v.vehicle_id)" :label="`${v.vehicle_model} · ${v.vehicle_id}`"/></el-select></label>
   <label>用车成员<el-select v-model="form.fleet_member_id" placeholder="选择有效成员" filterable><el-option v-for="m in options.members" :key="String(m.fleet_member_id)" :value="String(m.fleet_member_id)" :label="`${m.member_name} · ${m.member_no||m.fleet_member_id}`"/></el-select></label>
   <label v-if="kind==='quotas'">额度月份<input v-model="form.quota_month" type="month" :min="minimumMonth" required/></label><label v-if="kind==='quotas'">额度 / 元<el-input v-model="form.quota_amount" placeholder="0.00" maxlength="13"/></label>
   <el-button native-type="submit" type="primary" :disabled="busy">{{ kind==='bindings'?'确认绑定':'保存额度' }}</el-button>
  </form><p class="muted">{{ kind==='bindings'?'绑定立即生效，卡片和车辆已有有效或未来绑定时不能重复绑定。车辆以内部编号及车型识别。':'仅可设置当月及未来月份。同一成员同一月份已有额度时，请在下方调整。' }}</p></section>
  <section class="panel section"><h2>{{ kind==='members'?'成员及退队记录':kind==='bindings'?'绑定历史':'额度记录' }}</h2>
   <el-table :data="data.items" empty-text="本企业暂无相关记录">
    <el-table-column v-if="kind==='bindings'" label="企业卡" prop="card_no" min-width="100"/>
    <el-table-column v-if="kind==='bindings'" label="车辆" min-width="180"><template #default="{row}">{{ row.vehicle_model }}<br/><span class="muted">{{ row.vehicle_id }}</span></template></el-table-column>
    <el-table-column label="成员" min-width="140"><template #default="{row}">{{ row.member_name }}<br/><span class="muted">{{ row.member_no||row.fleet_member_id }}</span></template></el-table-column>
    <el-table-column v-if="kind==='members'" label="加入时间" min-width="175"><template #default="{row}">{{ cell(row.joined_at,'joined_at') }}</template></el-table-column>
    <el-table-column v-if="kind==='members'" label="退队时间" min-width="175"><template #default="{row}">{{ cell(row.left_at,'left_at') }}</template></el-table-column>
    <el-table-column v-if="kind==='members'" label="未结束绑定" prop="binding_count" min-width="110"/>
    <el-table-column v-if="kind==='bindings'" label="生效时间" min-width="175"><template #default="{row}">{{ cell(row.effective_start_at,'start_time') }}</template></el-table-column>
    <el-table-column v-if="kind==='bindings'" label="结束时间" min-width="175"><template #default="{row}">{{ row.effective_end_at?cell(row.effective_end_at,'end_time'):'长期有效' }}</template></el-table-column>
    <el-table-column v-if="kind==='quotas'" label="月份" min-width="100"><template #default="{row}">{{ String(row.quota_month).slice(0,7) }}</template></el-table-column>
    <el-table-column v-if="kind==='quotas'" label="额度 / 元" min-width="120"><template #default="{row}">{{ money(row.quota_amount) }}</template></el-table-column>
    <el-table-column v-if="kind==='quotas'" label="已结清 / 元" min-width="120"><template #default="{row}">{{ money(row.settled_amount) }}</template></el-table-column>
    <el-table-column v-if="kind==='quotas'" label="已有预占 / 元" min-width="130"><template #default="{row}">{{ money(row.reserved_amount) }}</template></el-table-column>
    <el-table-column label="状态" min-width="95"><template #default="{row}">{{ kind==='quotas'?(row.editable?'可调整':'只读'):states[row.state]||row.state }}</template></el-table-column>
    <el-table-column label="操作" :width="kind==='members'?170:110"><template #default="{row}">
     <template v-if="kind==='members'&&row.state==='ACTIVE'&&!row.left_at"><el-button link type="primary" :disabled="busy" @click="mutate(row,'profile')">编辑编号</el-button><el-button link type="danger" :disabled="busy" @click="mutate(row,'leave')">退队</el-button></template>
     <el-button v-if="kind==='bindings'&&row.state==='ACTIVE'" link type="danger" :disabled="busy" @click="mutate(row,'end')">解绑</el-button>
     <el-button v-if="kind==='quotas'&&row.editable" link type="primary" :disabled="busy" @click="mutate(row,'adjust')">调整额度</el-button>
    </template></el-table-column>
   </el-table><el-pagination v-if="data.total" layout="total,prev,pager,next" :total="data.total" :current-page="data.page" :page-size="20" @current-change="refresh"/>
   <p v-if="kind==='quotas'" class="muted">已结清金额取关联该额度的企业订单应付金额；预占金额取数据库现有记录。充电过程的实时额度控制尚未接通，这些数据不代表实时可用余额。历史月份只读。</p>
  </section>
 </div>
</template>
<style scoped>
.fleet-page{max-width:1350px;margin:auto}.section{padding:28px;margin-top:24px}.section h2{font-size:19px;margin-top:0}.fleet-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}.fleet-form label{display:grid;gap:10px}.fleet-form input{font:inherit;border:1px solid #dce3e7;border-radius:5px;padding:8px 12px;min-width:0}.fleet-form>.el-button{align-self:end;justify-self:start}.enterprise-name{color:#174d5a;font-size:14px;font-weight:600;margin:8px 0}.muted{line-height:1.8}.section span.muted{font-size:12px}:deep(.el-table__empty-text){width:auto;max-width:90%;line-height:1.8;padding:20px 0}@media(max-width:700px){.fleet-form{grid-template-columns:1fr}.section{padding:18px}.panel-heading{flex-wrap:wrap}}
</style>
