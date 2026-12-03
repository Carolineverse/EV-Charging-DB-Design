<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { request } from '../api'
import { useAuthStore } from '../stores/auth'
import { walletMoney, walletMovement, walletTime } from '../wallet'

type Wallet = {
  wallet_balance: string | null
  wallet_status: string | null
  wallet_updated_at: string | null
}

type Transaction = { transaction_id: string; transaction_type: string; amount: string; balance_before: string; order_id: string | null; remark: string | null; transaction_at: string }
type Ledger = { items: Transaction[]; page: number; size: number; total: number }
const auth = useAuthStore()
const wallet = ref<Wallet | null>(null), walletBusy = ref(false), walletError = ref('')
const ledger = ref<Ledger>({ items: [], page: 1, size: 20, total: 0 }), ledgerBusy = ref(false), ledgerError = ref('')
const statuses: Record<string, string> = { ACTIVE: '使用中', FROZEN: '已冻结', CLOSED: '已关闭' }
const rows = computed(() => ledger.value.items.map(row => ({ ...row, movement: walletMovement(row.transaction_type, row.amount) })))
let walletSequence = 0, ledgerSequence = 0
async function loadWallet() {
  const ticket = ++walletSequence
  walletBusy.value = true; walletError.value = ''
  try {
    const result = await request<{ wallet: Wallet | null }>('/api/wallet')
    if (ticket === walletSequence) wallet.value = result.wallet
  } catch (reason) {
    if (ticket === walletSequence) { wallet.value = null; walletError.value = reason instanceof Error ? reason.message : '余额加载失败，请重试' }
  } finally { if (ticket === walletSequence) walletBusy.value = false }
}
async function loadTransactions(page = 1) {
  const ticket = ++ledgerSequence
  ledgerBusy.value = true; ledgerError.value = ''
  try {
    const result = await request<Ledger>(`/api/wallet/transactions?page=${page}`)
    if (ticket === ledgerSequence) ledger.value = result
  } catch (reason) {
    if (ticket === ledgerSequence) { ledgerError.value = reason instanceof Error ? reason.message : '流水加载失败，请重试'; ledger.value.items = [] }
  } finally { if (ticket === ledgerSequence) ledgerBusy.value = false }
}
async function refresh() { await Promise.all([loadWallet(), loadTransactions(ledger.value.page)]) }
onMounted(refresh)
</script>

<template>
  <div class="wallet-page">
    <header class="wallet-header"><h1>账户余额</h1><el-button :disabled="walletBusy || ledgerBusy" @click="refresh">刷新</el-button></header>
    <section class="panel wallet-summary" aria-label="钱包余额" v-loading="walletBusy">
      <el-alert v-if="walletError" :title="walletError" type="error" :closable="false" show-icon />
      <template v-else-if="wallet && wallet.wallet_balance !== null">
        <div class="balance-card"><span>账户余额（元）</span><strong>{{ walletMoney(wallet.wallet_balance) }}</strong></div>
        <div class="wallet-info"><h2>我的钱包</h2><dl><div><dt>状态</dt><dd><el-tag :type="wallet.wallet_status === 'ACTIVE' ? 'success' : 'info'">{{ statuses[wallet.wallet_status ?? ''] ?? '待核实' }}</el-tag></dd></div><div><dt>更新时间</dt><dd>{{ walletTime(wallet.wallet_updated_at) }}</dd></div></dl></div>
      </template>
      <el-empty v-else-if="!walletBusy" description="暂无钱包记录" />
    </section>
    <section class="panel ledger-panel" aria-label="钱包流水" v-loading="ledgerBusy">
      <header class="ledger-header"><h2>资金明细</h2><span v-if="!ledgerBusy && !ledgerError">共 {{ ledger.total }} 笔</span></header>
      <el-alert v-if="ledgerError" :title="ledgerError" type="error" :closable="false" show-icon />
      <template v-else>
        <el-table :data="rows" empty-text="暂无资金变动" stripe>
          <el-table-column label="时间" min-width="170"><template #default="{ row }">{{ walletTime(row.transaction_at) }}</template></el-table-column>
          <el-table-column label="业务" min-width="120"><template #default="{ row }">{{ row.movement.label }}</template></el-table-column>
          <el-table-column label="收支金额（元）" min-width="130" align="right"><template #default="{ row }"><strong class="movement" :class="row.movement.direction">{{ row.movement.amount }}</strong></template></el-table-column>
          <el-table-column label="变动前余额（元）" min-width="150" align="right"><template #default="{ row }">{{ walletMoney(row.balance_before) }}</template></el-table-column>
          <el-table-column label="关联订单" width="120" align="right"><template #default="{ row }"><RouterLink v-if="row.order_id && auth.hasPermission('ORDER_VIEW')" :to="`/driver/orders/${row.order_id}`" class="order-link">#{{ row.order_id }} →</RouterLink><span v-else>{{ row.order_id ? `#${row.order_id}` : '—' }}</span></template></el-table-column>
          <el-table-column type="expand" width="35"><template #default="{ row }"><dl class="transaction-detail"><div><dt>流水编号</dt><dd>{{ row.transaction_id }}</dd></div><div><dt>备注</dt><dd>{{ row.remark || '—' }}</dd></div></dl></template></el-table-column>
        </el-table>
        <footer v-if="ledger.total > ledger.size" class="ledger-footer"><el-pagination layout="prev,pager,next" :total="ledger.total" :page-size="ledger.size" :current-page="ledger.page" @current-change="loadTransactions" /></footer>
      </template>
    </section>
  </div>
