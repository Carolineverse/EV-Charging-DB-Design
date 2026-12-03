<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { request } from '../api'
import { cents, formatMoney } from '../money'
import { walletTime } from '../wallet'
import { operationRequests } from '../marketing'
import { useAuthStore } from '../stores/auth'

type Coupon={coupon_id:string;name:string;face_value:string;min_spend:string;valid_end_at:string;discount:string;reason:string}
type Quote={order_id:string;basis_hash:string;amounts:{electricity:string;service:string;minimum_adjustment:string;payable:string};coupons:Coupon[]}
const route=useRoute(),router=useRouter(),requests=operationRequests(),quote=ref<Quote|null>(null),selected=ref(''),busy=ref(false),loading=ref(false),error=ref('')
const auth=useAuthStore()
const discount=computed(()=>quote.value?.coupons.find(c=>c.coupon_id===selected.value)?.discount??'0.00')
const payable=computed(()=>quote.value?formatMoney(cents(quote.value.amounts.payable)-cents(discount.value)):'—')
async function load(){loading.value=true;error.value='';try{quote.value=await request<Quote>(`/api/charging/${route.params.id}/checkout`);selected.value=''}catch(e){quote.value=null;error.value=e instanceof Error?e.message:'费用核对失败'}finally{loading.value=false}}
async function confirm(){if(!quote.value||busy.value)return;busy.value=true;error.value='';try{await request(`/api/charging/${route.params.id}/checkout`,{method:'POST',body:JSON.stringify(requests.body('checkout',{basis_hash:quote.value.basis_hash,coupon_id:selected.value||null,confirm_zero:payable.value==='0.00'}))});requests.clear('checkout');await router.replace(`/driver/orders/${route.params.id}`)}catch(e){error.value=e instanceof Error?e.message:'结算未完成，请重试'}finally{busy.value=false}}
onMounted(load)
</script>
<template>
  <div class="checkout-page" v-loading="loading"><header><h1>确认优惠结算</h1><el-button :disabled="busy||loading" @click="load">刷新费用</el-button></header><el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/><RouterLink v-if="error&&auth.hasPermission('ORDER_VIEW')" :to="`/driver/orders/${route.params.id}`">查看订单 →</RouterLink>
    <template v-if="quote"><section class="panel"><h2>本次费用 <small>#{{quote.order_id}}</small></h2><dl class="fees"><div><dt>电费</dt><dd>¥ {{quote.amounts.electricity}}</dd></div><div><dt>服务费</dt><dd>¥ {{quote.amounts.service}}</dd></div><div><dt>最低补差</dt><dd>¥ {{quote.amounts.minimum_adjustment}}</dd></div><div><dt>优惠抵扣</dt><dd class="credit">− ¥ {{discount}}</dd></div></dl></section>
    <section class="panel"><h2>选择优惠券</h2><div class="choices" role="radiogroup" aria-label="本单优惠券"><button type="button" role="radio" :aria-checked="!selected" :class="{active:!selected}" :disabled="busy" @click="selected=''">不使用优惠券</button><button v-for="coupon in quote.coupons" :key="coupon.coupon_id" type="button" role="radio" :aria-checked="selected===coupon.coupon_id" :disabled="!!coupon.reason||busy" :class="{active:selected===coupon.coupon_id}" @click="selected=coupon.coupon_id"><span><strong>{{coupon.name}} · ¥ {{coupon.face_value}}</strong><small>服务费满 {{coupon.min_spend}} 元 · {{walletTime(coupon.valid_end_at)}} 到期</small></span><b v-if="!coupon.reason">抵 ¥ {{coupon.discount}}</b><em v-else>{{coupon.reason}}</em></button></div><p v-if="!quote.coupons.length" class="empty">暂无可核对的优惠券，可选择不使用优惠券继续。</p></section>
    <footer class="panel checkout-footer"><div><span>本单应付（元）</span><strong>{{payable}}</strong></div><el-button type="primary" :loading="busy" :disabled="loading" @click="confirm">{{payable==='0.00'?'确认0元结清':'确认结算，查看账单'}}</el-button></footer></template>
  </div>
</template>
<style scoped>
.checkout-page{display:grid;gap:22px;max-width:1040px;margin:auto;min-width:0}.checkout-page>header{display:flex;justify-content:space-between;align-items:center;gap:20px}h1{margin:0;font-size:28px}.checkout-page .panel{border:1px solid #b4cbd3;border-radius:12px;background:#fff;padding:26px;box-shadow:0 3px 12px #23454f0a}h2{font-size:18px;margin:0 0 22px}h2 small{margin-left:12px;font-size:13px;font-weight:400;color:#5b7380}.fees{margin:0;background:#eaf2f8;border:1px solid #c1d3df;border-radius:10px;padding:0 20px}.fees>div{display:flex;justify-content:space-between;padding:16px 0;border-bottom:1px solid #cbdce6;font-size:14px}.fees>div:last-child{border:0}.fees dt{color:#405b6b}.fees dd{margin:0;font-variant-numeric:tabular-nums}.credit{color:#0d7566}.choices{display:grid;gap:14px}.choices button{display:flex;align-items:center;justify-content:space-between;gap:20px;border:1px solid #a5bdcc;border-radius:9px;background:#edf3f8;padding:18px 20px;text-align:left;font:inherit;font-size:14px;color:#294853;cursor:pointer}.choices button.active{background:#dcefe8;border:2px solid #137d70;padding:17px 19px;color:#10685b}.choices button:disabled{opacity:1;background:#f0f2f4;color:#657782;border-color:#c9d3da;cursor:default}.choices button:focus-visible{outline:3px solid #87b9ad;outline-offset:3px}.choices strong{font-weight:600}.choices small{display:block;margin-top:9px;font-size:12px;color:#586f7b}.choices b{color:#0d7566;white-space:nowrap}.choices em{font-style:normal;font-size:13px;max-width:45%;text-align:right}.checkout-page .checkout-footer{display:flex;align-items:center;justify-content:space-between;gap:24px;border-color:#8cb8ae}.checkout-footer>div{display:grid;gap:10px}.checkout-footer span{font-size:13px;color:#526977}.checkout-footer strong{color:#0d7566;font-size:32px;font-variant-numeric:tabular-nums}.empty{font-size:13px;color:#5b7380;margin:18px 0 0}
</style>
