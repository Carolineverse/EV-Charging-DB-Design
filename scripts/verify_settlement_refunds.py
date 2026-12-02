"""Refund settlement workflow acceptance. Every financial/test write rolls back."""
import os
from datetime import datetime,timedelta
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.billing import price_order
from evplatform.device_service import price_completed
from evplatform.payments import record_payment,request_refund,complete_refund
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows,assert_original_rows
from verify_v4_pricing import fixture
from apply_settlement_supplements import canonical,refund_guard_body


def run():
    os.environ.update(EV_SETTLEMENT_GENERATION_ENABLED='1',EV_SETTLEMENT_DIFFERENCES_ENABLED='1',EV_SETTLEMENT_CONFIRMATION_ENABLED='1',EV_SETTLEMENT_REFUNDS_ENABLED='1')
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        sql=(Path(__file__).resolve().parents[1]/'04_SQL脚本与数据库实施/sql/routines/d_flows.sql').read_text(encoding='utf-8')
        for name in ('usp_RegisterDifference','usp_CloseDifference','usp_CheckSettlementRefundAmount','usp_LockSettlementRefundOrder'):
            actual=c.execute(text('SELECT OBJECT_DEFINITION(OBJECT_ID(:name))'),{'name':'dbo.'+name}).scalar_one()
            expected='CREATE PROCEDURE dbo.'+name+sql.split('CREATE PROCEDURE dbo.'+name,1)[1].split('\nGO',1)[0]
            if name=='usp_CheckSettlementRefundAmount' and c.execute(text("SELECT OBJECT_ID('dbo.v_SettlementOrderIncome','V')")).scalar_one() is not None:
                expected=refund_guard_body(expected)
            assert canonical(actual)==canonical(expected),'Installed procedure differs: '+name
        before=original_rows(c)
        accounts=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03','demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01')")).all())
        c.rollback();tx=c.begin()
        try:
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            with TestClient(app,raise_server_exceptions=False) as client:
                def h(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
                admin,service=h('demo_admin_r01'),h('demo_settlement_r03')
                def call(method,url,who,**kw):
                    response=client.request(method,url,headers=who,**kw)
                    assert response.status_code==200,f'{url}: {response.status_code} {response.text}'
                    return response.json()
                def ctx(rid,who=None):return call('GET',f'/api/settlement-refunds/{rid}',who or service)
                def new_bill(coupon=False):
                    with Session(bind=c,join_transaction_mode='create_savepoint') as s:
                        oid=fixture(s,start=datetime(2026,11,1,10),free=0,minimum='5' if coupon else '0')
                        station=s.execute(text('SELECT opening_station_id FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':oid}).scalar_one()
                        if coupon:
                            s.execute(text('''UPDATE r SET electricity_price=.2,service_price=.1 FROM dbo.BillingRule r
                                JOIN dbo.BillingRuleVersion v ON v.rule_version_id=r.rule_version_id WHERE v.station_id=:st'''),{'st':station})
                        price_completed(s,oid)
                        if coupon:
                            # Reprice only this new, uncommitted fixture with the
                            # approved B discount interface, never old orders.
                            s.execute(text('UPDATE dbo.ChargingOrder SET priced_at=NULL,gross_amount=0 WHERE order_id=:id'),{'id':oid})
                        priced=price_order(s,order_id=oid,discount_amount=D('3') if coupon else D('0'))
                        payment=record_payment(s,order_id=oid,pay_channel='OTHER',transaction_no='ROLLBACK-RF-'+uuid4().hex,pay_amount=priced.payable_amount)
                        now=s.execute(text('SELECT SYSDATETIME()')).scalar_one()
                        s.execute(text("INSERT dbo.OperatorSettlementRate(station_id,platform_rate,effective_from,status) VALUES(:st,.2,'20260101','ACTIVE')"),{'st':station});s.commit()
                    query={'station_id':station,'period_month':'202611'}
                    call('POST','/api/admin/settlement-assignments',admin,json={**query,'account_id':accounts['demo_settlement_r03'],'start':(now-timedelta(minutes=1)).isoformat()})
                    preview=call('GET','/api/settlement-generation/preview',service,params=query)
                    generated=call('POST','/api/settlement-generation/generate',service,json={**query,'preview_hash':preview['preview_hash'],'request_id':str(uuid4())})
                    return int(generated['settlement_id']),oid,payment.payment_id
                def refund(pid,amount,success=True):
                    with Session(bind=c,join_transaction_mode='create_savepoint') as s:
                        s.begin();r=request_refund(s,payment_id=pid,refund_no='ROLLBACK-RF-'+uuid4().hex,refund_amount=D(amount),reason='独立退款核定验收')
                        if success:complete_refund(s,refund_id=r.refund_id,final_status='SUCCESS')
                        s.commit();return r.refund_id
                def registration(rid,amount):return {'amount':amount,'assessment':'双方核定单：依原费用及承担约定核定，非按退款金额自动分摊','context_hash':ctx(rid)['context_hash'],'request_id':str(uuid4())}
                def register(rid,amount):return call('POST',f'/api/settlement-refunds/{rid}/adjustments',service,json=registration(rid,amount))['difference_id']
                def review(rid,did,approve=True,body=None):
                    body=body or {'decision':'APPROVED' if approve else 'REJECTED','evidence':'运营商已确认的验收核对单','opinion':'按核定承担额办理','context_hash':ctx(rid,admin)['context_hash']}
                    return call('POST',f'/api/settlement-refund-adjustments/{did}/decision',admin,json=body)
                def payable(sid):return c.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':sid}).scalar_one()

                sid,oid,pid=new_bill();base=payable(sid)
                rid=refund(pid,'2');url=f'/api/settlement-refunds/{rid}/adjustments'
                assert ctx(rid)['can_register'] and ctx(rid)['context_hash']==ctx(rid)['context_hash']
                other=next(int(r['account_id']) for r in call('GET','/api/admin/settlement-assignments/options',admin)['staff'] if int(r['account_id'])!=accounts['demo_settlement_r03'])
                assert client.get(f'/api/settlement-refunds/{rid}',headers={'Authorization':'Bearer '+app.state.token_service.create(other)[0]}).status_code==404
                assert client.get('/api/settlement-refunds').status_code==401
                for name in ('demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01'):
                    assert client.get('/api/settlement-refunds',headers=h(name)).status_code==403
                    assert client.post(url,headers=h(name),json=registration(rid,'1.20')).status_code==403
                assert client.post(url,headers=admin,json=registration(rid,'1.20')).status_code==403
                body=registration(rid,'1.20')
                for change in ({'amount':'0'},{'amount':'-1'},{'amount':'1.001'},{'assessment':' '}):
                    assert client.post(url,headers=service,json={**body,**change}).status_code==422
                assert client.post(url,headers=service,json={**body,'context_hash':'0'*64}).status_code==409
                assert client.post(url,headers=service,json={**body,'amount':str(base+D('.01'))}).status_code==409
                with patch('evplatform.web.settlement_refund_routes.log_operation',side_effect=RuntimeError('register audit failure')):
                    assert client.post(url,headers=service,json=body).status_code==500
                assert ctx(rid)['history']==[] and payable(sid)==base
                created=call('POST',url,service,json=body);did=created['difference_id']
                assert call('POST',url,service,json=body)['is_idempotent']
                assert client.post(url,headers=service,json={**body,'request_id':str(uuid4())}).status_code==409
                assert client.post(url,headers=service,json={**body,'amount':'1.21'}).status_code==409
                assert payable(sid)==base
                info=ctx(rid,admin);assert info['history'][-1]['assessment']==body['assessment'] and info['can_review']
                decision={'decision':'APPROVED','evidence':'双方核定书','opinion':'确认承担1.20元','context_hash':info['context_hash']}
                assert client.post(f'/api/settlement-refund-adjustments/{did}/decision',headers=service,json=decision).status_code==403
                with patch('evplatform.web.settlement_refund_routes.log_operation',side_effect=RuntimeError('decision audit failure')):
                    assert client.post(f'/api/settlement-refund-adjustments/{did}/decision',headers=admin,json=decision).status_code==500
                assert payable(sid)==base and ctx(rid)['history'][-1]['status']==0
                review(rid,did,body=decision);assert payable(sid)==base-D('1.20')
                assert review(rid,did,body=decision)['is_idempotent']
                assert client.post(f'/api/settlement-refund-adjustments/{did}/decision',headers=admin,json={**decision,'opinion':'覆盖旧结论'}).status_code==409
                assert not ctx(rid)['can_register']
                print('PASS registration/approval, exact signed amount, scopes/roles, input limits, duplicate requests, preserved evidence and audit failure rollback')

                second=refund(pid,'3');secondid=register(second,'2.20');stale=ctx(second,admin)['context_hash']
                third=refund(pid,'1');thirdid=register(third,'0.60')
                assert client.post(f'/api/settlement-refund-adjustments/{secondid}/decision',headers=admin,json={**decision,'context_hash':stale}).status_code==409
                # Pending assessments reserve the original order's remaining income.
                fourth=refund(pid,'1');limit=D(ctx(fourth)['registration_limit'])
                assert client.post(f'/api/settlement-refunds/{fourth}/adjustments',headers=service,json=registration(fourth,str(limit+D('.01')))).status_code==409
                before_reject=payable(sid);review(third,thirdid,False)
                assert payable(sid)==before_reject and D(ctx(third)['registration_limit'])==limit+D('.60')
                again=register(third,'0.50');assert len(ctx(third)['history'])==2
                review(third,again);review(second,secondid)
                assert payable(sid)==base-D('3.90')
                assert ctx(third)['history'][0]['status']==3 and ctx(third)['history'][1]['status']==2
                print('PASS multiple refunds, pending reservations, rejection releases capacity, new assessment preserves rejected history and stale facts rejected')

                # V4's actual coupon example: E2+S1+A2-C3=paid2,
                # operator income4.40. Verified full reversal is NOT capped at paid2.
                coupon,coid,cpid=new_bill(True);crid=refund(cpid,'2')
                assert payable(coupon)==D('4.40') and ctx(crid)['refund']['refund_amount']=='2.00'
                cdid=register(crid,'4.40');review(crid,cdid)
                assert payable(coupon)==0
                terminal=call('GET',f'/api/settlements/{coupon}/confirmation',admin)
                assert terminal['can_confirm'],terminal['blockers']
                result=call('POST',f'/api/settlements/{coupon}/confirmation',admin,json={'evidence':'本笔退款扣回完毕，双方核对','review_hash':terminal['review_hash'],'request_id':str(uuid4())})
                assert result['status']==2
                print('PASS original V4 coupon example: refund2/operator recovery4.40, then zero-payable final confirmation succeeds')

                locked,loid,lpid=new_bill();p=call('GET',f'/api/settlements/{locked}/confirmation',admin)
                call('POST',f'/api/settlements/{locked}/confirmation',admin,json={'evidence':'独立锁账验收','review_hash':p['review_hash'],'request_id':str(uuid4())})
                lrid=refund(lpid,'1');assert not ctx(lrid)['can_register']
                assert client.post(f'/api/settlement-refunds/{lrid}/adjustments',headers=service,json=registration(lrid,'0.50')).status_code==409
                another,aoid,apid=new_bill();processing=refund(apid,'1',False)
                assert not ctx(processing)['can_register']
                assert client.post(f'/api/settlement-refunds/{processing}/adjustments',headers=service,json=registration(processing,'0.50')).status_code==409
                srid=refund(apid,'1');self_id=register(srid,'0.50')
                c.execute(text('UPDATE dbo.ReconciliationDifference SET created_by=:actor WHERE difference_id=:id'),{'actor':accounts['demo_admin_r01'],'id':self_id})
                assert client.post(f'/api/settlement-refund-adjustments/{self_id}/decision',headers=admin,json={**decision,'context_hash':ctx(srid,admin)['context_hash']}).status_code==403
                with patch.dict(os.environ,{'EV_SETTLEMENT_REFUNDS_ENABLED':'0'}):
                    assert client.post(f'/api/settlement-refunds/{fourth}/adjustments',headers=service,json=registration(fourth,'0.50')).status_code==503
                    assert not ctx(fourth)['can_register']
                for state in ('ALL','UNRESOLVED','PENDING','HANDLED'):
                    assert call('GET','/api/settlement-refunds',admin,params={'state':state})['total']>=0
                assert client.get('/api/settlement-refunds',headers=admin,params={'page':0}).status_code==422
                assert client.get('/api/settlement-refunds',headers=admin,params={'state':'BAD'}).status_code==422
                assert call('GET',f'/api/v1/settlement-refunds/{rid}',service)['refund']['refund_id']==str(rid)
                print('PASS locked and processing refunds blocked, self-review denied, feature gate and list/v1 contract')

                bad,boid,bpid=new_bill();brid=refund(bpid,'1');bdid=register(brid,'0.50');before_bad=payable(bad)
                c.execute(text('UPDATE dbo.ChargingOrder SET end_time=DATEADD(second,1,end_time) WHERE order_id=:id'),{'id':boid})
                bad_context=ctx(brid,admin);assert bad_context['issues']
                assert client.post(f'/api/settlement-refund-adjustments/{bdid}/decision',headers=admin,json={**decision,'context_hash':bad_context['context_hash']}).status_code==409
                review(brid,bdid,False);assert payable(bad)==before_bad
                print('PASS changed source blocks approval even with refreshed fingerprint; rejection remains possible and leaves money unchanged')
        finally:
            if tx.is_active:tx.rollback()
        assert assert_original_rows(c,before)=={},'Original data changed or rollback incomplete'
        c.rollback()
        with engine.connect() as holder, engine.connect() as competitor:
            holder.execute(text('EXEC dbo.usp_LockSettlementRefundOrder :id'),{'id':oid})
            result=competitor.execute(text("DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=:resource,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=0; SELECT @r"),{'resource':'D:SettlementRefund:Order:'+str(oid)}).scalar_one()
            assert result<0,'Refund order mutex not shared across connections'
            competitor.rollback();holder.rollback()
        print('PASS independent connection refund mutex; all new refunds/assessments/bills and audits rolled back; original rows in all tables unchanged')
    engine.dispose()

if __name__=='__main__':run()
