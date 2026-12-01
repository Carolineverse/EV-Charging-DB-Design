<script setup lang="ts">
import {computed,onMounted,ref} from 'vue'
import {ElMessageBox} from 'element-plus'
import {request} from '../api'
import {useAuthStore} from '../stores/auth'
import {displayCell} from '../status'
const auth=useAuthStore(),enterprise=computed(()=>auth.user?.role_code==='R05')
const endpoint=computed(()=>enterprise.value?'/api/enterprise/fleet-invitations':'/api/me/fleet-invitations')
type Row=Record<string,string|null>
const data=ref<{items:Row[];total:number;page:number}>({items:[],total:0,page:1}),username=ref(''),busy=ref(false),error=ref(''),success=ref('')
let priorName='',requestId=crypto.randomUUID()
const states:Record<string,string>={PENDING:'待回应',ACCEPTED:'已同意',DECLINED:'已拒绝',CANCELLED:'已撤销',EXPIRED:'已过期'}
async function load(page=1){data.value=await request(`${endpoint.value}?page=${page}`)}
async function refresh(page=1){busy.value=true;error.value='';try{await load(page)}catch(e){error.value=e instanceof Error?e.message:'读取失败'}finally{busy.value=false}}
async function send(){
 if(busy.value)return
 const name=username.value.trim();if(!/^[A-Za-z0-9_-]{1,50}$/.test(name)){error.value='请输入准确的平台车主用户名';return}
 try{await ElMessageBox.confirm(`向账号 ${name} 发送7天有效的车队邀请。司机本人同意后才加入车队。`,'确认发送邀请',{confirmButtonText:'发送',cancelButtonText:'取消'})}catch{return}
 if(priorName!==name){requestId=crypto.randomUUID();priorName=name}
 busy.value=true;error.value='';success.value=''
 try{await request(endpoint.value,{method:'POST',body:JSON.stringify({username:name,request_id:requestId})});success.value='邀请已保存，请司机登录车主端查看';await load()}catch(e){error.value=e instanceof Error?e.message:'发送失败'}finally{busy.value=false}
}
async function act(row:Row,decision:string){
 if(busy.value)return
 const label=decision==='CANCELLED'?'撤销':decision==='ACCEPTED'?'同意加入':'拒绝'
 try{await ElMessageBox.confirm(decision==='ACCEPTED'?`确认加入 ${row.enterprise_name}？加入后企业可按车队关系管理你的成员编号、用车绑定和额度；已有有效车队关系时不能加入另一车队。`:`确认${label}这条邀请？处理后保留邀请记录。`,label,{confirmButtonText:'确认',cancelButtonText:'取消'})}catch{return}
 busy.value=true;error.value='';success.value=''
 try{await request(`${endpoint.value}/${row.invitation_id}/${enterprise.value?'cancel':'respond'}`,{method:'POST',...(enterprise.value?{}:{body:JSON.stringify({decision})})});success.value='处理已保存';await load(data.value.page)}catch(e){error.value=e instanceof Error?e.message:'处理失败'}finally{busy.value=false}
}
onMounted(()=>refresh())
</script>
<template><div v-loading="busy" class="invitation-page"><div class="panel-heading"><div><p class="eyebrow">FLEET INVITATIONS</p><h1>{{ enterprise?'成员邀请':'我的车队邀请' }}</h1><p class="muted">{{ enterprise?auth.user?.display_name:'仅显示发送给本人账号的邀请。' }}</p></div><el-button :disabled="busy" @click="refresh(data.page)">刷新</el-button></div><el-alert v-if="error" :title="error" type="error" :closable="false"/><el-alert v-if="success" :title="success" type="success" :closable="false"/>
<section v-if="enterprise" class="panel section"><h2>邀请司机加入</h2><form @submit.prevent="send"><label>车主平台用户名<el-input v-model="username" maxlength="50" placeholder="输入准确用户名，不是姓名或手机号"/></label><el-button native-type="submit" type="primary" :disabled="busy">发送邀请</el-button></form><p class="muted">邀请7天有效，司机登录后自行同意或拒绝。这里不提供全平台车主搜索。</p></section>
<section class="panel section"><h2>{{ enterprise?'已发送邀请':'收到的邀请' }}</h2><el-table :data="data.items" empty-text="暂无邀请"><el-table-column :prop="enterprise?'username':'enterprise_name'" :label="enterprise?'受邀账号':'邀请企业'" min-width="180"/><el-table-column label="发送时间" min-width="175"><template #default="{row}">{{ displayCell(row.created_at,'created_at') }}</template></el-table-column><el-table-column label="有效期至" min-width="175"><template #default="{row}">{{ displayCell(row.expires_at,'expires_at') }}</template></el-table-column><el-table-column label="状态" width="100"><template #default="{row}">{{ states[row.status] }}</template></el-table-column><el-table-column label="操作" width="180"><template #default="{row}"><template v-if="row.status==='PENDING'"><el-button v-if="enterprise" link type="danger" :disabled="busy" @click="act(row,'CANCELLED')">撤销邀请</el-button><template v-else><el-button v-if="auth.hasPermission('FLEET_INVITATION_RESPOND')" link type="primary" :disabled="busy" @click="act(row,'ACCEPTED')">同意加入</el-button><el-button v-if="auth.hasPermission('FLEET_INVITATION_RESPOND')" link type="danger" :disabled="busy" @click="act(row,'DECLINED')">拒绝</el-button></template></template></template></el-table-column></el-table><el-pagination v-if="data.total" layout="total,prev,pager,next" :total="data.total" :current-page="data.page" :page-size="20" @current-change="refresh"/></section></div></template>
<style scoped>.invitation-page{max-width:1250px;margin:auto}.section{margin-top:24px;padding:28px}.section h2{font-size:19px}.section form{display:flex;align-items:end;gap:20px}.section label{display:grid;gap:10px;flex:1}.muted{line-height:1.8}@media(max-width:700px){.section form{display:grid}.section{padding:18px}.panel-heading{flex-wrap:wrap}}</style>
