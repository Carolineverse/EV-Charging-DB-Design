"""R01/R03 exception and wallet refund acceptance. All writes roll back."""
import secrets
from decimal import Decimal
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
engine=create_engine_from_env()
with engine.connect() as c:
    outer=c.begin()
    try:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        row=c.execute(text("""SELECT TOP(1) o.order_id,o.user_id,o.refund_amount order_refund,p.payment_id,p.refund_amount payment_refund,
            p.pay_amount-p.refund_amount-COALESCE((SELECT SUM(refund_amount) FROM dbo.RefundRecord WHERE payment_id=p.payment_id AND status='PROCESSING'),0) available
            FROM dbo.ChargingOrder o JOIN dbo.PaymentRecord p ON p.order_id=o.order_id
            WHERE o.order_type='PERSONAL' AND o.status='PAID' AND p.pay_channel='BALANCE'
            AND p.pay_amount-p.refund_amount>=0.10 AND NOT EXISTS(SELECT 1 FROM dbo.ServiceCaseAssignment a WHERE a.case_id=CONVERT(varchar(50),o.order_id) AND a.case_type IN ('REFUND','ORDER_EXCEPTION'))
            ORDER BY o.order_id DESC""")).mappings().first()
        assert row and row['available']>=Decimal('0.10'),'Need an unassigned refundable wallet payment in test database'
        order=int(row['order_id']);pay=int(row['payment_id']);uid=row['user_id']
        initial=c.execute(text('SELECT balance FROM dbo.UserWallet WHERE user_id=:id'),{'id':uid}).scalar_one()
        def factory():return Session(bind=c,join_transaction_mode='create_savepoint')
        app=create_app(session_factory=factory,auth_secret=secrets.token_urlsafe(48));client=TestClient(app)
        def account(name):return c.execute(text('SELECT account_id FROM dbo.SysAccount WHERE username=:name'),{'name':name}).scalar_one()
        def headers(key):
            t,_=app.state.token_service.create(key);return {'Authorization':f'Bearer {t}'}
        admin=headers(account('demo_admin_r01'));service_id=account('demo_settlement_r03');service=headers(service_id)
        other_id=c.execute(text("SELECT TOP(1) a.account_id FROM dbo.SysAccount a JOIN dbo.SysRole r ON r.role_id=a.role_id WHERE r.role_code='R03' AND a.status=1 AND a.account_id<>:id"),{'id':service_id}).scalar_one()
        other=headers(other_id);driver=headers(account('B_DEMO_USER01'));engineer=headers(account('demo_engineer_r02'));enterprise=headers(account('B_DEMO_ENT01'))
        def check(method,path,status=200,as_user=None,body=None):
            r=client.request(method,'/api'+path,headers=as_user or service,json=body)
            assert r.status_code==status,(method,path,r.status_code,r.text)
            return r.json()
        base=f'/orders/{order}'
        check('GET',base+'/exception-context',404);check('GET',base+'/refund-context',404)
        for h in (driver,engineer,enterprise,admin):check('GET','/service/refund-orders',403,h)
        start=c.execute(text('SELECT DATEADD(minute,-1,SYSDATETIME())')).scalar_one().isoformat()
        assignment={'case_type':'ORDER_EXCEPTION','order_id':str(order),'account_id':str(service_id),'start':start,'end':None}
        check('POST','/admin/service-assignments',403,service,assignment)
        check('GET','/admin/service-assignments/options',as_user=admin)
        a=check('POST','/admin/service-assignments',as_user=admin,body=assignment)
        assert not a['is_idempotent']
        assert check('POST','/admin/service-assignments',as_user=admin,body=assignment)['is_idempotent']
        check('POST','/admin/service-assignments',409,admin,{**assignment,'account_id':str(other_id)})
        check('GET',base+'/exception-context');check('GET',base+'/exception-context',404,other)
        check('GET',base+'/refund-context',404)
        note={'request_id':str(uuid4()),'category':'BILLING_QUESTION','opinion':'核对付款及原始计量证据，保留原账单。','evidence':'回滚验收'}
        assert not check('POST',base+'/exception-actions',body=note)['is_idempotent']
        assert check('POST',base+'/exception-actions',body=note)['is_idempotent']
        check('POST',base+'/exception-actions',409,body={**note,'opinion':'同一请求不可替换意见'})
        assert len(check('GET',base+'/exception-context')['notes'])==1
        assert c.execute(text('SELECT balance FROM dbo.UserWallet WHERE user_id=:id'),{'id':uid}).scalar_one()==initial
        b=check('POST','/admin/service-assignments',as_user=admin,body={**assignment,'case_type':'REFUND'})
        context=check('GET',base+'/refund-context');assert any(p['payment_id']==str(pay) for p in context['payments'])
        check('GET',base+'/refund-context',404,other)
        assert any(x['order_id']==str(order) for x in check('GET','/service/refund-orders')['items'])
        request={'request_id':str(uuid4()),'payment_id':str(pay),'amount':'0.10','reason':'付款争议核实后的部分退款（回滚验收）'}
        check('POST',base+'/refunds',403,admin,request)
        check('POST',base+'/refunds',404,other,request)
        check('POST',base+'/refunds',422,body={**request,'amount':'0.001'})
        check('POST',base+'/refunds',404,body={**request,'payment_id':str(2**62)})
        check('POST',base+'/refunds',409,body={**request,'amount':str(row['available']+Decimal('0.01'))})
        r=check('POST',base+'/refunds',body=request);rid=r['refund_id'];assert not r['is_idempotent']
        assert check('POST',base+'/refunds',body=request)['is_idempotent']
        check('POST',base+'/refunds',409,body={**request,'amount':'0.11'})
        check('POST',base+'/refunds',409,body={**request,'reason':'修改原因'})
        check('POST',base+'/refunds',409,body={**request,'request_id':str(uuid4()),'amount':str(row['available'])})
        assert c.execute(text('SELECT balance FROM dbo.UserWallet WHERE user_id=:id'),{'id':uid}).scalar_one()==initial
        assert c.execute(text('SELECT created_by FROM dbo.RefundRecord WHERE refund_id=:id'),{'id':rid}).scalar_one()==service_id
        check('POST',f'/refunds/{rid}/execute',404,other)
        c.execute(text("UPDATE dbo.UserWallet SET status='CLOSED' WHERE user_id=:id"),{'id':uid})
        check('POST',f'/refunds/{rid}/execute',409)
        assert c.execute(text('SELECT status FROM dbo.RefundRecord WHERE refund_id=:id'),{'id':rid}).scalar_one()=='PROCESSING'
        c.execute(text("UPDATE dbo.UserWallet SET status='ACTIVE' WHERE user_id=:id"),{'id':uid})
        assert not check('POST',f'/refunds/{rid}/execute')['is_idempotent']
        assert check('POST',f'/refunds/{rid}/execute')['is_idempotent']
        assert check('POST',base+'/refunds',body=request)['is_idempotent']
        assert c.execute(text('SELECT balance FROM dbo.UserWallet WHERE user_id=:id'),{'id':uid}).scalar_one()==initial+Decimal('0.10')
        assert c.execute(text('SELECT refund_amount FROM dbo.PaymentRecord WHERE payment_id=:id'),{'id':pay}).scalar_one()==row['payment_refund']+Decimal('0.10')
        assert c.execute(text('SELECT refund_amount FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':order}).scalar_one()==row['order_refund']+Decimal('0.10')
        assert c.execute(text('SELECT COUNT(*) FROM dbo.WalletTransaction WHERE transaction_no=:no'),{'no':f'REF:{rid}'}).scalar_one()==1
        # External-channel guards, only within this rollback transaction.
        c.execute(text("UPDATE dbo.PaymentRecord SET pay_channel='OTHER' WHERE payment_id=:id"),{'id':pay})
        check('POST',base+'/refunds',409,body={**request,'request_id':str(uuid4())})
        check('POST',f'/refunds/{rid}/execute',409)
        c.execute(text("UPDATE dbo.PaymentRecord SET pay_channel='BALANCE' WHERE payment_id=:id"),{'id':pay})
        c.execute(text('UPDATE dbo.ServiceCaseAssignment SET effective_to=SYSDATETIME() WHERE case_assignment_id=:id'),{'id':b['case_assignment_id']})
        check('GET',base+'/refund-context',404);check('POST',f'/refunds/{rid}/execute',404)
        check('GET',base+'/exception-context')
        check('GET',base+'/refund-context',404,other)
        c.execute(text("UPDATE dbo.StaffProfile SET employment_status='RESIGNED' WHERE account_id=:id"),{'id':service_id})
        check('GET','/service/order-exceptions',403)
        check('GET','/service/refund-orders',403)
        c.execute(text("UPDATE dbo.StaffProfile SET employment_status='ACTIVE' WHERE account_id=:id"),{'id':service_id})
        print('PASS separate case scopes, five-role isolation, assignment overlap/idempotency, evidence notes, refund reservation/limits, original wallet credit, rollback on closed wallet, retry without duplicate ledger, external channels blocked, assignment expiry')
    finally:
        outer.rollback();print('All service/refund acceptance writes rolled back')
    c.rollback()
    assert c.execute(text('SELECT balance FROM dbo.UserWallet WHERE user_id=:id'),{'id':uid}).scalar_one()==initial
    assert c.execute(text('SELECT COUNT(*) FROM dbo.RefundRecord WHERE refund_no=:no'),{'no':'WEB-RFD-'+request['request_id']}).scalar_one()==0
    assert c.execute(text('SELECT COUNT(*) FROM dbo.ServiceCaseAssignment WHERE case_assignment_id=:id'),{'id':a['case_assignment_id']}).scalar_one()==0
    print('PASS post-rollback wallet and records unchanged')
engine.dispose()