</template>

<style scoped>
.wallet-page{display:grid;gap:22px;max-width:1040px;margin:auto;min-width:0}.wallet-header,.ledger-header{display:flex;justify-content:space-between;align-items:center;gap:16px}.wallet-header h1{font-size:28px;margin:0}.wallet-page .panel{background:#fff;border:1px solid #b9cdd2;border-radius:12px;box-shadow:0 3px 12px #23454f0a;min-width:0}.wallet-summary{display:flex;align-items:stretch;gap:28px;padding:24px}.balance-card{flex:0 0 300px;background:#137d70;border:1px solid #09695d;border-radius:10px;padding:24px;color:#fff;display:flex;flex-direction:column;justify-content:center;gap:16px}.balance-card>span{font-size:14px;color:#e0f4ed}.balance-card strong{font-size:38px;font-weight:650;line-height:1.2;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}.wallet-info{flex:1;min-width:0;padding:8px 0}.wallet-info h2,.ledger-header h2{font-size:18px;margin:0}.wallet-info dl{margin:16px 0 0}.wallet-info dl>div{display:flex;align-items:center;justify-content:space-between;gap:16px;border-top:1px solid #d7e3e8;padding:13px 0;font-size:14px}.wallet-info dt{color:#526977;white-space:nowrap}.wallet-info dd{margin:0;text-align:right;font-variant-numeric:tabular-nums}.ledger-panel{padding:24px}.ledger-header{margin-bottom:20px}.ledger-header>span{color:#526977;font-size:13px}.ledger-panel :deep(.el-table){--el-table-header-bg-color:#e7eff5;--el-table-header-text-color:#40596a;--el-table-border-color:#cedde5;--el-table-row-hover-bg-color:#edf5f4;--el-fill-color-lighter:#f5f8fa;font-size:14px}.ledger-panel :deep(.el-table th.el-table__cell){font-weight:600}.ledger-panel :deep(.el-table .cell){padding:4px 12px}.ledger-panel :deep(.el-table__expanded-cell){padding:14px 24px;background:#edf3f7}.movement{font-variant-numeric:tabular-nums;font-weight:600}.credit{color:#0c7564}.debit{color:#a44434}.unknown{color:#687680}.order-link{color:#0e7568;font-weight:500;text-decoration:none}.order-link:hover{text-decoration:underline}.ledger-footer{display:flex;justify-content:flex-end;padding-top:18px;margin-top:12px;border-top:1px solid #cedde5}.transaction-detail{margin:0;font-size:13px;display:grid;gap:10px}.transaction-detail>div{display:flex;gap:18px}.transaction-detail dt{color:#526977;flex:0 0 65px}.transaction-detail dd{margin:0;white-space:pre-wrap;overflow-wrap:anywhere}.wallet-summary>.el-alert,.wallet-summary>.el-empty{width:100%}@media(max-width:1000px){.wallet-summary{gap:20px}.balance-card{flex-basis:240px;padding:22px}}@media(max-width:720px){.wallet-summary{flex-wrap:wrap}.balance-card{flex:1 1 100%}.wallet-info{width:100%}}
</style>
