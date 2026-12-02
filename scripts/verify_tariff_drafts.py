"""Shared-draft API acceptance. All writes (including optional trial DDL) roll back."""
import argparse
import os
import json
from datetime import timedelta
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch
from decimal import Decimal
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from verify_v4_pricing import snapshot


def verify(trial=False):
    os.environ['EV_TARIFF_DRAFTS_ENABLED']='1'
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=snapshot(c)
        existed=c.execute(text("SELECT OBJECT_ID('dbo.PublicTariffDraft','U')")).scalar_one()
        count_before=c.execute(text('SELECT COUNT(*) FROM dbo.PublicTariffDraft')).scalar_one() if existed else 0
        c.rollback()
        outer=c.begin()
        try:
            if trial:
                c.exec_driver_sql('SET QUOTED_IDENTIFIER ON')
                assert existed is None
                source=(Path(__file__).resolve().parents[1]/'docs/review/公共费率草稿表_待审批.sql').read_text(encoding='utf-8')
                c.exec_driver_sql(source[source.index(' CREATE TABLE'):source.index(' COMMIT;')])
            else:
                assert existed is not None
            now=c.execute(text('SELECT SYSDATETIME()')).scalar_one()
            ids=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_engineer_r02','demo_settlement_r03','B_DEMO_USER01','B_DEMO_ENT01')")).all())
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            with TestClient(app) as client:
                def headers(name):
                    token,_=app.state.token_service.create(ids[name]);return {'Authorization':'Bearer '+token}
                admin=headers('demo_admin_r01')
                draft_id=str(uuid4())
                body={'station_id':'QH_SIM_ST','effective_from':(now+timedelta(days=2)).strftime('%Y-%m-%dT00:00:00'),
                      'start_date':(now+timedelta(days=2)).date().isoformat(),'end_date':None,'free_minutes':0,'minimum_amount':'0.00','reason':'共享草稿回滚验收',
                      'periods':[{'start':'00:00:00','end':'12:00:00','electricity':'0.85','service':'0.30'},
                                 {'start':'12:00:00','end':'00:00:00','electricity':'1.20','service':'0.30'}]}
                url=f'/api/admin/tariffs/drafts/{draft_id}'
                first=client.post(url,headers=admin,json={'draft':body})
                assert first.status_code==200,first.text
                rev=first.json()['revision']
                assert client.post(url,headers=admin,json={'draft':body}).json()['revision']==rev
                assert client.get(url,headers=admin).json()['draft']['reason']==body['reason']
                assert client.get(url+'/comparison',headers=admin).status_code==422  # incomplete date range
                listing=client.get('/api/admin/tariffs/drafts',headers=admin)
                assert listing.status_code==200 and listing.json()['total']==count_before+1,listing.text
                body['reason']='第二次修改'
                updated=client.post(url,headers=admin,json={'draft':body,'revision':rev})
                assert updated.status_code==200 and updated.json()['revision']!=rev,updated.text
                body['reason']='旧页面试图覆盖'
                assert client.post(url,headers=admin,json={'draft':body,'revision':rev}).status_code==409
                assert client.get(url,headers=admin).json()['draft']['reason']=='第二次修改'
                assert c.execute(text("SELECT COUNT(*) FROM dbo.OperationLog WHERE object_type='PublicTariffDraft' AND object_id=:id"),{'id':draft_id}).scalar_one()==2
                for name in ids:
                    if name=='demo_admin_r01':continue
                    h=headers(name)
                    assert client.get('/api/admin/tariffs/drafts',headers=h).status_code==403
                    assert client.get(url,headers=h).status_code==403
                    assert client.get(url+'/comparison',headers=h).status_code==403
                    assert client.post(url,headers=h,json={'draft':body}).status_code==403
                assert client.get('/api/admin/tariffs/drafts').status_code==401
                assert client.get(url+'/comparison').status_code==401
                assert client.get('/api/admin/tariffs/drafts?page=0',headers=admin).status_code==422
                assert client.get('/api/admin/tariffs/drafts/'+str(uuid4()),headers=admin).status_code==404
                body['station_id']='MISSING-STATION'
                assert client.post('/api/admin/tariffs/drafts/'+str(uuid4()),headers=admin,json={'draft':body}).status_code==404
                body['station_id']='QH_SIM_ST'
                failed_id=str(uuid4())
                with patch('evplatform.web.tariff_routes.log_operation',side_effect=RuntimeError('acceptance audit failure')):
                    try:
                        client.post('/api/admin/tariffs/drafts/'+failed_id,headers=admin,json={'draft':body})
                    except RuntimeError:
                        pass
                    else:
                        raise AssertionError('Expected audit failure')
                assert client.get('/api/admin/tariffs/drafts/'+failed_id,headers=admin).status_code==404
                # Single-day inclusive end -> next-day exclusive boundary, with 24:00 normalized.
                body['end_date']=body['start_date']
                body['periods']=[{'start':'00:00:00','end':'24:00:00','electricity':'0.85','service':'0.30'}]
                day_preview=client.post('/api/admin/tariffs/preview',headers=admin,json=body)
                assert day_preview.status_code==200,day_preview.text
                assert day_preview.json()['effective_to']==(now+timedelta(days=3)).strftime('%Y-%m-%dT00:00:00')
                assert any('接续' in item for item in day_preview.json()['errors'])
                # Legacy timestamps are returned verbatim, never silently rounded or rewritten.
                legacy={**body,'effective_from':body['effective_from'][:10]+'T12:34:00'}
                legacy.pop('start_date');legacy.pop('end_date')
                c.execute(text('UPDATE dbo.PublicTariffDraft SET draft_payload=:payload WHERE draft_id=:id'),
                          {'payload':json.dumps(legacy),'id':draft_id})
                old=client.get(url,headers=admin).json()
                assert old['draft']['effective_from'].endswith('T12:34:00')
                assert client.post(url,headers=admin,json={'draft':legacy,'revision':old['revision']}).status_code==422
                fixed=client.post(url,headers=admin,json={'draft':body,'revision':old['revision']})
                assert fixed.status_code==200,fixed.text
                assert fixed.json()['draft']['periods'][0]['end']=='00:00:00'
                assert fixed.json()['draft']['periods'][0]['end_of_day'] is True
                original=client.get(url,headers=admin).json()
                audit_before=c.execute(text("SELECT COUNT(*) FROM dbo.OperationLog WHERE object_type='PublicTariffDraft' AND object_id=:id"),{'id':draft_id}).scalar_one()
                compared=client.get(url+'/comparison',headers=admin)
                assert compared.status_code==200,compared.text
                data=compared.json()
                assert data['revision']==original['revision'] and not data['publication_enabled']
                assert data['baseline_version'] is not None and data['baseline_issue'] is None and len(data['rows'])>=2
                assert all(Decimal(r['delta'])==Decimal(r['new']['total'])-Decimal(r['old']['total']) for r in data['rows'])
                assert data['rows'][0]['start']=='00:00:00' and data['rows'][-1]['end']=='24:00:00'
                assert client.get(url,headers=admin).json()==original
                assert c.execute(text("SELECT COUNT(*) FROM dbo.OperationLog WHERE object_type='PublicTariffDraft' AND object_id=:id"),{'id':draft_id}).scalar_one()==audit_before
                assert client.get('/api/admin/tariffs/drafts/'+str(uuid4())+'/comparison',headers=admin).status_code==404
                print('PASS saved-draft comparison: actual public baseline, union time windows, Decimal differences, unchanged draft/audit, permission isolation')
                body['periods']=[{'start':'00:00:00','end':'12:00:00','electricity':'1','service':'0'},
                                 {'start':'11:00:00','end':'23:00:00','electricity':'1','service':'0'}]
                assert client.post(url,headers=admin,json={'draft':body,'revision':fixed.json()['revision']}).status_code==422
                print('PASS inclusive single day / exclusive next midnight, missing continuation, legacy timestamp preservation, explicit date revision, 24:00 storage, balanced gap/overlap rejection')
                os.environ['EV_TARIFF_DRAFTS_ENABLED']='0'
                assert client.post(url,headers=admin,json={'draft':body}).status_code==503
                assert client.get(url+'/comparison',headers=admin).status_code==503
                assert not client.get('/api/admin/tariffs/options',headers=admin).json()['draft_storage_enabled']
                os.environ['EV_TARIFF_DRAFTS_ENABLED']='1'
                print('PASS create/load/list/update, retry idempotency, stale revision conflict/no overwrite, audit failure rollback, five roles, paging/404, disabled gate')
        finally:
            outer.rollback()
        assert snapshot(c)==before,'Pre-existing protected records changed'
        if trial:
            assert c.execute(text("SELECT OBJECT_ID('dbo.PublicTariffDraft','U')")).scalar_one() is None
        else:
            assert c.execute(text('SELECT COUNT(*) FROM dbo.PublicTariffDraft')).scalar_one()==count_before
        print('PASS all draft/audit writes rolled back; all protected existing rows unchanged')
    engine.dispose()

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--trial',action='store_true');verify(p.parse_args().trial)
