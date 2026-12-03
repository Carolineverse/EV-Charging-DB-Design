<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { request } from '../api'

type Vehicle = {
  vehicle_id: string
  vehicle_model: string
  battery_capacity_kwh: number
  max_charging_power_kw: number
  supports_fast_charge: boolean
  status: string
}

const vehicles = ref<Vehicle[]>([])
const newcomerEnabled = ref(false)
const busy = ref(false)
const error = ref('')

async function load() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const result = await request<{items: Vehicle[]; newcomer_enabled: boolean}>('/api/driver/vehicles')
    vehicles.value = result.items
    newcomerEnabled.value = result.newcomer_enabled
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '车辆加载失败'
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <section class="panel" v-loading="busy">
    <div class="panel-heading">
      <h1>我的车辆</h1>
      <RouterLink v-if="newcomerEnabled" to="/driver/newcomer">新人券包</RouterLink>
      <el-button :disabled="busy" @click="load">刷新</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <el-table v-else :data="vehicles" row-key="vehicle_id" empty-text="暂无车辆记录">
      <el-table-column prop="vehicle_model" label="车型" min-width="180" />
      <el-table-column prop="battery_capacity_kwh" label="电池容量（kWh）" min-width="145" />
      <el-table-column prop="max_charging_power_kw" label="最大充电功率（kW）" min-width="165" />
      <el-table-column label="快充" width="90">
        <template #default="{row}">{{ row.supports_fast_charge ? '支持' : '不支持' }}</template>
      </el-table-column>
      <el-table-column label="状态" width="110">
        <template #default="{row}">
          <el-tag :type="row.status === 'ACTIVE' ? 'success' : 'info'">
            {{ row.status === 'ACTIVE' ? '启用' : row.status === 'INACTIVE' ? '停用' : '待核实' }}
          </el-tag>
        </template>
      </el-table-column>
    </el-table>
  </section>
</template>
