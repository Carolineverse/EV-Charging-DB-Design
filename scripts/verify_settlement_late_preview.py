"""Real SQL/API late-paid read-only acceptance. Every fixture is rolled back."""
import argparse
from datetime import datetime, timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from evplatform.db import create_engine_from_env
from evplatform.billing import price_order
from evplatform.device_service import price_completed
from evplatform.payments import record_payment, request_refund, complete_refund
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows, assert_original_rows
from verify_v4_pricing import fixture


def run(browser=False):
    engine = create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'
        before = original_rows(c)
        schema_count = c.execute(text('SELECT COUNT(*) FROM sys.tables')).scalar_one()
        supplement = c.execute(text("SELECT OBJECT_ID('dbo.SettlementSupplement')")).scalar_one()
        accounts = dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03','demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01','demo_price_reviewer_r01')")).all())
        now = c.execute(text('SELECT SYSDATETIME()')).scalar_one()
        # Derive an already-ended consumption month and two later ended months.
        current = datetime(now.year, now.month, 1)
        months = []
        for _ in range(4):
            current = (current-timedelta(days=1)).replace(day=1)
            months.append(current)
        origin_month, target_month = months[3], months[2]
        confirmed = months[2]+timedelta(days=1)
        c.rollback()
        tx = c.begin()
        try:
            s = Session(bind=c, join_transaction_mode='create_savepoint')
            app = create_app(session_factory=lambda: Session(bind=c, join_transaction_mode='create_savepoint'))
            with TestClient(app, raise_server_exceptions=False) as client:
                def h(name):return {'Authorization': 'Bearer '+app.state.token_service.create(accounts[name])[0]}
                admin, service = h('demo_admin_r01'), h('demo_settlement_r03')
                def call(path, who=service, status=200, **kwargs):
                    r=client.get('/api'+path, headers=who, **kwargs)
                    assert r.status_code==status, (path,r.status_code,r.text)
                    return r.json()
                before_total = call('/settlement-late-orders')['total']
                def make(assignee=None, state=1, refund=False, paid=True):
                    oid=fixture(s,start=origin_month+timedelta(days=9,hours=10),free=0,minimum='0')
                    price_completed(s,oid)
                    price=price_order(s,order_id=oid)
                    pid=None
                    if paid:
                        pid=record_payment(s,order_id=oid,pay_channel='OTHER',transaction_no='LATE-ROLLBACK-'+uuid4().hex,pay_amount=price.payable_amount).payment_id
                    station=s.execute(text('SELECT opening_station_id FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':oid}).scalar_one()
                    s.execute(text('UPDATE dbo.ChargingStation SET station_name=:name WHERE station_id=:id'),{'name':'顺义物流园充电站 · 迟到核对验收','id':station})
                    sid=s.execute(text('''INSERT dbo.SettlementStatement(station_id,period_month,platform_rate,status,assigned_account_id,created_by,created_at,confirmed_by,confirmed_at,confirmation_evidence)
                        OUTPUT inserted.settlement_id VALUES(:station,:month,.2,:state,:actor,:actor,:created,:admin,:confirmed,N'临时回滚验收：原账单已确认')'''),
                        {'station':station,'month':origin_month.strftime('%Y%m'),'state':state,'actor':assignee or accounts['demo_settlement_r03'],'created':confirmed-timedelta(hours=1),'confirmed':confirmed,'admin':accounts['demo_admin_r01']}).scalar_one()
                    if refund:
                        rid=request_refund(s,payment_id=pid,refund_no='LATE-REFUND-'+uuid4().hex,refund_amount=D('1'),reason='临时迟到订单退款核对').refund_id
                        complete_refund(s,refund_id=rid,final_status='SUCCESS')
                    s.commit()
                    return oid,sid,station,pid
                oid,sid,station,pid=make()
                path=f'/settlement-late-orders/{sid}/{oid}'
                info=call(path)
                assert not info['writes_enabled'] and not info['order']['issues']
                order=info['order']
                expected=D(order['electricity_base'])+D(order['service_total'])-(D(order['service_total'])*D('.2')).quantize(D('.01'),rounding=ROUND_HALF_UP)
                assert D(order['estimated_income'])==expected
                assert call('/settlement-late-orders')['total']==before_total+1
                assert client.get('/api'+path).status_code==401
                for role in ('demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01','demo_price_reviewer_r01'):
                    call(path,h(role),403)
                    call('/settlement-late-orders',h(role),403)
                call(path,admin)
                assert client.post('/api'+path,headers=service,json={}).status_code==405
                call('/settlement-late-orders?period_month=202613',status=422)
                call('/settlement-late-orders?page=0',status=422)
                other,other_sid,_,_=make(accounts['demo_admin_r01'])
                other_path=f'/settlement-late-orders/{other_sid}/{other}'
                call(other_path,status=404);call(other_path,admin)
                c.execute(text("INSERT dbo.SettlementReviewCase(order_id,period_month,reason_code,assigned_account_id,status) VALUES(:oid,:month,'PAYMENT_FAILED',:actor,'PENDING')"),{'oid':other,'month':origin_month.strftime('%Y%m'),'actor':accounts['demo_settlement_r03']})
                call(other_path,status=404)
                c.execute(text("INSERT dbo.SettlementReviewCase(order_id,period_month,reason_code,assigned_account_id,status) VALUES(:oid,:month,'LATE_PAID',:actor,'PENDING')"),{'oid':other,'month':origin_month.strftime('%Y%m'),'actor':accounts['demo_settlement_r03']})
                call(other_path)
                blocked,blocked_sid,_,_=make(refund=True)
                assert call(f'/settlement-late-orders/{blocked_sid}/{blocked}')['order']['category']=='BLOCKED'
                assert call('/settlement-late-orders?category=BLOCKED')['counts']['BLOCKED']>=1
                pending,pending_sid,_,_=make(state=0)
                unpaid,unpaid_sid,_,_=make(paid=False)
                call(f'/settlement-late-orders/{pending_sid}/{pending}',admin,404)
                call(f'/settlement-late-orders/{unpaid_sid}/{unpaid}',admin,404)
                # A valid later bill is selectable only when assigned and in the same station.
                def target(month,assignee,status=0,st=station):
                    return c.execute(text('''INSERT dbo.SettlementStatement(station_id,period_month,platform_rate,status,assigned_account_id,created_by)
                        OUTPUT inserted.settlement_id VALUES(:station,:month,.8,:status,:actor,:actor)'''),{'station':st,'month':month,'actor':assignee,'status':status}).scalar_one()
                target_id=target(target_month.strftime('%Y%m'),accounts['demo_settlement_r03'])
                target(months[1].strftime('%Y%m'),accounts['demo_admin_r01'])
                target(now.strftime('%Y%m'),accounts['demo_settlement_r03'])
                assert [r['settlement_id'] for r in call(path)['targets']]==[str(target_id)]
                assert D(call(path)['order']['platform_rate'])==D('.2'), 'Later rate must not replace original statement rate'
                # Existing normal inclusion must remove the candidate instead of counting its income twice.
                c.execute(text('''INSERT dbo.SettlementDetail(settlement_id,order_id,ended_at_snapshot,settled_at_snapshot,energy_snapshot,electricity_base,service_base,minimum_adjustment,settlement_source,refund_state_snapshot,eligibility_checked_at)
                    SELECT :sid,order_id,ended_at,settled_at,energy_kwh,electricity_base,service_base,minimum_adjustment,settlement_source,refund_state_snapshot,eligibility_checked_at FROM dbo.v_OrderSettlementSource WHERE order_id=:oid'''),{'sid':sid,'oid':oid})
                call(path,status=404)
                c.execute(text('DELETE dbo.SettlementDetail WHERE order_id=:oid'),{'oid':oid})
                c.execute(text('UPDATE dbo.SettlementStatement SET confirmed_at=DATEADD(second,1,SYSDATETIME()) WHERE settlement_id=:sid'),{'sid':sid})
                call(path,status=404)
                c.execute(text('UPDATE dbo.SettlementStatement SET confirmed_at=:at WHERE settlement_id=:sid'),{'sid':sid,'at':confirmed})
                # Revoking the required ledger scope immediately denies even an assigned review case.
                role=c.execute(text("SELECT role_id FROM dbo.SysRole WHERE role_code='R03'")).scalar_one()
                c.execute(text("UPDATE rp SET status=0 FROM dbo.RolePermission rp JOIN dbo.SysPermission p ON p.permission_id=rp.permission_id WHERE rp.role_id=:role AND p.permission_code='SETTLEMENT_VIEW'"),{'role':role})
                call(other_path,status=403)
                c.execute(text("UPDATE rp SET status=1 FROM dbo.RolePermission rp JOIN dbo.SysPermission p ON p.permission_id=rp.permission_id WHERE rp.role_id=:role AND p.permission_code='SETTLEMENT_VIEW'"),{'role':role})
                print('PASS original-month frozen rate, exact income, timeline eligibility, refund blockers and ended later bill scope')
                print('PASS anonymous/four-role denial, bill-or-specific-late-case assignment, grant revocation, normal inclusion exclusion and no write endpoint')
                if browser:
                    from rollback_browser import serve
                    browser_app=create_app(session_factory=lambda: Session(bind=c,join_transaction_mode='create_savepoint'))
                    print(f'BROWSER late order /service/settlement-late-orders/{sid}/{oid}',flush=True)
                    serve(browser_app,'settlement-late')
            s.close()
        finally:
            if tx.is_active:tx.rollback()
        assert assert_original_rows(c,before)=={}
        assert c.execute(text('SELECT COUNT(*) FROM sys.tables')).scalar_one()==schema_count
        assert c.execute(text("SELECT OBJECT_ID('dbo.SettlementSupplement')")).scalar_one()==supplement
        print('PASS all original records, amounts, permissions and schema unchanged after full rollback')
    engine.dispose()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--browser',action='store_true')
    run(parser.parse_args().browser)
