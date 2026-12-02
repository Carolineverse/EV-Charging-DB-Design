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
    os.environ['EV_INSPECTIONS_ENABLED']='1';engine=create_engine_from_env()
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
                print('PASS actual normal/incomplete/abnormal submissions, current station roles, time/gun/required validation, idempotency, audit failure rollback and alarm association without device recovery')
        finally:
            if tx.is_active:tx.rollback()
            assert assert_original_rows(c,before)=={}
            print('PASS every pre-existing row preserved; all new inspections, alarms, links and logs rolled back')
    engine.dispose()


if __name__=='__main__':run()
