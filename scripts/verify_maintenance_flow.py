"""Maintenance acceptance: fresh workorder and all writes rolled back."""
import secrets
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
engine=create_engine_from_env()
with engine.connect() as conn:
    outer=conn.begin()
    try:
        assert conn.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        def factory(): return Session(bind=conn,join_transaction_mode='create_savepoint')
        app=create_app(session_factory=factory,auth_secret=secrets.token_urlsafe(48))
        client=TestClient(app)
        def headers(name):
            account=conn.execute(text('SELECT account_id FROM dbo.SysAccount WHERE username=:name'),{'name':name}).scalar_one()
            token,_=app.state.token_service.create(account)
            return {'Authorization':f'Bearer {token}'}
        own=headers('demo_engineer_r02'); admin=headers('demo_admin_r01'); driver=headers('B_DEMO_USER01')
        staff=conn.execute(text("SELECT f.staff_id FROM dbo.StaffProfile f JOIN dbo.SysAccount a ON a.account_id=f.account_id WHERE a.username='demo_engineer_r02'")).scalar_one()
        alarm=conn.execute(text('''SELECT TOP(1) a.alarm_id,p.station_id FROM dbo.Alarm a
            JOIN dbo.ChargingPile p ON p.pile_id=a.pile_id ORDER BY a.alarm_id''')).one()
        conn.execute(text('''INSERT dbo.StaffStationAssignment(staff_id,station_id,effective_from)
            SELECT :staff,:station,DATEADD(day,-1,SYSDATETIME()) WHERE NOT EXISTS(
            SELECT 1 FROM dbo.StaffStationAssignment WHERE staff_id=:staff AND station_id=:station
            AND effective_from<=SYSDATETIME() AND (effective_to IS NULL OR effective_to>SYSDATETIME()))'''),{'staff':staff,'station':alarm.station_id})
        conn.execute(text("UPDATE dbo.Alarm SET status='PROCESSING' WHERE alarm_id=:id"),{'id':alarm.alarm_id})
        order=conn.execute(text('''INSERT dbo.WorkOrder(alarm_id,engineer_staff_id,assigned_at,accept_deadline)
            OUTPUT inserted.work_order_id VALUES(:alarm,:staff,SYSDATETIME(),DATEADD(hour,1,SYSDATETIME()))'''),{'alarm':alarm.alarm_id,'staff':staff}).scalar_one()
        url=f'/api/workorders/{order}'
        assert client.get(url,headers=own).status_code==200
        assert client.get(url,headers=admin).status_code==200
        assert client.get(url,headers=driver).status_code==403
        payload={'result':'检查接线与绝缘，重新紧固端子并验证；等待独立复核','parts_replaced':'无'}
        assert client.post(url+'/arrival',headers=own).status_code==409
        assert client.post(url+'/repair',headers=own,json=payload).status_code==409
        for suffix in ('accept','arrival'):
            for _ in range(2):
                response=client.post(url+'/'+suffix,headers=own)
                assert response.status_code==200,response.text
        assert client.post(url+'/repair',headers=own,json={'result':'   '}).status_code==422
        assert client.post(url+'/repair',headers=admin,json=payload).status_code==403
        device_before=conn.execute(text('SELECT status FROM dbo.ChargingPile WHERE pile_id=(SELECT pile_id FROM dbo.Alarm WHERE alarm_id=:id)'),{'id':alarm.alarm_id}).scalar_one()
        for _ in range(2):
            response=client.post(url+'/repair',headers=own,json=payload)
            assert response.status_code==200,response.text
        assert client.post(url+'/repair',headers=own,json={**payload,'result':'尝试覆盖'}).status_code==409
        detail=client.get(url,headers=own).json()
        assert detail['workorder']['status']=='PENDING_REVIEW'
        assert detail['workorder']['alarm_status']=='PENDING_REVIEW'
        assert detail['workorder']['pile_status']==device_before
        assert [e['action_code'] for e in detail['events']]==['ACCEPT','ARRIVAL','REPAIR_SUBMIT']
        # Revoke only the test assignment inside the rollback transaction.
        conn.execute(text("UPDATE dbo.StaffStationAssignment SET effective_to=SYSDATETIME() WHERE staff_id=:staff AND station_id=:station AND (effective_to IS NULL OR effective_to>SYSDATETIME())"),{'staff':staff,'station':alarm.station_id})
        assert client.get(url,headers=own).status_code==404
        assert client.post(url+'/repair',headers=own,json=payload).status_code==404
        print('PASS detail scope, no role escalation, state ordering, blank validation, idempotent arrival/repair, conflict rejection, atomic pending-review and no device recovery, expired assignment')
    finally:
        outer.rollback()
        print('All maintenance verification writes rolled back')
engine.dispose()
