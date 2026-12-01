import secrets
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
engine=create_engine_from_env()
with engine.connect() as c:
 tx=c.begin()
 try:
  assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
  app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'),auth_secret=secrets.token_urlsafe(48));client=TestClient(app)
  def auth(name):
   aid=c.execute(text('SELECT account_id FROM dbo.SysAccount WHERE username=:n'),{'n':name}).scalar_one();t,_=app.state.token_service.create(aid);return {'Authorization':f'Bearer {t}'}
  owner=auth('B_DEMO_ENT01');driver=auth('B_DEMO_USER01');other=auth('fleet_accept_07')
  # Newly-created rollback recipient has no membership; never alter historical membership.
  aid=c.execute(text("INSERT dbo.SysAccount(username,password_hash,role_id) OUTPUT inserted.account_id SELECT :name,:hash,role_id FROM dbo.SysRole WHERE role_code='R04'"),{'name':'invite_'+uuid4().hex[:12],'hash':'unusable-fixture-credential'}).scalar_one()
  uid='IV'+uuid4().hex[:18]
  c.execute(text("INSERT dbo.UserProfile(user_id,account_id,real_name,phone_ciphertext,phone_hash,real_name_status,registered_at,status) VALUES(:u,:a,N'邀请验收司机',:cipher,:hash,'UNVERIFIED',SYSDATETIME(),'ACTIVE')"),{'u':uid,'a':aid,'cipher':bytes(16),'hash':uuid4().hex+uuid4().hex})
  name=c.execute(text('SELECT username FROM dbo.SysAccount WHERE account_id=:a'),{'a':aid}).scalar_one();t,_=app.state.token_service.create(aid);recipient={'Authorization':f'Bearer {t}'}
  def req(method,path,h=owner,body=None,status=200):
   r=client.request(method,'/api'+path,headers=h,json=body);assert r.status_code==status,(path,r.status_code,r.text);return r.json()
  base='/enterprise/fleet-invitations';body={'username':name,'request_id':str(uuid4())}
  req('POST',base,driver,body,403)
  key=req('POST',base,body=body)['invitation_id'];assert req('POST',base,body=body)['is_idempotent']
  req('POST',base,body={**body,'request_id':str(uuid4())},status=409)
  req('POST',f'/me/fleet-invitations/{key}/respond',other,{'decision':'ACCEPTED'},404)
  assert any(r['invitation_id']==key for r in req('GET','/me/fleet-invitations',recipient)['items'])
  result=req('POST',f'/me/fleet-invitations/{key}/respond',recipient,{'decision':'ACCEPTED'});mid=result['fleet_member_id'];assert mid
  assert req('POST',f'/me/fleet-invitations/{key}/respond',recipient,{'decision':'ACCEPTED'})['is_idempotent']
  assert c.execute(text('SELECT COUNT(*) FROM dbo.FleetMember WHERE user_id=:u AND left_at IS NULL'),{'u':uid}).scalar_one()==1
  req('POST',f'/me/fleet-invitations/{key}/respond',recipient,{'decision':'DECLINED'},409)
  req('POST',base+f'/{key}/cancel',status=409)
  key2=req('POST',base,body={'username':'B_DEMO_USER01','request_id':str(uuid4())})['invitation_id']
  req('POST',f'/me/fleet-invitations/{key2}/respond',driver,{'decision':'ACCEPTED'},409)
  req('POST',f'/me/fleet-invitations/{key2}/respond',driver,{'decision':'DECLINED'})
  key3=req('POST',base,body={'username':name,'request_id':str(uuid4())})['invitation_id']
  req('POST',base+f'/{key3}/cancel');assert req('POST',base+f'/{key3}/cancel')['is_idempotent']
  req('POST',f'/me/fleet-invitations/{key3}/respond',recipient,{'decision':'ACCEPTED'},409)
  key4=req('POST',base,body={'username':name,'request_id':str(uuid4())})['invitation_id']
  c.execute(text('UPDATE dbo.FleetInvitation SET created_at=DATEADD(day,-8,SYSDATETIME()),expires_at=DATEADD(day,-1,SYSDATETIME()) WHERE invitation_id=:id'),{'id':key4})
  req('POST',f'/me/fleet-invitations/{key4}/respond',recipient,{'decision':'ACCEPTED'},409)
  assert any(r['invitation_id']==key4 and r['status']=='EXPIRED' for r in req('GET','/me/fleet-invitations',recipient)['items'])
  req('POST',base,body={'username':name,'request_id':str(uuid4())})
  print('PASS invite, own consent, scope, existing membership guard, retries, decline, cancel, expiry, resend')
 finally:tx.rollback();print('All invitation test writes rolled back')
engine.dispose()
