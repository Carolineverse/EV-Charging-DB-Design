<script setup lang="ts">
import {onMounted,ref,watch} from 'vue'
import {useRoute} from 'vue-router'
import {ElMessageBox,ElMessage} from 'element-plus'
import TariffPriceTable from '../components/TariffPriceTable.vue'
import type {Comparison} from '../tariffs'
import {request} from '../api'
import {feedbackTime} from '../feedback'
import '../feedback.css'
const route=useRoute()
type Item={request_id:string;station_name:string;start_date:string;end_date:string;submitted_by:string;submitted_at:string;state:string}
type Detail={request_id:string;snapshot:Comparison;state:string;submitted_by:string;submitted_at:string;opinion:string|null;decision:string|null;reviewed_by:string|null;reviewed_at:string|null;can_review:boolean;publication_check_enabled?:boolean}
const items=ref<Item[]>([]), detail=ref<Detail|null>(null),page=ref(1),total=ref(0),error=ref(''),opinion=ref(''),busy=ref(false)
const labels:Record<string,string>={PENDING:'待审核',APPROVED:'已通过 · 未发布',PUBLISHED:'已发布',REJECTED:'已驳回',STALE:'已失效，需重新提交'}
async function load(){
  error.value='';busy.value=true;opinion.value='';detail.value=null
  try{
    if(route.params.id)detail.value=await request<Detail>(`/api/admin/price-reviews/${route.params.id}`)
    else{const data=await request<{items:Item[];total:number}>(`/api/admin/price-reviews?page=${page.value}`);items.value=data.items;total.value=data.total}
  }catch(e){error.value=e instanceof Error?e.message:'加载失败'}finally{busy.value=false}
}
async function decide(decision:'APPROVED'|'REJECTED'){
  if(busy.value||!detail.value)return
  if(!opinion.value.trim()){ElMessage.warning('请填写审核意见');return}
  try{await ElMessageBox.confirm(decision==='APPROVED'?'确认通过这份提交快照？通过不会发布价格。':'确认驳回这份方案？','确认审核',{confirmButtonText:'确认',cancelButtonText:'取消'})}catch{return}
  busy.value=true;error.value=''
  try{await request(`/api/admin/price-reviews/${detail.value.request_id}/decision`,{method:'POST',body:JSON.stringify({decision,opinion:opinion.value})});await load();ElMessage.success('审核意见已记录')}
  catch(e){error.value=e instanceof Error?e.message:'审核失败，请刷新核对'}finally{busy.value=false}
}
onMounted(load);watch(()=>route.params.id,load)
</script>
<template>
  <div class="review-page feedback-page" v-loading="busy">
    <header class="page-intro"><h1>{{route.params.id?'价格审核详情':'价格调整审批'}}</h1><div><el-button :disabled="busy" @click="load">刷新</el-button> <router-link v-if="route.params.id" to="/admin/price-reviews">返回列表</router-link></div></header>
    <el-alert v-if="error" :title="error" type="error" :closable="false"/>
    <section v-if="!route.params.id" class="panel fb-panel"><el-table :data="items" empty-text="暂无价格审核申请">
      <el-table-column prop="station_name" label="场站" min-width="160"/>
      <el-table-column label="适用日期" min-width="200"><template #default="{row}">{{row.start_date}} — {{row.end_date}}</template></el-table-column>
      <el-table-column prop="submitted_by" label="提交人" min-width="130"/>
      <el-table-column label="状态" min-width="170"><template #default="{row}">{{labels[row.state]??'状态待核实'}}</template></el-table-column>
      <el-table-column label="操作" width="100" fixed="right"><template #default="{row}"><router-link :to="`/admin/price-reviews/${row.request_id}`">查看</router-link></template></el-table-column>
    </el-table><el-pagination v-if="total>20" v-model:current-page="page" :total="total" :page-size="20" layout="prev,pager,next" @current-change="load"/></section>
    <section v-if="detail" class="panel fb-panel">
      <div class="review-heading"><h2>{{detail.snapshot.station_name}}</h2><el-tag :type="detail.state==='PENDING'?'warning':'info'">{{labels[detail.state]??'状态待核实'}}</el-tag></div>
      <p class="muted">{{detail.snapshot.start_date}} — {{detail.snapshot.end_date}} · {{detail.submitted_by}} 提交</p>
      <p>调整原因：{{detail.snapshot.reason}}</p>
      <TariffPriceTable :value="detail.snapshot"/>
      <p v-if="detail.state==='STALE'" class="warning">草稿、原价或适用日期已变化，需要重新提交审核。</p>
      <section v-if="detail.decision" class="review-decision"><h3>历史审核意见 · {{detail.decision==='APPROVED'?'通过':'驳回'}}</h3><p>{{detail.reviewed_by}} · {{feedbackTime(detail.reviewed_at)}}</p><p>{{detail.opinion}}</p></section>
      <template v-if="detail.state==='PENDING' && detail.can_review"><label for="price-review-opinion">审核意见</label><el-input id="price-review-opinion" v-model="opinion" type="textarea" :rows="3" maxlength="1000" show-word-limit :disabled="busy" placeholder="填写通过或驳回的依据"/><div class="review-actions"><el-button :disabled="busy" @click="decide('REJECTED')">驳回</el-button><el-button type="primary" :disabled="busy" @click="decide('APPROVED')">通过审核</el-button></div></template>
      <p v-else-if="detail.state==='PENDING'" class="muted">请由另一位管理员审核，本人不能审核自己提交的方案。</p>
      <section v-if="detail.publication_check_enabled" class="publication-check"><router-link class="publication-entry" :to="`/admin/price-reviews/${detail.request_id}/publication`">{{detail.state==='PUBLISHED'?'查看发布结果':'核对发布安排'}} →</router-link></section>
    </section>
  </div>
</template>
<style scoped>.review-page{display:grid;gap:20px}.review-heading{display:flex;justify-content:space-between;gap:16px;align-items:center}.review-heading h2{margin:0}.review-page p{line-height:1.8;font-size:14px}.review-page .el-alert{margin-top:18px}.review-page label{display:block;margin:24px 0 10px}.review-actions{display:flex;justify-content:flex-end;gap:12px;margin-top:20px}.review-decision{padding:18px;margin-top:20px;background:#f3f7f8;border-radius:10px}.warning{color:#94641b}.publication-check{border-top:1px solid #dce5e9;margin-top:24px;padding-top:20px}.publication-entry{display:inline-flex;padding:12px 18px;border:1px solid #7faea2;border-radius:8px;background:#dcefe7;color:#086f62;font-weight:600}.review-page a{color:#086f62}.review-decision{border:1px solid #abc5d4;background:#e1edf6}</style>
