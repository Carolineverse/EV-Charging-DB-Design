"""Read-only generation preview acceptance; existing assignment scopes only."""
from decimal import Decimal,ROUND_HALF_UP
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from verify_v4_pricing import snapshot


def run():
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=snapshot(c)
        accounts=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03','demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01')")).all())
        c.rollback();tx=c.begin()
        try:
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            with TestClient(app) as client:
                def h(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
                headers=h('demo_settlement_r03')
                options=client.get('/api/settlement-generation/options',headers=headers)
                assert options.status_code==200,options.text
                choices=options.json()['items'];assert choices
                totals={'ELIGIBLE':0,'INCLUDED':0,'EXCLUDED':0}
                for choice in choices:
                    params={'station_id':choice['station_id'],'period_month':choice['period_month'],'size':1}
                    response=client.get('/api/settlement-generation/preview',headers=headers,params=params)
                    assert response.status_code==200,response.text
                    data=response.json();assert data['generation_enabled'] is False
                    raw=c.execute(text('''SELECT v.order_id,v.is_settleable,v.settled_at,v.electricity_base,v.service_base,v.minimum_adjustment,
                        CASE WHEN EXISTS(SELECT 1 FROM dbo.SettlementDetail d WHERE d.order_id=v.order_id) THEN 1 ELSE 0 END included
                        FROM dbo.v_OrderSettlementSource v WHERE v.station_id=:station
                        AND CONVERT(char(6),v.ended_at,112)=:month'''),{'station':choice['station_id'],'month':choice['period_month']}).mappings().all()
                    now=__import__('datetime').datetime.fromisoformat(data['checked_at'])
                    expected={'ELIGIBLE':0,'INCLUDED':0,'EXCLUDED':0};eligible=[]
                    for r in raw:
                        key='INCLUDED' if r['included'] else 'ELIGIBLE' if r['is_settleable'] and r['settled_at'] and r['settled_at']<=now else 'EXCLUDED'
                        expected[key]+=1
                        if key=='ELIGIBLE':eligible.append(r)
                    assert data['counts']==expected and data['total']==len(raw)
                    if not eligible:
                        assert Decimal(data['gross_amount'])==0
                        if data['platform_rate'] is not None:assert Decimal(data['estimated_payable'])==0
                    assert len(data['items'])==min(1,len(raw))
                    if eligible and data['platform_rate'] is not None:
                        gross=sum(r['electricity_base']+r['service_base']+r['minimum_adjustment'] for r in eligible)
                        rate=Decimal(data['platform_rate'])
                        fee=sum(((r['service_base']+r['minimum_adjustment'])*rate).quantize(Decimal('.01'),rounding=ROUND_HALF_UP) for r in eligible)
                        assert Decimal(data['gross_amount'])==gross and Decimal(data['platform_fee'])==fee
                        assert Decimal(data['estimated_payable'])==gross-fee
                    for k in totals:totals[k]+=expected[k]
                params={'station_id':choices[0]['station_id'],'period_month':choices[0]['period_month']}
                for category in ('ELIGIBLE','INCLUDED','EXCLUDED'):
                    data=client.get('/api/settlement-generation/preview',headers=headers,params={**params,'category':category}).json()
                    assert all(r['category']==category for r in data['items'])
                assert client.get('/api/settlement-generation/preview',headers=headers,params={**params,'period_month':'209901'}).status_code==404
                for change in ({'period_month':'202613'},{'page':0},{'size':101},{'category':'BAD'}):
                    assert client.get('/api/settlement-generation/preview',headers=headers,params={**params,**change}).status_code==422
                assert client.get('/api/settlement-generation/options').status_code==401
                for name in ('demo_admin_r01','demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01'):
                    assert client.get('/api/settlement-generation/options',headers=h(name)).status_code==403
                    assert client.get('/api/settlement-generation/preview',headers=h(name),params=params).status_code==403
                assert client.get('/api/v1/settlement-generation/options',headers=headers).status_code==200
                print('PASS assignment scope, four other roles denied, validation/filter/paging and source parity; classified:',totals)
                # Isolated new station/gun/order only; existing orders and wallets are untouched.
                from datetime import datetime,timedelta
                from uuid import uuid4
                from verify_v4_pricing import fixture
                from evplatform.billing import price_order
                from evplatform.device_service import price_completed
                from evplatform.payments import record_payment
                with Session(bind=c,join_transaction_mode='create_savepoint') as s:
                    oid=fixture(s,start=datetime(2026,11,1,10),free=0)
                    price_completed(s,oid)
                    priced=price_order(s,order_id=oid)
                    record_payment(s,order_id=oid,pay_channel='OTHER',transaction_no='ROLLBACK-PREVIEW-'+uuid4().hex,pay_amount=priced.payable_amount)
                    station=s.execute(text('SELECT opening_station_id FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':oid}).scalar_one()
                    now=s.execute(text('SELECT SYSDATETIME()')).scalar_one()
                    s.execute(text("""INSERT dbo.ServiceCaseAssignment(case_type,case_id,assigned_account_id,assigned_by,effective_from)
                        VALUES('SETTLEMENT_GENERATE',:case,:actor,:admin,:start)"""),{'case':station+'|202611','actor':accounts['demo_settlement_r03'],'admin':accounts['demo_admin_r01'],'start':now-timedelta(days=1)})
                    s.execute(text("""INSERT dbo.OperatorSettlementRate(station_id,platform_rate,effective_from,status)
                        VALUES(:station,.2,'20260101','ACTIVE')"""),{'station':station})
                    s.commit()
                result=client.get('/api/settlement-generation/preview',headers=headers,params={'station_id':station,'period_month':'202611'} )
                assert result.status_code==200,result.text
                d=result.json();assert d['counts']=={'ELIGIBLE':1,'INCLUDED':0,'EXCLUDED':0} and not d['blockers'],d
                source=c.execute(text('SELECT electricity_base,service_base,minimum_adjustment FROM dbo.v_OrderSettlementSource WHERE order_id=:id'),{'id':oid}).mappings().one()
                gross=sum(source.values());fee=((source['service_base']+source['minimum_adjustment'])*Decimal('.2')).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
                assert Decimal(d['gross_amount'])==gross and Decimal(d['platform_fee'])==fee and Decimal(d['estimated_payable'])==gross-fee
                assert d['items'][0]['category']=='ELIGIBLE' and d['generation_enabled'] is False
                print('PASS positive candidate and exact fee preview on isolated rollback fixture; no wallet or external payment interaction')
        finally:tx.rollback()
        assert snapshot(c)==before
        print('PASS original protected rows unchanged; no generation or adjustment')
    engine.dispose()

if __name__=='__main__':run()
