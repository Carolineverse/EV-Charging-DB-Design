"""Approved pre-arrival reassignment acceptance; all writes roll back."""
import json,secrets
from uuid import uuid4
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
        admin_id=c.execute(text("SELECT account_id FROM dbo.SysAccount WHERE username='demo_admin_r01'")).scalar_one()
        old=c.execute(text("SELECT f.staff_id,f.account_id FROM dbo.StaffProfile f JOIN dbo.SysAccount a ON a.account_id=f.account_id WHERE a.username='demo_engineer_r02'")).one()
        new=c.execute(text("SELECT TOP(1) f.staff_id,f.account_id FROM dbo.StaffProfile f JOIN dbo.SysAccount a ON a.account_id=f.account_id JOIN dbo.SysRole r ON r.role_id=a.role_id WHERE r.role_code='R02' AND f.staff_id<>:old AND a.status=1 AND f.employment_status='ACTIVE' ORDER BY f.staff_id"),{'old':old.staff_id}).one()
        def h(account):
            t,_=app.state.token_service.create(account);return {'Authorization':f'Bearer {t}'}
        admin=h(admin_id);previous=h(old.account_id);current=h(new.account_id)
        alarm=c.execute(text("""INSERT dbo.Alarm(pile_id,gun_id,alarm_code,alarm_level,alarm_description,alarm_source,occurred_at,status)
            OUTPUT inserted.alarm_id SELECT 'QH_MAINT_PILE','QH_MAINT_GUN01','AL008',default_level,N'转派回滚验收','MANUAL_ENTRY',SYSDATETIME(),'PROCESSING' FROM dbo.AlarmCodeDict WHERE alarm_code='AL008'""")).scalar_one()
        order=c.execute(text("""INSERT dbo.WorkOrder(alarm_id,engineer_staff_id,assigned_at,accept_deadline,status,accepted_at)
            OUTPUT inserted.work_order_id VALUES(:alarm,:staff,DATEADD(minute,-2,SYSDATETIME()),DATEADD(minute,3,SYSDATETIME()),'PENDING_ARRIVAL',DATEADD(minute,-1,SYSDATETIME()))"""),{'alarm':alarm,'staff':old.staff_id}).scalar_one()
        url=f'/api/workorders/{order}'
        payload={'request_id':str(uuid4()),'engineer_staff_id':new.staff_id,'expected_engineer_staff_id':old.staff_id,'reason':'原负责人临时无法到场，安排其他工程师接手'}
        assert client.post(url+'/reassign',headers=previous,json=payload).status_code==403
        assert client.post(url+'/reassign',headers=admin,json={**payload,'reason':'  '}).status_code==422
        # Isolate target eligibility using the rollback transaction only.
        c.execute(text("UPDATE dbo.EngineerDutySchedule SET accepting_status='UNAVAILABLE' WHERE staff_id=:staff"),{'staff':new.staff_id})
        assert client.post(url+'/reassign',headers=admin,json=payload).status_code==409
        c.execute(text("INSERT dbo.StaffStationAssignment(staff_id,station_id,effective_from) SELECT :staff,'QH_MAINT_ST',DATEADD(day,-1,SYSDATETIME()) WHERE NOT EXISTS(SELECT 1 FROM dbo.StaffStationAssignment WHERE staff_id=:staff AND station_id='QH_MAINT_ST' AND effective_from<=SYSDATETIME() AND (effective_to IS NULL OR effective_to>SYSDATETIME()))"),{'staff':new.staff_id})
        c.execute(text("INSERT dbo.EngineerDutySchedule(staff_id,duty_start,duty_end,accepting_status) VALUES(:staff,DATEADD(minute,-1,SYSDATETIME()),DATEADD(hour,1,SYSDATETIME()),'ACCEPTING')"),{'staff':new.staff_id})
        assert new.staff_id in [r['staff_id'] for r in client.get(url+'/reassign-candidates',headers=admin).json()['items']]
        assert client.get(url,headers=previous).status_code==200
        assert client.get(url,headers=current).status_code==404
        r=client.post(url+'/reassign',headers=admin,json={**payload,'expected_engineer_staff_id':new.staff_id});assert r.status_code==409,r.text
        r=client.post(url+'/reassign',headers=admin,json=payload);assert r.status_code==200,r.text
        deadline=c.execute(text('SELECT accept_deadline FROM dbo.WorkOrder WHERE work_order_id=:id'),{'id':order}).scalar_one()
        r=client.post(url+'/reassign',headers=admin,json=payload);assert r.status_code==200 and r.json()['is_idempotent'],r.text
        assert c.execute(text('SELECT accept_deadline FROM dbo.WorkOrder WHERE work_order_id=:id'),{'id':order}).scalar_one()==deadline
        assert client.post(url+'/reassign',headers=admin,json={**payload,'reason':'修改原请求内容'}).status_code==409
        assert client.get(url,headers=previous).status_code==404
        assert client.post(url+'/arrival',headers=previous).status_code==404
        detail=client.get(url,headers=current).json()['workorder']
        assert detail['status']=='PENDING_ACCEPT' and detail['accepted_at'] is None
        snapshot=json.loads(c.execute(text("SELECT after_data FROM dbo.OperationLog WHERE object_type='WorkOrder' AND object_id=:id AND action_code='REASSIGN'"),{'id':str(order)}).scalar_one())
        assert snapshot['before']['engineer_staff_id']==old.staff_id and snapshot['before']['accepted_at'] is not None
        assert client.post(url+'/arrival',headers=current).status_code==409
        assert client.post(url+'/accept',headers=current).status_code==200
        assert client.post(url+'/arrival',headers=current).status_code==200
        r=client.post(url+'/reassign',headers=admin,json={**payload,'request_id':str(uuid4()),'engineer_staff_id':old.staff_id,'expected_engineer_staff_id':new.staff_id});assert r.status_code==409,r.text
        count=c.execute(text("SELECT COUNT(*) FROM dbo.OperationLog WHERE object_type='WorkOrder' AND object_id=:id AND action_code='REASSIGN'"),{'id':str(order)}).scalar_one()
        assert count==1
        print('PASS role scope, reason validation, eligibility, stale owner, old access revoked/new access granted, same workorder ID, reaccept required, deadline unchanged on retry, audit snapshot, arrived workorder blocked')
    finally:outer.rollback();print('All reassignment acceptance writes rolled back')
engine.dispose()
