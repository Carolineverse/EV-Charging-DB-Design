"""Actual SQL/API scope verification; read-only, no fixtures or migrations."""
from datetime import datetime
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows,assert_original_rows


def run():
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=original_rows(c)
        names=['demo_admin_r01','demo_engineer_r02','demo_settlement_r03','B_DEMO_USER01','B_DEMO_ENT01']
        accounts=dict(c.execute(text('SELECT username,account_id FROM dbo.SysAccount')).all())
        app=create_app(session_factory=lambda:Session(bind=c))
        with TestClient(app) as client:
            def headers(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
            assert client.get('/api/monitoring/options').status_code==401
            for name in names[2:]:assert client.get('/api/monitoring/options',headers=headers(name)).status_code==403
            for name in names[:2]:
                h=headers(name);response=client.get('/api/monitoring/options',headers=h);assert response.status_code==200,response.text
                items=response.json()['items']
                if name=='demo_engineer_r02':
                    permitted=set(c.execute(text('''SELECT p.pile_id FROM dbo.ChargingPile p WHERE EXISTS(
                        SELECT 1 FROM dbo.StaffStationAssignment a JOIN dbo.StaffProfile f ON f.staff_id=a.staff_id
                        WHERE f.account_id=:actor AND f.employment_status='ACTIVE' AND a.station_id=p.station_id
                        AND a.effective_from<=SYSDATETIME() AND (a.effective_to IS NULL OR a.effective_to>SYSDATETIME()))'''),{'actor':accounts[name]}).scalars().all())
                    assert {i['pile_id'] for i in items}==permitted
                    foreign=c.execute(text('SELECT pile_id FROM dbo.ChargingPile')).scalars().all()
                    foreign=next((p for p in foreign if p not in permitted),None)
                    if foreign:assert client.get('/api/monitoring',params={'pile_id':foreign},headers=h).status_code==404
                if items:
                    result=client.get('/api/monitoring',params={'pile_id':items[0]['pile_id']},headers=h)
                    assert result.status_code==200,result.text
                    payload=result.json();rows=payload['items'];assert len(rows)<=50
                    times=[datetime.fromisoformat(r['collected_at']) for r in rows]
                    assert times==sorted(times,reverse=True) and all(t<=datetime.fromisoformat(payload['server_time']) for t in times)
                assert client.get('/api/monitoring',params={'pile_id':"' OR 1=1 --"},headers=h).status_code==404
            assert client.get('/api/monitoring',params={'pile_id':''},headers=headers(names[0])).status_code==422
        assert assert_original_rows(c,before)=={}
        print('PASS five-role authorization, exact active station scope, foreign device denial, bounded ordered samples, parameter validation and every original row unchanged')
    engine.dispose()


if __name__=='__main__':run()
