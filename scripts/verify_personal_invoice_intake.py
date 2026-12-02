"""Real personal-invoice API acceptance. All fixtures and actions are rolled back."""
import os
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows, assert_original_rows


def run(browser=False):
    os.environ['EV_PERSONAL_INVOICE_INTAKE_ENABLED']='1'
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=original_rows(c)
        accounts=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03','demo_engineer_r02','B_DEMO_ENT01','B_DEMO_USER01')")).all())
        user=c.execute(text('SELECT user_id FROM dbo.UserProfile WHERE account_id=:a'),{'a':accounts['B_DEMO_USER01']}).scalar_one()
        other=c.execute(text("SELECT TOP(1) a.account_id,u.user_id FROM dbo.UserProfile u JOIN dbo.SysAccount a ON a.account_id=u.account_id JOIN dbo.SysRole r ON r.role_id=a.role_id WHERE u.user_id<>:u AND u.status='ACTIVE' AND a.status=1 AND r.role_code='R04' ORDER BY a.account_id"),{'u':user}).mappings().one()
        now=c.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
        base=c.execute(text("SELECT TOP(1) order_id FROM dbo.ChargingOrder WHERE user_id=:u AND order_type='PERSONAL' AND status='PAID' AND paid_amount=2 AND refund_amount=0 AND priced_at IS NOT NULL ORDER BY order_id"),{'u':user}).scalar_one()
        c.rollback();tx=c.begin()
        try:
            def fresh(who=user):
                key=c.execute(text('''INSERT dbo.ChargingOrder(order_type,user_id,gun_id,start_time,end_time,energy_kwh,status,gross_amount,
                    minimum_adjustment,discount_amount,paid_amount,refund_amount,opening_station_id,settled_at,startup_rule_version_id,priced_at,device_released_at)
                    OUTPUT inserted.order_id SELECT 'PERSONAL',:user,gun_id,start_time,end_time,energy_kwh,'PAID',gross_amount,
                    minimum_adjustment,discount_amount,paid_amount,0,opening_station_id,settled_at,startup_rule_version_id,priced_at,device_released_at
                    FROM dbo.ChargingOrder WHERE order_id=:old'''),{'user':who,'old':base}).scalar_one()
                payment=c.execute(text("INSERT dbo.PaymentRecord(order_id,pay_channel,transaction_no,pay_amount,pay_time) OUTPUT inserted.payment_id SELECT order_id,'OTHER',:txn,paid_amount,settled_at FROM dbo.ChargingOrder WHERE order_id=:id"),{'id':key,'txn':'PI-ROLLBACK-'+uuid4().hex}).scalar_one()
                c.execute(text('''INSERT dbo.OrderFeeDetail(order_id,billing_rule_id,segment_start,segment_end,segment_energy_kwh,free_service_fee)
                    SELECT :new,billing_rule_id,segment_start,segment_end,segment_energy_kwh,free_service_fee FROM dbo.OrderFeeDetail WHERE order_id=:old'''),{'new':key,'old':base})
                return key,payment
            def refund(key,payment,state='SUCCESS',amount='1.00'):
                rid=c.execute(text('''INSERT dbo.RefundRecord(payment_id,refund_no,refund_amount,status,reason,refunded_at)
                    OUTPUT inserted.refund_id VALUES(:p,:no,:amount,:state,N'独立回滚验收',:time)'''),{'p':payment,'no':'PI-R-'+uuid4().hex,'amount':amount,'state':state,'time':now-timedelta(seconds=1) if state=='SUCCESS' else None}).scalar_one()
                if state=='SUCCESS':
                    c.execute(text('UPDATE dbo.PaymentRecord SET refund_amount=:amount WHERE payment_id=:id'),{'id':payment,'amount':amount})
                    c.execute(text('UPDATE dbo.ChargingOrder SET refund_amount=:amount WHERE order_id=:id'),{'id':key,'amount':amount})
                return rid
            good,pay=fresh();partial,partial_pay=fresh();refund(partial,partial_pay)
            processing,processing_pay=fresh();refund(processing,processing_pay,'PROCESSING')
            full,full_pay=fresh();refund(full,full_pay,amount='2.00')
            mismatch,mismatch_pay=fresh();c.execute(text('UPDATE dbo.PaymentRecord SET pay_amount=1 WHERE payment_id=:id'),{'id':mismatch_pay})
            audit,audit_pay=fresh();late,late_pay=fresh();foreign,foreign_pay=fresh(other['user_id'])
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            if browser:
                from rollback_browser import serve
                print('BROWSER_FRESH_ORDER',late,flush=True)
                serve(app,'personal-invoice')
                tx.rollback()
                assert assert_original_rows(c,before)=={}
                print('PASS browser actions and incidental login changes fully rolled back; all original rows unchanged',flush=True)
                return
            with TestClient(app,raise_server_exceptions=False) as client:
                def h(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
                own,admin,staff=h('B_DEMO_USER01'),h('demo_admin_r01'),h('demo_settlement_r03')
                def call(method,path,headers,expected=200,**kw):
                    r=getattr(client,method)('/api'+path,headers=headers,**kw)
                    assert r.status_code==expected,(path,r.status_code,r.text)
                    return r.json() if expected!=500 else None
                def order(key):return call('get',f'/personal-invoices/orders/{key}',own)
                def body(key):return {'request_id':str(uuid4()),'order_id':str(key),'eligibility_hash':order(key)['eligibility_hash'],'invoice_title':'回滚验收个人抬头','recipient_email':'acceptance@example.com'}
                assert order(good)['can_apply'] and order(partial)['net_amount']=='1.00'
                assert not order(processing)['can_apply'] and not order(full)['can_apply'] and not order(mismatch)['can_apply']
                call('get',f'/personal-invoices/orders/{foreign}',own,404)
                call('post','/personal-invoices/applications',own,404,json={**body(good),'order_id':foreign})
                for role in ('demo_admin_r01','demo_engineer_r02','demo_settlement_r03','B_DEMO_ENT01'):
                    call('get','/personal-invoices/orders',h(role),403)
                call('get','/personal-invoices/orders',{},401)
                request=body(good)
                with engine.connect() as blocker:
                    resource='personal-invoice-request:WEB_P_INVOICE_APPLY:'+request['request_id']
                    acquired=blocker.execute(text("DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=:resource,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=0; SELECT @r"),{'resource':resource}).scalar_one()
                    assert acquired>=0
                    call('post','/personal-invoices/applications',own,409,json=request)
                    blocker.rollback()
                result=call('post','/personal-invoices/applications',own,json=request);key=result['invoice_application_id']
                assert result['invoice_amount']=='2.00'
                assert call('post','/personal-invoices/applications',own,json=request)['is_idempotent']
                call('post','/personal-invoices/applications',own,409,json={**request,'invoice_title':'不同抬头'})
                call('post','/personal-invoices/applications',own,409,json=body(good))
                for changes in ({'invoice_amount':'0.01'},{'recipient_email':'not-an-email'},{'invoice_title':'  '},{'recipient_email':'a\nb@example.com'}):
                    call('post','/personal-invoices/applications',own,422,json={**body(audit),**changes})
                bad=body(audit)
                with patch('evplatform.web.personal_invoice_routes.log_operation',side_effect=RuntimeError('audit failure')):
                    call('post','/personal-invoices/applications',own,500,json=bad)
                assert not c.execute(text('SELECT 1 FROM dbo.PersonalInvoiceApplication WHERE order_id=:id'),{'id':audit}).first()
                audit_key=call('post','/personal-invoices/applications',own,json=bad)['invoice_application_id']
                personal=call('get',f'/personal-invoices/applications/{key}',own)
                assert not personal['can_process']
                call('get',f'/service/personal-invoices/{key}',staff,404)
                other_h={'Authorization':'Bearer '+app.state.token_service.create(other['account_id'])[0]}
                call('get',f'/personal-invoices/applications/{key}',other_h,404)
                admin_rows=call('get','/admin/personal-invoice-assignments',admin)['items']
                assert all('recipient_email' not in r and 'invoice_title' not in r for r in admin_rows)
                detail=call('get',f'/admin/personal-invoice-assignments/{key}',admin)
                assert 'recipient_email' not in detail['application'] and 'handling_hash' not in detail
                assignment={'request_id':str(uuid4()),'application_hash':detail['application_hash'],'account_id':str(accounts['demo_settlement_r03']),
                    'start':(now-timedelta(minutes=1)).isoformat(),'end':(now+timedelta(days=1)).isoformat()}
                route=f'/admin/personal-invoice-assignments/{key}'
                call('post',route,admin,409,json={**assignment,'account_id':str(accounts['demo_engineer_r02'])})
                with patch('evplatform.web.personal_invoice_routes.log_operation',side_effect=RuntimeError('audit failure')):
                    call('post',route,admin,500,json=assignment)
                assert not c.execute(text("SELECT 1 FROM dbo.ServiceCaseAssignment WHERE case_type='PERSONAL_INVOICE' AND case_id=:id"),{'id':key}).first()
                assigned=call('post',route,admin,json=assignment)
                assert call('post',route,admin,json=assignment)['is_idempotent']
                call('post',route,admin,409,json={**assignment,'request_id':str(uuid4())})
                candidates=call('get','/admin/personal-invoice-assignments/options',admin)['staff']
                different=next(s['account_id'] for s in candidates if s['account_id']!=str(accounts['demo_settlement_r03']))
                call('get',f'/service/personal-invoices/{key}',{'Authorization':'Bearer '+app.state.token_service.create(int(different))[0]},404)
                future_detail=call('get',f'/admin/personal-invoice-assignments/{audit_key}',admin)
                call('post',f'/admin/personal-invoice-assignments/{audit_key}',admin,json={**assignment,'request_id':str(uuid4()),'application_hash':future_detail['application_hash'],'start':(now+timedelta(days=1)).isoformat(),'end':(now+timedelta(days=2)).isoformat()})
                call('get',f'/service/personal-invoices/{audit_key}',staff,404)
                handling=call('get',f'/service/personal-invoices/{key}',staff)
                assert handling['can_process'] and handling['application']['recipient_email']=='acceptance@example.com'
                c.execute(text("UPDATE dbo.PersonalInvoiceApplication SET invoice_number='CONFLICT' WHERE invoice_application_id=:id"),{'id':key})
                conflicting=call('get',f'/service/personal-invoices/{key}',staff)
                assert not conflicting['can_process'] and not conflicting['can_reject']
                call('post',f'/service/personal-invoices/{key}/decision',staff,409,json={'request_id':str(uuid4()),'decision':'REJECT','handling_hash':conflicting['handling_hash'],'reason':'不能覆盖矛盾票据事实'})
                c.execute(text('UPDATE dbo.PersonalInvoiceApplication SET invoice_number=NULL WHERE invoice_application_id=:id'),{'id':key})
                decision={'request_id':str(uuid4()),'decision':'PROCESS','handling_hash':handling['handling_hash']}
                process_route=f'/service/personal-invoices/{key}/decision'
                for role in ('demo_admin_r01','demo_engineer_r02','B_DEMO_ENT01','B_DEMO_USER01'):
                    call('post',process_route,h(role),403,json=decision)
                call('post',process_route,staff,422,json={**decision,'decision':'ISSUED','invoice_number':'FAKE'})
                with patch('evplatform.web.personal_invoice_routes.log_operation',side_effect=RuntimeError('audit failure')):
                    call('post',process_route,staff,500,json=decision)
                assert c.execute(text('SELECT status FROM dbo.PersonalInvoiceApplication WHERE invoice_application_id=:id'),{'id':key}).scalar_one()=='PENDING'
                assert call('post',process_route,staff,json=decision)['status']=='PROCESSING'
                assert call('post',process_route,staff,json=decision)['is_idempotent']
                assert c.execute(text('SELECT invoice_number FROM dbo.PersonalInvoiceApplication WHERE invoice_application_id=:id'),{'id':key}).scalar_one() is None
                # Refund after submission must invalidate the saved handling snapshot.
                late_body=body(late);late_key=call('post','/personal-invoices/applications',own,json=late_body)['invoice_application_id']
                late_admin=call('get',f'/admin/personal-invoice-assignments/{late_key}',admin)
                call('post',f'/admin/personal-invoice-assignments/{late_key}',admin,json={**assignment,'application_hash':late_admin['application_hash'],'request_id':str(uuid4())})
                old=call('get',f'/service/personal-invoices/{late_key}',staff)
                refund(late,late_pay)
                late_path=f'/service/personal-invoices/{late_key}/decision'
                call('post',late_path,staff,409,json={'request_id':str(uuid4()),'decision':'PROCESS','handling_hash':old['handling_hash']})
                fresh_state=call('get',f'/service/personal-invoices/{late_key}',staff)
                assert not fresh_state['can_process'] and fresh_state['current_net_amount']=='1.00'
                call('post',late_path,staff,409,json={'request_id':str(uuid4()),'decision':'PROCESS','handling_hash':fresh_state['handling_hash']})
                rejected=call('post',late_path,staff,json={'request_id':str(uuid4()),'decision':'REJECT','handling_hash':fresh_state['handling_hash'],'reason':'申请后发生退款，请先核实新的票据金额'})
                assert rejected['status']=='REJECTED'
                assert call('get',f'/personal-invoices/applications/{late_key}',own)['application']['reject_reason']
                # Expiry removes scope even for a prior successful action receipt.
                c.execute(text('UPDATE dbo.ServiceCaseAssignment SET effective_to=:end WHERE case_assignment_id=:id'),{'id':assigned['case_assignment_id'],'end':now-timedelta(seconds=1)})
                call('get',f'/service/personal-invoices/{key}',staff,404)
                os.environ['EV_PERSONAL_INVOICE_INTAKE_ENABLED']='0'
                call('post','/personal-invoices/applications',own,503,json=body(partial))
                os.environ['EV_PERSONAL_INVOICE_INTAKE_ENABLED']='1'
                assert client.get('/api/v1/personal-invoices/orders',headers=own).status_code==200
                print('PASS five roles, owner and assigned isolation, admin PII minimization, expiry and disabled gate')
                print('PASS real payments/refunds, partial/full/processing/mismatched money, duplicate requests and invoice uniqueness, concurrent request lock')
                print('PASS apply/assign/handle audit failure rollback, process retry, refund invalidates handling, rejection visible to owner; no fake ISSUED')
        finally:
            if tx.is_active:tx.rollback()
        assert assert_original_rows(c,before)=={}
        print('PASS full rollback: all original business rows, invoice history, permissions and schema unchanged')
    engine.dispose()


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--browser',action='store_true');args=parser.parse_args()
    run(args.browser)
