<script setup lang="ts">
import { onMounted, reactive, ref, watch } from 'vue'
import { request } from '../api'
const stations = ref<{station_id:string;station_name:string;status:string}[]>([])
const serverTime = ref('')
const error = ref('')
const busy = ref(false)
const result = ref<{errors:string[];validation_passed:boolean;notice:string;currently_charging_orders:number;replacing_versions:Record<string,unknown>[];scheduled_versions:Record<string,unknown>[]} | null>(null)
const draft = reactive({station_id:'',effective_from:'',free_minutes:0,minimum_amount:'0.00',reason:'',periods:[
  {start:'00:00:00',end:'12:00:00',electricity:'',service:''},
  {start:'12:00:00',end:'00:00:00',electricity:'',service:''},
]})
watch(draft, () => { result.value=null })
onMounted(async () => {
  try { const data=await request<{stations:typeof stations.value;server_time:string}>('/api/admin/tariffs/options'); stations.value=data.stations;serverTime.value=data.server_time }
  catch(e) { error.value=e instanceof Error ? e.message : '加载失败' }
})
async function preview() {
  if(busy.value)return
  busy.value=true;error.value='';result.value=null
  try { result.value=await request('/api/admin/tariffs/preview',{method:'POST',body:JSON.stringify(draft)}) }
  catch(e) { error.value=e instanceof Error ? e.message : '预览失败' }
  finally { busy.value=false }
}
</script>
<template>
  <div class="module-page">
    <section class="page-intro"><div><h1>计费规则</h1><p>先核对每日分时价格和生效计划，再检查对订单的影响。</p></div></section>
    <el-alert title="公共费率临时草稿：当前仅校验和预览，不保存、不发布；离开或刷新页面会清空。企业专属价格另行办理。" type="info" :closable="false"/>
    <el-alert v-if="error" :title="error" type="error" :closable="false"/>
    <section class="panel">
      <h2>拟定公共价格</h2>
      <el-form label-position="top" :disabled="busy">
        <el-form-item label="场站"><el-select v-model="draft.station_id" filterable placeholder="选择场站"><el-option v-for="s in stations" :key="s.station_id" :value="s.station_id" :label="`${s.station_name} · ${s.station_id}`" :disabled="s.status!=='OPERATING'"/></el-select></el-form-item>
        <el-form-item label="拟生效时间"><el-date-picker v-model="draft.effective_from" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" placeholder="选择未来时间"/><span class="muted">服务器时间：{{serverTime}}</span></el-form-item>
        <el-form-item label="免费服务时长 / 分钟"><el-input-number v-model="draft.free_minutes" :min="0" :max="1440" :precision="0"/></el-form-item>
        <el-form-item label="起步金额 / 元"><el-input v-model="draft.minimum_amount"/></el-form-item>
        <el-table :data="draft.periods">
          <el-table-column label="开始"><template #default="{row}"><el-time-picker v-model="row.start" value-format="HH:mm:ss"/></template></el-table-column>
          <el-table-column label="结束"><template #default="{row}"><el-time-picker v-model="row.end" value-format="HH:mm:ss"/></template></el-table-column>
          <el-table-column label="电价 / 元每kWh"><template #default="{row}"><el-input v-model="row.electricity" placeholder="最多四位小数"/></template></el-table-column>
          <el-table-column label="服务费 / 元每kWh"><template #default="{row}"><el-input v-model="row.service" placeholder="最多四位小数"/></template></el-table-column>
          <el-table-column label="操作" width="80"><template #default="{ $index }"><el-button link :disabled="draft.periods.length<=1" @click="draft.periods.splice($index,1)">移除</el-button></template></el-table-column>
        </el-table>
        <el-button :disabled="draft.periods.length>=48" @click="draft.periods.push({start:'',end:'',electricity:'',service:''})">添加时段</el-button>
        <p>时段须完整覆盖每天24小时且不能重叠；跨午夜可填写18:00至00:00。免费仅抵服务费。</p>
        <el-form-item label="调整原因"><el-input v-model="draft.reason" type="textarea" maxlength="1000" show-word-limit/></el-form-item>
        <el-button type="primary" :loading="busy" @click="preview">校验并预览影响</el-button>
      </el-form>
    </section>
    <section v-if="result" class="panel">
      <h2>{{result.validation_passed?'校验通过，尚未发布':'请先处理以下问题'}}</h2>
      <el-alert v-for="message in result.errors" :key="message" :title="message" type="warning" :closable="false"/>
      <p>{{result.notice}}</p><p>当前充电订单：{{result.currently_charging_orders}} 笔</p>
      <h3>发布时需要结束适用的新订单旧版本区间（本次未修改）</h3>
      <el-table :data="result.replacing_versions"><el-table-column prop="rule_version_id" label="版本"/><el-table-column prop="effective_from" label="生效时间"/><el-table-column prop="effective_to" label="截止时间"/></el-table>
      <h3>已有后续发布计划</h3><el-table :data="result.scheduled_versions"><el-table-column prop="rule_version_id" label="版本"/><el-table-column prop="effective_from" label="生效时间"/></el-table>
    </section>
  </div>
</template>
