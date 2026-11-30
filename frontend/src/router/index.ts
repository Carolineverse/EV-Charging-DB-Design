import { createMemoryHistory, createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { portalBase, portalRedirect } from '../access'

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
        { path: '', component: () => import('../views/DashboardView.vue'), meta: { title: '账号工作区', accountHome: true } },
        { path: 'dashboard', component: () => import('../views/DashboardView.vue'), meta: { title: '工作台' } },
        { path: 'stations', component: () => import('../views/StationsView.vue'), meta: { title: '场站信息' } },
        { path: 'notifications', component: () => import('../views/NotificationsView.vue'), meta: { title: '我的通知' } },
        { path: 'devices', component: () => import('../views/BusinessListView.vue'), props: { kind: 'devices' }, meta: { title: '设备信息' } },
        { path: 'wallet', component: () => import('../views/WalletView.vue'), meta: { title: '账户余额' } },
        { path: 'fleet-orders', component: () => import('../views/BusinessListView.vue'), props: { kind: 'fleetOrders' }, meta: { title: '车队订单明细' } },
        { path: 'monthly-bills', component: () => import('../views/BusinessListView.vue'), props: { kind: 'monthlyBills' }, meta: { title: '企业月结账单' } },
        { path: 'orders', component: () => import('../views/BusinessListView.vue'), props: { kind: 'orders' }, meta: { title: '我的充电订单' } },
        { path: 'alarms', component: () => import('../views/BusinessListView.vue'), props: { kind: 'alarms' }, meta: { title: '待处理告警' } },
        { path: 'settlements', component: () => import('../views/BusinessListView.vue'), props: { kind: 'settlements' }, meta: { title: '结算台账' } },
        { path: 'enterprise-cards', component: () => import('../views/BusinessListView.vue'), props: { kind: 'cards' }, meta: { title: '企业卡管理' } },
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
    path: to.path, fullPath: to.fullPath, portal: to.params.portal, accountHome: to.meta.accountHome,
  })
  if (redirect) return redirect
  document.title = `${String(to.meta.title ?? auth.moduleFor(String(to.params.key ?? ''))?.label ?? '工作台')} · 充电运营服务平台`
  return true
})

export default router
