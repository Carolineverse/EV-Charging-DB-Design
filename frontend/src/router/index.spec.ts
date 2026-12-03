import { beforeEach, describe, expect, it, vi } from 'vitest'

const auth = vi.hoisted(() => ({
  token: null as string | null,
  loaded: true,
  user: null as { role_code: 'R01' | 'R02' | 'R03' | 'R04' | 'R05' } | null,
  groups: [] as { group: string; items: { path: string }[] }[],
  moduleFor: () => undefined,
}))
vi.mock('../stores/auth', () => ({ useAuthStore: () => auth }))
import router from './index'

beforeEach(() => {
  vi.stubGlobal('document', { title: '' })
  auth.token = null
  auth.user = null
  auth.groups = []
})

describe('application entry routing', () => {
  it('does not grant coupon or parts pages through unrelated wallet and workorder menus', async () => {
    auth.token='test-token';auth.user={role_code:'R04'}
    auth.groups=[{group:'个人服务',items:[{path:'/driver/wallet'}]}]
    await router.push('/driver/coupons')
    expect(router.currentRoute.value.path).toBe('/403')
    auth.user={role_code:'R02'}
    auth.groups=[{group:'设备运维',items:[{path:'/engineer/workorders'}]}]
    await router.push('/engineer/parts-replacements')
    expect(router.currentRoute.value.path).toBe('/403')
  })
  it('denies late-order and supplement pages through an unrelated ledger menu', async () => {
    auth.token='test-token';auth.user={role_code:'R03'}
    auth.groups=[{group:'财务结算',items:[{path:'/service/settlements'}]}]
    for(const path of ['/service/settlement-late-orders/1/2','/service/settlement-supplements/new','/service/settlement-supplements/example']){
      await router.push(path)
      expect(router.currentRoute.value.path).toBe('/403')
    }
  })
  it('recognizes refund reconciliation under its own granted menu', () => {
    for(const portal of ['admin','service']){
      const route=router.resolve(`/${portal}/settlement-refunds/1`)
      expect(route.meta.parentPage).toBe('settlement-refunds')
    }
  })
  it('does not grant refund handling through settlement viewing alone', async () => {
    auth.token='test-token';auth.user={role_code:'R03'}
    auth.groups=[{group:'财务结算',items:[{path:'/service/settlements'}]}]
    await router.push('/service/settlement-refunds/1')
    expect(router.currentRoute.value.path).toBe('/403')
  })
  it('recognizes final review under the existing settlement ledger grant', () => {
    for(const portal of ['admin','service']){
      const route=router.resolve(`/${portal}/settlements/53/confirmation`)
      expect(route.meta.parentPage).toBe('settlements')
      expect(route.meta.title).toBe('结算终审')
    }
  })

  it('denies final review when the account has no settlement ledger grant', async () => {
    auth.token='test-token';auth.user={role_code:'R03'}
    auth.groups=[{group:'工作台',items:[{path:'/service/dashboard'}]}]
    await router.push('/service/settlements/53/confirmation')
    expect(router.currentRoute.value.path).toBe('/403')
  })

  it('recognizes settlement details under the existing ledger permission', () => {
    for(const portal of ['admin','service']){
      const route=router.resolve(`/${portal}/settlements/5`)
      expect(route.meta.parentPage).toBe('settlements')
      expect(route.meta.title).toBe('结算核对')
    }
  })

  it('denies settlement detail access without a ledger menu grant', async () => {
    auth.token='test-token';auth.user={role_code:'R03'}
    auth.groups=[{group:'工作台',items:[{path:'/service/dashboard'}]}]
    await router.push('/service/settlements/5')
    expect(router.currentRoute.value.path).toBe('/403')
  })
  it('recognizes publication preparation as a child of the existing review permission', () => {
    const route=router.resolve('/admin/price-reviews/example/publication')
    expect(route.meta.parentPage).toBe('price-reviews')
    expect(route.meta.title).toBe('价格发布')
  })

  it('denies publication preparation when the account cannot open reviews', async () => {
    auth.token='test-token'
    auth.user={role_code:'R01'}
    auth.groups=[{group:'工作台',items:[{path:'/admin/dashboard'}]}]
    await router.push('/admin/price-reviews/example/publication')
    expect(router.currentRoute.value.path).toBe('/403')
  })
  it('keeps the root and legacy entry points out of the 404 catch-all', () => {
    for (const path of ['/', '/dashboard', '/stations', '/notifications', '/modules/orders']) {
      const route = router.resolve(path)
      expect(route.matched[0]?.redirect).toBeUndefined()
    }
    expect(router.resolve('/missing-page').matched[0]?.redirect).toBe('/404')
  })
  it('binds coupon checkout to the existing charging progress entry', () => {
    expect(router.resolve('/driver/charging/123/checkout').meta.parentPage).toBe('charging/current')
  })
  it('does not expose charging checkout through coupon or wallet navigation alone', async () => {
    auth.token='test-token';auth.user={role_code:'R04'}
    auth.groups=[{group:'我的账户',items:[{path:'/driver/wallet'},{path:'/driver/coupons'}]}]
    await router.push('/driver/charging/123/checkout')
    expect(router.currentRoute.value.path).toBe('/403')
  })

  it('takes a signed-out visitor from root to login', async () => {
    await router.push('/')
    expect(router.currentRoute.value.path).toBe('/login')
  })

  it.each([
    ['R01', 'admin'], ['R02', 'engineer'], ['R03', 'service'],
    ['R04', 'driver'], ['R05', 'enterprise'],
  ] as const)('takes %s from root to its dashboard', async (role, prefix) => {
    auth.token = 'test-token'
    auth.user = { role_code: role }
    auth.groups = [{ group: '工作台', items: [{ path: `/${prefix}/dashboard` }] }]
    await router.push('/404')
    await router.push('/')
    expect(router.currentRoute.value.path).toBe(`/${prefix}/dashboard`)
  })
})
