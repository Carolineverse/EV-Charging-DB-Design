"""Actual inspection writes and links in one outer rollback; no DDL."""
import os
from datetime import timedelta
from uuid import uuid4
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows,assert_original_rows


def run():
    os.environ.update(EV_INSPECTIONS_ENABLED='1',EV_INSPECTION_RECHECK_ENABLED='1',EV_ALARM_CHECKS_ENABLED='1',EV_CUSTOMER_FEEDBACK_ENABLED='1');engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=original_rows(c);accounts=dict(c.execute(text('SELECT username,account_id FROM dbo.SysAccount')).all())
        c.rollback();tx=c.begin()
        try:
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            with TestClient(app,raise_server_exceptions=False) as client:
                def h(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
                engineer=h('demo_engineer_r02')
                def call(method,path,status=200,who=None,**kwargs):
                    r=client.request(method,'/api/engineer/inspections'+path,headers=engineer if who is None else who,**kwargs)
                    assert r.status_code==status,(path,r.status_code,r.text)
                    return r.json() if r.status_code!=500 else None
                options=call('GET','/options');assert options['items'] and options['write_enabled']
                item=options['items'][0]
                now=c.execute(text('SELECT SYSDATETIME()')).scalar_one()
                body={'pile_id':item['pile_id'],'gun_id':None,'inspected_at':(now-timedelta(minutes=5)).isoformat(),
                    'result':'NORMAL','evidence':'回滚验收：外观、线缆和界面现场检查记录','reason':'','request_id':str(uuid4())}
                call('POST','',401,who={},json=body)
                for name in ('demo_admin_r01','demo_settlement_r03','B_DEMO_USER01','B_DEMO_ENT01'):
                    call('POST','',403,who=h(name),json=body)
                call('POST','',422,json={**body,'inspected_at':(now+timedelta(days=1)).isoformat()})
                call('POST','',422,json={**body,'result':'ABNORMAL'})
                call('POST','',409,json={**body,'gun_id':'NOT_THIS_GUN'})
                with patch('evplatform.web.inspection_routes.log_operation',side_effect=RuntimeError('audit failed')):
                    call('POST','',500,json=body)
                first=call('POST','',json=body)['asset_case_id'];assert call('POST','',json=body)['is_idempotent']
                call('POST','',409,json={**body,'evidence':'同编号不同材料'})
                second=call('POST','',json={**body,'request_id':str(uuid4()),'result':'INCOMPLETE','reason':'设备被占用，未完成检查'})['asset_case_id']
                original=dict(call('GET',f'/{second}')['record'])
                context=call('GET',f'/{second}/recheck');assert context['can_recheck']
                continuation={**body,'request_id':str(uuid4()),'previous_case_id':second,'previous_hash':context['source_hash'],
                    'continuation_reason':'设备已结束使用，补做剩余检查','inspected_at':context['server_time'],
                    'result':'INCOMPLETE','reason':'进一步检查发现需要打开机柜，等待现场许可'}
                call('POST','',422,json={**continuation,'continuation_reason':' '})
                call('POST','',422,json={**continuation,'inspected_at':(now-timedelta(days=1)).isoformat()})
                call('POST','',409,json={**continuation,'previous_hash':'0'*64})
                with patch.dict(os.environ,EV_INSPECTION_RECHECK_ENABLED='0'):
                    call('POST','',503,json=continuation)
                from evplatform.web import inspection_routes
                real_log=inspection_routes.log_operation
                def fail_relation(*args,**kwargs):
                    if args[4]=='INSPECTION_RECHECK':raise RuntimeError('relation audit failed')
                    return real_log(*args,**kwargs)
                before_count=c.execute(text('SELECT COUNT(*) FROM dbo.DeviceInspectionEvidence')).scalar_one()
                with patch('evplatform.web.inspection_routes.log_operation',side_effect=fail_relation):call('POST','',500,json=continuation)
                assert c.execute(text('SELECT COUNT(*) FROM dbo.DeviceInspectionEvidence')).scalar_one()==before_count
                third=call('POST','',json=continuation)['asset_case_id'];assert call('POST','',json=continuation)['is_idempotent']
                call('POST','',409,json={**continuation,'request_id':str(uuid4())})
                assert call('GET',f'/{second}')['record']==original
                assert call('GET',f'/{second}')['next_case_id']==third
                assert not call('GET',f'/{second}/recheck')['can_recheck']
                later=call('GET',f'/{third}/recheck')
                fourth=call('POST','',json={**continuation,'request_id':str(uuid4()),'previous_case_id':third,
                    'previous_hash':later['source_hash'],'inspected_at':later['server_time'],'result':'NORMAL','reason':'',
                    'evidence':'取得现场许可后完成机柜与接线检查，未发现异常'})['asset_case_id']
                assert call('GET',f'/{fourth}')['previous_case_id']==third
                assert call('GET',f'/{fourth}')['continuation_reason']==continuation['continuation_reason']
                assert not call('GET',f'/{fourth}/recheck')['can_recheck']
                assert c.execute(text('SELECT status FROM dbo.DeviceAssetCase WHERE asset_case_id=:id'),{'id':second}).scalar_one()=='SUBMITTED'
                print('PASS incomplete recheck chain, prior evidence retained, future/backward/hash/blank checks, disabled gate, duplicate and relation-audit rollback')
                abnormal=call('POST','',json={**body,'request_id':str(uuid4()),'result':'ABNORMAL','reason':'设备接口异常，需要故障核实'})['asset_case_id']
                pending=c.execute(text('''INSERT dbo.Alarm(pile_id,alarm_code,alarm_level,alarm_description,alarm_source,occurred_at,status)
                    OUTPUT inserted.alarm_id SELECT TOP(1) :pile,d.alarm_code,d.default_level,N'巡检关联隔离回滚验收','MANUAL_ENTRY',SYSDATETIME(),'PENDING_VERIFY'
                    FROM dbo.AlarmCodeDict d WHERE d.status='ACTIVE' AND d.target_type IN ('PILE','BOTH')
                    AND NOT EXISTS(SELECT 1 FROM dbo.Alarm a WHERE a.pile_id=:pile AND a.alarm_code=d.alarm_code AND a.status NOT IN ('RECOVERED','CLOSED_UNCONFIRMED'))'''),{'pile':item['pile_id']}).scalar_one()
                link={'request_id':str(uuid4()),'alarm_id':pending,'evidence':'核对同一设备及接口异常现象，交既有故障流程继续处理'}
                call('POST',f'/{first}/alarms',409,json=link)
                candidates=call('GET',f'/{abnormal}/alarms')['items'];assert any(int(a['alarm_id'])==pending for a in candidates)
                with patch('evplatform.web.inspection_routes.log_operation',side_effect=RuntimeError('audit failed')):
                    call('POST',f'/{abnormal}/alarms',500,json=link)
                call('POST',f'/{abnormal}/alarms',json=link);assert call('POST',f'/{abnormal}/alarms',json=link)['is_idempotent']
                call('POST',f'/{abnormal}/alarms',409,json={**link,'request_id':str(uuid4())})
                assert c.execute(text('SELECT status FROM dbo.Alarm WHERE alarm_id=:id'),{'id':pending}).scalar_one()=='PENDING_VERIFY'
                listed={r['asset_case_id']:r for r in call('GET','')['items']}
                assert listed[second]['inspection_result']=='INCOMPLETE' and listed[abnormal]['linked_alarms']==1
                assert c.execute(text('SELECT status FROM dbo.DeviceAssetCase WHERE asset_case_id=:id'),{'id':second}).scalar_one()=='SUBMITTED'
                def other(method,path,who=engineer,**kwargs):
                    r=client.request(method,'/api'+path,headers=who,**kwargs);assert r.status_code==200,(path,r.text);return r.json()
                fresh=call('GET',f'/{abnormal}/followup');assert fresh['issues'] and not fresh['can_close']
                close={'request_id':str(uuid4()),'review_hash':fresh['review_hash'],'evidence':'检查故障处理依据后结束本次异常跟进'}
                call('POST',f'/{abnormal}/close',409,json=close)
                checked=other('GET',f'/engineer/alarm-checks/{pending}')
                verification=other('POST',f'/engineer/alarm-checks/{pending}',json={'request_id':str(uuid4()),'alarm_hash':checked['alarm_hash'],
                    'checked_at':checked['server_time'],'conclusion':'NO_FAULT','inspection_evidence':'回滚核查：设备外观及接线检查正常','function_test_evidence':'回滚核查：功能测试及告警现象复现核验未发现故障'})['verification_id']
                review=other('GET',f'/admin/alarm-checks/{verification}',h('demo_admin_r01'))
                other('POST',f'/admin/alarm-checks/{verification}',h('demo_admin_r01'),json={'request_id':str(uuid4()),'review_hash':review['review_hash'],
                    'decision':'APPROVED','review_opinion':'独立复核现场及功能测试依据，确认此次核查未发现故障'})
                fresh=call('GET',f'/{abnormal}/followup');assert fresh['can_close'] and not fresh['issues'],fresh
                close.update(review_hash=fresh['review_hash'])
                call('POST',f'/{abnormal}/close',409,json={**close,'review_hash':'0'*64})
                call('POST',f'/{abnormal}/close',422,json={**close,'evidence':' '})
                call('POST',f'/{abnormal}/close',403,who=h('demo_admin_r01'),json=close)
                with patch('evplatform.web.inspection_routes.log_operation',side_effect=RuntimeError('audit failed')):
                    call('POST',f'/{abnormal}/close',500,json=close)
                assert call('GET',f'/{abnormal}/followup')['closure'] is None
                call('POST',f'/{abnormal}/close',json=close);assert call('POST',f'/{abnormal}/close',json=close)['is_idempotent']
                call('POST',f'/{abnormal}/close',409,json={**close,'request_id':str(uuid4())})
                call('POST',f'/{abnormal}/alarms',409,json={**link,'request_id':str(uuid4())})
                finished=call('GET',f'/{abnormal}/followup');assert finished['closure'] and not finished['closure']['source_changed']
                c.execute(text("UPDATE dbo.Alarm SET alarm_description=N'结案后来源变化回滚反例' WHERE alarm_id=:id"),{'id':pending})
                assert call('GET',f'/{abnormal}/followup')['closure']['source_changed']
                print('PASS unresolved alarm blocks closure; actual engineer check and independent administrator review unlock it; stale/empty/role/duplicate/audit failure and post-closure source change verified')
                print('PASS actual normal/incomplete/abnormal submissions, current station roles, time/gun/required validation, idempotency, audit failure rollback and alarm association without device recovery')
        finally:
            if tx.is_active:tx.rollback()
            assert assert_original_rows(c,before)=={}
            print('PASS every pre-existing row preserved; all new inspections, alarms, links and logs rolled back')
    engine.dispose()


if __name__=='__main__':run()
