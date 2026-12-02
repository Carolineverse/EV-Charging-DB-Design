"""Read-only acceptance on EV_WEB_TEST; no fixture writes or login mutations."""
from decimal import Decimal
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
        accounts=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03','demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01') AND status=1")).all())
        rows=c.execute(text('SELECT settlement_id,assigned_account_id FROM dbo.SettlementStatement ORDER BY settlement_id')).all()
        assert rows,'Need existing settlements for read acceptance'
        c.rollback();tx=c.begin()
        try:
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            with TestClient(app) as client:
                def h(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
                admin,service=h('demo_admin_r01'),h('demo_settlement_r03')
                section_counts={}
                for id,assigned in rows:
                    url=f'/api/settlements/{id}'
                    assert client.get(url,headers=service).status_code==(200 if assigned==accounts['demo_settlement_r03'] else 404)
                    for section,table,predicate in [('orders','SettlementDetail','settlement_id=:id'),('differences','ReconciliationDifference','settlement_id=:id'),('carryovers','SettlementCarryoverAdjustment','original_settlement_id=:id OR target_settlement_id=:id')]:
                        r=client.get(url,headers=admin,params={'section':section,'size':1})
                        assert r.status_code==200,r.text
                        body=r.json();assert body['summary']['settlement_id']==str(id)
                        expected=c.execute(text(f'SELECT COUNT(*) FROM dbo.{table} WHERE {predicate}'),{'id':id}).scalar_one()
                        assert body['total']==expected and len(body['items'])==min(1,expected)
                        section_counts[section]=section_counts.get(section,0)+expected
                        s=body['summary']
                        assert Decimal(s['payable_amount'])==Decimal(s['gross_amount'])-Decimal(s['platform_fee'])+Decimal(s['adjustment_amount'])+Decimal(s['carryover_amount'])
                        assert client.get(url,headers=admin,params={'section':section,'page':expected+2,'size':1}).json()['items']==[]
                url=f'/api/settlements/{rows[0][0]}'
                assert client.get(url).status_code==401
                for name in ('demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01'):
                    assert client.get(url,headers=h(name)).status_code==403
                assert client.get('/api/settlements/9223372036854775807',headers=admin).status_code==404
                for params in ({'page':0},{'size':101},{'section':'invalid'}):assert client.get(url,headers=admin,params=params).status_code==422
                assert client.get('/api/settlements/0',headers=admin).status_code==422
                assert client.get(f'/api/v1/settlements/{rows[0][0]}',headers=admin).status_code==200
                print('PASS scoped access, anonymous/other roles denied, sections/pagination, exact ledger arithmetic, validation, v1 alias; existing row counts:',section_counts)
        finally:tx.rollback()
        assert snapshot(c)==before,'Protected original data changed'
        print('PASS read-only acceptance; protected original rows unchanged')
    engine.dispose()


if __name__=='__main__':run()
