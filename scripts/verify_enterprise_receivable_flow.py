"""New bills only: generation, confirmation, split receipts and atomic B writeback.

Every fixture and business write is rolled back; no existing row is modified.
"""
import os
from datetime import datetime, timedelta, date
from decimal import Decimal as D
from unittest.mock import patch
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows, assert_original_rows


def make_orders(c, source, month):
    """Create only two fresh, priced acceptance orders using the verified 5/6 tariff."""
    rates = c.execute(text("SELECT r.electricity_price,r.service_price,v.minimum_amount FROM dbo.OrderFeeDetail f JOIN dbo.BillingRule r ON r.billing_rule_id=f.billing_rule_id JOIN dbo.BillingRuleVersion v ON v.rule_version_id=r.rule_version_id WHERE f.order_id=:id"), {"id": source["order_id"]}).all()
    assert len(rates)==1 and tuple(rates[0])==(D(2),D(1),D(5)), "Fixture tariff changed; no guessed repricing"
    quota = c.execute(text('SELECT enterprise_quota_id FROM dbo.EnterpriseQuota WHERE fleet_member_id=:m AND quota_month=:date'),
        {'m': source['fleet_member_id'], 'date': date(int(month[:4]),int(month[4:]),1)}).scalar_one_or_none()
    if not quota:
        quota = 'Q'+uuid4().hex[:19]
        c.execute(text('INSERT dbo.EnterpriseQuota(enterprise_quota_id,fleet_member_id,quota_month,quota_amount) VALUES(:id,:m,:date,1000)'),
            {'id': quota, 'm': source['fleet_member_id'], 'date': date(int(month[:4]),int(month[4:]),1)})
    ids = []
    for index, energy in enumerate((D(1), D(2))):
        begin = datetime(int(month[:4]),int(month[4:]),15,9+index*2)
        end = begin+timedelta(hours=1)
        key = c.execute(text('''INSERT dbo.ChargingOrder(order_type,user_id,gun_id,binding_id,enterprise_quota_id,start_time,end_time,
            energy_kwh,status,gross_amount,minimum_adjustment,discount_amount,paid_amount,refund_amount,opening_station_id,
            startup_rule_version_id,priced_at,device_released_at)
            OUTPUT inserted.order_id SELECT order_type,user_id,gun_id,binding_id,:quota,:start,:end,:energy,'PENDING_PAYMENT',
            :gross,:minimum,0,0,0,opening_station_id,startup_rule_version_id,:priced,:priced FROM dbo.ChargingOrder WHERE order_id=:old'''),
            {'quota': quota,'start': begin,'end':end,'energy':energy,'gross':max(D(5),energy*3), 'minimum':max(D(0),D(5)-energy*3),'priced':end+timedelta(seconds=5),'old':source['order_id']}).scalar_one()
        c.execute(text('''INSERT dbo.OrderFeeDetail(order_id,billing_rule_id,segment_start,segment_end,segment_energy_kwh,free_service_fee)
            SELECT :new,billing_rule_id,:start,:end,:energy,0 FROM dbo.OrderFeeDetail WHERE order_id=:old'''),
            {'new':key,'start':begin,'end':end,'energy':energy,'old':source['order_id']})
        ids.append(key)
    return ids


