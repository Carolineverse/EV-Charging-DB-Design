<script setup lang="ts">
import {computed,onBeforeUnmount,ref} from 'vue'
import {ElDatePicker,ElSelect,ElOption,ElCheckbox,ElMessage,ElMessageBox} from 'element-plus'
import {request} from '../api'
import {type InvoiceDetail,type InvoiceRecord,validateInvoiceAmount} from '../invoice'
import {cents,formatMoney} from '../money'
const props=defineProps<{mode:'blue'|'request'|'decision';detail:InvoiceDetail;invoice:InvoiceRecord|null}>()
const emit=defineEmits<{saved:[];cancel:[];busy:[value:boolean]}>()
const step=ref(1),busy=ref(false),prompting=ref(false),error=ref(''),decision=ref('APPROVED')
const number=ref(''),title=ref(''),tax=ref(''),amount=ref(''),issued=ref(''),evidence=ref(''),reason=ref(''),opinion=ref(''),verified=ref(false)
const requestId=crypto.randomUUID()
let disposed=false
onBeforeUnmount(()=>{disposed=true;emit('busy',false)})
const approving=computed(()=>props.mode==='decision'&&decision.value==='APPROVED')
const needsReceipt=computed(()=>props.mode==='blue'||approving.value)
const heading=computed(()=>props.mode==='blue'?'登记蓝票':props.mode==='request'?'申请整张红冲':'红冲核验')
const action=computed(()=>props.mode==='blue'?'登记已核验蓝票':props.mode==='request'?'提交整张红冲':approving.value?'登记已核验红票':'驳回申请')
const originalNumber=computed(()=>props.mode==='request'?props.invoice?.invoice_no:props.detail.items.find(i=>i.invoice_id===props.invoice?.original_invoice_id)?.invoice_no)
const projected=computed(()=>{
 try{return formatMoney(cents(props.detail.invoice_balance)+(props.mode==='blue'?-cents(amount.value):approving.value?-cents(props.invoice?.amount):0n))}catch{return '—'}
})
function validate():string{
 if(needsReceipt.value){
  if(!/^[A-Za-z0-9][A-Za-z0-9/_-]{0,49}$/.test(number.value))return '请填写50位以内的票号，仅含英文字母、数字、/、_、-'
  if(!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/.test(issued.value))return '请选择票面实际开具时间'
  if(approving.value&&props.invoice){
   const original=props.detail.items.find(i=>i.invoice_id===props.invoice!.original_invoice_id)
   if(original?.issued_at&&issued.value<original.issued_at.slice(0,19))return '红票开具时间不能早于原蓝票'
  }
  if(!verified.value)return '请确认已取得并核验票据'
 }
 if(props.mode==='blue'){
  if(!title.value.trim()||title.value.trim().length>100)return '请填写100字以内的平台购方抬头'
  if(!/^[A-Za-z0-9]{1,30}$/.test(tax.value))return '请填写30位以内的平台购方税号，仅含英文字母或数字'
  const issue=validateInvoiceAmount(amount.value,props.detail.invoice_balance)
  if(issue)return issue
 }
 if(props.mode==='request'&&!reason.value.trim())return '请填写红冲原因'
 if(props.mode==='decision'&&!opinion.value.trim())return '请填写审核意见'
 if(!evidence.value.trim())return '请填写核验或申请依据'
 return ''
}
function next(){error.value=validate();if(!error.value)step.value=2}
async function submit(){
 if(busy.value||prompting.value)return
 error.value=validate();if(error.value){step.value=1;return}
 let path=`/api/settlement-invoices/${props.detail.summary.settlement_id}`
 const body:Record<string,unknown>={request_id:requestId,context_hash:props.detail.context_hash,evidence:evidence.value.trim()}
 if(props.mode==='blue'){
  path+='/blue';Object.assign(body,{invoice_no:number.value,invoice_title:title.value.trim(),tax_number:tax.value,amount:amount.value,issued_at:issued.value,verified:true})
 }else if(props.mode==='request'){
  path+=`/blue/${props.invoice!.invoice_id}/red`;body.reason=reason.value.trim()
 }else{
  path+=`/red/${props.invoice!.invoice_id}/decision`;Object.assign(body,{decision:decision.value,opinion:opinion.value.trim()})
  if(approving.value)Object.assign(body,{invoice_no:number.value,issued_at:issued.value,verified:true})
 }
 try{
  prompting.value=true;emit('busy',true)
  await ElMessageBox.confirm(props.mode==='request'?'仅保存整张红冲申请，票据净额暂不变化。':props.mode==='decision'&&!approving.value?'驳回该申请，保留原记录，金额不变。':`登记后待补票余额为 ¥${projected.value}，原结算金额不变。`,action.value,{confirmButtonText:'确认提交',cancelButtonText:'返回核对',type:'warning'})
 }catch(reason){
  if(reason!=='cancel'&&reason!=='close')error.value=reason instanceof Error?reason.message:'确认窗口未能打开，请返回核对后重试'
  return
 }finally{prompting.value=false;if(!busy.value)emit('busy',false)}
 if(disposed)return
 busy.value=true;emit('busy',true)
 try{
  await request(path,{method:'POST',body:JSON.stringify(body)})
  if(!disposed){ElMessage.success(props.mode==='request'?'红冲申请已提交':props.mode==='decision'&&!approving.value?'已驳回':'票据已登记');emit('saved')}
 }catch(e){if(!disposed)error.value=e instanceof Error?e.message:'提交未完成，请核对后重试'}
 finally{busy.value=false;emit('busy',false)}
}
</script>
<template>
 <section class="panel invoice-form">
  <header class="form-heading"><h2>{{heading}}</h2><el-button :disabled="busy||prompting" @click="emit('cancel')">取消办理</el-button></header>
  <nav class="form-steps" aria-label="票据办理步骤"><span :class="{active:step===1}"><b>1</b>填写信息</span><span :class="{active:step===2}"><b>2</b>核对提交</span></nav>
  <div v-if="invoice" class="original"><span>{{mode==='request'?'原蓝票':'原蓝票及红冲申请'}}</span><strong>{{originalNumber}}</strong><span>整张红冲金额</span><strong>¥ {{mode==='request'?formatMoney(-cents(invoice.amount)):invoice.amount}}</strong><template v-if="mode==='decision'"><span>申请原因</span><strong>{{invoice.red_reason}}</strong></template></div>
  <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon class="form-error" aria-live="assertive"/>
  <form v-if="step===1" @submit.prevent="next">
   <div class="form-grid">
    <label v-if="mode==='decision'">审核结论<el-select v-model="decision" aria-label="审核结论" :disabled="busy"><el-option value="APPROVED" label="核验红票后登记成功"/><el-option value="REJECTED" label="驳回申请"/></el-select></label>
    <template v-if="needsReceipt">
     <label>{{mode==='blue'?'蓝票号':'红票号'}}<el-input v-model="number" :aria-label="mode==='blue'?'蓝票号':'红票号'" maxlength="50" placeholder="填写票面号码" :disabled="busy"/></label>
     <label>实际开具时间<el-date-picker v-model="issued" aria-label="实际开具时间" type="datetime" format="YYYY-MM-DD HH:mm:ss" value-format="YYYY-MM-DDTHH:mm:ss" placeholder="选择票面时间" :editable="false" :disabled="busy"/></label>
    </template>
    <template v-if="mode==='blue'">
     <label>购方抬头（平台）<el-input v-model="title" aria-label="购方抬头（平台）" maxlength="100" placeholder="按已核验票面填写" :disabled="busy"/></label>
     <label>购方税号（平台）<el-input v-model="tax" aria-label="购方税号（平台）" maxlength="30" placeholder="按已核验票面填写" :disabled="busy"/></label>
     <label>金额 / 元<el-input v-model="amount" aria-label="蓝票金额" inputmode="decimal" placeholder="最多两位小数" :disabled="busy"/><small>当前待补 ¥{{detail.invoice_balance}}</small></label>
    </template>
    <label v-if="mode==='request'" class="wide">红冲原因<el-input v-model="reason" aria-label="红冲原因" type="textarea" :rows="3" maxlength="500" show-word-limit :disabled="busy"/></label>
    <label v-if="mode==='decision'" class="wide">审核意见<el-input v-model="opinion" aria-label="审核意见" type="textarea" :rows="3" maxlength="500" show-word-limit :disabled="busy"/></label>
    <label class="wide">{{mode==='request'?'申请依据':'核验依据'}}<el-input v-model="evidence" :aria-label="mode==='request'?'申请依据':'核验依据'" type="textarea" :rows="3" maxlength="500" show-word-limit placeholder="填写核对结果及可追溯的凭据编号" :disabled="busy"/></label>
    <el-checkbox v-if="needsReceipt" v-model="verified" class="wide" :disabled="busy">已取得并核验本次票据</el-checkbox>
   </div>
   <footer class="form-actions"><el-button type="primary" native-type="submit">下一步</el-button></footer>
  </form>
  <template v-else>
   <dl class="preview"><dt>结算单</dt><dd>#{{detail.summary.settlement_id}} · {{detail.summary.station_name}}</dd><template v-if="needsReceipt"><dt>本次票号</dt><dd>{{number}}</dd><dt>实际开具时间</dt><dd>{{issued.replace('T',' ')}}</dd></template><template v-if="mode==='blue'"><dt>平台购方</dt><dd>{{title}} / {{tax}}</dd><dt>登记金额</dt><dd>¥ {{formatMoney(cents(amount))}}</dd></template><template v-if="mode==='request'"><dt>红冲原因</dt><dd>{{reason}}</dd></template><template v-if="mode==='decision'"><dt>审核结论</dt><dd>{{approving?'核验红票后登记成功':'驳回申请'}}</dd><dt>审核意见</dt><dd>{{opinion}}</dd></template><dt>依据</dt><dd>{{evidence}}</dd><dt>提交后待补票</dt><dd class="preview-money">¥ {{projected}}</dd></dl>
   <p v-if="mode==='request'" class="pending-note">本次提交申请，票据净额暂不变化。</p>
   <footer class="form-actions"><el-button :disabled="busy||prompting" @click="step=1">上一步</el-button><el-button type="primary" :loading="busy" :disabled="prompting" @click="submit">{{action}}</el-button></footer>
  </template>
 </section>
