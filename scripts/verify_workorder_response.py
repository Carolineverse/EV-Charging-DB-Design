"""Response reminder/escalation acceptance; no permanent business writes."""
import secrets
from unittest.mock import patch
from datetime import timedelta
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from evplatform.workorder_response import escalate
from evplatform.workorder_response_worker import poll_once
engine=create_engine_from_env()
with engine.connect() as c:
    outer=c.begin()
    try:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        def factory():return Session(bind=c,join_transaction_mode='create_savepoint')
        app=create_app(session_factory=factory,auth_secret=secrets.token_urlsafe(48));client=TestClient(app)
        def headers(name):
            account=c.execute(text('SELECT account_id FROM dbo.SysAccount WHERE username=:name'),{'name':name}).scalar_one()
            t,_=app.state.token_service.create(account);return {'Authorization':f'Bearer {t}'}
        admin=headers('demo_admin_r01');owner=headers('demo_engineer_r02')
        staff=c.execute(text("SELECT f.staff_id FROM dbo.StaffProfile f JOIN dbo.SysAccount a ON a.account_id=f.account_id WHERE a.username='demo_engineer_r02'")).scalar_one()
        alarm=c.execute(text("""INSERT dbo.Alarm(pile_id,gun_id,alarm_code,alarm_level,alarm_description,alarm_source,occurred_at,status)
            OUTPUT inserted.alarm_id VALUES('QH_MAINT_PILE','QH_MAINT_GUN01','AL008',3,N'催办回滚验收','MANUAL_ENTRY',SYSDATETIME(),'PROCESSING')""")).scalar_one()
        order=c.execute(text("""INSERT dbo.WorkOrder(alarm_id,engineer_staff_id,assigned_at,accept_deadline)
            OUTPUT inserted.work_order_id VALUES(:alarm,:staff,DATEADD(minute,-8,SYSDATETIME()),DATEADD(minute,-3,SYSDATETIME()))"""),{'alarm':alarm,'staff':staff}).scalar_one()
        url=f'/api/workorders/{order}'
        def detail():return client.get(url,headers=admin).json()
        def payload():
            d=detail();return {'request_id':str(uuid4()),'phase':d['response']['phase'],'engineer_staff_id':d['workorder']['engineer_staff_id'],'assigned_at':d['workorder']['assigned_at']}
        body=payload();original=detail()['workorder']['accept_deadline']
        assert client.post(url+'/urge',headers=owner,json=body).status_code==403
        assert client.post(url+'/urge',headers=admin,json={**body,'engineer_staff_id':'STALE'}).status_code==409
        r=client.post(url+'/urge',headers=admin,json=body);assert r.status_code==200 and not r.json()['is_idempotent'],r.text
        for _ in range(2):
            r=client.post(url+'/urge',headers=admin,json=payload());assert r.status_code==200 and r.json()['is_idempotent'],r.text
        assert detail()['workorder']['accept_deadline']==original
        notifications=c.execute(text("SELECT COUNT(*) FROM dbo.NotificationLog WHERE business_type='WORKORDER' AND business_id=:id AND event_code LIKE 'URGE_ACCEPT_%'"),{'id':order}).scalar_one();assert notifications==1
        grace=c.execute(text('SELECT accept_urge_deadline FROM dbo.WorkOrder WHERE work_order_id=:id'),{'id':order}).scalar_one()
        with factory() as s:
            assert not escalate(s,order,grace-timedelta(seconds=1));s.commit()
        with factory() as s:
            assert escalate(s,order,grace+timedelta(seconds=1));s.commit()
        with factory() as s:
            assert not escalate(s,order,grace+timedelta(seconds=2));s.commit()
        r=client.post(url+'/accept',headers=owner);assert r.status_code==200,r.text
        before=c.execute(text('SELECT accepted_at,arrival_deadline FROM dbo.WorkOrder WHERE work_order_id=:id'),{'id':order}).one()
        assert before.arrival_deadline-before.accepted_at==timedelta(minutes=30)
        assert client.post(url+'/accept',headers=owner).status_code==200
        assert c.execute(text('SELECT arrival_deadline FROM dbo.WorkOrder WHERE work_order_id=:id'),{'id':order}).scalar_one()==before.arrival_deadline
        assert client.post(url+'/urge',headers=admin,json=payload()).status_code==409
        c.execute(text('UPDATE dbo.WorkOrder SET arrival_deadline=NULL WHERE work_order_id=:id'),{'id':order})
        assert detail()['response']['state']=='UNKNOWN'
        assert client.post(url+'/urge',headers=admin,json=payload()).status_code==409
        c.execute(text('UPDATE dbo.WorkOrder SET arrival_deadline=DATEADD(minute,-1,SYSDATETIME()) WHERE work_order_id=:id'),{'id':order})
        r=client.post(url+'/urge',headers=admin,json=payload());assert r.status_code==200,r.text
        assert c.execute(text('SELECT arrival_urge_deadline FROM dbo.WorkOrder WHERE work_order_id=:id'),{'id':order}).scalar_one() is None
        with factory() as s:assert escalate(s,order);s.commit()
        with factory() as s:assert not escalate(s,order);s.commit()
        assert c.execute(text('SELECT alarm_level FROM dbo.Alarm WHERE alarm_id=:id'),{'id':alarm}).scalar_one()==3
        assert client.get('/api/notifications',headers=owner).status_code==200
        try:poll_once(factory)
        except RuntimeError:pass
        else:raise AssertionError('Worker must remain disabled by default')
        with patch.dict('os.environ',{'EV_WORKORDER_RESPONSE_ENABLED':'1','EV_WORKORDER_RESPONSE_IDS':''}):
            try:poll_once(factory)
            except RuntimeError:pass
            else:raise AssertionError('Explicit workorder scope is required')
        with patch.dict('os.environ',{'EV_WORKORDER_RESPONSE_ENABLED':'1','EV_WORKORDER_RESPONSE_IDS':str(order)}):
            count=c.execute(text("SELECT COUNT(*) FROM dbo.NotificationLog WHERE business_type='WORKORDER' AND business_id=:id"),{'id':order}).scalar_one()
            poll_once(factory)
            assert c.execute(text("SELECT COUNT(*) FROM dbo.NotificationLog WHERE business_type='WORKORDER' AND business_id=:id"),{'id':order}).scalar_one()==count
        assert client.post(url+'/arrival',headers=owner).status_code==200
        assert client.post(url+'/urge',headers=admin,json=body).status_code==409
        print('PASS role scope, stale cycle, one reminder per phase, deadlines unchanged, grace boundary, arrival deadline once, missing history blocked, notification/escalation retry, severity unchanged, default worker disabled')
    finally:outer.rollback();print('All response acceptance writes rolled back')
engine.dispose()
