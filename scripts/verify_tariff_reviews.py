"""Price review acceptance: all business records and optional trial DDL roll back."""
import argparse
import os
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from verify_v4_pricing import snapshot


def verify(trial=False):
    os.environ.update(EV_TARIFF_DRAFTS_ENABLED='1',EV_TARIFF_REVIEWS_ENABLED='1')
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=snapshot(c)
        drafts_before=[tuple(r) for r in c.execute(text('SELECT * FROM dbo.PublicTariffDraft ORDER BY draft_id')).all()]
        existed=c.execute(text("SELECT OBJECT_ID('dbo.TariffReviewRequest','U')")).scalar_one()
        counts=None if existed is None else tuple(c.execute(text('SELECT (SELECT COUNT(*) FROM dbo.TariffReviewRequest),(SELECT COUNT(*) FROM dbo.TariffReviewDecision)')).one())
        c.rollback();outer=c.begin()
        try:
            if trial:
                assert existed is None
                c.exec_driver_sql('SET QUOTED_IDENTIFIER ON')
                source=(Path(__file__).resolve().parents[1]/'docs/review/公共价格审核记录_待审批.sql').read_text(encoding='utf-8')
                c.exec_driver_sql(source[source.index(' CREATE TABLE'):source.index(' COMMIT;')])
            else:assert existed is not None
            now=c.execute(text('SELECT SYSDATETIME()')).scalar_one()
            accounts=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_price_reviewer_r01','demo_engineer_r02','demo_settlement_r03','B_DEMO_USER01','B_DEMO_ENT01')")).all())
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            with TestClient(app) as client:
                def h(name):
                    token,_=app.state.token_service.create(accounts[name]);return {'Authorization':'Bearer '+token}
                author,reviewer=h('demo_admin_r01'),h('demo_price_reviewer_r01')
                body={'station_id':'QH_SIM_ST','effective_from':(now+timedelta(days=2)).strftime('%Y-%m-%dT00:00:00'),
                    'start_date':(now+timedelta(days=2)).date().isoformat(),'end_date':(now+timedelta(days=2)).date().isoformat(),
                    'free_minutes':0,'minimum_amount':'1.00','reason':'价格审核回滚验收',
                    'periods':[{'start':'00:00:00','end':'24:00:00','electricity':'0.85','service':'0.30','period_type':'平'}]}
                def create_draft():
                    id=str(uuid4());r=client.post('/api/admin/tariffs/drafts/'+id,headers=author,json={'draft':body})
                    assert r.status_code==200,r.text
                    return id
                def submit(id):
                    comp=client.get(f'/api/admin/tariffs/drafts/{id}/comparison',headers=author)
                    assert comp.status_code==200,comp.text
                    data=comp.json();payload={'revision':data['revision'],'comparison_hash':data['baseline_hash']}
                    url=f'/api/admin/tariffs/drafts/{id}/submit-review'
                    result=client.post(url,headers=author,json=payload)
                    assert result.status_code==200,result.text
                    again=client.post(url,headers=author,json=payload)
                    assert again.status_code==200 and again.json()['is_idempotent'] and again.json()['request_id']==result.json()['request_id'], (result.text,again.text)
                    return result.json()['request_id'],payload
                body['periods'][0]['period_type']=None
                legacy=create_draft()
                legacy_comparison=client.get(f'/api/admin/tariffs/drafts/{legacy}/comparison',headers=author).json()
                assert any('峰、平、谷' in e for e in legacy_comparison['errors'])
                rejected=client.post(f'/api/admin/tariffs/drafts/{legacy}/submit-review',headers=author,json={
                    'revision':legacy_comparison['revision'],'comparison_hash':legacy_comparison['baseline_hash']})
                assert rejected.status_code==409,rejected.text
                body['periods'][0]['period_type']='平'
                id=create_draft();rid,payload=submit(id);url='/api/admin/price-reviews/'+rid
                info=client.get(url,headers=reviewer);assert info.status_code==200,info.text
                assert info.json()['state']=='PENDING' and info.json()['can_review']
                assert info.json()['snapshot']['publication_warnings']
                assert not client.get(url,headers=author).json()['can_review']
                preflight=client.get(url+'/publication-check',headers=reviewer)
                assert preflight.status_code==200 and not preflight.json()['conditions_met'] and not preflight.json()['publication_enabled']
                decision={'decision':'APPROVED','opinion':'价格方案合理，接续条件在正式发布前仍须核验'}
                assert client.post(url+'/decision',headers=author,json=decision).status_code==403
                assert client.post(url+'/decision',headers=reviewer,json={'decision':'APPROVED','opinion':'  '}).status_code==422
                with patch('evplatform.web.tariff_review_routes.log_operation',side_effect=RuntimeError('acceptance audit failure')):
                    try:client.post(url+'/decision',headers=reviewer,json=decision)
                    except RuntimeError:pass
                    else:raise AssertionError('Expected audit failure')
                assert client.get(url,headers=reviewer).json()['decision'] is None
                approved=client.post(url+'/decision',headers=reviewer,json=decision)
                assert approved.status_code==200 and approved.json()['state']=='APPROVED' and not approved.json()['publication_enabled'],approved.text
                assert client.post(url+'/decision',headers=reviewer,json=decision).json()['is_idempotent']
                preflight=client.get(url+'/publication-check',headers=reviewer).json()
                assert preflight['checks'][0]['passed'] and not preflight['conditions_met']
                assert any('接续' in issue for issue in preflight['issues'])
                assert client.post(url+'/decision',headers=reviewer,json={'decision':'REJECTED','opinion':'不能覆盖旧结论'}).status_code==409
                body['reason']='修改草稿，原结论失效'
                original=client.get('/api/admin/tariffs/drafts/'+id,headers=author).json()
                assert client.post('/api/admin/tariffs/drafts/'+id,headers=author,json={'draft':body,'revision':original['revision']}).status_code==200
                stale=client.get(url,headers=reviewer).json()
                assert stale['state']=='STALE' and stale['decision']=='APPROVED'
                drafts=client.get('/api/admin/tariffs/drafts',headers=author).json()['items']
                assert next(r for r in drafts if UUID(r['draft_id'])==UUID(id))['review_state']=='STALE'
                rid2,_=submit(id);assert rid2!=rid
                rejected=client.post('/api/admin/price-reviews/'+rid2+'/decision',headers=reviewer,json={'decision':'REJECTED','opinion':'请完善成本依据'})
                assert rejected.status_code==200 and rejected.json()['state']=='REJECTED',rejected.text
                # Simulate a competing original-price change via a fingerprint seam;
                # no existing version or price record is written for this scenario.
                id3=create_draft();rid3,_=submit(id3)
                with patch('evplatform.web.tariff_review_routes.baseline_hash',return_value='0'*64):
                    assert client.get('/api/admin/price-reviews/'+rid3,headers=reviewer).json()['state']=='STALE'
                    assert client.post('/api/admin/price-reviews/'+rid3+'/decision',headers=reviewer,json=decision).status_code==409
                comp=client.get('/api/admin/tariffs/drafts/'+id3+'/comparison',headers=author).json()
                assert client.post('/api/admin/tariffs/drafts/'+id3+'/submit-review',headers=author,json={'revision':comp['revision'],'comparison_hash':'0'*64}).status_code==409
                listing=client.get('/api/admin/price-reviews',headers=reviewer)
                assert listing.status_code==200 and listing.json()['total']>=3,listing.text
                for name in ('demo_engineer_r02','demo_settlement_r03','B_DEMO_USER01','B_DEMO_ENT01'):
                    assert client.get(url,headers=h(name)).status_code==403
                    assert client.get(url+'/publication-check',headers=h(name)).status_code==403
                    assert client.get('/api/admin/price-reviews',headers=h(name)).status_code==403
                    assert client.post(url+'/decision',headers=h(name),json=decision).status_code==403
                    assert client.post('/api/admin/tariffs/drafts/'+id+'/submit-review',headers=h(name),json=payload).status_code==403
                assert client.get(url).status_code==401
                assert client.get('/api/admin/price-reviews/'+str(uuid4()),headers=reviewer).status_code==404
                os.environ['EV_TARIFF_REVIEWS_ENABLED']='0'
                assert client.get(url,headers=reviewer).status_code==503
                assert client.post('/api/admin/tariffs/drafts/'+id+'/submit-review',headers=author,json=payload).status_code==503
                os.environ['EV_TARIFF_REVIEWS_ENABLED']='1'
                assert c.execute(text("SELECT COUNT(*) FROM sys.triggers WHERE name IN ('tr_TariffReviewRequest_Immutable','tr_TariffReviewDecision_Immutable') AND is_disabled=0")).scalar_one()==2
                print('PASS two existing admins, submission/decision retries, no self review, mandatory opinion, approval/rejection, audit failure rollback, immutable conclusions, draft/price staleness, stale comparison token, four-role denial, disabled gate')
        finally:outer.rollback()
        assert snapshot(c)==before
        assert [tuple(r) for r in c.execute(text('SELECT * FROM dbo.PublicTariffDraft ORDER BY draft_id')).all()]==drafts_before
        if trial:assert c.execute(text("SELECT OBJECT_ID('dbo.TariffReviewRequest','U')")).scalar_one() is None
        else:assert tuple(c.execute(text('SELECT (SELECT COUNT(*) FROM dbo.TariffReviewRequest),(SELECT COUNT(*) FROM dbo.TariffReviewDecision)')).one())==counts
        print('PASS all new drafts, reviews, decisions, audit and trial DDL rolled back; all protected original rows unchanged')
    engine.dispose()

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--trial',action='store_true');verify(p.parse_args().trial)
