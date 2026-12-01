"""Dispatch/review acceptance; every scenario rolls back all business writes."""
import secrets
from contextlib import contextmanager
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
engine=create_engine_from_env()
@contextmanager
def scenario():
    with engine.connect() as c:
        outer=c.begin()
        try:
            assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
            assert c.execute(text("SELECT OBJECT_ID('dbo.WorkOrderReview','U')")).scalar_one()
            def factory():return Session(bind=c,join_transaction_mode='create_savepoint')
            app=create_app(session_factory=factory,auth_secret=secrets.token_urlsafe(48)); client=TestClient(app)
            ids=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_engineer_r02','B_DEMO_USER01')")).all())
            def h(name):
                t,_=app.state.token_service.create(ids[name]);return {'Authorization':f'Bearer {t}'}
            yield c,client,h,ids
        finally:outer.rollback()

with scenario() as (c,client,h,ids):
    staff=c.execute(text("SELECT staff_id FROM dbo.StaffProfile WHERE account_id=:id"),{'id':ids['demo_engineer_r02']}).scalar_one()
    alarm=c.execute(text("""INSERT dbo.Alarm(pile_id,gun_id,alarm_code,alarm_level,alarm_description,alarm_source,occurred_at,status)
        OUTPUT inserted.alarm_id SELECT 'QH_MAINT_PILE','QH_MAINT_GUN01','AL008',default_level,N'首次派单回滚验收','MANUAL_ENTRY',SYSDATETIME(),'PENDING' FROM dbo.AlarmCodeDict WHERE alarm_code='AL008'""")).scalar_one()
    url=f'/api/alarms/{alarm}'
    admin=h('demo_admin_r01'); own=h('demo_engineer_r02')
    assert client.post(url+'/dispatch',headers=own,json={'engineer_staff_id':staff}).status_code==403
    c.execute(text("UPDATE dbo.EngineerDutySchedule SET accepting_status='UNAVAILABLE' WHERE staff_id=:staff"),{'staff':staff})
    assert client.post(url+'/dispatch',headers=admin,json={'engineer_staff_id':staff}).status_code==409
    c.execute(text("INSERT dbo.EngineerDutySchedule(staff_id,duty_start,duty_end,accepting_status) VALUES(:staff,DATEADD(minute,-1,SYSDATETIME()),DATEADD(hour,2,SYSDATETIME()),'ACCEPTING')"),{'staff':staff})
    candidates=client.get(url+'/dispatch-candidates',headers=admin)
    assert candidates.status_code==200 and staff in [r['staff_id'] for r in candidates.json()['items']],candidates.text
    a=client.post(url+'/dispatch',headers=admin,json={'engineer_staff_id':staff});assert a.status_code==200,a.text
    b=client.post(url+'/dispatch',headers=admin,json={'engineer_staff_id':staff});assert b.status_code==200 and b.json()['is_idempotent'],b.text
    assert a.json()['work_order_id']==b.json()['work_order_id']
    c.execute(text("UPDATE dbo.StaffStationAssignment SET effective_to=SYSDATETIME() WHERE staff_id=:staff AND station_id='QH_MAINT_ST' AND effective_to IS NULL"),{'staff':staff})
    assert staff not in [r['staff_id'] for r in client.get(url+'/dispatch-candidates',headers=admin).json()['items']]
    print('PASS dispatch role denial, unavailable engineer, duty/assignment candidate checks and no duplicate workorder')

