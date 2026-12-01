"""Enterprise fleet/vehicle/quota acceptance; all fixture and business writes roll back."""
import secrets
from decimal import Decimal
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from evplatform.auth import hash_password
engine=create_engine_from_env()
with engine.connect() as c:
    outer=c.begin()
    try:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        def factory():return Session(bind=c,join_transaction_mode='create_savepoint')
        app=create_app(session_factory=factory,auth_secret=secrets.token_urlsafe(48));client=TestClient(app)
        def account(name):return c.execute(text('SELECT account_id FROM dbo.SysAccount WHERE username=:n'),{'n':name}).scalar_one()
        def headers(key):
            t,_=app.state.token_service.create(key);return {'Authorization':f'Bearer {t}'}
        aid=account('B_DEMO_ENT01');owner=headers(aid)
        ent=c.execute(text('SELECT enterprise_id FROM dbo.EnterpriseProfile WHERE account_id=:id'),{'id':aid}).scalar_one()
        other_account=c.execute(text("SELECT TOP(1) account_id FROM dbo.EnterpriseProfile WHERE status='ACTIVE' AND enterprise_id<>:id"),{'id':ent}).scalar_one()
        other=headers(other_account)
        def check(method,path,status=200,body=None,who=None):
            r=client.request(method,'/api'+path,headers=who or owner,json=body)
            assert r.status_code==status,(method,path,r.status_code,r.text)
            return r.json()
        def key():return {'request_id':str(uuid4())}
        for name in ('demo_admin_r01','demo_engineer_r02','demo_settlement_r03','B_DEMO_USER01'):
            h=headers(account(name))
            for path in ('/enterprise/fleet-members','/enterprise/vehicle-bindings','/enterprise/quotas'):
                check('GET',path,403,who=h)
        token=uuid4().hex[:12].upper();uid='UT'+token;member='FT'+token;vehicle='VT'+token
        role=c.execute(text("SELECT role_id FROM dbo.SysRole WHERE role_code='R04'")).scalar_one()
        user_account=c.execute(text('INSERT dbo.SysAccount(username,password_hash,role_id) OUTPUT inserted.account_id VALUES(:n,:hash,:role)'),{'n':'fleet_'+token,'hash':hash_password(secrets.token_urlsafe(32),secrets.token_bytes(16)),'role':role}).scalar_one()
        c.execute(text("""INSERT dbo.UserProfile(user_id,account_id,real_name,phone_ciphertext,phone_hash,real_name_status,registered_at,status)
            VALUES(:id,:account,N'周师傅（回滚验收）',:cipher,:hash,'UNVERIFIED',SYSDATETIME(),'ACTIVE')"""),{'id':uid,'account':user_account,'cipher':bytes(16),'hash':uuid4().hex+uuid4().hex})
        c.execute(text("""INSERT dbo.FleetMember(fleet_member_id,enterprise_id,user_id,member_no,joined_at)
            VALUES(:id,:enterprise,:user,'FLEET-ACCEPT',DATEADD(day,-2,SYSDATETIME()))"""),{'id':member,'enterprise':ent,'user':uid})
        c.execute(text("""INSERT dbo.Vehicle(vehicle_id,enterprise_id,plate_ciphertext,plate_hash,vehicle_model,battery_capacity_kwh,max_charging_power_kw)
            VALUES(:id,:enterprise,:cipher,:hash,N'纯电物流车（回滚验收）',70,120)"""),{'id':vehicle,'enterprise':ent,'cipher':bytes(16),'hash':uuid4().hex+uuid4().hex})
        card=check('POST','/enterprise/cards',201,{'card_no':'FT'+token})['enterprise_card_id']
        assert any(r['fleet_member_id']==member for r in check('GET','/enterprise/fleet-members')['items'])
        assert not any(r['fleet_member_id']==member for r in check('GET','/enterprise/fleet-members',who=other)['items'])
        opts=check('GET','/enterprise/vehicle-bindings/options')
        assert any(r['vehicle_id']==vehicle for r in opts['vehicles'])
        assert all('plate_ciphertext' not in r and 'plate_hash' not in r for r in opts['vehicles'])
        check('POST',f'/enterprise/fleet-members/{member}/profile',404,{**key(),'member_no':'BAD','expected_member_no':'FLEET-ACCEPT'},other)
        edit={**key(),'member_no':'ZHOU-001','expected_member_no':'FLEET-ACCEPT'}
        assert not check('POST',f'/enterprise/fleet-members/{member}/profile',body=edit)['is_idempotent']
        assert check('POST',f'/enterprise/fleet-members/{member}/profile',body=edit)['is_idempotent']
        check('POST',f'/enterprise/fleet-members/{member}/profile',409,{**key(),'member_no':'STALE','expected_member_no':'FLEET-ACCEPT'})
        assert c.execute(text('SELECT user_id FROM dbo.FleetMember WHERE fleet_member_id=:id'),{'id':member}).scalar_one()==uid
        create={**key(),'enterprise_card_id':card,'vehicle_id':vehicle,'fleet_member_id':member}
        check('POST','/enterprise/vehicle-bindings',404,create,other)
        c.execute(text("UPDATE dbo.Vehicle SET status='INACTIVE' WHERE vehicle_id=:id"),{'id':vehicle})
        check('POST','/enterprise/vehicle-bindings',409,create)
        c.execute(text("UPDATE dbo.Vehicle SET status='ACTIVE' WHERE vehicle_id=:id"),{'id':vehicle})
        result=check('POST','/enterprise/vehicle-bindings',body=create);binding=result['binding_id']
        assert check('POST','/enterprise/vehicle-bindings',body=create)['is_idempotent']
        check('POST','/enterprise/vehicle-bindings',409,{**create,**key()})
        check('POST',f'/enterprise/fleet-members/{member}/leave',409,key())
        today=c.execute(text('SELECT CAST(SYSDATETIME() AS date)')).scalar_one();month=today.replace(day=1)
        quota={**key(),'fleet_member_id':member,'quota_month':month.isoformat(),'quota_amount':'100.00'}
        qid=check('POST','/enterprise/quotas',body=quota)['enterprise_quota_id']
        assert check('POST','/enterprise/quotas',body=quota)['is_idempotent']
        check('POST','/enterprise/quotas',409,{**quota,**key()})
        check('POST','/enterprise/quotas',422,{**quota,**key(),'quota_amount':'0.001'})
        check('POST','/enterprise/quotas',422,{**quota,**key(),'quota_month':month.replace(day=2).isoformat()})
        check('POST','/enterprise/quotas',404,{**quota,**key()},other)
        gun=c.execute(text('SELECT TOP(1) g.gun_id,p.station_id FROM dbo.ChargingGun g JOIN dbo.ChargingPile p ON p.pile_id=g.pile_id ORDER BY g.gun_id')).one()
        order=c.execute(text("""INSERT dbo.ChargingOrder(order_type,user_id,gun_id,binding_id,enterprise_quota_id,status,opening_station_id)
            OUTPUT inserted.order_id VALUES('ENTERPRISE',:user,:gun,:binding,:quota,'CREATED',:station)"""),{'user':uid,'gun':gun.gun_id,'binding':binding,'quota':qid,'station':gun.station_id}).scalar_one()
        check('POST',f'/enterprise/vehicle-bindings/{binding}/end',409,key())
        check('POST',f'/enterprise/fleet-members/{member}/leave',409,key())
        # Complete only this isolated order, with times within its actual binding interval.
        c.execute(text("""UPDATE o SET status='PAID',gross_amount=30,discount_amount=5,paid_amount=25,
            start_time=b.effective_start_at,end_time=DATEADD(millisecond,1,b.effective_start_at),settled_at=SYSDATETIME(),priced_at=SYSDATETIME()
            FROM dbo.ChargingOrder o JOIN dbo.EnterpriseCardBinding b ON b.binding_id=o.binding_id WHERE o.order_id=:id"""),{'id':order})
        c.execute(text('UPDATE dbo.EnterpriseQuota SET reserved_amount=10 WHERE enterprise_quota_id=:id'),{'id':qid})
        def qrow():return next(r for r in check('GET','/enterprise/quotas')['items'] if r['enterprise_quota_id']==qid)
        row=qrow();assert Decimal(row['settled_amount'])==Decimal('25.00')
        body={**key(),'quota_amount':'34.99','expected_amount':row['quota_amount'],'expected_updated_at':row['updated_at']}
        check('POST',f'/enterprise/quotas/{qid}/adjust',409,body)
        body={**body,**key(),'quota_amount':'35.00'}
        check('POST',f'/enterprise/quotas/{qid}/adjust',404,body,other)
        assert not check('POST',f'/enterprise/quotas/{qid}/adjust',body=body)['is_idempotent']
        assert check('POST',f'/enterprise/quotas/{qid}/adjust',body=body)['is_idempotent']
        check('POST',f'/enterprise/quotas/{qid}/adjust',409,{**body,**key(),'quota_amount':'99.00'})
        # Historical month: no insert and no adjust, leaving the original value intact.
        past=month.replace(year=month.year-1)
        check('POST','/enterprise/quotas',409,{**quota,**key(),'quota_month':past.isoformat()})
        c.execute(text('UPDATE dbo.EnterpriseQuota SET quota_month=:month WHERE enterprise_quota_id=:id'),{'id':qid,'month':past})
        old=qrow();assert not old['editable']
        check('POST',f'/enterprise/quotas/{qid}/adjust',409,{**key(),'quota_amount':'100','expected_amount':old['quota_amount'],'expected_updated_at':old['updated_at']})
        c.execute(text('UPDATE dbo.EnterpriseQuota SET quota_month=:month WHERE enterprise_quota_id=:id'),{'id':qid,'month':month})
        # A paid status alone is insufficient if device work remains pending or release is unproven.
        for state in ('PENDING','CONFIRMED'):
            savepoint=c.begin_nested()
            try:
                c.execute(text("""INSERT dbo.OrderCommand(order_id,command_type,status,created_at,deadline_at,confirmed_at,processed_event_id,result_hash,result_snapshot)
                    VALUES(:id,'START',:state,SYSDATETIME(),DATEADD(minute,1,SYSDATETIME()),:confirmed,:event,:hash,:snapshot)"""),
                    {'id':order,'state':state,'confirmed':today if state=='CONFIRMED' else None,'event':str(uuid4()) if state=='CONFIRMED' else None,'hash':'0'*64 if state=='CONFIRMED' else None,'snapshot':'{}' if state=='CONFIRMED' else None})
                check('POST',f'/enterprise/vehicle-bindings/{binding}/end',409,key())
                check('POST',f'/enterprise/fleet-members/{member}/leave',409,key())
            finally:savepoint.rollback()
        end=key();check('POST',f'/enterprise/vehicle-bindings/{binding}/end',404,end,other)
        assert not check('POST',f'/enterprise/vehicle-bindings/{binding}/end',body=end)['is_idempotent']
        endtime=c.execute(text('SELECT effective_end_at FROM dbo.EnterpriseCardBinding WHERE binding_id=:id'),{'id':binding}).scalar_one()
        assert check('POST',f'/enterprise/vehicle-bindings/{binding}/end',body=end)['is_idempotent']
        assert c.execute(text('SELECT effective_end_at FROM dbo.EnterpriseCardBinding WHERE binding_id=:id'),{'id':binding}).scalar_one()==endtime
        leave=key();assert not check('POST',f'/enterprise/fleet-members/{member}/leave',body=leave)['is_idempotent']
        assert check('POST',f'/enterprise/fleet-members/{member}/leave',body=leave)['is_idempotent']
        check('POST','/enterprise/vehicle-bindings',409,{**create,**key()})
        check('POST','/enterprise/quotas',409,{**quota,**key(),'quota_month':month.replace(year=month.year+1).isoformat()})
        row=qrow();check('POST',f'/enterprise/quotas/{qid}/adjust',409,{**key(),'quota_amount':'100','expected_amount':row['quota_amount'],'expected_updated_at':row['updated_at']})
        assert c.execute(text('SELECT COUNT(*) FROM dbo.ChargingOrder WHERE order_id=:id AND binding_id=:binding'),{'id':order,'binding':binding}).scalar_one()==1
        assert c.execute(text('SELECT COUNT(*) FROM dbo.EnterpriseCardBinding WHERE binding_id=:id'),{'id':binding}).scalar_one()==1
        assert c.execute(text('SELECT COUNT(*) FROM dbo.FleetMember WHERE fleet_member_id=:id'),{'id':member}).scalar_one()==1
        c.execute(text("UPDATE dbo.EnterpriseProfile SET status='DISABLED' WHERE enterprise_id=:id"),{'id':ent})
        check('GET','/enterprise/quotas',403)
        c.execute(text("UPDATE dbo.EnterpriseProfile SET status='ACTIVE' WHERE enterprise_id=:id"),{'id':ent})
        print('PASS enterprise ownership, five-role isolation, safe fields, member identity preserved, binding retries/conflicts, unfinished order guard, quota amount/month validation, settled plus reserved floor, stale edits, historical readonly, unbind then leave, retired-member guards and retained history')
    finally:outer.rollback();print('All enterprise fixture and business writes rolled back')
    c.rollback()
    assert c.execute(text('SELECT COUNT(*) FROM dbo.FleetMember WHERE fleet_member_id=:id'),{'id':member}).scalar_one()==0
    assert c.execute(text('SELECT COUNT(*) FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':order}).scalar_one()==0
    assert c.execute(text('SELECT COUNT(*) FROM dbo.SysAccount WHERE account_id=:id'),{'id':user_account}).scalar_one()==0
    print('PASS post-rollback fixture absence')
engine.dispose()
