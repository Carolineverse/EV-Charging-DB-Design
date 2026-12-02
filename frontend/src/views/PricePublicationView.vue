<script setup lang="ts">
import {onMounted,ref,watch} from 'vue'
import {useRoute} from 'vue-router'
import {request} from '../api'
import type {Comparison} from '../tariffs'
import TariffPriceTable from '../components/TariffPriceTable.vue'
const route=useRoute()
type Detail={snapshot:Comparison;state:string;submitted_by:string;reviewed_by:string|null;opinion:string|null;publication_check_enabled?:boolean}
type Check={checks:{label:string;passed:boolean}[];issues:string[];conditions_met:boolean;checked_at:string;notice:string}
const detail=ref<Detail|null>(null),check=ref<Check|null>(null),busy=ref(false),error=ref('')
let generation=0
async function load(){
  const current=++generation,id=String(route.params.id)
  busy.value=true;error.value='';detail.value=null;check.value=null
  try{
    const value=await request<Detail>(`/api/admin/price-reviews/${encodeURIComponent(id)}`)
    if(current!==generation)return
    detail.value=value
    if(!value.publication_check_enabled){error.value='当前服务未启用发布条件检查';return}
    const result=await request<Check>(`/api/admin/price-reviews/${encodeURIComponent(id)}/publication-check`)
    if(current===generation)check.value=result
  }catch(e){if(current===generation)error.value=e instanceof Error?e.message:'加载失败，请重试'}
  finally{if(current===generation)busy.value=false}
}
onMounted(load);watch(()=>route.params.id,load)
</script>
<template>
  <div class="publication-page" v-loading="busy">
    <header class="page-intro"><div><h1>发布前核对</h1><p class="muted">核对方案与接续价格，当前不执行发布。</p></div><router-link :to="`/admin/price-reviews/${route.params.id}`">返回审核详情</router-link></header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
    <section v-if="detail" class="panel">
      <h2>{{detail.snapshot.station_name}}</h2>
      <dl class="facts"><div><dt>适用日期（含结束日）</dt><dd>{{detail.snapshot.start_date}} — {{detail.snapshot.end_date}}</dd></div><div><dt>提交人</dt><dd>{{detail.submitted_by}}</dd></div><div><dt>审核人</dt><dd>{{detail.reviewed_by??'尚未审核'}}</dd></div><div><dt>审核意见</dt><dd>{{detail.opinion??'暂无'}}</dd></div></dl>
      <h3>提交审核时的新旧价格</h3><TariffPriceTable :value="detail.snapshot"/>
    </section>
    <section class="panel">
      <div class="check-heading"><h2>当前发布条件</h2><el-button :disabled="busy" @click="load">重新检查</el-button></div>
      <template v-if="check">
        <el-alert :title="check.conditions_met?'当前条件检查通过，正式发布功能尚未开放':'仍有待处理项'" :type="check.conditions_met?'success':'warning'" :closable="false" show-icon/>
        <ul class="check-list"><li v-for="item in check.checks" :key="item.label"><span>{{item.label}}</span><el-tag :type="item.passed?'success':'warning'">{{item.passed?'通过':'待处理'}}</el-tag></li></ul>
        <ul v-if="check.issues.length" class="issues"><li v-for="issue in check.issues" :key="issue">{{issue}}</li></ul>
        <p class="muted">检查时间：{{check.checked_at.replace('T',' ')}}</p>
        <p class="muted">{{check.notice}}</p>
      </template>
      <el-empty v-else-if="!busy" description="未取得检查结果，请重新检查"/>
    </section>
  </div>
</template>
<style scoped>
.publication-page{display:grid;gap:20px}.publication-page h2{margin-top:0}.facts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px;margin:24px 0}.facts dt{font-size:13px;color:#526774}.facts dd{margin:8px 0 0;white-space:pre-wrap;overflow-wrap:anywhere}.check-heading,.check-list li{display:flex;align-items:center;justify-content:space-between;gap:16px}.check-list{list-style:none;padding:0}.check-list li{padding:16px 0;border-bottom:1px solid #dce5e9}.issues{padding-left:24px;color:#885b13;line-height:1.9}.publication-page .muted{font-size:14px;line-height:1.7}@media(max-width:640px){.facts{grid-template-columns:1fr}}
</style>
