<script setup lang="ts">
import type {Comparison} from '../tariffs'
defineProps<{value:Comparison}>()
</script>
<template>
  <el-alert v-if="value.baseline_issue" :title="value.baseline_issue" type="warning" :closable="false"/>
  <el-table v-else :data="value.rows">
    <el-table-column label="时段" min-width="160"><template #default="{row}">{{row.start.slice(0,5)}} — {{row.end.slice(0,5)}}</template></el-table-column>
    <el-table-column label="时段类型" min-width="130"><template #default="{row}">{{row.old?.period_type??'未记录'}} → {{row.new.period_type??'待补齐'}}</template></el-table-column>
    <el-table-column label="原价 / 元每度" min-width="140"><template #default="{row}">{{row.old?.total??row.issue}}</template></el-table-column>
    <el-table-column label="新价 / 元每度" min-width="140"><template #default="{row}">{{row.new.total}}</template></el-table-column>
    <el-table-column label="每度差额" min-width="120"><template #default="{row}">{{row.delta===null?'无法计算':(Number(row.delta)>0?'+':'')+row.delta}}</template></el-table-column>
    <el-table-column type="expand"><template #default="{row}"><p class="price-detail">电费：{{row.old?.electricity??'未知'}} → {{row.new.electricity}} 元/度；服务费：{{row.old?.service??'未知'}} → {{row.new.service}} 元/度</p></template></el-table-column>
  </el-table>
  <div class="review-facts"><p><span>免费服务时长</span><strong>{{value.fees.old_free_minutes??'未知'}} → {{value.fees.new_free_minutes}} 分钟</strong></p><p><span>最低收费</span><strong>{{value.fees.old_minimum??'未知'}} → {{value.fees.new_minimum}} 元</strong></p></div>
</template>
<style scoped>.review-facts{margin-top:18px;padding:16px;background:#f3f7f8;border-radius:8px}.review-facts p{display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px;font-size:14px}.review-facts p:last-child{margin:0}.price-detail{padding:10px 20px;color:#526774;line-height:1.8;font-size:13px}</style>
