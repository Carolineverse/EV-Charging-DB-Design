<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { init, use, type ECharts } from 'echarts/core'
import { PieChart } from 'echarts/charts'
import { LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { request } from '../api'
import { useAuthStore } from '../stores/auth'
import { portalConfig } from '../portal'
import { displayCell } from '../status'
import { portalBase } from '../access'
use([PieChart, LegendComponent, TooltipComponent, CanvasRenderer])

interface Dashboard {
  metrics: { label: string; value: string; unit: string }[]
  distribution: { name: string; value: number }[]
  panels: { title: string; path: string; items: Record<string, unknown>[]; columns: { key: string; label: string }[] }[]
  notifications: { notification_id: number; content: string; created_at: string }[]
}
const auth = useAuthStore()
const config = computed(() => auth.user ? portalConfig[auth.user.role_code] : null)
const data = ref<Dashboard>({ metrics: [], distribution: [], panels: [], notifications: [] })
const loading = ref(true)
const error = ref('')
const chartElement = ref<HTMLElement>()
let chart: ECharts | undefined
let observer: ResizeObserver | undefined
const shortcuts = computed(() => auth.items.filter(item => item.implemented && !item.path.endsWith('/dashboard')).slice(0, 5))
const today = new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' }).format(new Date())
const lead = computed(() => ({
  R01: '掌握充电网络的每一次运行', R02: '今天的设备与现场任务',
  R03: '从客户诉求到业务结清', R04: '下一程，满电出发', R05: '让车队的每一度电清晰可见',
}[auth.user?.role_code ?? 'R01']))
async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await request<Dashboard>('/api/dashboard')
    await nextTick()
    if (chartElement.value) {
      chart ??= init(chartElement.value)
      chart.setOption({
        color: ['#1c8977', '#6078d4', '#df6757', '#a9b3c0', '#e4c36e'],
        tooltip: { trigger: 'item' }, legend: { bottom: 0, icon: 'circle' },
        series: [{ type: 'pie', radius: ['56%', '76%'], center: ['50%', '43%'],
          label: { show: false }, itemStyle: { borderRadius: 5, borderWidth: 3, borderColor: '#fff' },
          data: data.value.distribution }],
      })
      observer ??= new ResizeObserver(() => chart?.resize())
      observer.observe(chartElement.value)
    }
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '概览暂时无法加载'
  } finally { loading.value = false }
}
onMounted(load)
onBeforeUnmount(() => { observer?.disconnect(); chart?.dispose() })
</script>

<template>
  <div v-if="config && auth.user" class="business-dashboard" v-loading="loading">
    <section class="dashboard-heading">
      <div><p class="section-kicker">{{ today }} · {{ config.portalName }}</p><h1>{{ config.title }}</h1><p>{{ lead }}</p></div>
      <el-button @click="load" :disabled="loading">刷新数据</el-button>
    </section>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <section class="metric-grid business-metrics">
      <article v-for="(metric, index) in data.metrics" :key="metric.label">
        <span>{{ metric.label }}</span><div><strong>{{ metric.value }}</strong><small>{{ metric.unit }}</small></div>
        <span class="metric-rule" :class="`tone-${index % 4}`" />
      </article>
    </section>
    <section class="shortcut-strip">
      <router-link v-for="item in shortcuts" :key="item.key" :to="item.path">{{ item.label }}</router-link>
    </section>
    <div class="overview-grid">
      <section v-if="data.distribution.length" class="panel health-panel">
        <div class="panel-heading"><h3>充电枪状态</h3><span class="muted">当前快照</span></div>
        <div v-if="data.distribution.some(item => item.value)" ref="chartElement" class="status-chart" role="img"
          :aria-label="data.distribution.map(item => item.name + item.value + '把').join('，')" />
        <el-empty v-else description="当前范围暂无充电枪" />
        <div class="status-summary"><span v-for="item in data.distribution" :key="item.name">{{ item.name }} <b>{{ item.value }}</b></span></div>
      </section>
      <section v-for="panel in data.panels" :key="panel.path" class="panel overview-panel">
        <div class="panel-heading"><h3>{{ panel.title }}</h3><router-link :to="panel.path" class="text-link">查看全部</router-link></div>
        <el-table :data="panel.items" empty-text="当前没有记录">
          <el-table-column v-for="column in panel.columns" :key="column.key" :prop="column.key" :label="column.label" min-width="100" show-overflow-tooltip>
            <template #default="{ row }">{{ displayCell(row[column.key], column.key) }}</template>
          </el-table-column>
        </el-table>
      </section>
      <section class="panel notice-panel">
        <div class="panel-heading"><h3>消息动态</h3><router-link :to="`/${portalBase(auth.user.role_code)}/notifications`" class="text-link">消息中心</router-link></div>
        <div v-for="notice in data.notifications" :key="notice.notification_id" class="notice-item">
          <span class="notice-marker" /><div><p>{{ notice.content }}</p><time>{{ notice.created_at.replace('T', ' ').slice(0, 16) }}</time></div>
        </div>
        <el-empty v-if="!data.notifications.length" description="暂无新消息" :image-size="72" />
      </section>
    </div>
  </div>
</template>
