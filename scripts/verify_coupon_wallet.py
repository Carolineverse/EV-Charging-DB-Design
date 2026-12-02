"""Wallet reads with temporary coupons, all fixture changes rolled back."""
import os
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows,assert_original_rows


def verify(c,browser=False):
    transaction=c.begin_nested()
    try:
        accounts=dict(c.execute(text('SELECT username,account_id FROM dbo.SysAccount')).all())
        user=c.execute(text('SELECT user_id FROM dbo.UserProfile WHERE account_id=:id'),{'id':accounts['B_DEMO_USER01']}).scalar_one()
        other=c.execute(text('SELECT TOP(1) user_id FROM dbo.UserProfile WHERE user_id<>:user ORDER BY user_id'),{'user':user}).scalar_one()
        promo='CW'+uuid4().hex[:18]
        c.execute(text('''INSERT dbo.Promotion(promotion_id,promotion_name,promotion_type,face_value,min_spend,issue_start_at,
            issue_end_at,valid_start_at,valid_end_at,issue_quantity,member_level_scope,target_audience,redemption_rule,status,reviewed_by,reviewed_at,review_result)
            VALUES(:id,N'夜间补能服务费优惠','GENERAL',5,10,DATEADD(day,-3,SYSDATETIME()),DATEADD(day,30,SYSDATETIME()),
            DATEADD(day,-3,SYSDATETIME()),DATEADD(day,30,SYSDATETIME()),100,'ALL','ALL',N'个人订单服务费抵扣','ACTIVE',:admin,SYSDATETIME(),'APPROVED')'''),{'id':promo,'admin':accounts['demo_admin_r01']})
        c.execute(text('''INSERT dbo.PromotionStation(promotion_id,station_id)
            SELECT TOP(1) :id,station_id FROM dbo.ChargingStation WHERE status='OPERATING' ORDER BY station_id'''),{'id':promo})
        coupons={}
        for state,start,end,holder in [('UNUSED',-1,5,user),('UNUSED',1,5,user),('UNUSED',-5,-1,user),('REVOKED',-1,5,user),('USED',-1,5,user),('UNUSED',-1,5,other)]:
            key='CW'+uuid4().hex[:18];coupons[len(coupons)]=key
            c.execute(text('''INSERT dbo.UserCoupon(user_coupon_id,promotion_id,user_id,coupon_code,face_value,min_spend,valid_start_at,valid_end_at,status)
                VALUES(:key,:promo,:user,:key,5,10,DATEADD(day,:start,SYSDATETIME()),DATEADD(day,:end,SYSDATETIME()),:status)'''),
                {'key':key,'promo':promo,'user':holder,'start':start,'end':end,'status':state})
        app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
        with TestClient(app) as client:
            def h(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
            def call(path,expected=200,who='B_DEMO_USER01'):
                response=client.get('/api/driver/coupons'+path,headers=h(who) if who else {})
                assert response.status_code==expected,(path,response.status_code,response.text)
                return response.json()
            call('',401,who=None)
            for name in ('demo_admin_r01','demo_engineer_r02','demo_settlement_r03','B_DEMO_ENT01'):call('',403,who=name)
            expected=['UNUSED','NOT_STARTED','EXPIRED','REVOKED','NEEDS_REVIEW']
            for index,state in enumerate(expected):
                data=call('/'+coupons[index]);assert data['coupon']['display_state']==state
                assert data['stations'] and data['conditions']['member_level_scope']=='ALL'
                assert 'coupon_code' not in data['coupon'] and 'user_id' not in data['coupon']
                if state=='NEEDS_REVIEW':assert data['coupon']['order_id'] is None
            call('/'+coupons[5],404);call('/not-found',404)
            call('?section=OTHER',422);call('?page=0',422)
            initial=call('');assert initial['counts']['UNUSED']>=2 and initial['counts']['UNAVAILABLE']>=3
            assert all(row['user_coupon_id']!=coupons[5] for row in call('?section=UNUSED&user_id='+other)['items'])
            c.execute(text("UPDATE g SET status=0 FROM dbo.RolePermission g JOIN dbo.SysPermission p ON p.permission_id=g.permission_id JOIN dbo.SysRole r ON r.role_id=g.role_id WHERE p.permission_code='COUPON_VIEW_SELF' AND r.role_code='R04'"))
            call('',403)
            c.execute(text("UPDATE g SET status=1 FROM dbo.RolePermission g JOIN dbo.SysPermission p ON p.permission_id=g.permission_id JOIN dbo.SysRole r ON r.role_id=g.role_id WHERE p.permission_code='COUPON_VIEW_SELF' AND r.role_code='R04'"))
            assert client.post('/api/driver/coupons',headers=h('B_DEMO_USER01'),json={}).status_code==405
            assert call('/'+coupons[4])['coupon']['display_state']=='NEEDS_REVIEW'
            # A read fixture may attach a new zero-value redemption to an existing
            # personal order without changing that order or its payments.
            order=c.execute(text('''SELECT TOP(1) o.order_id,o.discount_amount FROM dbo.ChargingOrder o
                WHERE o.user_id=:user AND o.order_type='PERSONAL' AND o.discount_amount=0
                AND NOT EXISTS(SELECT 1 FROM dbo.CouponRedemption r WHERE r.order_id=o.order_id) ORDER BY o.order_id'''),{'user':user}).first()
            assert order,'An own uncouponed order is needed for the redemption read fixture'
            c.execute(text('INSERT dbo.CouponRedemption(user_coupon_id,order_id,redeemed_amount) VALUES(:coupon,:order,0)'),{'coupon':coupons[4],'order':order.order_id})
            used=call('/'+coupons[4])['coupon'];assert used['display_state']=='USED' and int(used['order_id'])==order.order_id
            assert call('?section=USED')['counts']['USED']>=1
            foreign_order=c.execute(text('''SELECT TOP(1) o.order_id FROM dbo.ChargingOrder o
                WHERE o.user_id<>:user AND o.order_type='PERSONAL'
                AND NOT EXISTS(SELECT 1 FROM dbo.CouponRedemption r WHERE r.order_id=o.order_id) ORDER BY o.order_id'''),{'user':user}).scalar_one()
            bad='CW'+uuid4().hex[:18]
            c.execute(text('''INSERT dbo.UserCoupon(user_coupon_id,promotion_id,user_id,coupon_code,face_value,min_spend,valid_start_at,valid_end_at,status)
                VALUES(:key,:promo,:user,:key,5,10,DATEADD(day,-1,SYSDATETIME()),DATEADD(day,5,SYSDATETIME()),'USED')'''),{'key':bad,'promo':promo,'user':user})
            c.execute(text('INSERT dbo.CouponRedemption(user_coupon_id,order_id,redeemed_amount) VALUES(:coupon,:order,0)'),{'coupon':bad,'order':foreign_order})
            bad_read=call('/'+bad)['coupon'];assert bad_read['display_state']=='NEEDS_REVIEW' and bad_read['order_id'] is None and bad_read['redeemed_amount'] is None
            if browser:
                def engineer_call(method,path,**kwargs):
                    response=client.request(method,'/api'+path,headers=h('demo_engineer_r02'),**kwargs)
                    assert response.status_code==200,(path,response.status_code,response.text)
                    return response.json()
                option=engineer_call('GET','/engineer/inspections/options')['items'][0]
                station=c.execute(text('SELECT station_id FROM dbo.ChargingPile WHERE pile_id=:pile'),{'pile':option['pile_id']}).scalar_one()
                pile='CW'+uuid4().hex[:18]
                c.execute(text('''INSERT dbo.ChargingPile(pile_id,station_id,device_model,rated_power_kw,communication_protocol,commissioned_date,warranty_end_date,status)
                    VALUES(:pile,:station,N'60kW直流一体桩',60,N'LOCAL','20260101','20300101','FAULT')'''),{'pile':pile,'station':station})
                alarm=c.execute(text('''INSERT dbo.Alarm(pile_id,alarm_code,alarm_level,alarm_description,alarm_source,occurred_at,status)
                    OUTPUT inserted.alarm_id SELECT TOP(1) :pile,alarm_code,default_level,N'接触器反馈异常','MANUAL_ENTRY',DATEADD(hour,-1,SYSDATETIME()),'PROCESSING'
                    FROM dbo.AlarmCodeDict WHERE status='ACTIVE' AND target_type IN ('PILE','BOTH') ORDER BY alarm_code'''),{'pile':pile}).scalar_one()
                staff=c.execute(text('SELECT staff_id FROM dbo.StaffProfile WHERE account_id=:id'),{'id':accounts['demo_engineer_r02']}).scalar_one()
                work=c.execute(text('''INSERT dbo.WorkOrder(alarm_id,engineer_staff_id,assigned_at,accepted_at,arrival_at,accept_deadline,status)
                    OUTPUT inserted.work_order_id VALUES(:alarm,:staff,DATEADD(minute,-30,SYSDATETIME()),DATEADD(minute,-20,SYSDATETIME()),DATEADD(minute,-10,SYSDATETIME()),DATEADD(hour,1,SYSDATETIME()),'PROCESSING')'''),{'alarm':alarm,'staff':staff}).scalar_one()
                now=c.execute(text('SELECT SYSDATETIME()')).scalar_one().isoformat()
                engineer_call('POST',f'/workorders/{work}/repair-materials',json={'request_id':str(uuid4()),'result':'更换接触器后完成通断与绝缘检查',
                    'parts':[{'name':'直流接触器','specification':'1000V / 200A','quantity':1,'reason':'触点烧蚀、反馈异常','replaced_at':now}]})
                inspection=engineer_call('POST','/engineer/inspections',json={'request_id':str(uuid4()),'pile_id':pile,'gun_id':None,'inspected_at':now,
                    'result':'INCOMPLETE','evidence':'已完成外观检查，内部检查待现场许可','reason':'机柜钥匙未到场，未完成内部检查'})['asset_case_id']
                print(f'BROWSER inspection={inspection} workorder={work}; own unused/future/expired/revoked/used/inconsistent coupons',flush=True)
                from rollback_browser import serve
                serve(create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint')),'coupon-wallet')
        print('PASS coupon self scope, roles and live grant, snapshot/time/revoked/missing redemption, station conditions, no other-user/code leakage and no write endpoint')
    finally:
        if transaction.is_active:transaction.rollback()


def run(browser=False):
    if browser:os.environ.update(EV_INSPECTIONS_ENABLED='1',EV_INSPECTION_RECHECK_ENABLED='1',EV_STRUCTURED_PARTS_ENABLED='1')
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=original_rows(c);c.rollback();transaction=c.begin()
        try:verify(c,browser)
        finally:
            if transaction.is_active:transaction.rollback()
            assert assert_original_rows(c,before)=={}
            print('PASS every original row preserved; temporary coupon fixtures fully rolled back')
    engine.dispose()


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--browser',action='store_true');args=parser.parse_args();run(args.browser)
