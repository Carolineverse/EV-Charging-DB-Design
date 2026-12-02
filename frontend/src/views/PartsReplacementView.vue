<script setup lang="ts">
import {onMounted,ref} from 'vue'
import {request} from '../api'
type Row={work_order_id:string;work_order_status:string;pile_id:string;gun_id:string|null;station_name:string;submission_id?:string;line_number?:number;part_name?:string;specification?:string;quantity?:number;replacement_reason?:string;replaced_at?:string;submitted_at:string|null;parts_replaced?:string}
const kind=ref<'STRUCTURED'|'LEGACY'>('STRUCTURED'),rows=ref<Row[]>([]),page=ref(1),total=ref(0),busy=ref(false),error=ref(''),order=ref(''),storageReady=ref(true)
const labels:Record<string,string>={PENDING_ACCEPT:'待接单',PENDING_ARRIVAL:'待到场',PROCESSING:'维修中',PENDING_REVIEW:'待复核',COMPLETED:'已完成',TERMINATED:'已终止'}
const time=(value:string|null|undefined)=>value?value.replace('T',' ').split('.')[0]:'—'
let sequence=0
async function load(p=1){
  if(order.value&&!/^[1-9]\d{0,18}$/.test(order.value.trim())){error.value='请输入有效工单编号';return}
  const ticket=++sequence;busy.value=true;error.value=''
  const query=new URLSearchParams({kind:kind.value,page:String(p)})
  if(order.value.trim())query.set('work_order_id',order.value.trim())
  try{
    const result=await request<{items:Row[];total:number;page:number;storage_ready:boolean}>(`/api/engineer/parts-replacements?${query}`)
    if(ticket!==sequence)return
    rows.value=result.items;total.value=result.total;page.value=result.page;storageReady.value=result.storage_ready
  }catch(e){if(ticket===sequence){rows.value=[];total.value=0;error.value=e instanceof Error?e.message:'读取失败'}}
  finally{if(ticket===sequence)busy.value=false}
}
function switchKind(value:'STRUCTURED'|'LEGACY'){kind.value=value;rows.value=[];total.value=0;load()}
onMounted(()=>load())
</script>
<template>
  <div class="parts-page">
    <header class="plan-header"><h1>备件更换记录</h1><el-button :disabled="busy" @click="load(page)">刷新</el-button></header>
    <nav class="record-tabs" aria-label="备件记录类型"><button type="button" :class="{active:kind==='STRUCTURED'}" :aria-pressed="kind==='STRUCTURED'" @click="switchKind('STRUCTURED')">结构化明细</button><button type="button" :class="{active:kind==='LEGACY'}" :aria-pressed="kind==='LEGACY'" @click="switchKind('LEGACY')">旧文字记录</button></nav>
    <section class="panel">
      <form class="record-filter" @submit.prevent="load()"><label for="parts-order">工单编号</label><el-input id="parts-order" v-model="order" clearable placeholder="输入工单编号" maxlength="19"/><el-button type="primary" native-type="submit" :disabled="busy">查询</el-button></form>
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
      <el-alert v-else-if="kind==='STRUCTURED'&&!storageReady" title="明细记录暂不可用，可查看旧文字记录" type="info" :closable="false"/>
      <el-table :data="rows" v-loading="busy" :empty-text="error?'记录暂不可用':kind==='STRUCTURED'?'暂无当前提交的备件明细':'暂无旧文字记录'" stripe>
        <el-table-column label="工单" width="110"><template #default="{row}"><RouterLink :to="`/engineer/workorders/${row.work_order_id}`" class="record-link">#{{row.work_order_id}}</RouterLink></template></el-table-column>
        <el-table-column prop="station_name" label="场站" min-width="160" show-overflow-tooltip/>
        <el-table-column prop="pile_id" label="设备" min-width="150" show-overflow-tooltip/>
        <template v-if="kind==='STRUCTURED'">
          <el-table-column prop="part_name" label="备件名称" min-width="130"/>
          <el-table-column prop="specification" label="规格型号" min-width="140"/>
          <el-table-column prop="quantity" label="数量" width="80" align="right"/>
          <el-table-column label="更换时间" min-width="180"><template #default="{row}">{{time(row.replaced_at)}}</template></el-table-column>
          <el-table-column prop="replacement_reason" label="更换原因" min-width="180" show-overflow-tooltip/>
        </template>
        <template v-else><el-table-column prop="parts_replaced" label="原始备件记录" min-width="260"/><el-table-column label="提交时间" min-width="180"><template #default="{row}">{{time(row.submitted_at)}}</template></el-table-column></template>
        <el-table-column label="工单状态" width="120"><template #default="{row}"><el-tag :type="row.work_order_status==='COMPLETED'?'success':row.work_order_status==='PENDING_REVIEW'?'warning':'info'">{{labels[row.work_order_status]||'待核实'}}</el-tag></template></el-table-column>
      </el-table>
      <footer><span>{{kind==='STRUCTURED'?'仅列当前提交；历次材料在工单详情查看。':'保留原文，不换算备件数量。'}}</span><el-pagination v-if="total>20" :current-page="page" :total="total" :page-size="20" layout="prev,pager,next" @current-change="load"/></footer>
    </section>
  </div>
</template>
<style scoped>
.parts-page{display:grid;gap:20px;min-width:0}.plan-header{display:flex;justify-content:space-between;align-items:center;gap:20px}.plan-header h1{font-size:28px;margin:0}.parts-page .panel{min-width:0;border:1px solid #b9cdd2;background:#fff;border-radius:12px;box-shadow:0 3px 12px #23454f0a}.record-tabs{display:flex;gap:12px;padding:12px;background:#e3ecee;border:1px solid #b9cdd2;border-radius:12px}.record-tabs button{flex:1;padding:14px 18px;border:1px solid #becfd4;border-radius:9px;background:#fff;font:inherit;font-size:14px;color:#405b65;cursor:pointer}.record-tabs button.active{background:#d8eee5;border-color:#147d70;color:#0b5f50;font-weight:600}.record-tabs button:focus-visible{outline:2px solid #147d70;outline-offset:3px}.record-filter{display:flex;align-items:center;gap:14px;padding-bottom:20px;margin-bottom:20px;border-bottom:1px solid #dce5e9}.record-filter label{font-size:14px;color:#223d48;white-space:nowrap}.record-filter .el-input{max-width:280px}.parts-page :deep(.el-input__wrapper){min-height:44px;background:#f7fafc;box-shadow:0 0 0 1px #95aab7 inset;border-radius:8px}.parts-page :deep(.el-input__wrapper.is-focus){box-shadow:0 0 0 2px #147d70 inset}.parts-page :deep(th.el-table__cell){background:#eaf1f5;color:#284654;height:48px}.record-link{color:#147d70;text-decoration:none;font-weight:600}.record-link:hover{text-decoration:underline}footer{display:flex;justify-content:space-between;align-items:center;gap:16px;margin-top:20px;padding-top:18px;border-top:1px solid #dce5e9;font-size:12px;color:#61727b}.el-alert{margin-bottom:16px}@media(max-width:650px){.record-filter{flex-wrap:wrap}.record-filter .el-input{max-width:none;flex:1;min-width:150px}.record-filter .el-button{margin-left:auto}footer{flex-wrap:wrap}.record-tabs button{padding:12px 8px}}
</style>
