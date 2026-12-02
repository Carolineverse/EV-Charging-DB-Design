<script setup lang="ts">
import {onMounted,ref} from 'vue'
import {ElDrawer} from 'element-plus'
import {request} from '../api'
import {useAuthStore} from '../stores/auth'
type Coupon={user_coupon_id:string;promotion_name:string;promotion_status:string;face_value:string;min_spend:string;valid_start_at:string;valid_end_at:string;display_state:string;order_id?:string|null;redeemed_amount?:string|null;redeemed_at?:string|null}
type Detail={coupon:Coupon;conditions:{member_level_scope:string;redemption_rule:string};stations:{station_id:string;station_name:string;status:string}[];member_levels:{member_level_id:string;level_name:string}[]}
type Section='UNUSED'|'USED'|'UNAVAILABLE'
const sections:{key:Section;label:string}[]=[{key:'UNUSED',label:'未使用'},{key:'USED',label:'已使用'},{key:'UNAVAILABLE',label:'不可用'}]
const auth=useAuthStore(),section=ref<Section>('UNUSED'),rows=ref<Coupon[]>([]),counts=ref<Record<Section,number>|null>(null),page=ref(1),total=ref(0),busy=ref(false),error=ref(''),opened=ref(false),detail=ref<Detail|null>(null),detailBusy=ref(false),detailError=ref('')
const states:Record<string,string>={UNUSED:'未使用',NOT_STARTED:'未到使用时间',USED:'已使用',EXPIRED:'已过期',REVOKED:'已撤销',NEEDS_REVIEW:'记录待核实'}
const activities:Record<string,string>={DRAFT:'未启用',ACTIVE:'进行中',PAUSED:'已暂停',ENDED:'已结束'}
const time=(value:string|null|undefined)=>value?value.replace('T',' ').split('.')[0]:'—'
let sequence=0,detailSequence=0
async function load(p=1){
  const ticket=++sequence;busy.value=true;error.value='';rows.value=[]
  try{const result=await request<{items:Coupon[];counts:Record<Section,number>;total:number;page:number}>(`/api/driver/coupons?section=${section.value}&page=${p}`);if(ticket!==sequence)return;rows.value=result.items;counts.value=result.counts;total.value=result.total;page.value=result.page}
  catch(e){if(ticket===sequence){error.value=e instanceof Error?e.message:'读取失败';counts.value=null;total.value=0}}
  finally{if(ticket===sequence)busy.value=false}
}
function switchSection(value:Section){section.value=value;load()}
async function show(item:Coupon){const ticket=++detailSequence;opened.value=true;detail.value=null;detailError.value='';detailBusy.value=true;try{const value=await request<Detail>(`/api/driver/coupons/${encodeURIComponent(item.user_coupon_id)}`);if(ticket===detailSequence)detail.value=value}catch(e){if(ticket===detailSequence)detailError.value=e instanceof Error?e.message:'读取失败'}finally{if(ticket===detailSequence)detailBusy.value=false}}
onMounted(()=>load())
</script>
<template>
  <div class="coupon-page">
    <header class="plan-header"><h1>我的优惠券</h1><el-button :disabled="busy" @click="load(page)">刷新</el-button></header>
    <nav class="coupon-tabs" aria-label="优惠券分类"><button v-for="tab in sections" :key="tab.key" type="button" :class="{active:section===tab.key}" :aria-pressed="section===tab.key" @click="switchSection(tab.key)">{{tab.label}}<span>{{counts?.[tab.key]??'—'}}</span></button></nav>
    <section class="panel" v-loading="busy">
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
      <div v-else-if="rows.length" class="coupon-grid">
        <article v-for="item in rows" :key="item.user_coupon_id" class="coupon-card" :class="{inactive:item.display_state!=='UNUSED'&&item.display_state!=='NOT_STARTED'}">
          <div class="coupon-value"><strong><small>¥</small>{{item.face_value}}</strong><span>服务费满 {{item.min_spend}} 元</span></div>
          <div class="coupon-content"><header><h2>{{item.promotion_name}}</h2><el-tag :type="item.display_state==='UNUSED'?'success':item.display_state==='NEEDS_REVIEW'?'warning':'info'" size="small">{{states[item.display_state]||'待核实'}}</el-tag></header><p class="coupon-dates">{{time(item.valid_start_at)}}<br/>至 {{time(item.valid_end_at)}}</p><footer><span v-if="item.promotion_status!=='ACTIVE'">活动{{activities[item.promotion_status]||'待核实'}}</span><span v-else>个人充电券</span><el-button link type="primary" @click="show(item)">查看详情 →</el-button></footer></div>
        </article>
      </div>
      <el-empty v-else-if="!busy" :description="`暂无${sections.find(s=>s.key===section)?.label}的优惠券`"/>
      <footer class="list-footer"><span>使用时核对适用场站、会员等级与订单金额。</span><el-pagination v-if="!error&&total>12" :current-page="page" :total="total" :page-size="12" layout="prev,pager,next" @current-change="load"/></footer>
    </section>
    <el-drawer v-model="opened" title="优惠券详情" size="min(620px, 95vw)">
      <div v-loading="detailBusy" class="coupon-detail"><el-alert v-if="detailError" :title="detailError" type="error" :closable="false"/>
        <template v-if="detail"><h2>{{detail.coupon.promotion_name}}</h2><div class="detail-amount"><span>券面额</span><strong>¥ {{detail.coupon.face_value}}</strong><el-tag :type="detail.coupon.display_state==='NEEDS_REVIEW'?'warning':'info'">{{states[detail.coupon.display_state]}}</el-tag></div>
          <dl class="coupon-facts"><div><dt>使用门槛</dt><dd>服务费满 {{detail.coupon.min_spend}} 元</dd></div><div><dt>开始时间</dt><dd>{{time(detail.coupon.valid_start_at)}}</dd></div><div><dt>结束时间</dt><dd>{{time(detail.coupon.valid_end_at)}}</dd></div><div><dt>活动状态</dt><dd>{{activities[detail.coupon.promotion_status]||'待核实'}}</dd></div><div><dt>会员范围</dt><dd>{{detail.conditions.member_level_scope==='ALL'?'全部会员':detail.member_levels.map(x=>x.level_name).join('、')||'范围待核实'}}</dd></div></dl>
          <h3>适用场站</h3><ul class="station-list"><li v-for="station in detail.stations" :key="station.station_id"><span>{{station.station_name}}</span><el-tag v-if="station.status!=='OPERATING'" type="info" size="small">暂未营业</el-tag></li><li v-if="!detail.stations.length">未配置适用场站</li></ul>
          <template v-if="detail.coupon.display_state==='USED'"><h3>使用记录</h3><dl class="coupon-facts"><div><dt>抵扣金额</dt><dd>¥ {{detail.coupon.redeemed_amount}}</dd></div><div><dt>核销时间</dt><dd>{{time(detail.coupon.redeemed_at)}}</dd></div><div><dt>关联订单</dt><dd><RouterLink v-if="detail.coupon.order_id&&auth.hasPermission('ORDER_VIEW')" :to="`/driver/orders/${detail.coupon.order_id}`" class="order-link">#{{detail.coupon.order_id}} →</RouterLink><span v-else>—</span></dd></div></dl></template>
          <el-alert v-if="detail.coupon.display_state==='NEEDS_REVIEW'" title="券状态与核销记录不一致，请联系客服核实" type="warning" :closable="false"/>
          <details class="coupon-rules"><summary>活动说明</summary><p>{{detail.conditions.redemption_rule||'暂无补充说明'}}</p></details>
        </template>
      </div>
    </el-drawer>
  </div>
