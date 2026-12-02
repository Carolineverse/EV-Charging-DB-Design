"""Difference register/review acceptance. Every new fixture and adjustment rolls back."""
import os
from datetime import datetime,timedelta
from decimal import Decimal
from uuid import uuid4
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from evplatform.billing import price_order
from evplatform.device_service import price_completed
from evplatform.payments import record_payment
from verify_v4_pricing import fixture,snapshot

EXTRA=('SettlementStatement','SettlementDetail','ReconciliationDifference','SettlementReviewCase','SettlementCarryoverAdjustment','ServiceCaseAssignment','OperatorSettlementRate')
def extra(c):return {t:sorted(map(tuple,c.execute(text('SELECT * FROM dbo.'+t)).all()),key=repr) for t in EXTRA}

def run():
    os.environ.update(EV_SETTLEMENT_GENERATION_ENABLED='1',EV_SETTLEMENT_DIFFERENCES_ENABLED='1')
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=snapshot(c);extra_before=extra(c)
        accounts=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03','demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01')")).all())
        c.rollback();outer=c.begin()
        try:
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            with TestClient(app,raise_server_exceptions=False) as client:
                def h(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
                admin,service=h('demo_admin_r01'),h('demo_settlement_r03')
                opts=client.get('/api/admin/settlement-assignments/options',headers=admin).json()
                other=next(r['account_id'] for r in opts['staff'] if int(r['account_id'])!=accounts['demo_settlement_r03'])
                other_headers={'Authorization':'Bearer '+app.state.token_service.create(int(other))[0]}
                with Session(bind=c,join_transaction_mode='create_savepoint') as s:
                    oid=fixture(s,start=datetime(2026,11,1,10),free=0);price_completed(s,oid);priced=price_order(s,order_id=oid)
                    record_payment(s,order_id=oid,pay_channel='OTHER',transaction_no='ROLLBACK-DIFF-'+uuid4().hex,pay_amount=priced.payable_amount)
                    station=s.execute(text('SELECT opening_station_id FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':oid}).scalar_one()
                    now=s.execute(text('SELECT SYSDATETIME()')).scalar_one()
                    s.execute(text("INSERT dbo.OperatorSettlementRate(station_id,platform_rate,effective_from,status) VALUES(:station,.2,'20260101','ACTIVE')"),{'station':station})
                    s.commit()
                assigned=client.post('/api/admin/settlement-assignments',headers=admin,json={'station_id':station,'period_month':'202611','account_id':accounts['demo_settlement_r03'],'start':(now-timedelta(minutes=1)).isoformat()})
                assert assigned.status_code==200,assigned.text
                query={'station_id':station,'period_month':'202611'}
                preview=client.get('/api/settlement-generation/preview',headers=service,params=query).json()
                generated=client.post('/api/settlement-generation/generate',headers=service,json={**query,'preview_hash':preview['preview_hash'],'request_id':str(uuid4())})
                assert generated.status_code==200,generated.text
                sid=int(generated.json()['settlement_id'])
                base=c.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':sid}).scalar_one()
                body={'settlement_id':sid,'order_id':oid,'difference_type':1,'amount':'1.25','reason':'计量记录与双方确认费用不一致','request_id':str(uuid4())}
                context='/api/settlement-differences/context'
                assert client.get(context,headers=service,params={'settlement_id':sid,'order_id':oid}).status_code==200
                assert client.get(context,headers=other_headers,params={'settlement_id':sid,'order_id':oid}).status_code==404
                for change in ({'amount':'0'},{'amount':'1.001'},{'reason':'   '},{'difference_type':3},{'difference_type':4}):
                    assert client.post('/api/settlement-differences',headers=service,json={**body,**change}).status_code==422
                with patch('evplatform.web.settlement_difference_routes.log_operation',side_effect=RuntimeError('register audit failure')):
                    r=client.post('/api/settlement-differences',headers=service,json=body);assert r.status_code==500,r.text
                assert c.execute(text('SELECT COUNT(*) FROM dbo.ReconciliationDifference WHERE settlement_id=:id'),{'id':sid}).scalar_one()==0
                first=client.post('/api/settlement-differences',headers=service,json=body);assert first.status_code==200,first.text
                did=first.json()['difference_id'];url='/api/settlement-differences/'+did
                again=client.post('/api/settlement-differences',headers=service,json=body);assert again.status_code==200 and again.json()['is_idempotent']
                assert client.post('/api/settlement-differences',headers=service,json={**body,'request_id':str(uuid4())}).status_code==409
                assert client.post('/api/settlement-differences',headers=service,json={**body,'amount':'2.25'}).status_code==409
                assert client.get(url,headers=other_headers).status_code==404
                info=client.get(url,headers=admin).json();assert info['registration_reason']==body['reason'] and info['can_review']
                assert Decimal(info['summary']['payable_amount'])==base
                decision={'decision':'APPROVED','evidence':'运营商费用核对确认记录','opinion':'按已核对差额计入','expected_payable':str(base)}
                assert client.post(url+'/decision',headers=admin,json={**decision,'evidence':' '}).status_code==422
                assert client.post(url+'/decision',headers=service,json=decision).status_code==403
                assert client.post(url+'/decision',headers=admin,json={**decision,'expected_payable':str(base-Decimal('.01'))}).status_code==409
                with patch('evplatform.web.settlement_difference_routes.log_operation',side_effect=RuntimeError('review audit failure')):
                    r=client.post(url+'/decision',headers=admin,json=decision);assert r.status_code==500,r.text
                assert c.execute(text('SELECT adjustment_amount FROM dbo.SettlementStatement WHERE settlement_id=:id'),{'id':sid}).scalar_one()==0
                assert c.execute(text('SELECT status FROM dbo.ReconciliationDifference WHERE difference_id=:id'),{'id':did}).scalar_one()==0
                approved=client.post(url+'/decision',headers=admin,json=decision);assert approved.status_code==200,approved.text
                again=client.post(url+'/decision',headers=admin,json=decision);assert again.status_code==200 and again.json()['is_idempotent']
                current=base+Decimal('1.25')
                assert c.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':sid}).scalar_one()==current
                assert client.post(url+'/decision',headers=admin,json={**decision,'opinion':'改写旧意见'}).status_code==409
                # Rejection leaves the amount intact; excessive negative approval is forbidden.
                negative={**body,'difference_type':2,'amount':str(-current-1),'request_id':str(uuid4())}
                registered=client.post('/api/settlement-differences',headers=service,json=negative);assert registered.status_code==200,registered.text
                negurl='/api/settlement-differences/'+registered.json()['difference_id']+'/decision'
                r=client.post(negurl,headers=admin,json={**decision,'expected_payable':str(current)});assert r.status_code==409 and '不能为负' in r.text,r.text
                rejected={**decision,'decision':'REJECTED','opinion':'金额依据不足，退回核实','expected_payable':str(current)}
                r=client.post(negurl,headers=admin,json=rejected);assert r.status_code==200,r.text
                assert client.post(negurl,headers=admin,json=rejected).json()['is_idempotent']
                assert c.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':sid}).scalar_one()==current
                valid_negative={**body,'difference_type':2,'amount':'-0.50','request_id':str(uuid4())}
                result=client.post('/api/settlement-differences',headers=service,json=valid_negative);assert result.status_code==200,result.text
                r=client.post('/api/settlement-differences/'+result.json()['difference_id']+'/decision',headers=admin,json={**decision,'expected_payable':str(current)});assert r.status_code==200,r.text
                current-=Decimal('.50')
                assert c.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':sid}).scalar_one()==current
                # Self-review is rejected even for a legacy/manual administrator-created record.
                self_id=c.execute(text('''INSERT dbo.ReconciliationDifference(settlement_id,order_id,difference_type,difference_amount,created_by)
                    OUTPUT inserted.difference_id VALUES(:sid,:oid,1,1,:actor)'''),{'sid':sid,'oid':oid,'actor':accounts['demo_admin_r01']}).scalar_one()
                assert client.post(f'/api/settlement-differences/{self_id}/decision',headers=admin,json={**decision,'expected_payable':str(current)}).status_code==403
                for name in ('demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01'):
                    assert client.get('/api/settlement-differences',headers=h(name)).status_code==403
                    assert client.post('/api/settlement-differences',headers=h(name),json=body).status_code==403
                assert client.post('/api/settlement-differences',headers=admin,json=body).status_code==403
                assert client.get('/api/settlement-differences').status_code==401
                cases=client.get('/api/settlement-review-cases',headers=service).json()
                expected=c.execute(text("SELECT COUNT(*) FROM dbo.SettlementReviewCase WHERE assigned_account_id=:id AND status='PENDING'"),{'id':accounts['demo_settlement_r03']}).scalar_one()
                assert cases['total']==expected and client.get('/api/settlement-review-cases',headers=admin).status_code==403
                for params in ({'page':0},{'size':101},{'state':'BAD'}):assert client.get('/api/settlement-differences',headers=service,params=params).status_code==422
                with patch.dict(os.environ,{'EV_SETTLEMENT_DIFFERENCES_ENABLED':'0'}):
                    assert client.post('/api/settlement-differences',headers=service,json=body).status_code==503
                print('PASS register/approve/reject, signed amount rules, unchanged before approval, original reason retained, stale amount, no self-review, no repeated adjustment, negative balance prevention, audit failure rollback, role/scope isolation, assigned review cases and disabled gate')
        finally:
            if outer.is_active:outer.rollback()
        assert snapshot(c)==before and extra(c)==extra_before,'Original records changed'
        print('PASS all fixture orders, new bill, differences, approvals and logs rolled back; all original business and settlement rows unchanged')
    engine.dispose()

if __name__=='__main__':run()
