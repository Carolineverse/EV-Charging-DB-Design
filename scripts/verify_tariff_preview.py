"""Read-only live-schema acceptance; no business mutations."""
from datetime import timedelta
from fastapi.testclient import TestClient
from sqlalchemy import text
from evplatform.db import create_engine_from_env, create_session_factory
from evplatform.web.app import create_app

engine=create_engine_from_env()
with engine.connect() as c:
    assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
    accounts=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_engineer_r02','demo_settlement_r03','B_DEMO_USER01','B_DEMO_ENT01')")).all())
    now=c.execute(text('SELECT SYSDATETIME()')).scalar_one()
app=create_app(session_factory=create_session_factory(engine))
with TestClient(app) as client:
    for name,account_id in accounts.items():
        token,_=app.state.token_service.create(account_id)
        headers={'Authorization':'Bearer '+token}
        response=client.get('/api/admin/tariffs/options',headers=headers)
        if name!='demo_admin_r01':
            assert response.status_code==403,(name,response.text)
            assert client.post('/api/admin/tariffs/preview',headers=headers,json={}).status_code==403
            continue
        assert response.status_code==200,response.text
        station=next(s for s in response.json()['stations'] if s['station_id']=='QH_SIM_ST')
        body=dict(station_id=station['station_id'],effective_from=(now+timedelta(days=2)).strftime('%Y-%m-%dT00:00:00'),
                  start_date=(now+timedelta(days=2)).date().isoformat(),end_date=None,free_minutes=15,minimum_amount='1.00',reason='只读接口验收，不发布',periods=[
                  dict(start='00:00:00',end='12:00:00',electricity='0.9',service='0.3'),
                  dict(start='12:00:00',end='00:00:00',electricity='1.2',service='0.3')])
        result=client.post('/api/admin/tariffs/preview',headers=headers,json=body)
        assert result.status_code==200,result.text
        assert result.json()['validation_passed'] and not result.json()['publication_enabled'],result.text
        body['periods'][0]['end']='11:00:00'
        assert client.post('/api/admin/tariffs/preview',headers=headers,json=body).json()['errors']
        body['effective_from']=(now-timedelta(days=1)).strftime('%Y-%m-%dT00:00:00');body['start_date']=(now-timedelta(days=1)).date().isoformat()
        assert len(client.post('/api/admin/tariffs/preview',headers=headers,json=body).json()['errors'])>=2
    assert client.get('/api/admin/tariffs/options').status_code==401
print('PASS read-only options/preview, gap/past time, all five roles and unauthenticated access')
engine.dispose()
