"""Approved assignment/generation acceptance; every fixture and generated bill rolls back."""
import os
from datetime import datetime,timedelta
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


def run():
    os.environ['EV_SETTLEMENT_GENERATION_ENABLED']='1'
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=snapshot(c)
        extra_before={t:c.execute(text('SELECT COUNT(*) FROM dbo.'+t)).scalar_one() for t in ('ServiceCaseAssignment','OperationLog','OperatorSettlementRate')}
        accounts=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03','demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01')")).all())
        c.rollback();tx=c.begin()
        try:
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            with TestClient(app,raise_server_exceptions=False) as client:
                def h(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
                admin,service=h('demo_admin_r01'),h('demo_settlement_r03')
                opts=client.get('/api/admin/settlement-assignments/options',headers=admin)
                assert opts.status_code==200,opts.text
                assert str(accounts['demo_settlement_r03']) in [r['account_id'] for r in opts.json()['staff']]
                with Session(bind=c,join_transaction_mode='create_savepoint') as s:
                    oid=fixture(s,start=datetime(2026,11,1,10),free=0)
                    price_completed(s,oid);priced=price_order(s,order_id=oid)
                    record_payment(s,order_id=oid,pay_channel='OTHER',transaction_no='ROLLBACK-GENERATE-'+uuid4().hex,pay_amount=priced.payable_amount)
                    station=s.execute(text('SELECT opening_station_id FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':oid}).scalar_one()
                    s.execute(text("INSERT dbo.OperatorSettlementRate(station_id,platform_rate,effective_from,status) VALUES(:station,.2,'20260101','ACTIVE')"),{'station':station})
                    s.commit()
                now=c.execute(text('SELECT SYSDATETIME()')).scalar_one()
                assignment={'station_id':station,'period_month':'202611','account_id':accounts['demo_settlement_r03'],'start':(now-timedelta(minutes=1)).isoformat(),'end':None}
                # Unfinished months and unsuitable staff are rejected without granting access.
                r=client.post('/api/admin/settlement-assignments',headers=admin,json={**assignment,'period_month':now.strftime('%Y%m')});assert r.status_code==409,r.text
                r=client.post('/api/admin/settlement-assignments',headers=admin,json={**assignment,'account_id':accounts['demo_engineer_r02']});assert r.status_code==409,r.text
                with patch('evplatform.web.settlement_generation_routes.log_operation',side_effect=RuntimeError('assignment audit failure')):
                    r=client.post('/api/admin/settlement-assignments',headers=admin,json=assignment);assert r.status_code==500,r.text
                assert c.execute(text("SELECT COUNT(*) FROM dbo.ServiceCaseAssignment WHERE case_id=:case"),{'case':station+'|202611'}).scalar_one()==0
                first=client.post('/api/admin/settlement-assignments',headers=admin,json=assignment);assert first.status_code==200,first.text
                again=client.post('/api/admin/settlement-assignments',headers=admin,json=assignment);assert again.status_code==200 and again.json()['is_idempotent']
                r=client.post('/api/admin/settlement-assignments',headers=admin,json={**assignment,'start':(now-timedelta(seconds=30)).isoformat()});assert r.status_code==409,r.text
                query={'station_id':station,'period_month':'202611'}
                def preview():
                    r=client.get('/api/settlement-generation/preview',headers=service,params=query);assert r.status_code==200,r.text
                    return r.json()
                data=preview();assert data['generation_enabled'] and not data['blockers']
                body={**query,'preview_hash':data['preview_hash'],'request_id':str(uuid4())}
                current_month=now.strftime('%Y%m')
                c.execute(text("""INSERT dbo.ServiceCaseAssignment(case_type,case_id,assigned_account_id,assigned_by,effective_from)
                    VALUES('SETTLEMENT_GENERATE',:case,:actor,:admin,:start)"""),{'case':station+'|'+current_month,'actor':accounts['demo_settlement_r03'],'admin':accounts['demo_admin_r01'],'start':now-timedelta(minutes=1)})
                r=client.post('/api/settlement-generation/generate',headers=service,json={**body,'period_month':current_month,'request_id':str(uuid4())})
                assert r.status_code==409 and '尚未结束' in r.text,r.text
                # Assignment expiry after preview forbids new generation.
                c.execute(text("UPDATE dbo.ServiceCaseAssignment SET effective_to=:expired WHERE case_id=:case AND case_type='SETTLEMENT_GENERATE'"),{'expired':now-timedelta(seconds=1),'case':station+'|202611'})
                r=client.post('/api/settlement-generation/generate',headers=service,json=body);assert r.status_code==404,r.text
                c.execute(text("UPDATE dbo.ServiceCaseAssignment SET effective_to=NULL WHERE case_id=:case AND case_type='SETTLEMENT_GENERATE'"),{'case':station+'|202611'})
                # Independent connection cannot enter the same station/month critical section.
                competing=create_app(session_factory=lambda:Session(bind=engine))
                with TestClient(competing) as second:
                    token=competing.state.token_service.create(accounts['demo_settlement_r03'])[0]
                    r=second.post('/api/settlement-generation/generate',headers={'Authorization':'Bearer '+token},json={**body,'request_id':str(uuid4())})
                    assert r.status_code==409 and '正在办理' in r.text,r.text
                c.execute(text('UPDATE dbo.OperatorSettlementRate SET platform_rate=.25 WHERE station_id=:station'),{'station':station})
                r=client.post('/api/settlement-generation/generate',headers=service,json=body);assert r.status_code==409 and '变化' in r.text,r.text
                body['preview_hash']=preview()['preview_hash']
                with patch('evplatform.web.settlement_generation_routes.log_operation',side_effect=RuntimeError('audit failure')):
                    r=client.post('/api/settlement-generation/generate',headers=service,json=body);assert r.status_code==500,r.text
                assert c.execute(text('SELECT COUNT(*) FROM dbo.SettlementStatement WHERE station_id=:station'),{'station':station}).scalar_one()==0
                assert c.execute(text('SELECT COUNT(*) FROM dbo.SettlementDetail WHERE order_id=:id'),{'id':oid}).scalar_one()==0
                r=client.post('/api/settlement-generation/generate',headers=service,json=body);assert r.status_code==200,r.text
                key=r.json()['settlement_id']
                again=client.post('/api/settlement-generation/generate',headers=service,json=body);assert again.status_code==200 and again.json()['is_idempotent'] and again.json()['settlement_id']==key,again.text
                assert c.execute(text('SELECT COUNT(*) FROM dbo.SettlementStatement WHERE station_id=:station'),{'station':station}).scalar_one()==1
                assert client.get('/api/settlements/'+key,headers=service).status_code==200
                r=client.post('/api/settlement-generation/generate',headers=service,json={**body,'request_id':str(uuid4())});assert r.status_code==409,r.text
                r=client.post('/api/settlement-generation/generate',headers=service,json={**body,'period_month':'202610'});assert r.status_code==409,r.text
                for name in ('demo_admin_r01','demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01'):
                    assert client.post('/api/settlement-generation/generate',headers=h(name),json=body).status_code==403
                assert client.post('/api/admin/settlement-assignments',headers=service,json=assignment).status_code==403
                assert client.post('/api/settlement-generation/generate',json=body).status_code==401
                with patch.dict(os.environ,{'EV_SETTLEMENT_GENERATION_ENABLED':'0'}):
                    assert client.post('/api/settlement-generation/generate',headers=service,json=body).status_code==503
                print('PASS valid assignment, unsuitable/month/overlap/expired denial, independent connection contention, stale preview rejection, audit failure rollback, exact generation, retries, no duplicate bill, role isolation and disabled gate')
        finally:
            if tx.is_active:tx.rollback()
        assert snapshot(c)==before
        assert {t:c.execute(text('SELECT COUNT(*) FROM dbo.'+t)).scalar_one() for t in extra_before}==extra_before
        print('PASS all fixture assignments, rates, payments, generated bill/details and audits rolled back; originals unchanged')
    engine.dispose()

if __name__=='__main__':run()