for blocked in ('none','offline','pile_offline','active','other_alarm'):
    with scenario() as (c,client,h,ids):
        # Exercise an already approved fixture inside this outer rollback only.
        order=c.execute(text("SELECT w.work_order_id FROM dbo.WorkOrder w JOIN dbo.Alarm a ON a.alarm_id=w.alarm_id WHERE a.pile_id='QH_MAINT_PILE'")).scalar_one()
        c.execute(text("UPDATE dbo.WorkOrder SET status='PENDING_ACCEPT',accepted_at=NULL,arrival_at=NULL,repaired_at=NULL WHERE work_order_id=:id"),{'id':order})
        c.execute(text("UPDATE dbo.Alarm SET status='PROCESSING',recovered_at=NULL WHERE pile_id='QH_MAINT_PILE'"))
        admin=h('demo_admin_r01'); own=h('demo_engineer_r02'); url=f'/api/workorders/{order}'
        for action in ('accept','arrival'):
            response=client.post(url+'/'+action,headers=own);assert response.status_code==200,response.text
        repair={'result':'更换破损绝缘套并完成绝缘复测','parts_replaced':'绝缘保护套 1 件'}
        response=client.post(url+'/repair',headers=own,json=repair);assert response.status_code==200,response.text
        review={'request_id':str(uuid4()),'decision':'RETURNED','review_evidence':'补充绝缘测试读数与测试时间','device_recovery_evidence':''}
        assert client.post(url+'/review',headers=own,json=review).status_code==403
        returned=client.post(url+'/review',headers=admin,json=review);assert returned.status_code==200,returned.text
        assert client.post(url+'/review',headers=admin,json=review).json()['is_idempotent']
        response=client.post(url+'/repair',headers=own,json={**repair,'result':'已补充绝缘测试读数、时间及证据编号'});assert response.status_code==200,response.text
        approval={'request_id':str(uuid4()),'decision':'APPROVED','review_evidence':'维修记录及复测证据完整','device_recovery_evidence':'现场复测核验通过，证据编号 TEST-IR-01'}
        assert client.post(url+'/review',headers=admin,json={**approval,'device_recovery_evidence':''}).status_code==422
        log_id=c.execute(text("SELECT MAX(log_id) FROM dbo.OperationLog WHERE object_type='WorkOrder' AND object_id=:id AND action_code='REPAIR_SUBMIT'"),{'id':str(order)}).scalar_one()
        c.execute(text("INSERT dbo.OperationLog(module_code,object_type,object_id,action_code,actor_type,actor_account_id,occurred_at) VALUES('C','WorkOrder',:id,'REPAIR_SUBMIT','HUMAN',:actor,SYSDATETIME())"),{'actor':ids['demo_admin_r01'],'id':str(order)})
        assert client.post(url+'/review',headers=admin,json=approval).status_code==409
        c.execute(text("INSERT dbo.OperationLog(module_code,object_type,object_id,action_code,actor_type,actor_account_id,occurred_at) VALUES('C','WorkOrder',:id,'REPAIR_SUBMIT','HUMAN',:actor,SYSDATETIME())"),{'actor':ids['demo_engineer_r02'],'id':str(order)})
        if blocked=='offline':
            c.execute(text("UPDATE dbo.ChargingGun SET status='OFFLINE' WHERE gun_id='QH_MAINT_GUN01'"))
            c.execute(text("UPDATE dbo.ChargingPile SET status='OFFLINE' WHERE pile_id='QH_MAINT_PILE'"))
        if blocked=='pile_offline':
            c.execute(text("UPDATE dbo.ChargingPile SET status='OFFLINE' WHERE pile_id='QH_MAINT_PILE'"))
        if blocked=='active':
            c.execute(text("INSERT dbo.ChargingOrder(order_type,user_id,gun_id,opening_station_id) VALUES('PERSONAL','B_DEMO_USER01','QH_MAINT_GUN01','QH_MAINT_ST')"))
        if blocked=='other_alarm':
            c.execute(text("INSERT dbo.Alarm(pile_id,gun_id,alarm_code,alarm_level,alarm_description,alarm_source,occurred_at,status) SELECT 'QH_MAINT_PILE','QH_MAINT_GUN01','AL008',default_level,N'其他阻断告警验收','MANUAL_ENTRY',SYSDATETIME(),'PENDING' FROM dbo.AlarmCodeDict WHERE alarm_code='AL008'"))
        response=client.post(url+'/review',headers=admin,json=approval);assert response.status_code==200,response.text
        assert client.post(url+'/review',headers=admin,json=approval).json()['is_idempotent']
        assert client.post(url+'/review',headers=admin,json={**approval,'review_evidence':'覆盖尝试'}).status_code==409
        detail=client.get(url,headers=admin).json()
        assert detail['workorder']['status']=='COMPLETED' and detail['workorder']['alarm_status']=='RECOVERED'
        state=c.execute(text("SELECT status FROM dbo.ChargingGun WHERE gun_id='QH_MAINT_GUN01'")).scalar_one()
        assert state=={'none':'IDLE','offline':'OFFLINE','active':'FAULT','other_alarm':'FAULT','pile_offline':'FAULT'}[blocked],state
        assert len(detail['reviews'])==2
        print('PASS return/resubmit, independent reviewer, evidence, request retry/conflict, review history,', 'protected state scenario: '+blocked)
engine.dispose()
print('All dispatch/review writes rolled back; permanent fixture remains unchanged')
