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
   aid=c.execute(text('SELECT account_id FROM dbo.SysAccount WHERE username=:name'),{'name':name}).scalar_one();t,_=app.state.token_service.create(aid);return {'Authorization':f'Bearer {t}'}
  owner=auth('B_DEMO_ENT01');other=auth('BLK_ENT_01')
  base='/api/enterprise/service-applications'
  def req(method,path='',body=None,h=owner,status=200):
   r=client.request(method,base+path,headers=h,json=body);assert r.status_code==status,(r.status_code,r.text);return r.json()
  for name in ('demo_admin_r01','demo_engineer_r02','demo_settlement_r03','B_DEMO_USER01'):req('GET',h=auth(name),status=403)
  station=req('GET','/options')['stations'][0]['station_id']
  body={'request_id':str(uuid4()),'application_type':'CORPORATE','request_details':'城市配送车队申请月结，预计月用电5000kWh，请核实结算条件。'}
  result=req('POST',body=body);key=result['application_id'];assert not result['is_idempotent']
  assert req('POST',body=body)['is_idempotent']
  req('POST',body={**body,'request_details':'同一编号不同申请'},status=409)
  assert any(r['application_id']==key for r in req('GET')['items'])
  assert not any(r['application_id']==key for r in req('GET',h=other)['items'])
  req('POST',body={**body,'request_id':str(uuid4()),'request_details':'   '},status=422)
  req('POST',body={**body,'request_id':str(uuid4()),'station_id':station},status=422)
  price={**body,'request_id':str(uuid4()),'application_type':'ENTERPRISE_PRICE'}
  req('POST',body=price,status=422)
  req('POST',body={**price,'station_id':'NO_SUCH_STATION'},status=409)
  p=req('POST',body={**price,'station_id':station});assert p['status']=='PENDING'
  before=c.execute(text('SELECT COUNT(*) FROM dbo.BillingRuleVersion')).scalar_one()
  c.execute(text("""UPDATE rp SET status=0 FROM dbo.RolePermission rp JOIN dbo.SysPermission p ON p.permission_id=rp.permission_id JOIN dbo.SysRole r ON r.role_id=rp.role_id WHERE r.role_code='R05' AND p.permission_code='CORPORATE_SETTLEMENT_APPLY'"""))
  assert req('GET','/options')['application_types']==['ENTERPRISE_PRICE']
  assert all(r['application_type']=='ENTERPRISE_PRICE' for r in req('GET')['items'])
  req('POST',body={**body,'request_id':str(uuid4())},status=403)
  nav=client.get('/api/navigation',headers=owner).json()
  assert any(i['path']=='/enterprise/service-applications' for g in nav['groups'] for i in g['items'])
  c.execute(text("""UPDATE rp SET status=0 FROM dbo.RolePermission rp JOIN dbo.SysPermission p ON p.permission_id=rp.permission_id JOIN dbo.SysRole r ON r.role_id=rp.role_id WHERE r.role_code='R05' AND p.permission_code='ENTERPRISE_PRICE_APPLY'"""))
  req('GET',status=403)
  assert c.execute(text('SELECT COUNT(*) FROM dbo.BillingRuleVersion')).scalar_one()==before
  assert c.execute(text('SELECT reviewed_at FROM dbo.EnterpriseServiceApplication WHERE application_id=:id'),{'id':key}).scalar_one() is None
  print('PASS roles, enterprise ownership, two independent permissions, menu fallback, validation, retry, conflict, no automatic approval or tariff change')
 finally:tx.rollback();print('All service application test writes and permission changes rolled back')
engine.dispose()