</template>
<style scoped>
.invoice-form{background:#fff;border:1px solid #adc4ce;min-width:0}.form-heading{display:flex;justify-content:space-between;gap:16px;align-items:center}.form-heading h2{margin:0;font-size:20px}.form-steps{display:flex;gap:24px;margin:24px 0;border:1px solid #c4d7df;border-radius:10px;background:#edf4f8;padding:18px}.form-steps span{display:flex;gap:10px;align-items:center;flex:1;color:#526b78}.form-steps b{display:grid;place-items:center;width:30px;height:30px;border-radius:50%;background:#dce7ed}.form-steps .active{color:#0c7060;font-weight:600}.form-steps .active b{background:#147d70;color:#fff}.form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:22px}.form-grid label{display:grid;gap:10px;font-size:14px;min-width:0}.wide{grid-column:1/-1}.form-grid small,.pending-note{font-size:13px;color:#526b78}.form-actions{display:flex;justify-content:flex-end;gap:12px;border-top:1px solid #c4d7df;margin-top:28px;padding-top:22px}.original{display:grid;grid-template-columns:130px 1fr;gap:12px;border:1px solid #c3d5e2;border-radius:9px;background:#eaf2f8;padding:18px;margin-bottom:24px;font-size:14px}.original span{color:#526b78}.original strong{font-weight:500;overflow-wrap:anywhere}.form-error{margin-bottom:24px}.preview{display:grid;grid-template-columns:150px 1fr;gap:20px;font-size:14px;line-height:1.7}.preview dt{color:#526b78}.preview dd{margin:0;overflow-wrap:anywhere;white-space:pre-wrap}.preview-money{font-size:22px;color:#0c7060;font-weight:600}.invoice-form :deep(.el-input__wrapper),.invoice-form :deep(.el-select__wrapper){background:#eaf2f8;box-shadow:0 0 0 1px #92aeba inset;min-height:40px}.invoice-form :deep(.el-textarea__inner){background:#eaf2f8;box-shadow:0 0 0 1px #92aeba inset}.invoice-form :deep(.el-date-editor){width:100%}.invoice-form :deep(.el-checkbox__label){white-space:normal}@media(max-width:700px){.form-grid{grid-template-columns:1fr}.preview,.original{grid-template-columns:1fr;gap:10px}.preview dd{margin-bottom:12px}.form-steps{gap:12px;padding:14px;font-size:13px}}
</style>
