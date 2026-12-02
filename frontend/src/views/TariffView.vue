<script setup lang="ts">
import { onMounted, reactive, ref, watch } from 'vue'
import { ElConfigProvider, ElForm, ElFormItem, ElDatePicker, ElTimePicker, ElInputNumber, ElOption } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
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
  <el-config-provider :locale="zhCn">
  <div class="module-page tariff-page">
    <section class="page-intro"><div><h1>计费规则</h1><p>先核对每日分时价格和生效计划，再检查对订单的影响。</p></div></section>
    <el-alert title="公共费率临时草稿：当前仅校验和预览，不保存、不发布；离开或刷新页面会清空。企业专属价格另行办理。" type="info" :closable="false"/>
    <el-alert v-if="error" :title="error" type="error" :closable="false"/>
    <section class="panel">
      <div class="tariff-section-heading"><span class="tariff-step">01</span><div><h2>拟定公共价格</h2><p>选择场站与生效计划，填写本次价格调整的基本信息。</p></div></div>
      <el-form label-position="top" :disabled="busy">
        <div class="tariff-fields">
        <el-form-item label="场站"><el-select v-model="draft.station_id" filterable placeholder="选择场站"><el-option v-for="s in stations" :key="s.station_id" :value="s.station_id" :label="`${s.station_name} · ${s.station_id}`" :disabled="s.status!=='OPERATING'"/></el-select></el-form-item>
        <el-form-item label="拟生效时间"><el-date-picker v-model="draft.effective_from" type="datetime" :editable="false" value-format="YYYY-MM-DDTHH:mm:ss" format="YYYY-MM-DD HH:mm:ss" placeholder="点击选择日期和时间"/><span class="tariff-hint">服务器时间：{{serverTime.replace('T',' ').split('.')[0]}}</span></el-form-item>
        <el-form-item label="免费服务时长 / 分钟"><el-input-number v-model="draft.free_minutes" :min="0" :max="1440" :precision="0"/></el-form-item>
        <el-form-item label="起步金额 / 元"><el-input v-model="draft.minimum_amount"/></el-form-item>
        </div>
        <div class="tariff-section-heading"><span class="tariff-step">02</span><div><h2>每日分时价格</h2><p>点击时钟选择开始与结束时间；电价、服务费分别填写。</p></div></div>
        <el-table :data="draft.periods">
          <el-table-column label="开始时间" min-width="185"><template #default="{row, $index}"><el-time-picker v-model="row.start" :editable="false" :clearable="false" value-format="HH:mm:ss" format="HH:mm:ss" placeholder="选择开始时间" :aria-label="`第${$index+1}段开始时间`"/></template></el-table-column>
          <el-table-column label="结束时间" min-width="185"><template #default="{row, $index}"><el-time-picker v-model="row.end" :editable="false" :clearable="false" value-format="HH:mm:ss" format="HH:mm:ss" placeholder="选择结束时间" :aria-label="`第${$index+1}段结束时间`"/></template></el-table-column>
          <el-table-column label="电价（元/kWh）" min-width="165"><template #default="{row}"><el-input v-model="row.electricity" placeholder="如 0.8500"/></template></el-table-column>
          <el-table-column label="服务费（元/kWh）" min-width="165"><template #default="{row}"><el-input v-model="row.service" placeholder="如 0.3000"/></template></el-table-column>
          <el-table-column label="操作" width="80"><template #default="{ $index }"><el-button link :disabled="draft.periods.length<=1" @click="draft.periods.splice($index,1)">移除</el-button></template></el-table-column>
        </el-table>
        <div class="tariff-period-footer"><el-button plain :disabled="draft.periods.length>=48" @click="draft.periods.push({start:'',end:'',electricity:'',service:''})">＋ 添加时段</el-button><span>共 {{draft.periods.length}} 个时段 · 单价最多四位小数</span></div>
        <p class="tariff-guidance">时段须完整覆盖每天24小时且不能重叠；例如跨午夜可选择18:00至00:00。免费时长仅抵服务费。</p>
        <el-form-item label="调整原因"><el-input v-model="draft.reason" type="textarea" :rows="3" maxlength="1000" show-word-limit placeholder="请说明调整依据，便于后续核对与审核"/></el-form-item>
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
  </el-config-provider>
</template>

<style scoped>
.tariff-page { display: grid; gap: 22px; }
.tariff-page .page-intro { margin-bottom: 0; }
.tariff-section-heading { display: flex; align-items: flex-start; gap: 12px; margin-bottom: 22px; }
.tariff-section-heading h2 { font-size: 20px; margin: 0 0 6px; }
.tariff-section-heading p { margin: 0; color: #536b73; font-size: 14px; line-height: 1.6; }
.tariff-step { display: grid; place-items: center; flex: 0 0 34px; height: 34px; border-radius: 10px; background: #e0f2ec; color: #116d60; font-weight: 700; }
.tariff-fields { display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap: 0 28px; margin-bottom: 20px; padding-bottom: 12px; border-bottom: 1px solid #dce5e9; }
.tariff-hint { display: block; margin-top: 7px; color: #526774; font-size: 12px; line-height: 1.5; }
.tariff-page :deep(.el-form-item__label) { color: #223d48; font-weight: 600; padding-bottom: 9px; }
.tariff-page :deep(.el-select), .tariff-page :deep(.el-date-editor.el-input), .tariff-page :deep(.el-input-number) { width: 100%; }
.tariff-page :deep(.el-input__wrapper), .tariff-page :deep(.el-select__wrapper) { min-height: 44px; border-radius: 8px; background: #f7fafc; box-shadow: 0 0 0 1px #95aab7 inset; }
.tariff-page :deep(.el-input__wrapper:hover), .tariff-page :deep(.el-select__wrapper:hover) { box-shadow: 0 0 0 1px #477b83 inset; background: #f0f8f7; }
.tariff-page :deep(.el-input__wrapper.is-focus), .tariff-page :deep(.el-select__wrapper.is-focused) { box-shadow: 0 0 0 2px #147d70 inset; background: #fff; }
.tariff-page :deep(.el-input__inner), .tariff-page :deep(.el-select__selected-item) { color: #213d48; }
.tariff-page :deep(.el-input__inner::placeholder), .tariff-page :deep(.el-select__placeholder.is-transparent) { color: #617784; }
.tariff-page :deep(.el-input__prefix), .tariff-page :deep(.el-select__caret) { color: #316d78; font-size: 17px; }
.tariff-page :deep(.el-date-editor .el-input__inner) { cursor: pointer; }
.tariff-page :deep(.el-table th.el-table__cell) { background: #eaf1f5; color: #284654; height: 48px; }
.tariff-page :deep(.el-table .el-date-editor.el-input) { width: 100%; }
.tariff-page :deep(.el-table .el-cell) { padding: 12px 10px; }
.tariff-page :deep(.el-textarea__inner) { background: #f7fafc; box-shadow: 0 0 0 1px #95aab7 inset; border-radius: 8px; padding: 12px; }
.tariff-page :deep(.el-textarea__inner:focus) { box-shadow: 0 0 0 2px #147d70 inset; }
.tariff-period-footer { display: flex; flex-wrap: wrap; align-items: center; gap: 14px; margin: 16px 0; color: #526774; font-size: 13px; }
.tariff-guidance { background: #eef6f5; border-left: 3px solid #208476; border-radius: 4px; padding: 12px 16px; color: #365e61; line-height: 1.7; font-size: 13px; margin-bottom: 24px; }
@media(max-width: 760px) { .tariff-fields { grid-template-columns: 1fr; } }
</style>
