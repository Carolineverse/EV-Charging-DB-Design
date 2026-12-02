"""Full supplement lifecycle on deployed schema; all business writes roll back."""
import argparse
import os
from datetime import datetime,timedelta
from decimal import Decimal as D
from uuid import uuid4
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.billing import price_order
from evplatform.device_service import price_completed,add_sample
from evplatform.payments import record_payment
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows,assert_original_rows
from verify_v4_pricing import fixture
from apply_settlement_supplements import ROOT,canonical,refund_guard_body


def run(browser=False,revisions=False):
    os.environ.update(EV_SETTLEMENT_SUPPLEMENTS_ENABLED='1',EV_SETTLEMENT_CONFIRMATION_ENABLED='1',EV_SETTLEMENT_REFUNDS_ENABLED='1',EV_SETTLEMENT_CARRYOVERS_ENABLED='1',EV_SETTLEMENT_INVOICES_ENABLED='1')
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=original_rows(c)
        old_ledger=[dict(r) for r in c.execute(text('SELECT * FROM dbo.v_SettlementLedger ORDER BY settlement_id')).mappings().all()]
        accounts=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03','demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01','demo_price_reviewer_r01')")).all())
        for name in ('v_SettlementOrderIncome','v_SettlementLedger'):
            actual=c.execute(text('SELECT OBJECT_DEFINITION(OBJECT_ID(:name))'),{'name':'dbo.'+name}).scalar_one()
            assert actual and canonical(actual)==canonical((ROOT/f'docs/review/{name}_补结.sql').read_text(encoding='utf-8')),'Inspect installed view: '+name
        old_sql=(ROOT/'04_SQL脚本与数据库实施/sql/routines/d_flows.sql').read_text(encoding='utf-8')
        guard='CREATE PROCEDURE dbo.usp_CheckSettlementRefundAmount'+old_sql.split('CREATE PROCEDURE dbo.usp_CheckSettlementRefundAmount',1)[1].split('\nGO',1)[0]
        assert canonical(c.execute(text("SELECT OBJECT_DEFINITION(OBJECT_ID('dbo.usp_CheckSettlementRefundAmount'))")).scalar_one())==canonical(refund_guard_body(guard))
        assert c.execute(text('''SELECT COUNT(*) FROM dbo.v_SettlementOrderIncome d JOIN dbo.SettlementStatement s ON s.settlement_id=d.settlement_id
            WHERE d.supplement_id IS NULL AND CONVERT(varchar(50),d.platform_rate)<>CONVERT(varchar(50),s.platform_rate)''')).scalar_one()==0,'Legacy rate serialization changed'
        if revisions:
            from apply_supplement_returns import SCRIPT,trigger_body
            actual=c.execute(text("SELECT OBJECT_DEFINITION(OBJECT_ID('dbo.tr_SettlementSupplement_AppliedImmutable'))")).scalar_one()
            assert canonical(actual)==canonical(trigger_body(SCRIPT.read_text(encoding='utf-8'))),'Approved revision structure must be installed separately first'
        now=c.execute(text('SELECT SYSDATETIME()')).scalar_one()
        origin=(datetime(now.year,now.month,1)-timedelta(days=100)).replace(day=1)
        confirmed=(origin+timedelta(days=32)).replace(day=2)
        target_month=(confirmed+timedelta(days=32)).replace(day=1)
        c.rollback();tx=c.begin()
        try:
            assert c.execute(text("SELECT OBJECT_ID('dbo.SettlementSupplement','U')")).scalar_one() is not None, 'Run the separately approved schema rehearsal/migration first; do not mix trial DDL and business writes'
            s=Session(bind=c,join_transaction_mode='create_savepoint')
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            with TestClient(app,raise_server_exceptions=True) as client:
                def h(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
                admin,service=h('demo_admin_r01'),h('demo_settlement_r03')
                def call(method,path,who=service,status=200,**kw):
                    try:r=client.request(method,'/api'+path,headers=who,**kw)
                    except RuntimeError as exc:
                        if status==500 and str(exc)=='audit failure':return None
                        raise
                    assert r.status_code==status,(method,path,r.status_code,r.text)
                    return r.json() if status!=500 else None
                def scenario():
                    oid=fixture(s,start=origin+timedelta(days=9,hours=10),free=0,minimum='0')
                    price_completed(s,oid);price=price_order(s,order_id=oid)
                    assert s.execute(text('SELECT COUNT(*) FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':oid}).scalar_one()==1
                    s.execute(text("UPDATE dbo.UserWallet SET balance=balance+:amount WHERE user_id='B_DEMO_USER01' AND balance<:amount"),{'amount':price.payable_amount})
                    pay=record_payment(s,order_id=oid,pay_channel='BALANCE',transaction_no='SUP-ROLLBACK-'+uuid4().hex,pay_amount=price.payable_amount)
                    station=s.execute(text('SELECT opening_station_id FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':oid}).scalar_one()
                    s.execute(text("UPDATE dbo.ChargingStation SET station_name=N'顺义配送园充电站',address=N'北京市顺义区配送园配套停车场' WHERE station_id=:id"),{'id':station})
                    s.execute(text("UPDATE o SET operator_name=N'青禾能源顺义运营中心' FROM dbo.Operator o JOIN dbo.ChargingStation st ON st.operator_id=o.operator_id WHERE st.station_id=:id"),{'id':station})
                    sid=s.execute(text('''INSERT dbo.SettlementStatement(station_id,period_month,platform_rate,status,assigned_account_id,created_by,created_at,confirmed_by,confirmed_at,confirmation_evidence)
                        OUTPUT inserted.settlement_id VALUES(:station,:month,.2,1,:staff,:staff,:created,:admin,:confirmed,N'临时补结验收：原账单已锁定')'''),
                        {'station':station,'month':origin.strftime('%Y%m'),'staff':accounts['demo_settlement_r03'],'created':confirmed-timedelta(hours=1),'confirmed':confirmed,'admin':accounts['demo_admin_r01']}).scalar_one()
                    target=s.execute(text('''INSERT dbo.SettlementStatement(station_id,period_month,platform_rate,status,assigned_account_id,created_by)
                        OUTPUT inserted.settlement_id VALUES(:station,:month,.8,0,:staff,:staff)'''),
                        {'station':station,'month':target_month.strftime('%Y%m'),'staff':accounts['demo_settlement_r03']}).scalar_one()
                    later_month=(target_month+timedelta(days=32)).replace(day=1)
                    base_start=later_month+timedelta(days=9,hours=10);base_end=base_start+timedelta(minutes=20)
                    gun=s.execute(text('SELECT gun_id FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':oid}).scalar_one()
                    version=s.execute(text('''SELECT rule_version_id FROM dbo.BillingRuleVersion WHERE station_id=:id
                        AND effective_from<=:start AND (effective_to IS NULL OR effective_to>:start) AND status='ACTIVE' '''),{'id':station,'start':base_start}).scalar_one()
                    s.execute(text('UPDATE dbo.BillingRuleVersion SET minimum_amount=0 WHERE rule_version_id=:id'),{'id':version})
                    boid=s.execute(text('''INSERT dbo.ChargingOrder(order_type,user_id,gun_id,opening_station_id,start_time,end_time,device_released_at,energy_kwh,status,startup_rule_version_id)
                        OUTPUT inserted.order_id VALUES('PERSONAL','B_DEMO_USER01',:gun,:station,:start,:end,:end,2,'PENDING_PAYMENT',:version)'''),
                        {'gun':gun,'station':station,'start':base_start,'end':base_end,'version':version}).scalar_one()
                    base_order={'order_id':boid,'gun_id':gun}
                    add_sample(s,base_order,base_start,D('1000'),'START');add_sample(s,base_order,base_end,D('1002'),'END')
                    price_completed(s,boid);bprice=price_order(s,order_id=boid)
                    s.execute(text("UPDATE dbo.UserWallet SET balance=balance+:amount WHERE user_id='B_DEMO_USER01' AND balance<:amount"),{'amount':bprice.payable_amount})
                    record_payment(s,order_id=boid,pay_channel='BALANCE',transaction_no='SUP-BASE-'+uuid4().hex,pay_amount=bprice.payable_amount)
                    later=s.execute(text('''INSERT dbo.SettlementStatement(station_id,period_month,platform_rate,status,assigned_account_id,created_by)
                        OUTPUT inserted.settlement_id VALUES(:station,:month,.8,0,:staff,:staff)'''),
                        {'station':station,'month':later_month.strftime('%Y%m'),'staff':accounts['demo_settlement_r03']}).scalar_one()
                    s.execute(text('''INSERT dbo.SettlementDetail(settlement_id,order_id,ended_at_snapshot,settled_at_snapshot,energy_snapshot,
                        electricity_base,service_base,minimum_adjustment,settlement_source,refund_state_snapshot,eligibility_checked_at)
                        SELECT :target,order_id,ended_at,settled_at,energy_kwh,electricity_base,service_base,minimum_adjustment,
                        settlement_source,refund_state_snapshot,eligibility_checked_at FROM dbo.v_OrderSettlementSource WHERE order_id=:order'''),{'target':later,'order':boid})
                    s.commit();return oid,sid,target,pay.payment_id,later
                def proposal(oid,sid):
                    view=call('GET','/settlement-supplements/preview',params={'settlement_id':sid,'order_id':oid})
                    assert view['can_register'],view
                    return {'original_settlement_id':sid,'order_id':oid,'basis_hash':view['basis_hash'],'evidence':'原订单收款凭证、原月结算确认单及费用逐项核对一致','request_id':str(uuid4())}
                def context(key,who=service):return call('GET','/settlement-supplements/'+key,who)
                def decision(key,state='APPROVED'):
                    view=context(key,admin)
                    return {'supplement_id':key,'context_hash':view['context_hash'],'decision':state,'evidence':'运营商双方确认补结凭据','opinion':'原账单冻结费率核对一致，按核定收益办理','request_id':str(uuid4())}
                def apply_body(key,target):
                    assert not context(key)['issues'],context(key)['issues']
                    view=call('GET',f'/settlement-supplements/{key}/application',params={'target_id':target})
                    return {'supplement_id':key,'target_settlement_id':target,'preview_hash':view['preview_hash'],'request_id':str(uuid4())}
                oid,sid,target,pid,later=scenario()
                if browser:
                    from rollback_browser import serve
                    browser_app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
                    print(f'BROWSER fresh late order /service/settlement-late-orders/{sid}/{oid}',flush=True)
                    serve(browser_app,'settlement-supplement')
                    s.close()
                    return
                body=proposal(oid,sid)
                for role in ('demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01','demo_price_reviewer_r01'):
                    call('POST','/settlement-supplements',h(role),403,json=body)
                call('POST','/settlement-supplements',{},401,json=body)
                call('POST','/settlement-supplements',status=422,json={**body,'evidence':' '})
                call('POST','/settlement-supplements',status=409,json={**body,'basis_hash':'0'*64})
                with patch('evplatform.web.settlement_supplement_routes.log_operation',side_effect=RuntimeError('audit failure')):
                    call('POST','/settlement-supplements',status=500,json=body)
                assert c.execute(text('SELECT COUNT(*) FROM dbo.SettlementSupplement WHERE order_id=:id'),{'id':oid}).scalar_one()==0
                key=call('POST','/settlement-supplements',json=body)['supplement_id']
                assert call('POST','/settlement-supplements',json=body)['is_idempotent']
                call('POST','/settlement-supplements',status=409,json={**body,'request_id':str(uuid4())})
                call('GET',f'/settlement-supplements/{key}/application',status=409,params={'target_id':target})
                if revisions:
                    original_key=key
                    def back(key):return {'context_hash':context(key,admin)['context_hash'],'reason':'请补充到账凭据编号及双方核验记录','request_id':str(uuid4())}
                    def corrected(key):
                        value=context(key);assert value['resubmission']['can_submit'],value
                        return {'original_settlement_id':sid,'order_id':oid,'context_hash':value['context_hash'],
                            'basis_hash':value['resubmission']['basis_hash'],'evidence':'已补充独立到账凭据及双方核验结果，本次材料完整','request_id':str(uuid4())}
                    ret=back(key)
                    call('POST',f'/settlement-supplements/{key}/return',service,403,json=ret)
                    call('POST',f'/settlement-supplements/{key}/return',admin,422,json={**ret,'reason':' '})
                    call('POST',f'/settlement-supplements/{key}/return',admin,409,json={**ret,'context_hash':'0'*64})
                    with patch('evplatform.web.settlement_supplement_routes.log_operation',side_effect=RuntimeError('audit failure')):
                        call('POST',f'/settlement-supplements/{key}/return',admin,500,json=ret)
                    assert context(key)['record']['status']=='PENDING'
                    call('POST',f'/settlement-supplements/{key}/return',admin,json=ret)
                    assert call('POST',f'/settlement-supplements/{key}/return',admin,json=ret)['is_idempotent']
                    assert context(key)['record']['status']=='RETURNED' and context(key)['record']['reviewed_at'] is None
                    call('POST','/settlement-supplements',status=409,json={**body,'request_id':str(uuid4())})
                    sub=corrected(key)
                    call('POST',f'/settlement-supplements/{key}/resubmit',admin,403,json=sub)
                    call('POST',f'/settlement-supplements/{key}/resubmit',status=422,json={**sub,'evidence':' '})
                    call('POST',f'/settlement-supplements/{key}/resubmit',status=409,json={**sub,'basis_hash':'0'*64})
                    with patch('evplatform.web.settlement_supplement_routes.log_operation',side_effect=RuntimeError('audit failure')):
                        call('POST',f'/settlement-supplements/{key}/resubmit',status=500,json=sub)
                    assert context(key)['successor_id'] is None
                    key=call('POST',f'/settlement-supplements/{original_key}/resubmit',json=sub)['supplement_id']
                    assert call('POST',f'/settlement-supplements/{original_key}/resubmit',json=sub)['is_idempotent']
                    call('POST',f'/settlement-supplements/{original_key}/resubmit',status=409,json={**sub,'request_id':str(uuid4())})
                    second=context(key)['record'];assert second['status']=='PENDING' and second['submission_number']==2
                    assert second['review_case_id']==context(original_key)['record']['review_case_id']
                    call('POST','/settlement-supplements/decision',admin,json=decision(key))
                    frozen=context(key)['record'];cached_apply=apply_body(key,target)
                    ret=back(key);call('POST',f'/settlement-supplements/{key}/return',admin,json=ret)
                    returned=context(key)['record']
                    assert all(returned[field]==frozen[field] for field in ('source_snapshot','reviewed_by','reviewed_at','review_evidence','review_opinion'))
                    call('POST','/settlement-supplements/apply',status=409,json=cached_apply)
                    second_key=key;key=call('POST',f'/settlement-supplements/{key}/resubmit',json=corrected(key))['supplement_id']
                    third=context(key);assert third['record']['submission_number']==3 and third['record']['status']=='PENDING'
                    assert third['record']['reviewed_at'] is None and third['record']['previous_supplement_id'].lower()==second_key
                    assert sum(event['title']=='退回补正' for event in third['history'])==2
                    assert sum(event['title']=='提交审核' for event in third['history'])==3
                    active=call('GET','/settlement-supplements')['items'];assert any(item['supplement_id'].lower()==key for item in active)
                    assert not any(item['supplement_id'].lower() in (original_key,second_key) for item in active)
                    assert c.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':target}).scalar_one()==0
                    print('PASS pending/approved returns, immutable prior materials/review, twice-resubmitted same case, no old approval reuse, current-only list, roles/validation/idempotency/audit rollback')
                choice=decision(key)
                call('POST','/settlement-supplements/decision',service,403,json=choice)
                with engine.connect() as blocker:
                    held=blocker.execute(text("DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=:resource,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=0; SELECT @r"),{'resource':'supplement-record:'+key}).scalar_one()
                    assert held>=0
                    call('POST','/settlement-supplements/decision',admin,409,json=choice)
                    blocker.rollback()
                call('POST','/settlement-supplements/decision',admin,json=choice)
                assert call('POST','/settlement-supplements/decision',admin,json=choice)['is_idempotent']
                assert c.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':target}).scalar_one()==0
                c.execute(text('UPDATE dbo.PaymentRecord SET pay_amount=pay_amount+.01 WHERE payment_id=:id'),{'id':pid})
                assert context(key)['issues'] and not context(key)['can_prepare_apply']
                call('GET',f'/settlement-supplements/{key}/application',status=409,params={'target_id':target})
                c.execute(text('UPDATE dbo.PaymentRecord SET pay_amount=pay_amount-.01 WHERE payment_id=:id'),{'id':pid})
                call('GET',f'/settlement-supplements/{key}/application',status=409,params={'target_id':sid})
                c.execute(text('UPDATE dbo.SettlementStatement SET assigned_account_id=:actor WHERE settlement_id=:id'),{'actor':accounts['demo_admin_r01'],'id':target})
                call('GET',f'/settlement-supplements/{key}/application',status=404,params={'target_id':target})
                c.execute(text('UPDATE dbo.SettlementStatement SET assigned_account_id=:actor WHERE settlement_id=:id'),{'actor':accounts['demo_settlement_r03'],'id':target})
                value=apply_body(key,target)
                call('POST','/settlement-supplements/apply',status=409,json={**value,'preview_hash':'0'*64})
                with patch('evplatform.web.settlement_supplement_routes.log_operation',side_effect=RuntimeError('audit failure')):
                    call('POST','/settlement-supplements/apply',status=500,json=value)
                assert context(key)['record']['status']=='APPROVED'
                assert c.execute(text('SELECT COUNT(*) FROM dbo.SettlementDetail WHERE order_id=:id'),{'id':oid}).scalar_one()==0
                result=call('POST','/settlement-supplements/apply',json=value)
                assert call('POST','/settlement-supplements/apply',json=value)['is_idempotent']
                call('POST','/settlement-supplements/apply',status=409,json={**value,'request_id':str(uuid4())})
                assert result['payable_amount']=='17.80',result
                ledger=c.execute(text('SELECT * FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':target}).mappings().one()
                assert ledger['payable_amount']==D('17.80') and ledger['supplement_amount']==D('17.80') and ledger['gross_amount']==0
                assert c.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':sid}).scalar_one()==0
                assert context(key)['record']['status']=='APPLIED'
                if revisions:
                    call('POST',f'/settlement-supplements/{key}/return',admin,409,json=back(key))
                call('GET',f'/settlement-late-orders/{sid}/{oid}',status=404)
                # Use the actual authorized refund API, including order-specific
                # assignment and platform-wallet execution; no external callback is faked.
                call('POST','/admin/service-assignments',admin,json={'case_type':'REFUND','order_id':oid,'account_id':accounts['demo_settlement_r03'],'start':(now-timedelta(minutes=1)).isoformat()})
                rid=call('POST',f'/orders/{oid}/refunds',json={'payment_id':pid,'amount':'1','reason':'临时验收补结后的平台钱包退款','request_id':str(uuid4())})['refund_id']
                call('POST',f'/refunds/{rid}/execute')
                refund=call('GET',f'/settlement-refunds/{rid}')
                assert refund['income']=='17.80',refund
                assert refund['summary']['settlement_id']==str(target)
                call('POST',f'/settlement-refunds/{rid}/adjustments',status=409,json={'amount':'18.00','assessment':'回滚边界反例：不允许超过原收益','context_hash':refund['context_hash'],'request_id':str(uuid4())})
                reg=call('POST',f'/settlement-refunds/{rid}/adjustments',json={'amount':'.80','assessment':'退还服务费1元，双方核定运营商承担0.80元','context_hash':refund['context_hash'],'request_id':str(uuid4())})
                fresh=call('GET',f'/settlement-refunds/{rid}',admin)
                call('POST',f"/settlement-refund-adjustments/{reg['difference_id']}/decision",admin,json={'decision':'APPROVED','evidence':'双方退款承担确认依据','opinion':'按原分成比例核定承担额','context_hash':fresh['context_hash']})
                confirm=call('GET',f'/settlements/{target}/confirmation',admin)
                assert confirm['can_confirm'] and not confirm['blockers'],confirm['blockers']
                assert confirm['summary']['payable_amount']=='17.00'
                call('POST',f'/settlements/{target}/confirmation',admin,json={'review_hash':confirm['review_hash'],'evidence':'双方确认含补结及退款调整的账单','request_id':str(uuid4())})
                invoice=call('GET',f'/settlement-invoices/{target}')
                assert invoice['invoice_balance']=='17.00' and invoice['can_register_blue']
                call('POST',f'/settlement-invoices/{target}/blue',json={'context_hash':invoice['context_hash'],'request_id':str(uuid4()),'evidence':'隔离回滚验收票面及双方核验记录',
                    'invoice_no':'SUP-'+uuid4().hex,'invoice_title':'青禾充电运营平台','tax_number':'91110108000000001X','amount':'17.00','issued_at':invoice['server_time'],'verified':True})
                assert call('GET',f'/settlement-invoices/{target}')['invoice_balance']=='0.00'
                rid2=call('POST',f'/orders/{oid}/refunds',json={'payment_id':pid,'amount':'.50','reason':'锁定后另退服务费0.50元','request_id':str(uuid4())})['refund_id']
                call('POST',f'/refunds/{rid2}/execute')
                carry=call('GET',f'/settlement-carryovers/refunds/{rid2}')
                assert carry['origin']['settlement_id']==str(target) and carry['income']=='17.80' and carry['can_register'],carry
                cid=call('POST',f'/settlement-carryovers/refunds/{rid2}',json={'amount':'.40','evidence':'第二次退费双方核定承担0.40元','target_settlement_id':later,'context_hash':carry['context_hash'],'request_id':str(uuid4())})['carryover_id']
                review=call('GET',f'/settlement-carryovers/refunds/{rid2}',admin)
                call('POST',f'/settlement-carryovers/{cid}/decision',admin,json={'decision':'APPROVED','evidence':'双方核定原单及第二次退款承担依据','opinion':'同意在后期账单扣回0.40元','context_hash':review['context_hash']})
                before_apply=c.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':later}).scalar_one()
                execute=call('GET',f'/settlement-carryovers/refunds/{rid2}')
                call('POST',f'/settlement-carryovers/{cid}/apply',json={'target_settlement_id':later,'context_hash':execute['context_hash'],'request_id':str(uuid4())})
                assert c.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':later}).scalar_one()==before_apply-D('.40')
                assert call('GET',f'/settlement-invoices/{target}')['summary']['payable_amount']=='17.00'
                print('PASS late supplement -> real wallet refund -> original-rate capped deduction -> final confirmation -> exact invoice balance -> post-lock refund collected from later bill')
            s.close()
        finally:
            if tx.is_active:tx.rollback()
            assert assert_original_rows(c,before)=={}
            assert [dict(r) for r in c.execute(text('SELECT * FROM dbo.v_SettlementLedger ORDER BY settlement_id')).mappings().all()]==old_ledger
            print('PASS original rows and ledger checked by the final rollback handler')
        assert assert_original_rows(c,before)=={}
        rows=[dict(r) for r in c.execute(text('SELECT * FROM dbo.v_SettlementLedger ORDER BY settlement_id')).mappings().all()]
        assert rows==old_ledger
        print('PASS all original rows, ledger amounts, grants and installed schema unchanged after complete rollback')
    engine.dispose()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--installed',action='store_true',help='Use deployed structure (default)');parser.add_argument('--browser',action='store_true');parser.add_argument('--revisions',action='store_true');args=parser.parse_args();run(args.browser,args.revisions)
