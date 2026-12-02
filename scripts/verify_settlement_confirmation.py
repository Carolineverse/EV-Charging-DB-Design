"""Final-review acceptance on new, isolated facts; all writes roll back."""
import os
import re
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy.exc import DBAPIError

from evplatform.billing import price_order
from evplatform.db import create_engine_from_env
from evplatform.device_service import price_completed
from evplatform.payments import record_payment, request_refund, complete_refund
from evplatform.web.app import create_app
from evplatform.web.access import load_account_context
from evplatform.web.settlement_confirmation_routes import inspect
from create_difference_acceptance_fixture import original_rows, assert_original_rows
from verify_v4_pricing import fixture


def run():
    os.environ.update(EV_SETTLEMENT_GENERATION_ENABLED='1', EV_SETTLEMENT_DIFFERENCES_ENABLED='1', EV_SETTLEMENT_CONFIRMATION_ENABLED='1')
    engine = create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'
        # Inspect installed code, never silently replace it while testing.
        actual = c.execute(text("SELECT OBJECT_DEFINITION(OBJECT_ID('dbo.usp_ConfirmSettlement'))")).scalar_one()
        source = (Path(__file__).resolve().parents[1]/'04_SQL脚本与数据库实施/sql/routines/d_flows.sql').read_text(encoding='utf-8')
        expected = source.split('CREATE PROCEDURE dbo.usp_ConfirmSettlement',1)[1].split('\nGO',1)[0]
        def body(v):
            v = re.sub(r'CREATE\s+(?:OR\s+ALTER\s+)?PROCEDURE\s+dbo.usp_ConfirmSettlement', '', v, flags=re.I)
            v = re.sub(r'--[^\n]*', '', v.replace('\r\n','\n'))
            return ''.join(v.split()).strip()
        assert body(actual) == body(expected), 'Installed confirmation differs from repository; inspect first'
        before = original_rows(c)
        accounts = dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03','demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01','demo_price_reviewer_r01')")).all())
        c.rollback()
        tx = c.begin()
        try:
            app = create_app(session_factory=lambda: Session(bind=c, join_transaction_mode='create_savepoint'))
            with TestClient(app, raise_server_exceptions=False) as client:
                def h(name): return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
                admin, service = h('demo_admin_r01'), h('demo_settlement_r03')
                def call(method,url,who,**kw):
                    r = client.request(method,url,headers=who,**kw)
                    assert r.status_code == 200, f'{url}: {r.status_code} {r.text}'
                    return r.json()
                def new_bill():
                    with Session(bind=c,join_transaction_mode='create_savepoint') as s:
                        oid = fixture(s,start=datetime(2026,11,1,10),free=0)
                        price_completed(s,oid)
                        priced = price_order(s,order_id=oid)
                        payment = record_payment(s,order_id=oid,pay_channel='OTHER',transaction_no='ROLLBACK-CONFIRM-'+uuid4().hex,pay_amount=priced.payable_amount)
                        station = s.execute(text('SELECT opening_station_id FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':oid}).scalar_one()
                        now = s.execute(text('SELECT SYSDATETIME()')).scalar_one()
                        s.execute(text("INSERT dbo.OperatorSettlementRate(station_id,platform_rate,effective_from,status) VALUES(:st,.2,'20260101','ACTIVE')"),{'st':station})
                        s.commit()
                    query = {'station_id':station,'period_month':'202611'}
                    call('POST','/api/admin/settlement-assignments',admin,json={**query,'account_id':accounts['demo_settlement_r03'],'start':(now-timedelta(minutes=1)).isoformat()})
                    p = call('GET','/api/settlement-generation/preview',service,params=query)
                    generated = call('POST','/api/settlement-generation/generate',service,json={**query,'preview_hash':p['preview_hash'],'request_id':str(uuid4())})
                    return int(generated['settlement_id']),oid,payment.payment_id
                def review(sid): return call('GET',f'/api/settlements/{sid}/confirmation',admin)
                def register(sid,oid,amount):
                    return call('POST','/api/settlement-differences',service,json={'settlement_id':sid,'order_id':oid,'difference_type':1,
                        'amount':str(amount),'reason':'独立回滚验收双方核对单','request_id':str(uuid4())})['difference_id']
                def decision(did,sid,approve):
                    return call('POST',f'/api/settlement-differences/{did}/decision',admin,json={'decision':'APPROVED' if approve else 'REJECTED',
                        'evidence':'独立回滚验收核对依据','opinion':'按核定差额处理','expected_payable':review(sid)['summary']['payable_amount']})
                def body_for(sid): return {'evidence':'运营商验收对账确认单，不涉及外部转账','review_hash':review(sid)['review_hash'],'request_id':str(uuid4())}

                sid,oid,pid = new_bill()
                url = f'/api/settlements/{sid}/confirmation'
                p = review(sid)
                assert p['can_confirm'] and not p['blockers'] and p['review_hash']==review(sid)['review_hash']
                assert not call('GET',url,service)['can_confirm']
                base = D(p['summary']['payable_amount'])
                body = body_for(sid)
                assert client.get(url).status_code == 401
                for name in ('demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01'):
                    assert client.get(url,headers=h(name)).status_code==403
                    assert client.post(url,headers=h(name),json=body).status_code==403
                assert client.post(url,headers=service,json=body).status_code==403
                assert client.post(url,headers=h('demo_price_reviewer_r01'),json=body).status_code==403
                assert client.post(url,headers=admin,json={**body,'evidence':' '}).status_code==422
                assert client.post(url,headers=admin,json={**body,'review_hash':'0'*64}).status_code==409
                did=register(sid,oid,'1.25')
                assert any(i['code']=='PENDING_DIFFERENCE' for i in review(sid)['blockers'])
                assert client.post(url,headers=admin,json=body).status_code==409
                decision(did,sid,False)
                assert client.post(url,headers=admin,json=body).status_code==409, 'Old review hash accepted'
                body=body_for(sid)
                with patch('evplatform.web.settlement_confirmation_routes.log_operation',side_effect=RuntimeError('audit failure')):
                    r=client.post(url,headers=admin,json=body)
                    assert r.status_code==500,r.text
                assert c.execute(text('SELECT status FROM dbo.SettlementStatement WHERE settlement_id=:id'),{'id':sid}).scalar_one()==0
                with patch.dict(os.environ,{'EV_SETTLEMENT_CONFIRMATION_ENABLED':'0'}):
                    assert client.post(url,headers=admin,json=body).status_code==503
                    assert not review(sid)['can_confirm']
                result=call('POST',url,admin,json=body)
                assert result['status']==1 and not result['is_idempotent']
                assert call('POST',url,admin,json=body)['is_idempotent']
                assert client.post(url,headers=admin,json={**body,'evidence':'覆盖旧确认'}).status_code==409
                assert client.post(url,headers=admin,json={**body,'request_id':str(uuid4())}).status_code==409
                assert D(review(sid)['summary']['payable_amount'])==base
                assert not review(sid)['can_confirm']
                assert client.post('/api/settlement-differences',headers=service,json={'settlement_id':sid,'order_id':oid,'difference_type':1,'amount':'1','reason':'应拒绝锁账后修改','request_id':str(uuid4())}).status_code==409
                print('PASS clean/stale review, pending differences, staff/role separation, evidence, disabled gate, audit rollback, confirmation, idempotency and locked adjustment')

                # Zero payable comes from an approved settlement adjustment, not
                # fabricated zero payments or changed original fee snapshots.
                zero,zoid,_=new_bill()
                zbase=D(review(zero)['summary']['payable_amount'])
                decision(register(zero,zoid,-zbase),zero,True)
                result=call('POST',f'/api/settlements/{zero}/confirmation',admin,json=body_for(zero))
                assert result['status']==2
                assert review(zero)['summary']['completed_at'] is not None
                own,_,_=new_bill()
                c.execute(text('UPDATE dbo.SettlementStatement SET created_by=:actor WHERE settlement_id=:id'),{'actor':accounts['demo_admin_r01'],'id':own})
                assert any(i['code']=='SELF_REVIEW' for i in review(own)['blockers'])
                assert client.post(f'/api/settlements/{own}/confirmation',headers=admin,json=body_for(own)).status_code==409

                refunded,roid,rpid=new_bill()
                with Session(bind=c,join_transaction_mode='create_savepoint') as s:
                    s.begin()
                    rf=request_refund(s,payment_id=rpid,refund_no='ROLLBACK-CONFIRM-RF-'+uuid4().hex,refund_amount=D('1'),reason='独立退款终审验收')
                    s.commit()
                assert any(i['code']=='REFUND_PROCESSING' for i in review(refunded)['blockers'])
                assert client.post(f'/api/settlements/{refunded}/confirmation',headers=admin,json=body_for(refunded)).status_code==409
                with Session(bind=c,join_transaction_mode='create_savepoint') as s:
                    s.begin()
                    complete_refund(s,refund_id=rf.refund_id,final_status='SUCCESS')
                    s.commit()
                assert any(i['code']=='REFUND_UNRESOLVED' for i in review(refunded)['blockers'])
                assert client.post(f'/api/settlements/{refunded}/confirmation',headers=admin,json=body_for(refunded)).status_code==409
                # Existing DB type-4 workflow, solely on the new rollback bill.
                # No new web refund-adjustment capability is exposed here.
                c.execute(text('''DECLARE @d bigint; EXEC dbo.usp_RegisterDifference @settlement_id=:sid,@order_id=:oid,
                    @difference_type=4,@difference_amount=-.50,@refund_id=:rf,@created_by=:actor,@difference_id=@d OUTPUT;
                    EXEC dbo.usp_CloseDifference @d,:admin,N'双方核定本笔运营商承担0.50元',N'独立回滚验收扣回';'''),
                    {'sid':refunded,'oid':roid,'rf':rf.refund_id,'actor':accounts['demo_settlement_r03'],'admin':accounts['demo_admin_r01']})
                assert review(refunded)['can_confirm'], review(refunded)['blockers']
                assert call('POST',f'/api/settlements/{refunded}/confirmation',admin,json=body_for(refunded))['status']==1
                print('PASS zero internal completion, no self-review, processing and unresolved refunds blocked, individually approved successful refund can proceed')

                # Protect source changes without rewriting historical snapshots.
                changed,coid,_=new_bill()
                old=body_for(changed)
                c.execute(text('UPDATE dbo.ChargingOrder SET energy_kwh=energy_kwh+1 WHERE order_id=:id'),{'id':coid})
                assert any(i['code'] in ('SOURCE_CHANGED','SOURCE_INVALID') for i in review(changed)['blockers'])
                assert client.post(f'/api/settlements/{changed}/confirmation',headers=admin,json=old).status_code==409
                print('PASS changed source blocks final review; no automatic snapshot repair')
        finally:
            if tx.is_active: tx.rollback()
        assert assert_original_rows(c,before)=={}, 'Rollback left new data'
        print('PASS all fixture bills/orders/refunds/adjustments/confirmations/audits rolled back; all original rows in all tables unchanged')
        # Independent committed-record lock probe. Both connections only read
        # and acquire transaction locks; neither confirms nor changes old rows.
        target=c.execute(text('''SELECT TOP(1) s.settlement_id,d.order_id FROM dbo.SettlementStatement s
            JOIN dbo.SettlementDetail d ON d.settlement_id=s.settlement_id ORDER BY s.settlement_id DESC''')).one()
        c.rollback()
        with Session(engine) as holder:
            actor=load_account_context(holder,accounts['demo_admin_r01'])
            inspect(holder,target.settlement_id,actor,write=True)
            with engine.connect() as competing:
                competing.exec_driver_sql('SET LOCK_TIMEOUT 500')
                try:
                    competing.execute(text('SELECT order_id FROM dbo.ChargingOrder WITH(UPDLOCK,HOLDLOCK) WHERE order_id=:id'),{'id':target.order_id}).all()
                    raise AssertionError('Competing refund writer was not blocked by confirmation order lock')
                except DBAPIError as exc:
                    assert '1222' in str(exc), 'Unexpected lock failure'
                finally:
                    competing.rollback()
                    competing.exec_driver_sql('SET LOCK_TIMEOUT -1')
                    competing.rollback()
            holder.rollback()
        assert assert_original_rows(c,before)=={}
        print('PASS independent connections: final review holds the same order lock required by refund/payment writers; no old records written')
    engine.dispose()


if __name__=='__main__': run()
