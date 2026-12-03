import { createMemoryHistory, createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { canOpenPath, portalBase, portalRedirect } from '../access'

const router = createRouter({
  history: typeof window === 'undefined' ? createMemoryHistory() : createWebHistory(),
  routes: [
    {
      path: '/',
      component: { render: () => null },
    },
    {
      path: '/:legacy(dashboard|stations|notifications)',
      component: { render: () => null },
    },
    {
      path: '/modules/:key',
      component: { render: () => null },
    },
    {
      path: '/login',
      component: () => import('../views/LoginView.vue'),
      meta: { public: true, title: '登录' },
    },
    {
      path: '/:portal(admin|engineer|service|driver|enterprise|staff|personal)',
      component: () => import('../layouts/AppLayout.vue'),
      children: [
        {path:'newcomer-review',component:()=>import('../views/NewcomerView.vue'),meta:{title:'新人资格核验'}},
        {path:'newcomer',component:()=>import('../views/NewcomerView.vue'),meta:{title:'新人券包',parentPage:'vehicles'}},
        {path:'marketing-tasks',component:()=>import('../views/MarketingView.vue'),meta:{title:'营销任务分派'}},
        {path:'marketing-activities',component:()=>import('../views/MarketingView.vue'),meta:{title:'营销活动'}},
        {path:'marketing-issuance',component:()=>import('../views/MarketingView.vue'),meta:{title:'定向发券'}},
        {path:'marketing-activities/:id',component:()=>import('../views/MarketingDetailView.vue'),meta:{title:'活动详情',parentPage:'marketing-activities'}},
        {path:'marketing-issuance/:id',component:()=>import('../views/MarketingDetailView.vue'),meta:{title:'发券详情',parentPage:'marketing-issuance'}},
        {path:'marketing-tasks/:id',component:()=>import('../views/MarketingDetailView.vue'),meta:{title:'任务详情',parentPage:'marketing-tasks'}},
        {path:'coupons',component:()=>import('../views/CouponWalletView.vue'),meta:{title:'我的优惠券'}},
        {path:'parts-replacements',component:()=>import('../views/PartsReplacementView.vue'),meta:{title:'备件更换记录'}},
        {path:'inspections',component:()=>import('../views/InspectionView.vue'),meta:{title:'日常巡检'}},
        {path:'monitoring',component:()=>import('../views/MonitoringView.vue'),meta:{title:'设备运行数据'}},
        {path:'alarm-checks',component:()=>import('../views/AlarmCheckView.vue'),meta:{title:'报障核查'}},
        {path:'alarm-check-reviews',component:()=>import('../views/AlarmCheckReviewView.vue'),meta:{title:'核查复核'}},
        {path:'feedback',component:()=>import('../views/FeedbackView.vue'),meta:{title:'服务反馈'}},
        {path:'feedback-assignments',component:()=>import('../views/FeedbackDeskView.vue'),meta:{title:'反馈分派'}},
        {path:'personal-invoices',component:()=>import('../views/PersonalInvoiceView.vue'),meta:{title:'个人发票服务'}},
        {path:'personal-invoice-assignments',component:()=>import('../views/PersonalInvoiceDeskView.vue'),meta:{title:'个人发票分派'}},
        {path:'enterprise-bill-assignments',component:()=>import('../views/EnterpriseBillAssignmentView.vue'),meta:{title:'企业月结分派'}},
        {path:'monthly-preview',component:()=>import('../views/EnterpriseMonthlyPreviewView.vue'),meta:{title:'月结核对预览'}},
        {path:'settlement-invoices',component:()=>import('../views/SettlementInvoiceView.vue'),meta:{title:'运营商票据'}},
        {path:'settlement-invoices/:id(\\d+)',component:()=>import('../views/SettlementInvoiceView.vue'),meta:{title:'结算票据核对',parentPage:'settlement-invoices'}},
        {path:'settlement-carryovers',component:()=>import('../views/SettlementCarryoverView.vue'),meta:{title:'退款跨期扣回'}},
        {path:'settlement-carryovers/refunds/:id(\\d+)',component:()=>import('../views/SettlementCarryoverView.vue'),meta:{title:'跨期核定详情',parentPage:'settlement-carryovers'}},
        {path:'settlement-refunds',component:()=>import('../views/SettlementRefundView.vue'),meta:{title:'退款结算核对'}},
        {path:'settlement-refunds/:id(\\d+)',component:()=>import('../views/SettlementRefundView.vue'),meta:{title:'退款核对详情',parentPage:'settlement-refunds'}},
        {path:'settlement-differences',component:()=>import('../views/SettlementDifferenceView.vue'),meta:{title:'结算差异'}},
        {path:'settlement-late-orders',component:()=>import('../views/SettlementLateView.vue'),meta:{title:'迟到入账核对'}},
        {path:'settlement-late-orders/records',component:()=>import('../views/SettlementSupplementView.vue'),meta:{title:'补结记录',parentPage:'settlement-late-orders'}},
        {path:'settlement-supplements/new',component:()=>import('../views/SettlementSupplementView.vue'),meta:{title:'登记补结',parentPage:'settlement-late-orders'}},
        {path:'settlement-supplements/:id',component:()=>import('../views/SettlementSupplementView.vue'),meta:{title:'补结详情',parentPage:'settlement-late-orders'}},
        {path:'settlement-late-orders/:settlementId(\\d+)/:orderId(\\d+)',component:()=>import('../views/SettlementLateView.vue'),meta:{title:'迟到订单详情',parentPage:'settlement-late-orders'}},
        {path:'settlement-differences/new',component:()=>import('../views/SettlementDifferenceView.vue'),meta:{title:'登记结算差异',parentPage:'settlement-differences'}},
        {path:'settlement-differences/:id(\\d+)',component:()=>import('../views/SettlementDifferenceView.vue'),meta:{title:'差异详情',parentPage:'settlement-differences'}},
        {path:'settlement-assignments',component:()=>import('../views/SettlementAssignmentView.vue'),meta:{title:'结算生成分派',parentPage:'service-assignments'}},
        {path:'settlement-preview',component:()=>import('../views/SettlementPreviewView.vue'),meta:{title:'结算生成预览',parentPage:'settlements'}},
        {path:'settlements/:id(\\d+)',component:()=>import('../views/SettlementDetailView.vue'),meta:{title:'结算核对',parentPage:'settlements'}},
        {path:'settlements/:id(\\d+)/confirmation',component:()=>import('../views/SettlementConfirmationView.vue'),meta:{title:'结算终审',parentPage:'settlements'}},
        { path:'price-reviews/:id/publication', component:()=>import('../views/PricePublicationView.vue'), meta:{title:'价格发布',parentPage:'price-reviews'} },
        { path:'price-reviews', component:()=>import('../views/PriceReviewView.vue'), meta:{title:'价格调整审批'} },
        { path:'price-reviews/:id', component:()=>import('../views/PriceReviewView.vue'), meta:{title:'价格审核详情',parentPage:'price-reviews'} },
        { path: 'tariffs', component: () => import('../views/TariffView.vue'), meta: { title: '计费规则' } },
        { path: '', component: () => import('../views/DashboardView.vue'), meta: { title: '账号工作区', accountHome: true } },
        { path: 'dashboard', component: () => import('../views/DashboardView.vue'), meta: { title: '工作台' } },
        { path: 'stations', component: () => import('../views/StationsView.vue'), meta: { title: '场站信息' } },
        { path: 'notifications', component: () => import('../views/NotificationsView.vue'), meta: { title: '我的通知' } },
        { path: 'devices', component: () => import('../views/BusinessListView.vue'), props: { kind: 'devices' }, meta: { title: '设备信息' } },
        { path: 'devices/:id', component: () => import('../views/DeviceDetailView.vue'), meta: { title: '设备档案', parentPage: 'devices' } },
        { path: 'asset-changes', component: () => import('../views/AssetChangesView.vue'), meta: { title: '设备变更' } },
        { path: 'wallet', component: () => import('../views/WalletView.vue'), meta: { title: '账户余额' } },
        { path: 'fleet-orders', component: () => import('../views/BusinessListView.vue'), props: { kind: 'fleetOrders' }, meta: { title: '车队订单明细' } },
        { path: 'monthly-bills', component: () => import('../views/BusinessListView.vue'), props: { kind: 'monthlyBills' }, meta: { title: '企业月结账单' } },
        { path: 'monthly-bills/:id', component: () => import('../views/EnterpriseBillDetailView.vue'), meta: { title: '企业账单详情', parentPage: 'monthly-bills' } },
        { path: 'orders', component: () => import('../views/BusinessListView.vue'), props: { kind: 'orders' }, meta: { title: '我的充电订单' } },
        { path: 'orders/:id(\\d+)', component: () => import('../views/OrderDetailView.vue'), meta: { title: '订单详情', parentPage: 'orders' } },
        { path: 'charging/start', component: () => import('../views/ChargingView.vue'), meta: { title: '开始充电' } },
        { path: 'charging/:id', component: () => import('../views/ChargingView.vue'), meta: { title: '充电进度', parentPage: 'charging/current' } },
        { path: 'alarms', component: () => import('../views/BusinessListView.vue'), props: { kind: 'alarms' }, meta: { title: '待处理告警' } },
        { path: 'settlements', component: () => import('../views/BusinessListView.vue'), props: { kind: 'settlements' }, meta: { title: '结算台账' } },
        { path: 'enterprise-cards', component: () => import('../views/BusinessListView.vue'), props: { kind: 'cards' }, meta: { title: '企业卡管理' } },
        { path: 'enterprise-payment-submissions', component: () => import('../views/EnterprisePaymentView.vue'), meta: { title: '企业收款核验' } },
        { path: 'monthly-bills/:id/payments', component: () => import('../views/EnterprisePaymentView.vue'), meta: { title: '付款申报', parentPage: 'monthly-bills' } },
        { path: 'enterprise-service-reviews', component: () => import('../views/EnterpriseReviewView.vue'), meta: { title: '企业申请审核' } },
        { path: 'service-applications', component: () => import('../views/EnterpriseApplicationView.vue'), meta: { title: '企业服务申请' } },
        { path: 'fleet-invitations', component: () => import('../views/FleetInvitationView.vue'), meta: { title: '车队邀请' } },
        { path: 'fleet', component: () => import('../views/EnterpriseFleetView.vue'), props: { kind: 'members' }, meta: { title: '车队成员管理' } },
        { path: 'vehicles', component: () => import('../views/PersonalVehiclesView.vue'), meta: { title: '我的车辆' } },
        { path: 'vehicles/bindings', component: () => import('../views/EnterpriseFleetView.vue'), props: { kind: 'bindings' }, meta: { title: '车辆绑定' } },
        { path: 'quotas', component: () => import('../views/EnterpriseFleetView.vue'), props: { kind: 'quotas' }, meta: { title: '月度用车额度' } },
        { path: 'workorders/:id(\\d+)', component: () => import('../views/WorkOrderDetailView.vue'), meta: { title: '工单详情', parentPage: 'workorders' } },
        { path: 'staff-stations', component: () => import('../views/StaffingView.vue'), props: { kind: 'assignments' }, meta: { title: '员工场站分配' } },
        { path: 'duties', component: () => import('../views/StaffingView.vue'), props: { kind: 'duties' }, meta: { title: '工程师值班管理' } },
        { path: 'service-assignments', component: () => import('../views/ServiceAssignmentView.vue'), meta: { title: '业务事项分派' } },
        { path: 'order-exceptions', component: () => import('../views/ServiceCaseView.vue'), props: { kind: 'exceptions' }, meta: { title: '订单异常处理' } },
        { path: 'order-exceptions/:id(\\d+)', component: () => import('../views/ServiceCaseView.vue'), props: { kind: 'exceptions' }, meta: { title: '订单异常处理', parentPage: 'order-exceptions' } },
        { path: 'refunds', component: () => import('../views/ServiceCaseView.vue'), props: { kind: 'refunds' }, meta: { title: '余额退款' } },
        { path: 'refunds/:id(\\d+)', component: () => import('../views/ServiceCaseView.vue'), props: { kind: 'refunds' }, meta: { title: '余额退款', parentPage: 'refunds' } },
        { path: 'workorders', component: () => import('../views/BusinessListView.vue'), props: { kind: 'workorders' }, meta: { title: '维修工单' } },
        { path: 'modules/:key', component: () => import('../views/ModulePlaceholderView.vue') },
      ],
    },
    { path: '/403', component: () => import('../views/ErrorView.vue'), props: { status: 403 }, meta: { errorPage: true } },
    { path: '/404', component: () => import('../views/ErrorView.vue'), props: { status: 404 }, meta: { errorPage: true } },
    { path: '/:pathMatch(.*)*', redirect: '/404' },
  ],
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  if (to.meta.errorPage) return true
  if (to.meta.public) {
    document.title = '登录 · 充电运营服务平台'
    if (!auth.token) return true
    if (!auth.loaded) {
      try {
        await auth.loadSession()
      } catch {
        return true
      }
    }
    return '/'
  }
  if (!auth.token) return { path: '/login', query: { redirect: to.fullPath } }
  if (!auth.loaded) {
    try {
      await auth.loadSession()
    } catch {
      return { path: '/login', query: { redirect: to.fullPath } }
    }
  }
  if (!auth.user) return '/login'
  const redirect = portalRedirect(portalBase(auth.user.role_code), auth.groups, {
    path: to.path, fullPath: to.fullPath, portal: to.params.portal,
    accountHome: to.meta.accountHome || (typeof to.meta.parentPage === 'string'
      && canOpenPath(auth.groups, `/${portalBase(auth.user.role_code)}/${to.meta.parentPage}`)),
  })
  if (redirect) return redirect
  document.title = `${String(to.meta.title ?? auth.moduleFor(String(to.params.key ?? ''))?.label ?? '工作台')} · 充电运营服务平台`
  return true
})

export default router
