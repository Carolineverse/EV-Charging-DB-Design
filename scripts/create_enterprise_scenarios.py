"""Additive enterprise acceptance scenarios. Default rollback; --apply persists only new rows."""
import argparse,json,secrets
from datetime import timedelta
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.auth import hash_password
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
MARK='FLEET_SCENARIOS_V1'
def run(apply=False):
 engine=create_engine_from_env()
 with engine.connect() as c:
  transaction=c.begin()
  try:
   assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
   if c.execute(text("SELECT log_id FROM dbo.OperationLog WHERE object_type='AcceptanceFixture' AND object_id=:id"),{'id':MARK}).first():
    print('Fixture already exists; preserved without resetting user progress');return
   for table,column,prefix in [('SysAccount','username','fleet_accept_%'),('FleetMember','fleet_member_id','FA_M%'),('Vehicle','vehicle_id','FA_V%'),('EnterpriseCard','enterprise_card_id','FA_C%'),('EnterpriseQuota','enterprise_quota_id','FA_Q%'),('ChargingPile','pile_id','FA_PILE')]:
    assert not c.execute(text(f'SELECT TOP(1) {column} FROM dbo.{table} WHERE {column} LIKE :prefix'),{'prefix':prefix}).first(),f'Collision in {table}'
   owner=c.execute(text("SELECT a.account_id,e.enterprise_id,e.enterprise_name FROM dbo.SysAccount a JOIN dbo.EnterpriseProfile e ON e.account_id=a.account_id WHERE a.username='B_DEMO_ENT01' AND e.status='ACTIVE'")).one()
   other=c.execute(text("SELECT TOP(1) a.account_id,a.username,e.enterprise_id,e.enterprise_name FROM dbo.SysAccount a JOIN dbo.EnterpriseProfile e ON e.account_id=a.account_id WHERE e.enterprise_id<>:id AND e.status='ACTIVE' AND a.status=1 ORDER BY a.account_id"),{'id':owner.enterprise_id}).one()
   now=c.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one();month=now.date().replace(day=1);past=(month-timedelta(days=1)).replace(day=1)
   role=c.execute(text("SELECT role_id FROM dbo.SysRole WHERE role_code='R04'")).scalar_one()
   station=c.execute(text("SELECT station_id FROM dbo.ChargingStation WHERE station_id='QH_MAINT_ST'")).scalar_one()
   c.execute(text("""INSERT dbo.ChargingPile(pile_id,station_id,device_model,rated_power_kw,communication_protocol,commissioned_date,warranty_end_date,status,reported_status)
     VALUES('FA_PILE',:station,N'物流车队直流充电机',120,N'验收场景设备，未连接物理桩','20260101','20280101','OCCUPIED','OCCUPIED')"""),{'station':station})
   c.execute(text("""INSERT dbo.ChargingGun(gun_id,pile_id,gun_sequence,gun_type,interface_standard,max_output_power_kw,status)
     VALUES('FA_GUN','FA_PILE',1,'DC_FAST',N'GB/T',120,'OCCUPIED')"""))
   result=[]
   names=['张晨','李航','王悦','陈宁','赵磊','孙晓','杜明']
   for i,name in enumerate(names,1):
    enterprise=other.enterprise_id if i==7 else owner.enterprise_id
    uid=f'FA_U{i:02}';mid=f'FA_M{i:02}';vid=f'FA_V{i:02}';card=f'FA_C{i:02}';qid=f'FA_Q{i:02}'
    account=c.execute(text('INSERT dbo.SysAccount(username,password_hash,role_id) OUTPUT inserted.account_id VALUES(:name,:hash,:role)'),{'name':f'fleet_accept_{i:02}','hash':hash_password(secrets.token_urlsafe(40),secrets.token_bytes(16)),'role':role}).scalar_one()
    c.execute(text("""INSERT dbo.UserProfile(user_id,account_id,real_name,phone_ciphertext,phone_hash,real_name_status,registered_at,status)
     VALUES(:id,:account,:name,:cipher,:hash,'UNVERIFIED',:now,'ACTIVE')"""),{'id':uid,'account':account,'name':name,'cipher':secrets.token_bytes(32),'hash':uuid4().hex+uuid4().hex,'now':now-timedelta(days=90)})
    joined=now+timedelta(days=7) if i==6 else now-timedelta(days=60)
    left=now-timedelta(days=10) if i==4 else None
    c.execute(text('INSERT dbo.FleetMember(fleet_member_id,enterprise_id,user_id,member_no,joined_at,left_at) VALUES(:id,:e,:u,:no,:joined,:left)'),{'id':mid,'e':enterprise,'u':uid,'no':f'JD-{i:03}','joined':joined,'left':left})
    c.execute(text("""INSERT dbo.Vehicle(vehicle_id,enterprise_id,plate_ciphertext,plate_hash,vehicle_model,battery_capacity_kwh,max_charging_power_kw,status)
     VALUES(:id,:e,:cipher,:hash,:model,72,120,:status)"""),{'id':vid,'e':enterprise,'cipher':secrets.token_bytes(32),'hash':uuid4().hex+uuid4().hex,'model':'冷链纯电轻卡' if i==2 else '城市配送纯电厢式车','status':'INACTIVE' if i==6 else 'ACTIVE'})
    c.execute(text('INSERT dbo.EnterpriseCard(enterprise_card_id,enterprise_id,card_no,status) VALUES(:id,:e,:no,:status)'),{'id':card,'e':enterprise,'no':f'JINGBEI-FLEET-{i:04}','status':'CANCELLED' if i==6 else 'ACTIVE'})
    if i!=6:c.execute(text("INSERT dbo.EnterpriseQuota(enterprise_quota_id,fleet_member_id,quota_month,quota_amount,reserved_amount) VALUES(:id,:m,:month,:amount,:reserved)"),{'id':qid,'m':mid,'month':past if i==4 else month,'amount':300 if i==5 else 500,'reserved':20 if i==5 else 0})
    binding=None;order=None
    if i in (1,2,4,5):
     binding=c.execute(text('INSERT dbo.EnterpriseCardBinding(enterprise_card_id,vehicle_id,fleet_member_id,effective_start_at,effective_end_at) OUTPUT inserted.binding_id VALUES(:card,:v,:m,:start,:end)'),{'card':card,'v':vid,'m':mid,'start':now-timedelta(days=50),'end':left if i==4 else None}).scalar_one()
    if i in (2,4,5):
     paid=i!=2
     start=now-timedelta(days=20) if i==4 else (now-timedelta(minutes=25) if i==2 else now-timedelta(hours=3))
     order=c.execute(text("""INSERT dbo.ChargingOrder(order_type,user_id,gun_id,binding_id,enterprise_quota_id,start_time,end_time,energy_kwh,status,gross_amount,discount_amount,paid_amount,settled_at,priced_at,opening_station_id,device_released_at)
      OUTPUT inserted.order_id VALUES('ENTERPRISE',:u,'FA_GUN',:b,:q,:start,:end,:energy,:status,:gross,:discount,:paid,:settled,:priced,:station,:released)"""),{'u':uid,'b':binding,'q':qid,'start':start,'end':start+timedelta(minutes=45) if paid else None,'energy':20 if paid else 8,'status':'PAID' if paid else 'CHARGING','gross':100 if paid else 0,'discount':20 if paid else 0,'paid':80 if paid else 0,'settled':start+timedelta(minutes=45) if paid else None,'priced':start+timedelta(minutes=45) if paid else None,'station':station,'released':start+timedelta(minutes=45) if paid else None}).scalar_one()
    result.append({'name':name,'member':mid,'binding':binding,'order':order,'quota':qid if i!=6 else None})
   # No changes to existing members, assignments, quotas, wallets or permissions.
   def factory():return Session(bind=c,join_transaction_mode='create_savepoint')
   app=create_app(session_factory=factory,auth_secret=secrets.token_urlsafe(48));client=TestClient(app)
   def headers(a):
    token,_=app.state.token_service.create(a);return {'Authorization':f'Bearer {token}'}
   opts=client.get('/api/enterprise/quotas/options',headers=headers(owner.account_id));assert opts.status_code==200,opts.text
   ids={r['fleet_member_id'] for r in opts.json()['members']}
   assert {'FA_M01','FA_M02','FA_M03','FA_M05'}<=ids
   assert not ids.intersection({'FA_M04','FA_M06','FA_M07'})
   foreign=client.get('/api/enterprise/quotas/options',headers=headers(other.account_id)).json()
   assert 'FA_M07' in {r['fleet_member_id'] for r in foreign['members']}
   rows=client.get('/api/enterprise/quotas',headers=headers(owner.account_id)).json()['items']
   q=next(r for r in rows if r['enterprise_quota_id']=='FA_Q05');assert str(q['settled_amount'])=='80.00' and str(q['reserved_amount'])=='20.00'
   c.execute(text("""INSERT dbo.OperationLog(module_code,object_type,object_id,action_code,actor_type,actor_account_id,occurred_at,after_data)
    VALUES('A2','AcceptanceFixture',:id,'CREATE','HUMAN',:actor,SYSDATETIME(),:data)"""),{'id':MARK,'actor':owner.account_id,'data':json.dumps({'scenarios':result,'other_enterprise_username':other.username},ensure_ascii=False)})
   print(json.dumps({'scenarios':result,'other_enterprise_username':other.username,'validation':'PASS scoped options and 80+20 quota floor'},ensure_ascii=True))
   if apply:transaction.commit();print('COMMITTED additive fixture')
   else:transaction.rollback();print('DRY RUN: all additions rolled back')
  finally:
   if transaction.is_active:transaction.rollback()
 engine.dispose()
if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');run(parser.parse_args().apply)
