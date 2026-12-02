"""Real public-price publication acceptance; all business rows roll back.

Sequence reservations may leave gaps, as SQL Server sequences are nontransactional.
"""
import os
from datetime import datetime,time,timedelta
from decimal import Decimal as D
from uuid import uuid4
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from evplatform.web.tariff_publication_routes import add_version,add_rate
from evplatform.tariff_versions import allocate_public_pair
from evplatform.device_service import add_sample,price_completed
from evplatform.billing import price_order
from create_difference_acceptance_fixture import original_rows,assert_original_rows


def run(browser=False):
    os.environ.update(EV_TARIFF_DRAFTS_ENABLED='1',EV_TARIFF_REVIEWS_ENABLED='1',EV_PUBLIC_TARIFF_PUBLICATION_ENABLED='1')
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=original_rows(c)
        accounts=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_price_reviewer_r01','demo_engineer_r02','demo_settlement_r03','B_DEMO_USER01','B_DEMO_ENT01')")).all())
        now=c.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
        start=datetime.combine((now+timedelta(days=3)).date(),time());end=start+timedelta(days=3)
        c.rollback();tx=c.begin()
        try:
            s=Session(bind=c,join_transaction_mode='create_savepoint')
            def infrastructure():
                suffix=uuid4().hex[:15].upper();station,pile,gun='TS'+suffix,'TP'+suffix,'TG'+suffix
                c.execute(text('''INSERT dbo.ChargingStation(station_id,station_name,address,longitude,latitude,operator_id,total_spaces,business_hours,parking_fee_standard,workorder_notice_account_id)
                    SELECT TOP(1) :id,N'西二旗科创园价格发布验收站',address,longitude,latitude,operator_id,2,business_hours,parking_fee_standard,:actor FROM dbo.ChargingStation'''),{'id':station,'actor':accounts['demo_admin_r01']})
                c.execute(text('''INSERT dbo.ChargingPile(pile_id,station_id,device_model,rated_power_kw,communication_protocol,commissioned_date,warranty_end_date,status)
                    SELECT TOP(1) :id,:station,device_model,rated_power_kw,communication_protocol,commissioned_date,warranty_end_date,'IDLE' FROM dbo.ChargingPile'''),{'id':pile,'station':station})
                c.execute(text('''INSERT dbo.ChargingGun(gun_id,pile_id,gun_sequence,gun_type,interface_standard,max_output_power_kw,status)
                    SELECT TOP(1) :id,:pile,1,gun_type,interface_standard,max_output_power_kw,'IDLE' FROM dbo.ChargingGun'''),{'id':gun,'pile':pile})
                if browser:
                    version=c.execute(text('SELECT MAX(rule_version_id)+1 FROM dbo.BillingRuleVersion')).scalar_one()
                else:
                    version,_=allocate_public_pair(s)
                add_version(s,version,station,start-timedelta(days=30),None,0,D('1'))
                for left,right in ((time(),time(12)),(time(12),time())):add_rate(s,version,'平',left,right,D('1'),D('.4'))
                s.commit()
                return station,pile,gun,version
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            with TestClient(app,raise_server_exceptions=False) as client:
                def h(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
                author,reviewer=h('demo_admin_r01'),h('demo_price_reviewer_r01')
                def call(method,path,who=author,expected=200,**kw):
                    r=getattr(client,method)('/api'+path,headers=who,**kw)
                    assert r.status_code==expected,(path,r.status_code,r.text)
                    return r.json() if expected!=500 else None
                def scenario(approve=True):
                    station,pile,gun,version=infrastructure();draft=str(uuid4())
                    body=dict(station_id=station,effective_from=start.isoformat(),start_date=start.date().isoformat(),end_date=(end-timedelta(days=1)).date().isoformat(),
                        free_minutes=5,minimum_amount='10',reason='独立价格发布回滚验收',periods=[dict(period_type='平',start='00:00:00',end='24:00:00',electricity='.85',service='.40')])
                    call('post','/admin/tariffs/drafts/'+draft,json={'draft':body})
                    comparison=call('get','/admin/tariffs/drafts/'+draft+'/comparison')
                    review=call('post','/admin/tariffs/drafts/'+draft+'/submit-review',json={'revision':comparison['revision'],'comparison_hash':comparison['baseline_hash']})['request_id']
                    if approve:call('post','/admin/price-reviews/'+review+'/decision',reviewer,json={'decision':'APPROVED','opinion':'核对时段、标签与原价，认可本次独立验收方案'})
                    return review,draft,station,gun,version,body
                def plan(key):return call('get','/admin/price-reviews/'+key+'/publication-plan')
                def payload(value):return dict(request_id=str(uuid4()),plan_hash=value['plan_hash'],continuation_hash=value['continuation_hash'],baseline_version=value['baseline_version'],confirm_continuation=True)
                if browser:
                    key,*_=scenario()
                    from rollback_browser import serve
                    browser_app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
                    print('BROWSER publication review',key,flush=True)
                    serve(browser_app,'tariff-publication')
                    s.close();tx.rollback()
                    assert assert_original_rows(c,before)=={}
                    print('PASS browser publication actions completely rolled back; all original prices/orders/grants unchanged',flush=True)
                    return
                pending,*_=scenario(False)
                assert plan(pending)['issues']
                call('post','/admin/price-reviews/'+pending+'/publish',expected=409,json=payload(plan(pending)))
                key,draft,station,gun,baseline,body=scenario()
                value=plan(key);assert value['can_publish'],value
                request=payload(value);path='/admin/price-reviews/'+key+'/publish'
                for role in ('demo_engineer_r02','demo_settlement_r03','B_DEMO_USER01','B_DEMO_ENT01'):
                    call('get','/admin/price-reviews/'+key+'/publication-plan',h(role),403)
                    call('post',path,h(role),403,json=request)
                call('post',path,{},401,json=request)
                call('post',path,expected=422,json={**request,'confirm_continuation':False})
                call('post',path,expected=409,json={**request,'continuation_hash':'0'*64})
                with engine.connect() as blocker:
                    result=blocker.execute(text("DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=:resource,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=0; SELECT @r"),{'resource':'public-tariff-publication:'+key}).scalar_one()
                    assert result>=0
                    call('post',path,expected=409,json=request);blocker.rollback()
                with patch('evplatform.web.tariff_publication_routes.log_operation',side_effect=RuntimeError('audit failure')):
                    call('post',path,expected=500,json=request)
                assert c.execute(text('SELECT effective_to FROM dbo.BillingRuleVersion WHERE rule_version_id=:id'),{'id':baseline}).scalar_one() is None
                assert c.execute(text('SELECT COUNT(*) FROM dbo.BillingRuleVersion WHERE station_id=:id'),{'id':station}).scalar_one()==1
                other_station,_,_,_=infrastructure()
                occupied=c.execute(text('SELECT MAX(rule_version_id)+1000 FROM dbo.BillingRuleVersion')).scalar_one()
                add_version(s,occupied,other_station,start,None,0,D('1'));s.commit()
                result=call('post',path,json=request)
                assert int(result['new_version_id'])>occupied
                assert call('post',path,json=request)['is_idempotent']
                call('post',path,expected=409,json={**request,'request_id':str(uuid4())})
                call('post',path,reviewer,409,json=request)
                assert plan(key)['state']=='PUBLISHED'
                assert call('get','/admin/price-reviews/'+key)['state']=='PUBLISHED'
                for at,expected in ((start-timedelta(milliseconds=1),str(baseline)),(start,result['new_version_id']),
                    (end-timedelta(milliseconds=1),result['new_version_id']),(end,result['continuation_version_id'])):
                    ids=c.execute(text("SELECT rule_version_id FROM dbo.BillingRuleVersion WHERE station_id=:station AND status='ACTIVE' AND effective_from<=:at AND (effective_to IS NULL OR effective_to>:at)"),{'station':station,'at':at}).scalars().all()
                    assert list(map(str,ids))==[expected],(at,ids)
                def priced(begin,finish,version):
                    oid=c.execute(text('''INSERT dbo.ChargingOrder(order_type,user_id,gun_id,opening_station_id,start_time,end_time,device_released_at,energy_kwh,status,startup_rule_version_id)
                        OUTPUT inserted.order_id VALUES('PERSONAL','B_DEMO_USER01',:gun,:station,:begin,:finish,:finish,2,'PENDING_PAYMENT',:version)'''),
                        {'gun':gun,'station':station,'begin':begin,'finish':finish,'version':version}).scalar_one()
                    order={'order_id':oid,'gun_id':gun}
                    add_sample(s,order,begin,D('100'),'START');add_sample(s,order,begin+(finish-begin)/2,D('101'),'PERIODIC');add_sample(s,order,finish,D('102'),'END')
                    price_completed(s,oid);return price_order(s,order_id=oid)
                cross=priced(start-timedelta(minutes=1),start+timedelta(minutes=1),baseline)
                assert cross.payable_amount==D('2.65'),cross
                after=priced(start+timedelta(minutes=2),start+timedelta(minutes=4),int(result['new_version_id']))
                assert after.payable_amount==D('10'),after
                restored=priced(end+timedelta(minutes=2),end+timedelta(minutes=4),int(result['continuation_version_id']))
                assert restored.payable_amount==D('2.80'),restored
                print('PASS future publication, exact date boundaries, full-day SQL representation, verified continuation and actual cross-version pricing/startup fee rules')
                print('PASS four-role denial, confirmation requirement, independent lock competition, request retry and complete audit-failure rollback')
                stale,draft2,station2,gun2,base2,body2=scenario()
                old=payload(plan(stale))
                c.execute(text('UPDATE dbo.BillingRuleVersion SET minimum_amount=2 WHERE rule_version_id=:id'),{'id':base2})
                call('post','/admin/price-reviews/'+stale+'/publish',expected=409,json=old)
                assert plan(stale)['issues']
                os.environ['EV_PUBLIC_TARIFF_PUBLICATION_ENABLED']='0'
                call('post','/admin/price-reviews/'+stale+'/publish',expected=503,json=old)
                print('PASS changed original price invalidates approval, no overwrite, disabled publication gate')
                os.environ['EV_PUBLIC_TARIFF_PUBLICATION_ENABLED']='1'
                self_key,*_=scenario(False)
                c.execute(text("INSERT dbo.TariffReviewDecision(request_id,decision,opinion,reviewed_by) VALUES(:id,'APPROVED',N'回滚反例：同人审核',:actor)"),{'id':self_key,'actor':accounts['demo_admin_r01']})
                assert plan(self_key)['issues']
                call('post','/admin/price-reviews/'+self_key+'/publish',expected=409,json=payload(plan(self_key)))
                scheduled,_,scheduled_station,_,_,_=scenario()
                scheduled_body=payload(plan(scheduled))
                future_id,_=allocate_public_pair(s)
                add_version(s,future_id,scheduled_station,start+timedelta(days=1),None,0,D('1'));s.commit()
                assert plan(scheduled)['issues']
                call('post','/admin/price-reviews/'+scheduled+'/publish',expected=409,json=scheduled_body)
                referenced,_,ref_station,ref_gun,ref_base,_=scenario()
                c.execute(text('''INSERT dbo.ChargingOrder(order_type,user_id,gun_id,opening_station_id,start_time,status,startup_rule_version_id)
                    VALUES('PERSONAL','B_DEMO_USER01',:gun,:station,:start,'CREATED',:version)'''),{'gun':ref_gun,'station':ref_station,'start':start+timedelta(days=1),'version':ref_base})
                assert any('订单' in issue for issue in plan(referenced)['issues'])
                call('post','/admin/price-reviews/'+referenced+'/publish',expected=409,json=payload(plan(referenced)))
                print('PASS occupied version IDs skipped, self-review/future-plan conflicts and pre-existing future-order references rejected')
        finally:
            s.close()
            if tx.is_active:tx.rollback()
        assert assert_original_rows(c,before)=={}
        print('PASS all original business rows, prices, orders, grants and publication receipts unchanged after complete rollback')
    engine.dispose()


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--browser',action='store_true');run(parser.parse_args().browser)