def run():
    os.environ['EV_ENTERPRISE_BILL_ASSIGNMENTS_ENABLED'] = '1'
    os.environ['EV_ENTERPRISE_MONTHLY_GENERATION_ENABLED'] = '1'
    engine = create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'
        before = original_rows(c)
        accounts = dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('B_DEMO_ENT01','B_DEMO_USER01','demo_admin_r01','demo_engineer_r02','demo_settlement_r03')")).all())
        enterprise = c.execute(text('SELECT enterprise_id FROM dbo.EnterpriseProfile WHERE account_id=:id'), {'id': accounts['B_DEMO_ENT01']}).scalar_one()
        source = c.execute(text('''SELECT TOP(1) o.order_id,b.fleet_member_id FROM dbo.ChargingOrder o
            JOIN dbo.EnterpriseCardBinding b ON b.binding_id=o.binding_id JOIN dbo.EnterpriseCard card ON card.enterprise_card_id=b.enterprise_card_id
            WHERE card.enterprise_id=:e AND o.order_type='ENTERPRISE' AND o.startup_rule_version_id=920260103 ORDER BY o.order_id'''), {'e': enterprise}).mappings().one()
        # Existing data is never cleared to make a test pass.
        month = next((m for m in ('202609','202608','202607','202606') if not c.execute(text('''SELECT 1 FROM dbo.EnterpriseSettlement WHERE enterprise_id=:e AND billing_period_start=:start
            UNION ALL SELECT 1 FROM dbo.ServiceCaseAssignment WHERE case_type='ENTERPRISE_BILL' AND case_id=:case
            UNION ALL SELECT 1 FROM dbo.ChargingOrder o JOIN dbo.EnterpriseCardBinding b ON b.binding_id=o.binding_id
            JOIN dbo.EnterpriseCard card ON card.enterprise_card_id=b.enterprise_card_id WHERE card.enterprise_id=:e AND o.end_time>=:start AND o.end_time<:end'''),
            {'e': enterprise, 'start': date(int(m[:4]),int(m[4:]),1), 'end': date(int(m[:4]),int(m[4:])+1,1), 'case': enterprise+'|'+m}).first()), None)
        assert month, 'No empty isolated historical month; existing data will not be changed'
        now = c.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
        c.rollback()
        tx = c.begin()
        try:
            ids = make_orders(c, source, month)
            app = create_app(session_factory=lambda: Session(bind=c, join_transaction_mode='create_savepoint'))
            with TestClient(app, raise_server_exceptions=False) as client:
                def h(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
                admin, staff, own = h('demo_admin_r01'),h('demo_settlement_r03'),h('B_DEMO_ENT01')
                root = '/api/service/enterprise-monthly-preview'
                query = {'enterprise_id':enterprise,'period_month':month}
                def call(method,path,headers,expected=200,**kw):
                    r = getattr(client,method)(path,headers=headers,**kw)
                    assert r.status_code==expected,(path,r.status_code,r.text)
                    return r.json() if expected!=500 else None
                call('get',root+'/generation-check',staff,404,params=query)
                assignment = call('post','/api/admin/enterprise-bill-assignments',admin,json={**query,'account_id':str(accounts['demo_settlement_r03']),
                    'start':(now-timedelta(minutes=1)).isoformat(),'end':None,'request_id':str(uuid4())})
                def check():return call('get',root+'/generation-check',staff,params=query)
                initial = check()
                assert initial['can_generate'] and initial['total_amount']=='11.00' and initial['order_count']==2,initial
                body={**query,'preview_hash':initial['preview_hash'],'request_id':str(uuid4())}
                def generate(expected=200,**changes):return call('post',root+'/generate',staff,expected,json={**body,**changes})
                for role in ('demo_admin_r01','demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01'):
                    call('get',root+'/generation-check',h(role),403,params=query)
                    call('post',root+'/generate',h(role),403,json=body)
                call('post',root+'/generate',{},401,json=body)
                call('get',root+'/generation-check',staff,404,params={**query,'enterprise_id':'UNKNOWN'})
                # Nested test commits are savepoints; unlike a real commit they
                # retain assignment's transaction app lock. Release only this
                # fixture lock before the independent connection contention test.
                resource='enterprise-bill-case:'+enterprise+'|'+month
                c.execute(text("EXEC sys.sp_releaseapplock @Resource=:resource,@LockOwner='Transaction'"),{'resource':resource})
                with engine.connect() as other:
                    acquired=other.execute(text("DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=:resource,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=0; SELECT @r"),{'resource':resource}).scalar_one()
                    assert acquired>=0
                    generate(409)
                    other.rollback()
                # Time-contiguous fee segments are stricter than amount-only preview.
                c.execute(text('UPDATE dbo.OrderFeeDetail SET segment_end=DATEADD(second,-1,segment_end) WHERE order_id=:id'),{'id':ids[0]})
                assert not check()['can_generate']
                generate(409)
                c.execute(text('UPDATE dbo.OrderFeeDetail SET segment_end=DATEADD(second,1,segment_end) WHERE order_id=:id'),{'id':ids[0]})
                c.execute(text('UPDATE dbo.ChargingOrder SET priced_at=DATEADD(second,1,priced_at) WHERE order_id=:id'),{'id':ids[0]})
                generate(409)  # valid facts changed after preview
                c.execute(text('UPDATE dbo.ChargingOrder SET priced_at=DATEADD(second,-1,priced_at) WHERE order_id=:id'),{'id':ids[0]})
                with patch('evplatform.web.enterprise_monthly_generation_routes.log_operation',side_effect=RuntimeError('acceptance audit failure')):
                    generate(500)
                assert not c.execute(text('SELECT 1 FROM dbo.EnterpriseSettlement WHERE enterprise_id=:e AND billing_period_start=:m'),{'e':enterprise,'m':date(int(month[:4]),int(month[4:]),1)}).first()
                saved=generate();bill=saved['enterprise_settlement_id']
                assert generate()['is_idempotent']
                generate(409,request_id=str(uuid4()))
                assert not check()['can_generate'] and check()['existing_bill']['enterprise_settlement_id']==bill
                def state():
                    return c.execute(text('SELECT status,paid_amount,settled_at FROM dbo.ChargingOrder WHERE order_id IN (:a,:b) ORDER BY order_id'),{'a':ids[0],'b':ids[1]}).all()
                assert all(r.status=='PENDING_PAYMENT' and r.paid_amount==0 and r.settled_at is None for r in state())
                billpath='/api/enterprise/monthly-bills/'+bill
                details=call('get',billpath,own)
                assert details['consistent'] and details['settlement_flow']=='RECEIVABLE'
                call('get',billpath,staff,403)
                c.execute(text('UPDATE dbo.ChargingOrder SET gross_amount=gross_amount+1 WHERE order_id=:id'),{'id':ids[0]})
                call('post',billpath+'/confirm',own,409)
                c.execute(text('UPDATE dbo.ChargingOrder SET gross_amount=gross_amount-1 WHERE order_id=:id'),{'id':ids[0]})
                call('post',billpath+'/confirm',own)
                call('post',billpath+'/confirm',own)
                def declare(amount):
                    return call('post',billpath+'/payments',own,json={'request_id':str(uuid4()),'payer_name':'企业月结回滚验收',
                        'payment_amount':amount,'payment_date':now.date().isoformat(),'payment_reference':'ROLLBACK-'+uuid4().hex,
                        'bill_amount_snapshot':'11.00'})['submission_id']
                first,second=declare('4.00'),declare('7.00')
                def match(sid,amount):
                    return {'request_id':str(uuid4()),'decision':'MATCHED','opinion':'独立测试账期回滚验收凭据，不代表真实银行转账',
                        'received_amount':amount,'received_date':now.date().isoformat(),'receiving_account_code':'CNY_MAIN','bank_transaction_no':'ROLLBACK-'+uuid4().hex}
                first_body,second_body=match(first,'4.00'),match(second,'7.00')
                reviewroot='/api/admin/enterprise-payment-submissions/'
                part=call('post',reviewroot+first+'/review',admin,json=first_body)
                assert part['settled_order_count']==0 and all(r.status=='PENDING_PAYMENT' for r in state())
                assert call('get',billpath+'/payments',own)['remaining_amount']=='7.00'
                os.environ['EV_ENTERPRISE_MONTHLY_GENERATION_ENABLED']='0'
                call('post',reviewroot+second+'/review',admin,503,json=second_body)
                os.environ['EV_ENTERPRISE_MONTHLY_GENERATION_ENABLED']='1'
                with patch('evplatform.web.enterprise_payment_routes.finish',side_effect=RuntimeError('acceptance final audit failure')):
                    call('post',reviewroot+second+'/review',admin,500,json=second_body)
                assert all(r.status=='PENDING_PAYMENT' and r.paid_amount==0 for r in state())
                assert c.execute(text('SELECT paid_at FROM dbo.EnterpriseSettlement WHERE enterprise_settlement_id=:id'),{'id':bill}).scalar_one() is None
                assert not c.execute(text('SELECT 1 FROM dbo.EnterprisePaymentReview WHERE submission_id=:id'),{'id':second}).first()
                complete=call('post',reviewroot+second+'/review',admin,json=second_body)
                assert complete['settled_order_count']==2
                assert call('post',reviewroot+second+'/review',admin,json=second_body)['is_idempotent']
                paid=c.execute(text('SELECT paid_at FROM dbo.EnterpriseSettlement WHERE enterprise_settlement_id=:id'),{'id':bill}).scalar_one()
                assert [r.paid_amount for r in state()]==[D('5.00'),D('6.00')]
                assert all(r.status=='PAID' and r.settled_at==paid for r in state())
                assert c.execute(text("SELECT COUNT(*) FROM dbo.OperationLog WHERE object_id=:id AND action_code='WEB_ENTERPRISE_BILL_SETTLE'"),{'id':bill}).scalar_one()==1
                assert c.execute(text('SELECT COUNT(*) FROM dbo.PaymentRecord WHERE order_id IN (:a,:b)'),{'a':ids[0],'b':ids[1]}).scalar_one()==0
                assert call('get',billpath,own)['consistent']
                print('PASS five roles/assigned scope, fee gap, stale preview, duplicate bill/request, lock contention and generation audit rollback')
                print('PASS generation leaves orders unpaid; enterprise confirmation; split 4+7 receipts; only full receipt writes B 5+6 with identical settled_at')
                print('PASS final audit failure rolls back receipt, B states and bill paid_at together; exact retry once; no duplicate personal payment records')
        finally:
            if tx.is_active:tx.rollback()
        assert assert_original_rows(c,before,allowed_extra=('EnterpriseQuota','EnterpriseSettlement','EnterpriseSettlementDetail','EnterprisePaymentSubmission','EnterprisePaymentReview'))=={}
        print('PASS full rollback: original rows, old bills, permissions and schema unchanged')
    engine.dispose()


if __name__=='__main__':run()
