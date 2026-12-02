"""Structured repair -> return -> resubmit -> approve, all business writes roll back."""
import os
from uuid import uuid4
from datetime import datetime,timedelta
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows,assert_original_rows


def run(browser=False):
    os.environ['EV_STRUCTURED_PARTS_ENABLED']='1';engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=original_rows(c);accounts=dict(c.execute(text('SELECT username,account_id FROM dbo.SysAccount')).all());c.rollback();tx=c.begin()
        try:
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            with TestClient(app,raise_server_exceptions=False) as client:
                def h(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
                engineer=h('demo_engineer_r02');admin=h('demo_admin_r01')
                def call(method,path,who=engineer,status=200,**kw):
                    r=client.request(method,'/api'+path,headers=who,**kw);assert r.status_code==status,(path,r.status_code,r.text);return r.json() if status!=500 else None
                staff=c.execute(text('SELECT staff_id FROM dbo.StaffProfile WHERE account_id=:id'),{'id':accounts['demo_engineer_r02']}).scalar_one()
                alarm=c.execute(text('SELECT TOP(1) a.alarm_id,p.station_id FROM dbo.Alarm a JOIN dbo.ChargingPile p ON p.pile_id=a.pile_id ORDER BY alarm_id')).one()
                c.execute(text('''INSERT dbo.StaffStationAssignment(staff_id,station_id,effective_from)
                    SELECT :staff,:station,DATEADD(day,-1,SYSDATETIME()) WHERE NOT EXISTS(SELECT 1 FROM dbo.StaffStationAssignment
                    WHERE staff_id=:staff AND station_id=:station AND effective_from<=SYSDATETIME() AND (effective_to IS NULL OR effective_to>SYSDATETIME()))'''),{'staff':staff,'station':alarm.station_id})
                if browser:
                    from types import SimpleNamespace
                    pile='RP'+uuid4().hex[:18]
                    c.execute(text('''INSERT dbo.ChargingPile(pile_id,station_id,device_model,rated_power_kw,communication_protocol,commissioned_date,warranty_end_date,status)
                        VALUES(:pile,:station,N'独立回滚验收设备',60,N'LOCAL','20260101','20300101','FAULT')'''),{'pile':pile,'station':alarm.station_id})
                    aid=c.execute(text('''INSERT dbo.Alarm(pile_id,alarm_code,alarm_level,alarm_description,alarm_source,occurred_at,status)
                        OUTPUT inserted.alarm_id SELECT :pile,alarm_code,alarm_level,N'备件页面回滚验收','MANUAL_ENTRY',DATEADD(hour,-1,SYSDATETIME()),'PROCESSING'
                        FROM dbo.Alarm WHERE alarm_id=:id'''),{'pile':pile,'id':alarm.alarm_id}).scalar_one()
                    alarm=SimpleNamespace(alarm_id=aid,station_id=alarm.station_id)
                else:c.execute(text("UPDATE dbo.Alarm SET status='PROCESSING' WHERE alarm_id=:id"),{'id':alarm.alarm_id})
                order=c.execute(text('''INSERT dbo.WorkOrder(alarm_id,engineer_staff_id,assigned_at,accepted_at,arrival_at,accept_deadline,status)
                    OUTPUT inserted.work_order_id VALUES(:alarm,:staff,DATEADD(minute,-30,SYSDATETIME()),DATEADD(minute,-20,SYSDATETIME()),DATEADD(minute,-10,SYSDATETIME()),DATEADD(hour,1,SYSDATETIME()),'PROCESSING')'''),{'alarm':alarm.alarm_id,'staff':staff}).scalar_one()
                url=f'/workorders/{order}';now=call('GET',url)['server_time']
                if browser:
                    from rollback_browser import serve
                    browser_app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
                    print(f'BROWSER /engineer/workorders/{order}',flush=True)
                    serve(browser_app,'repair-parts')
                    return
                body={'request_id':str(uuid4()),'result':'核对接线并更换损坏部件，现场复测待独立核验','parts':[
                    {'name':'接触器','specification':'测试型号A','quantity':1,'reason':'触点损坏','replaced_at':now},
                    {'name':'保险丝','specification':'测试规格B','quantity':2,'reason':'熔断更换','replaced_at':now}]}
                call('POST',url+'/repair-materials',h('B_DEMO_USER01'),403,json=body)
                parts_url=f'/engineer/parts-replacements?work_order_id={order}'
                for name in ('demo_admin_r01','demo_settlement_r03','B_DEMO_USER01','B_DEMO_ENT01'):
                    call('GET',parts_url,h(name),403)
                call('GET','/engineer/parts-replacements?work_order_id=0',status=422)
                call('POST',url+'/repair-materials',status=422,json={**body,'parts':[{**body['parts'][0],'quantity':0}]})
                call('POST',url+'/repair-materials',status=422,json={**body,'parts':[{**body['parts'][0],'replaced_at':(datetime.fromisoformat(now)+timedelta(days=1)).isoformat()}]})
                call('POST',url+'/repair-materials',status=422,json={**body,'parts':[{**body['parts'][0],'replaced_at':(datetime.fromisoformat(now)-timedelta(days=1)).isoformat()}]})
                c.execute(text("UPDATE g SET status=0 FROM dbo.RolePermission g JOIN dbo.SysRole r ON r.role_id=g.role_id JOIN dbo.SysPermission p ON p.permission_id=g.permission_id WHERE r.role_code='R02' AND p.permission_code='PARTS_REPLACEMENT_RECORD'"))
                call('POST',url+'/repair-materials',status=403,json=body)
                call('GET',parts_url,status=403)
                c.execute(text("UPDATE g SET status=1 FROM dbo.RolePermission g JOIN dbo.SysRole r ON r.role_id=g.role_id JOIN dbo.SysPermission p ON p.permission_id=g.permission_id WHERE r.role_code='R02' AND p.permission_code='PARTS_REPLACEMENT_RECORD'"))
                with patch('evplatform.web.maintenance_routes.log_operation',side_effect=RuntimeError('audit failure')):
                    call('POST',url+'/repair-materials',status=500,json=body)
                assert call('GET',url)['workorder']['status']=='PROCESSING'
                assert c.execute(text('SELECT COUNT(*) FROM dbo.WorkOrderRepairSubmission WHERE work_order_id=:id'),{'id':order}).scalar_one()==0
                call('POST',url+'/repair-materials',json=body);assert call('POST',url+'/repair-materials',json=body)['is_idempotent']
                first=call('GET',url)['repair_materials'];assert len(first['current']['parts'])==2
                records=call('GET',parts_url);assert records['total']==2 and len(records['items'])==2
                assert {r['part_name'] for r in records['items']}=={'接触器','保险丝'}
                assert call('GET',parts_url+'&kind=LEGACY')['total']==0
                c.execute(text("UPDATE g SET status=0 FROM dbo.RolePermission g JOIN dbo.SysRole r ON r.role_id=g.role_id JOIN dbo.SysPermission p ON p.permission_id=g.permission_id WHERE r.role_code='R02' AND p.permission_code='WORKORDER_VIEW'"))
                call('GET',parts_url,status=403)
                c.execute(text("UPDATE g SET status=1 FROM dbo.RolePermission g JOIN dbo.SysRole r ON r.role_id=g.role_id JOIN dbo.SysPermission p ON p.permission_id=g.permission_id WHERE r.role_code='R02' AND p.permission_code='WORKORDER_VIEW'"))
                with c.begin_nested() as isolated:
                    c.execute(text("UPDATE dbo.StaffStationAssignment SET effective_to=SYSDATETIME() WHERE staff_id=:staff AND station_id=:station AND effective_from<=SYSDATETIME() AND (effective_to IS NULL OR effective_to>SYSDATETIME())"),{'staff':staff,'station':alarm.station_id})
                    assert call('GET',parts_url)['total']==0
                    isolated.rollback()
                review={'request_id':str(uuid4()),'decision':'RETURNED','review_evidence':'请补充部件核对材料后重提','device_recovery_evidence':''}
                call('POST',url+'/review',admin,409,json=review)
                review['submission_hash']=first['current']['payload_hash'];call('POST',url+'/review',admin,json=review)
                call('POST',url+'/repair',status=409,json={'result':'绕过结构化补正','parts_replaced':'覆盖文字'})
                second={**body,'request_id':str(uuid4()),'result':'已补充损坏件及更换型号核对，现场复测正常','parts':[body['parts'][0]]}
                call('POST',url+'/repair-materials',json=second)
                current=call('GET',url)['repair_materials'];assert len(current['history'])==2 and len(current['current']['parts'])==1
                records=call('GET',parts_url);assert records['total']==1 and records['items'][0]['part_name']=='接触器'
                assert current['history'][0]['parts']==first['history'][0]['parts']
                approval={**review,'request_id':str(uuid4()),'decision':'APPROVED','device_recovery_evidence':'复测及现场核验依据完整'}
                call('POST',url+'/review',admin,409,json=approval)
                approval['submission_hash']=current['current']['payload_hash'];call('POST',url+'/review',admin,json=approval)
                assert call('GET',url)['workorder']['status']=='COMPLETED'
                call('POST',url+'/repair-materials',status=409,json={**body,'request_id':str(uuid4())})
                c.execute(text("UPDATE dbo.Alarm SET status='PROCESSING' WHERE alarm_id=:id"),{'id':alarm.alarm_id})
                empty_order=c.execute(text('''INSERT dbo.WorkOrder(alarm_id,engineer_staff_id,assigned_at,accepted_at,arrival_at,accept_deadline,status)
                    OUTPUT inserted.work_order_id VALUES(:alarm,:staff,DATEADD(minute,-30,SYSDATETIME()),DATEADD(minute,-20,SYSDATETIME()),DATEADD(minute,-10,SYSDATETIME()),DATEADD(hour,1,SYSDATETIME()),'PROCESSING')'''),{'alarm':alarm.alarm_id,'staff':staff}).scalar_one()
                call('POST',f'/workorders/{empty_order}/repair-materials',json={'request_id':str(uuid4()),'result':'无需换件，紧固接线并复测','parts':[]})
                assert call('GET',f'/workorders/{empty_order}')['repair_materials']['current']['parts']==[]
                assert call('GET',f'/engineer/parts-replacements?work_order_id={empty_order}')['total']==0
                assert call('GET',f'/engineer/parts-replacements?kind=LEGACY&work_order_id={empty_order}')['total']==0
                legacy=c.execute(text("SELECT TOP(1) w.work_order_id FROM dbo.WorkOrder w JOIN dbo.Alarm a ON a.alarm_id=w.alarm_id WHERE w.engineer_staff_id=:staff AND a.alarm_id=:alarm AND w.work_order_id NOT IN (:first,:second)"),{'staff':staff,'alarm':alarm.alarm_id,'first':order,'second':empty_order}).scalar_one_or_none()
                if legacy is not None:
                    assert call('GET',f'/engineer/parts-replacements?kind=LEGACY&work_order_id={legacy}')['kind']=='LEGACY'
                print('PASS scoped parts history: roles and both grants enforced; expired station hidden; latest submission only; no-parts omitted; legacy text not parsed')
                print('PASS two parts, atomic repair/log rollback, exact retry, independent return, immutable resubmission history, stale review denial and approval of the current packet')
        finally:
            if tx.is_active:tx.rollback()
            assert assert_original_rows(c,before)=={}
            print('PASS every original row preserved; test workorders, parts, submissions, reviews and state changes fully rolled back')
    engine.dispose()


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--browser',action='store_true');args=parser.parse_args();run(args.browser)
