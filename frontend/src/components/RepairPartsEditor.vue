<script setup lang="ts">
import {ElDatePicker,ElInputNumber} from 'element-plus'
type Part={name:string;specification:string;quantity:number;reason:string;replaced_at:string}
const model=defineModel<Part[]>({required:true})
const props=defineProps<{disabled:boolean;serverTime:string}>()
function add(){model.value=[...model.value,{name:'',specification:'',quantity:1,reason:'',replaced_at:props.serverTime.slice(0,19)}]}
</script>
<template><section class="parts-editor"><header><h3>更换备件</h3><el-button native-type="button" plain :disabled="disabled||model.length>=50" @click="add">添加备件</el-button></header><p v-if="!model.length" class="empty">未更换备件可直接提交维修结果</p><article v-for="(part,index) in model" :key="index"><header><strong>备件 {{index+1}}</strong><el-button native-type="button" type="danger" link :disabled="disabled" @click="model=model.filter((_,i)=>i!==index)">移除</el-button></header><div class="fields"><label>名称<el-input v-model="part.name" :disabled="disabled" maxlength="80"/></label><label>规格型号<el-input v-model="part.specification" :disabled="disabled" maxlength="120"/></label><label>数量<el-input-number v-model="part.quantity" :disabled="disabled" :min="1" :precision="0"/></label><label>实际更换时间<el-date-picker v-model="part.replaced_at" :disabled="disabled" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" format="YYYY-MM-DD HH:mm"/></label></div><label>更换原因<el-input v-model="part.reason" :disabled="disabled" type="textarea" :rows="2" maxlength="300"/></label></article></section></template>
<style scoped>
.parts-editor { border-top:1px solid #dce5e9; padding-top:22px; margin-top:8px; }
.parts-editor header { display:flex; justify-content:space-between; align-items:center; gap:16px; margin-bottom:18px; }
.parts-editor h3 { margin:0; font-size:16px; font-weight:600; color:#223d48; }
.parts-editor article { padding:18px; background:#fff; border:1px solid #bacdd1; border-radius:12px; margin-top:18px; }
.parts-editor article strong { display:flex; align-items:center; gap:8px; font-size:14px; color:#223d48; }
.parts-editor article strong:before { content:''; width:9px; height:9px; border-radius:50%; background:#198578; }
.fields { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:20px 28px; margin-bottom:20px; }
.parts-editor label { display:grid; gap:9px; font-size:14px; font-weight:600; color:#223d48; }
.empty { color:#61727b; font-size:13px; margin:0; padding:12px 0; }
.parts-editor :deep(.el-date-editor.el-input),.parts-editor :deep(.el-input-number) { width:100%; }
.parts-editor :deep(.el-input__wrapper),.parts-editor :deep(.el-textarea__inner) { background:#f7fafc; box-shadow:0 0 0 1px #95aab7 inset; border-radius:8px; }
.parts-editor :deep(.el-input__wrapper) { min-height:44px; }.parts-editor :deep(.el-input-number) { height:46px; }.parts-editor :deep(.el-input-number__decrease),.parts-editor :deep(.el-input-number__increase) { top:1px; bottom:1px; height:auto; }
.parts-editor :deep(.el-input__wrapper.is-focus),.parts-editor :deep(.el-textarea__inner:focus) { background:#fff; box-shadow:0 0 0 2px #147d70 inset; }
@media(max-width:650px) { .fields { grid-template-columns:1fr; gap:18px; }.parts-editor article { padding:14px; } }
</style>
