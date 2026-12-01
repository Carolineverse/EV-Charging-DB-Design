"""Staffing configuration acceptance; every business write rolls back."""
import secrets
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
engine=create_engine_from_env()
with engine.connect() as c:
    outer=c.begin()
    try:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        def factory():return Session(bind=c,join_transaction_mode='create_savepoint')
        app=create_app(session_factory=factory,auth_secret=secrets.token_urlsafe(48));client=TestClient(app)
        ids=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_engineer_r02','demo_settlement_r03')")).all())
        def headers(name):
            t,_=app.state.token_service.create(ids[name]);return {'Authorization':f'Bearer {t}'}
        admin=headers('demo_admin_r01'); own=headers('demo_engineer_r02'); service=headers('demo_settlement_r03')
        for path in ('/api/admin/staff-stations','/api/admin/staff-stations/options','/api/admin/duties','/api/admin/duties/options'):
            r=client.get(path,headers=admin);assert r.status_code==200,r.text
            assert client.get(path,headers=own).status_code==403
            assert client.get(path,headers=service).status_code==403
        staff=c.execute(text('SELECT staff_id FROM dbo.StaffProfile WHERE account_id=:id'),{'id':ids['demo_engineer_r02']}).scalar_one()
        station=c.execute(text("SELECT TOP(1) s.station_id FROM dbo.ChargingStation s WHERE s.status='OPERATING' AND NOT EXISTS(SELECT 1 FROM dbo.StaffStationAssignment g WHERE g.station_id=s.station_id AND g.staff_id=:staff AND g.effective_to IS NULL) ORDER BY s.station_id"),{'staff':staff}).scalar_one()
        assignment={'staff_id':staff,'station_id':station,'start':'2031-01-02T08:00:00','end':'2031-01-02T16:00:00'}
        url='/api/admin/staff-stations'
        first=client.post(url,headers=admin,json=assignment);assert first.status_code==200,first.text
        retry=client.post(url,headers=admin,json=assignment);assert retry.status_code==200 and retry.json()['is_idempotent'] and retry.json()['id']==first.json()['id'],retry.text
        assert client.post(url,headers=admin,json={**assignment,'start':'2031-01-02T09:00:00'}).status_code==409
        adjacent=client.post(url,headers=admin,json={**assignment,'start':'2031-01-02T16:00:00','end':'2031-01-02T17:00:00'});assert adjacent.status_code==200,adjacent.text
        assert client.post(url,headers=admin,json={**assignment,'end':'2031-01-02T07:00:00'}).status_code==422
        assert client.post(url,headers=admin,json={**assignment,'staff_id':'DOES_NOT_EXIST'}).status_code==409
        assert client.post(url,headers=own,json=assignment).status_code==403
        print('PASS assignment role scope, exact retry, overlap rejection, adjacent period, invalid time and missing staff')
        duty={k:v for k,v in assignment.items() if k!='station_id'};duty['accepting_status']='ACCEPTING'
        url='/api/admin/duties'
        first=client.post(url,headers=admin,json=duty);assert first.status_code==200,first.text
        retry=client.post(url,headers=admin,json=duty);assert retry.status_code==200 and retry.json()['is_idempotent'],retry.text
        assert client.post(url,headers=admin,json={**duty,'start':'2031-01-02T10:00:00'}).status_code==409
        assert client.post(url,headers=admin,json={**duty,'end':None}).status_code==422
        non_engineer=c.execute(text('SELECT staff_id FROM dbo.StaffProfile WHERE account_id=:id'),{'id':ids['demo_settlement_r03']}).scalar_one()
        assert client.post(url,headers=admin,json={**duty,'staff_id':non_engineer}).status_code==409
        status_url=url+'/'+first.json()['id']+'/availability'
        assert client.post(status_url,headers=own,json={'accepting_status':'UNAVAILABLE'}).status_code==403
        for expected in (False,True):
            r=client.post(status_url,headers=admin,json={'accepting_status':'UNAVAILABLE'});assert r.status_code==200 and r.json()['is_idempotent']==expected,r.text
        r=client.post(status_url,headers=admin,json={'accepting_status':'ACCEPTING'});assert r.status_code==200,r.text
        count=c.execute(text("SELECT COUNT(*) FROM dbo.OperationLog WHERE object_type='EngineerDutySchedule' AND object_id=:id AND action_code LIKE 'AVAILABILITY_%'"),{'id':first.json()['id']}).scalar_one()
        assert count==2,count
        print('PASS duty scope, engineer validation, no overlap, required end, availability retry and append-only audit')
        # Isolate the current shift in this rollback transaction, then prove that
        # configuration changes actually affect the existing dispatch candidates API.
        c.execute(text("UPDATE dbo.EngineerDutySchedule SET duty_status='CANCELLED' WHERE staff_id=:staff AND duty_start<SYSDATETIME() AND duty_end>SYSDATETIME()"),{'staff':staff})
        clock=c.execute(text('SELECT DATEADD(minute,-1,SYSDATETIME()) start_at,DATEADD(hour,1,SYSDATETIME()) end_at')).one()
        current={**duty,'start':clock.start_at.isoformat(),'end':clock.end_at.isoformat()}
        shift=client.post(url,headers=admin,json=current);assert shift.status_code==200,shift.text
        alarm=c.execute(text("SELECT TOP(1) alarm_id FROM dbo.Alarm WHERE pile_id='QH_MAINT_PILE' ORDER BY alarm_id")).scalar_one()
        candidate_url=f'/api/alarms/{alarm}/dispatch-candidates'
        assert staff in [r['staff_id'] for r in client.get(candidate_url,headers=admin).json()['items']]
        r=client.post(url+'/'+shift.json()['id']+'/availability',headers=admin,json={'accepting_status':'UNAVAILABLE'});assert r.status_code==200,r.text
        assert staff not in [r['staff_id'] for r in client.get(candidate_url,headers=admin).json()['items']]
        print('PASS created current duty enters dispatch candidates; pausing acceptance removes candidate')
    finally:outer.rollback();print('All staffing acceptance writes rolled back')
engine.dispose()