</template>
<style scoped>
.coupon-page{display:grid;gap:20px;max-width:1040px;margin:auto;min-width:0}.plan-header{display:flex;justify-content:space-between;align-items:center;gap:20px}.plan-header h1{font-size:28px;margin:0}.coupon-page .panel{border:1px solid #b9cdd2;border-radius:12px;background:#fff;box-shadow:0 3px 12px #23454f0a;min-width:0}.coupon-tabs{display:flex;gap:12px;padding:12px;background:#e3ecee;border:1px solid #b9cdd2;border-radius:12px}.coupon-tabs button{flex:1;display:flex;justify-content:center;gap:10px;padding:14px 18px;border:1px solid #becfd4;border-radius:9px;background:#fff;font:inherit;font-size:14px;color:#405b65;cursor:pointer}.coupon-tabs button.active{background:#d8eee5;border-color:#147d70;color:#0b5f50;font-weight:600}.coupon-tabs button:focus-visible{outline:2px solid #147d70;outline-offset:3px}.coupon-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}.coupon-card{display:grid;grid-template-columns:136px minmax(0,1fr);border:1px solid #a9c7c8;border-radius:12px;overflow:hidden}.coupon-value{display:flex;flex-direction:column;justify-content:center;align-items:center;gap:12px;padding:20px 12px;background:#dcefe9;border-right:1px dashed #99b8b5;color:#126d60}.coupon-value strong{font-size:30px;font-variant-numeric:tabular-nums}.coupon-value small{font-size:16px;margin-right:3px}.coupon-value>span{font-size:12px;line-height:1.7;text-align:center}.coupon-content{padding:18px;min-width:0}.coupon-content header{display:flex;flex-wrap:wrap;align-items:center;gap:8px}.coupon-content h2{font-size:16px;margin:0;line-height:1.6;overflow-wrap:anywhere}.coupon-dates{font-size:12px;line-height:1.8;color:#526774;margin:12px 0}.coupon-content footer{display:flex;justify-content:space-between;align-items:center;gap:8px;border-top:1px solid #dce5e9;padding-top:10px;font-size:12px;color:#61727b}.inactive .coupon-value{background:#edf1f4;color:#61727b;border-color:#bacbd3}.inactive{border-color:#b9cdd2}.list-footer{display:flex;justify-content:space-between;align-items:center;gap:16px;margin-top:20px;padding-top:18px;border-top:1px solid #dce5e9;font-size:12px;color:#61727b}.coupon-detail{display:grid;gap:20px;min-height:120px;color:#223d48}.coupon-detail h2{font-size:20px;margin:0}.coupon-detail h3{font-size:16px;margin:4px 0 0}.detail-amount{display:flex;align-items:center;gap:14px;background:#dcefe9;border:1px solid #a9c7c8;border-radius:10px;padding:18px}.detail-amount>span{font-size:13px;color:#405a6b}.detail-amount strong{font-size:26px;color:#126d60;margin-right:auto}.coupon-facts{margin:0;padding:4px 16px;background:#eaf2f8;border:1px solid #c3d5e2;border-radius:8px}.coupon-facts>div{display:flex;justify-content:space-between;gap:16px;padding:13px 0;border-bottom:1px solid #cfdee8;font-size:14px}.coupon-facts>div:last-child{border-bottom:0}.coupon-facts dt{color:#405a6b;flex-shrink:0}.coupon-facts dd{margin:0;text-align:right;line-height:1.6}.station-list{list-style:none;padding:0;margin:0;border:1px solid #c3d5e2;border-radius:8px}.station-list li{display:flex;justify-content:space-between;gap:12px;padding:13px 16px;border-bottom:1px solid #dce5e9;font-size:14px}.station-list li:last-child{border-bottom:0}.order-link{color:#147d70;text-decoration:none}.coupon-rules{font-size:13px;color:#526774;border-top:1px solid #dce5e9;padding-top:16px}.coupon-rules summary{cursor:pointer;color:#376b63}.coupon-rules p{white-space:pre-wrap;line-height:1.8;margin:12px 0 0}@media(max-width:1000px){.coupon-grid{grid-template-columns:1fr}}@media(max-width:650px){.coupon-tabs{gap:8px;padding:10px}.coupon-tabs button{padding:12px 6px;font-size:13px}.coupon-card{grid-template-columns:112px minmax(0,1fr)}.coupon-content{padding:14px}.list-footer{flex-wrap:wrap}.detail-amount{flex-wrap:wrap}.coupon-value strong{font-size:25px}}
</style>
