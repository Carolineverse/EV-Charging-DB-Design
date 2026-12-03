"""Real device/coupon/payment acceptance. Every change is rolled back."""
import os
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.device_service import poll_once
from evplatform.web.app import create_app
from apply_supplement_returns import snapshot

os.environ.update(EV_DEVICE_BACKEND='local', EV_MARKETING_ENABLED='1', EV_COUPON_CHECKOUT_ENABLED='1')


def run(browser=False,browser_zero=False):
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=snapshot(c); now=c.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(0))')).scalar_one()
        c.rollback(); outer=c.begin()
        independent_app=None
        try:
            accounts=dict(c.execute(text('SELECT username,account_id FROM dbo.SysAccount')).all())
            factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint')
            app=create_app(session_factory=factory)
            with TestClient(app) as client:
                def call(method,path,body=None,expected=200,who='B_DEMO_USER01'):
                    headers={'Authorization':'Bearer '+app.state.token_service.create(accounts[who])[0]} if who else {}
                    r=client.request(method,'/api'+path,json=body,headers=headers)
                    assert r.status_code==expected,(path,r.status_code,r.text)
                    return r.json()
                def write(path,body,who):return call('POST',path,body,who=who)
                key=write('/admin/marketing/tasks',dict(request_id=str(uuid4()),title='夜间服务费抵扣验收',account_id=accounts['demo_settlement_r03']),'demo_admin_r01')['promotion_id']
                content=call('GET','/marketing/activities/'+key,who='demo_settlement_r03')
                draft=dict(promotion_name='夜间服务费优惠',face_value='5.00',min_spend='0.00',issue_start_at=(now-timedelta(days=1)).isoformat(),issue_end_at=(now+timedelta(days=1)).isoformat(),valid_start_at=(now-timedelta(days=1)).isoformat(),valid_end_at=(now+timedelta(days=3)).isoformat(),issue_quantity=20,station_ids=['QH_SIM_ST'],member_level_scope='ALL',member_level_ids=[],redemption_rule='个人服务费与最低补差抵扣，电费不抵扣')
                base='/service/marketing/activities/'+key
                saved=write(base+'/save',dict(request_id=str(uuid4()),baseline_hash=content['content_hash'],draft=draft),'demo_settlement_r03')
                submission=str(uuid4())
                write(base+'/submit',dict(request_id=submission,content_hash=saved['content_hash']),'demo_settlement_r03')
                write('/admin/marketing/activities/'+key+'/review',dict(request_id=str(uuid4()),submission_id=submission,content_hash=saved['content_hash'],decision='APPROVED',opinion='核对时间、场站、总量及服务费抵扣范围'),'demo_admin_r01')
                def issue():return write(base+'/issue',dict(request_id=str(uuid4()),content_hash=saved['content_hash'],username='B_DEMO_USER01'),'demo_settlement_r03')['user_coupon_id']
                def charge():
                    start_at=now-timedelta(minutes=10)
                    offer=call('GET','/charging/available')['guns'][0]
                    body=dict(gun_id=offer['gun_id'],rule_version_id=offer['rule_version_id'],request_id=str(uuid4()),coupon_checkout=True)
                    with patch('evplatform.charging.server_time',return_value=start_at):order=call('POST','/charging',body,202)['order_id']
                    assert call('POST','/charging',body,202)['order_id']==order
                    call('POST','/charging',{**body,'coupon_checkout':False},409)
                    poll_once(factory,now=start_at+timedelta(seconds=1));poll_once(factory,now=start_at+timedelta(seconds=2))
                    call('GET',f'/charging/{order}/checkout',expected=409)
                    poll_once(factory,now=start_at+timedelta(seconds=62))
                    with patch('evplatform.charging.server_time',return_value=start_at+timedelta(seconds=122)):call('POST',f'/charging/{order}/stop',expected=202)
                    poll_once(factory,now=start_at+timedelta(seconds=123));poll_once(factory,now=start_at+timedelta(seconds=124));poll_once(factory,now=start_at+timedelta(seconds=125))
                    result=call('GET',f'/charging/{order}');assert result['stage']=='PRICING' and result['coupon_checkout'] and not result['order']['priced_at']
                    assert not c.execute(text('SELECT 1 FROM dbo.OrderFeeDetail WHERE order_id=:id'),{'id':order}).first()
                    return order
                coupon=issue();order=charge();path=f'/charging/{order}/checkout'
                call('GET',path,expected=401,who=None);call('GET',path,expected=403,who='demo_admin_r01');call('GET',path,expected=404,who='BLK_USER_01')
                q=call('GET',path);choice=next(x for x in q['coupons'] if x['coupon_id']==coupon)
                assert not choice['reason'] and Decimal(choice['discount'])>0
                body=dict(request_id=str(uuid4()),basis_hash=q['basis_hash'],coupon_id=coupon)
                call('POST',path,{**body,'basis_hash':'0'*64},409)
                # Audit failure after SQL pricing and coupon writes must undo the entire checkout.
                from evplatform.web import coupon_checkout_routes
                with patch.object(coupon_checkout_routes,'log_operation',side_effect=RuntimeError('Injected audit failure')):
                    try:call('POST',path,body)
                    except RuntimeError:pass
                    else:raise AssertionError('Expected audit failure')
                assert c.execute(text('SELECT priced_at FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':order}).scalar_one() is None
                assert c.execute(text('SELECT status FROM dbo.UserCoupon WHERE user_coupon_id=:id'),{'id':coupon}).scalar_one()=='UNUSED'
                assert not c.execute(text('SELECT 1 FROM dbo.CouponRedemption WHERE order_id=:id'),{'id':order}).first()
                expired=c.begin_nested()
                try:
                    c.execute(text('UPDATE dbo.UserCoupon SET valid_end_at=DATEADD(second,-1,:now) WHERE user_coupon_id=:id'),{'now':now,'id':coupon})
                    changed=call('GET',path)
                    assert '过期' in next(x for x in changed['coupons'] if x['coupon_id']==coupon)['reason']
                    call('POST',path,body,409)
                    call('POST',path,{**body,'basis_hash':changed['basis_hash']},409)
                    assert c.execute(text('SELECT priced_at FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':order}).scalar_one() is None
                finally:expired.rollback()
                # Pausing the campaign does not invalidate the issued coupon.
                write(base+'/status',dict(request_id=str(uuid4()),content_hash=saved['content_hash'],status='PAUSED',reason='暂停新发券，保留已发券'),'demo_settlement_r03')
                q=call('GET',path);body['basis_hash']=q['basis_hash']
                assert not next(x for x in q['coupons'] if x['coupon_id']==coupon)['reason']
                result=call('POST',path,body);assert Decimal(result['discount'])==Decimal(choice['discount'])
                assert Decimal(result['payable'])==Decimal(q['amounts']['payable'])-Decimal(choice['discount'])
                assert Decimal(result['payable'])>=Decimal(q['amounts']['electricity'])
                assert call('POST',path,body)['is_idempotent']
                call('POST',path,{**body,'coupon_id':None},409)
                call('POST',path,{**body,'request_id':str(uuid4())},409)
                assert c.execute(text('SELECT COUNT(*) FROM dbo.CouponRedemption WHERE order_id=:id'),{'id':order}).scalar_one()==1
                assert c.execute(text('SELECT status FROM dbo.UserCoupon WHERE user_coupon_id=:id'),{'id':coupon}).scalar_one()=='USED'
                payment=dict(request_id=str(uuid4()),amount=str(Decimal(result['payable'])+1))
                call('POST',f'/orders/{order}/payments',payment,409)
                assert c.execute(text('SELECT status FROM dbo.UserCoupon WHERE user_coupon_id=:id'),{'id':coupon}).scalar_one()=='USED'
                if Decimal(result['payable'])>0:
                    payment.update(request_id=str(uuid4()),amount=result['payable']);paid=call('POST',f'/orders/{order}/payments',payment)
                    assert call('POST',f'/orders/{order}/payments',payment)['is_idempotent']
                    from evplatform.payments import request_refund,complete_refund
                    with factory() as session:
                        session.begin()
                        refund=request_refund(session,payment_id=int(paid['payment_id']),refund_no='COUPON-'+uuid4().hex,refund_amount=Decimal(result['payable']),reason='用券订单余额退款回滚验收')
                        complete_refund(session,refund_id=refund.refund_id,final_status='SUCCESS')
                        session.commit()
                    assert c.execute(text('SELECT status FROM dbo.UserCoupon WHERE user_coupon_id=:id'),{'id':coupon}).scalar_one()=='USED'
                    assert c.execute(text('SELECT COUNT(*) FROM dbo.CouponRedemption WHERE order_id=:id'),{'id':order}).scalar_one()==1
                    print('PASS refund retains original coupon redemption and does not restore the coupon')
                write(base+'/status',dict(request_id=str(uuid4()),content_hash=saved['content_hash'],status='ACTIVE',reason='恢复后续验收发券'),'demo_settlement_r03')
                second=issue()
                case=c.begin_nested()
                try:
                    c.execute(text("UPDATE dbo.BillingRule SET service_price=0 WHERE rule_version_id IN (SELECT rule_version_id FROM dbo.BillingRuleVersion WHERE station_id='QH_SIM_ST')"))
                    c.execute(text("UPDATE dbo.BillingRuleVersion SET minimum_amount=0 WHERE station_id='QH_SIM_ST'"))
                    zero_order=charge();zero_path=f'/charging/{zero_order}/checkout';q=call('GET',zero_path)
                    selected=next(x for x in q['coupons'] if x['coupon_id']==second)
                    assert '无可抵扣' in selected['reason'] and Decimal(selected['discount'])==0
                    payload=dict(request_id=str(uuid4()),basis_hash=q['basis_hash'],coupon_id=second)
                    call('POST',zero_path,payload,409)
                    assert c.execute(text('SELECT status FROM dbo.UserCoupon WHERE user_coupon_id=:id'),{'id':second}).scalar_one()=='UNUSED'
                    done=call('POST',zero_path,{**payload,'coupon_id':None});assert Decimal(done['discount'])==0
                    assert not c.execute(text('SELECT 1 FROM dbo.CouponRedemption WHERE order_id=:id'),{'id':zero_order}).first()
                    assert c.execute(text('SELECT status FROM dbo.UserCoupon WHERE user_coupon_id=:id'),{'id':second}).scalar_one()=='UNUSED'
                finally:case.rollback()
                # Explicit zero-yuan confirmation, with and without a real coupon benefit.
                for free_service in (True,False):
                    case=c.begin_nested()
                    try:
                        c.execute(text("UPDATE dbo.BillingRule SET electricity_price=0 WHERE rule_version_id IN (SELECT rule_version_id FROM dbo.BillingRuleVersion WHERE station_id='QH_SIM_ST')"))
                        c.execute(text("UPDATE dbo.BillingRuleVersion SET minimum_amount=0 WHERE station_id='QH_SIM_ST'"))
                        if free_service:c.execute(text("UPDATE dbo.BillingRule SET service_price=0 WHERE rule_version_id IN (SELECT rule_version_id FROM dbo.BillingRuleVersion WHERE station_id='QH_SIM_ST')"))
                        zero_order=charge();zero_path=f'/charging/{zero_order}/checkout';q=call('GET',zero_path)
                        chosen=None if free_service else second
                        payload=dict(request_id=str(uuid4()),basis_hash=q['basis_hash'],coupon_id=chosen)
                        call('POST',zero_path,payload,409)
                        assert c.execute(text('SELECT priced_at FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':zero_order}).scalar_one() is None
                        done=call('POST',zero_path,{**payload,'confirm_zero':True})
                        assert done['zero_confirmed'] and Decimal(done['payable'])==0
                        assert call('POST',zero_path,{**payload,'confirm_zero':True})['is_idempotent']
                        fact=c.execute(text('SELECT status,settled_at,paid_amount FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':zero_order}).one()
                        assert fact.status=='PAID' and fact.settled_at and fact.paid_amount==0
                        for table in ('PaymentRecord','WalletTransaction'):
                            assert not c.execute(text(f'SELECT 1 FROM dbo.{table} WHERE order_id=:id'),{'id':zero_order}).first()
                        assert c.execute(text('SELECT status FROM dbo.UserCoupon WHERE user_coupon_id=:id'),{'id':second}).scalar_one()==('UNUSED' if free_service else 'USED')
                    finally:case.rollback()
                print('PASS explicit zero-yuan confirmation: only confirmed orders settle; no invented payment or wallet transaction; zero-benefit coupon preserved')
                if not browser:
                    # A separate DB connection must be stopped by the real per-user mutex,
                    # while another user remains able to reach their own order checks.
                    c.execute(text("""DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource='coupon-checkout:B_DEMO_USER01',
                        @LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=0; SELECT @r;""")).scalar_one()
                    independent_app=create_app(session_factory=lambda:Session(bind=engine))
                    with TestClient(independent_app) as independent:
                        payload=dict(request_id=str(uuid4()),basis_hash='0'*64,coupon_id=None)
                        def independent_post(who):
                            return independent.post('/api/charging/0/checkout',json=payload,headers={'Authorization':'Bearer '+independent_app.state.token_service.create(accounts[who])[0]})
                        assert independent_post('BLK_USER_01').status_code==404
                        blocked=independent_post('B_DEMO_USER01')
                        assert blocked.status_code==409 and '正在处理' in blocked.json()['detail'],blocked.text
                    print('PASS independent connections: same user serialized; unrelated user not blocked')
                if browser:
                    import threading,time,contextlib
                    import uvicorn
                    from pathlib import Path
                    coupon=issue()
                    if browser_zero:
                        c.execute(text("UPDATE dbo.BillingRule SET electricity_price=0,service_price=0 WHERE rule_version_id IN (SELECT rule_version_id FROM dbo.BillingRuleVersion WHERE station_id='QH_SIM_ST')"))
                        c.execute(text("UPDATE dbo.BillingRuleVersion SET minimum_amount=0 WHERE station_id='QH_SIM_ST'"))
                    order=charge()
                    guard=threading.RLock()
                    @contextlib.contextmanager
                    def browser_factory():
                        with guard:
                            with factory() as session:yield session
                    app.state.session_factory=browser_factory
                    stop=Path(__file__).resolve().parents[1]/'.local/coupon-checkout-browser.stop'
                    stop.parent.mkdir(exist_ok=True)
                    if stop.exists():stop.unlink()
                    server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=8016,log_level='warning'))
                    worker=threading.Thread(target=server.run,daemon=True);worker.start()
                    deadline=time.monotonic()+900
                    print(f'BROWSER READY order={order} coupon={coupon}; API8016; root rollback pending',flush=True)
                    try:
                        while not stop.exists() and worker.is_alive() and time.monotonic()<deadline:time.sleep(.25)
                    finally:
                        server.should_exit=True;worker.join(timeout=15)
                        assert not worker.is_alive(),'Stop browser server before rolling back'
                print('PASS coupon checkout: real device stop, no premature pricing, scoped quote, tariff comparison, retained paused coupon, service-only cap, atomic failure rollback, retry, payment failure/success, zero-discount preservation')
        finally:
            if outer.is_active:outer.rollback()
        assert snapshot(c)==before,'Old data changed after outer rollback'
        if independent_app:
            with TestClient(independent_app) as independent:
                released=independent.post('/api/charging/0/checkout',json=dict(request_id=str(uuid4()),basis_hash='0'*64),headers={'Authorization':'Bearer '+independent_app.state.token_service.create(accounts['B_DEMO_USER01'])[0]})
                assert released.status_code==404,released.text
            print('PASS independent mutex released after rollback')
        print('PASS all original rows preserved; all coupon/order/payment fixtures rolled back')
    engine.dispose()


if __name__=='__main__':
    import sys
    run('--browser' in sys.argv or '--browser-zero' in sys.argv,'--browser-zero' in sys.argv)
