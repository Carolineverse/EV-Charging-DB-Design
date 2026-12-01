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
   aid=c.execute(text('SELECT account_id FROM dbo.SysAccount WHERE username=:n'),{'n':name}).scalar_one();token,_=app.state.token_service.create(aid);return {'Authorization':f'Bearer {token}'}
  admin=auth('demo_admin_r01');owner=auth('B_DEMO_ENT01');other=auth('BLK_ENT_01');base='/api/admin/enterprise-service-applications'
  def req(method,path='',body=None,h=admin,status=200):
   r=client.request(method,base+path,headers=h,json=body);assert r.status_code==status,(path,r.status_code,r.text);return r.json()
  for name in ('demo_engineer_r02','demo_settlement_r03','B_DEMO_USER01','B_DEMO_ENT01'):req('GET',h=auth(name),status=403)
  count=c.execute(text('SELECT COUNT(*) FROM dbo.BillingRuleVersion')).scalar_one()
  def create(kind):
   data={'request_id':str(uuid4()),'application_type':kind,'request_details':'审核回滚验收，请核实车队预计用量与结算条件。'}
   if kind=='ENTERPRISE_PRICE':data['station_id']=client.get('/api/enterprise/service-applications/options',headers=owner).json()['stations'][0]['station_id']
   r=client.post('/api/enterprise/service-applications',headers=owner,json=data);assert r.status_code==200,r.text;return r.json()['application_id']
  for kind,decision in [('CORPORATE','APPROVED'),('ENTERPRISE_PRICE','REJECTED')]:
   key=create(kind);row=next(r for r in req('GET')['items'] if r['application_id']==key)
   body={'request_id':str(uuid4()),'decision':decision,'opinion':'已核对申请，按本次核实结论处理。','expected_fingerprint':row['fingerprint']}
   req('POST',f'/{key}/review',body={**body,'opinion':'   '},status=422)
   req('POST',f'/{key}/review',body={**body,'expected_fingerprint':'0'*64},status=409)
   assert not req('POST',f'/{key}/review',body=body)['is_idempotent']
   before=c.execute(text('SELECT reviewed_at FROM dbo.EnterpriseServiceApplication WHERE application_id=:id'),{'id':key}).scalar_one()
   assert req('POST',f'/{key}/review',body=body)['is_idempotent']
   assert req('POST',f'/{key}/review',body={**body,'request_id':str(uuid4())})['is_idempotent']
   req('POST',f'/{key}/review',body={**body,'opinion':'覆盖旧意见'},status=409)
   req('POST',f'/{key}/review',body={**body,'request_id':str(uuid4()),'decision':'REJECTED' if decision=='APPROVED' else 'APPROVED'},status=409)
   assert c.execute(text('SELECT reviewed_at FROM dbo.EnterpriseServiceApplication WHERE application_id=:id'),{'id':key}).scalar_one()==before
   assert any(r['application_id']==key and r['status']==decision for r in client.get('/api/enterprise/service-applications',headers=owner).json()['items'])
   assert not any(r['application_id']==key for r in client.get('/api/enterprise/service-applications',headers=other).json()['items'])
  req('POST','/999999999/review',body=body,status=404)
  assert c.execute(text('SELECT COUNT(*) FROM dbo.BillingRuleVersion')).scalar_one()==count
  c.execute(text("UPDATE rp SET status=0 FROM dbo.RolePermission rp JOIN dbo.SysPermission p ON p.permission_id=rp.permission_id WHERE p.permission_code='ENTERPRISE_SERVICE_REVIEW'"))
  req('GET',status=403);req('POST',f'/{key}/review',body=body,status=403)
  print('PASS separate reviewer role, approve/reject, blank opinion, stale content, retry once, immutable original result/time, enterprise visibility, live revocation, no automatic tariff changes')
 finally:tx.rollback();print('All application and permission test writes rolled back; user applications untouched')
engine.dispose()
