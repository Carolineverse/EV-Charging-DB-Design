<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { request } from '../api'
import { displayCell } from '../status'
const route=useRoute(),router=useRouter()
type Row=Record<string,string|number|null>
const data=ref<{bill:Row;totals:Row;consistent:boolean;settlement_flow:string;items:Row[];total:number;page:number;size:number}|null>(null)
const busy=ref(false),error=ref('')
const money=(v:unknown)=>Number(v??0).toFixed(2)
async function load(page=1){busy.value=true;error.value='';try{data.value=await request(`/api/enterprise/monthly-bills/${encodeURIComponent(String(route.params.id))}?page=${page}`)}catch(e){data.value=null;error.value=e instanceof Error?e.message:'读取失败'}finally{busy.value=false}}
onMounted(()=>load())
</script>
<template>
 <div v-loading="busy" class="bill-page"><div class="panel-heading"><div><p class="eyebrow">ENTERPRISE BILLING</p><h1>企业月结账单详情</h1><p class="muted">核对账期、订单明细与账单金额。</p></div><div><el-button type="primary" @click="router.push(`/enterprise/monthly-bills/${encodeURIComponent(String(route.params.id))}/payments`)">付款申报与记录</el-button><el-button @click="router.push('/enterprise/monthly-bills')">返回账单</el-button><el-button :disabled="busy" @click="load(data?.page||1)">刷新</el-button></div></div>
 <el-alert v-if="error" :title="error" type="error" :closable="false"/>
 <template v-if="data"><el-alert v-if="!data.consistent" title="账单汇总、明细或原订单证据存在差异，请先联系业务人员核对。" type="warning" :closable="false" show-icon/>
 <section class="panel section"><h2>{{ data.bill.enterprise_settlement_id }}</h2><div class="facts"><div>账期<strong>{{ String(data.bill.billing_period_start).slice(0,7) }}</strong></div><div>账单金额<strong>¥ {{ money(data.bill.total_amount) }}</strong></div><div>订单数<strong>{{ data.bill.total_order_count }}</strong></div><div>总电量<strong>{{ data.bill.total_energy_kwh }} kWh</strong></div></div><p>生成时间：{{ displayCell(data.bill.generated_at,'generated_at') }}</p><p>企业确认时间：{{ displayCell(data.bill.confirmed_at,'confirmed_at') }}</p><p>整单核销完成时间：{{ displayCell(data.bill.paid_at,'paid_at') }}</p><p>已核销付款参考号：{{ data.bill.payment_reference||'—' }}</p><el-tag :type="data.bill.paid_at?'success':'info'">{{ data.bill.paid_at?'已到账':data.bill.confirmed_at?'已确认，未核销到账':'待企业确认' }}</el-tag><p class="muted">{{data.settlement_flow==='RECEIVABLE'?'账单生成及企业确认不代表到账；足额核验收款后才结清关联订单。':'历史订单与银行收款记录分别保留，以付款核验记录为准。'}}</p></section>
 <section class="panel section"><h2>账单订单明细</h2><el-table :data="data.items" empty-text="暂无可核对的订单明细"><el-table-column prop="order_id" label="订单号"/><el-table-column prop="member_name" label="成员"/><el-table-column label="车辆" min-width="170"><template #default="{row}">{{ row.vehicle_model }}<br/>{{ row.vehicle_id }}</template></el-table-column><el-table-column label="充电结束" min-width="175"><template #default="{row}">{{ displayCell(row.order_end_time,'end_time') }}</template></el-table-column><el-table-column label="账单电量 / kWh" prop="detail_energy_kwh" min-width="140"/><el-table-column label="账单应付 / 元" min-width="130"><template #default="{row}">{{ money(row.detail_payable_amount) }}</template></el-table-column><el-table-column label="证据核对" min-width="130"><template #default="{row}">{{ row.period_matches_order_end_month&&row.detail_energy_matches_order&&row.detail_amount_matches_order?'一致':'待核实' }}</template></el-table-column></el-table><el-pagination v-if="data.total" layout="total,prev,pager,next" :total="data.total" :page-size="data.size" :current-page="data.page" @current-change="load"/><p class="muted">明细合计 ¥{{ money(data.totals.detail_amount) }} · {{ data.totals.detail_energy }} kWh。按订单结束月份核对账期；历史成员退队不删除原账单记录。</p></section></template></div>
</template>
<style scoped>.bill-page{max-width:1350px;margin:auto}.section{margin-top:24px;padding:28px}.section h2{font-size:19px}.facts{display:grid;grid-template-columns:repeat(4,1fr);gap:20px}.facts>div{display:grid;gap:12px;color:#697d85}.facts strong{color:#153e48;font-size:21px}.muted{line-height:1.8}@media(max-width:700px){.facts{grid-template-columns:repeat(2,1fr)}.section{padding:18px}.panel-heading{flex-wrap:wrap}}</style>
