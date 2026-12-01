import secrets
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
  def headers(name):
   aid=c.execute(text('SELECT account_id FROM dbo.SysAccount WHERE username=:name'),{'name':name}).scalar_one();t,_=app.state.token_service.create(aid);return {'Authorization':f'Bearer {t}'}
  owner=headers('B_DEMO_ENT01');path='/api/enterprise/monthly-bills/B_DEMO_ES01'
  response=client.get(path,headers=owner);assert response.status_code==200,response.text
  data=response.json();assert data['bill']['enterprise_settlement_id']=='B_DEMO_ES01';assert data['total']==1
  for name in ['demo_admin_r01','demo_engineer_r02','demo_settlement_r03','B_DEMO_USER01']:
   assert client.get(path,headers=headers(name)).status_code==403
  other=c.execute(text("SELECT TOP(1) a.username FROM dbo.SysAccount a JOIN dbo.EnterpriseProfile e ON e.account_id=a.account_id WHERE a.username<>'B_DEMO_ENT01' AND e.status='ACTIVE' AND a.status=1 ORDER BY a.account_id")).scalar_one()
  assert client.get(path,headers=headers(other)).status_code==404
  assert client.get(path+'?page=0',headers=owner).status_code==422
  assert client.get('/api/enterprise/monthly-bills/MISSING',headers=owner).status_code==404
  c.execute(text("UPDATE dbo.EnterpriseSettlement SET total_amount=total_amount+1 WHERE enterprise_settlement_id='B_DEMO_ES01'"))
  assert not client.get(path,headers=owner).json()['consistent']
  print('PASS own bill snapshots, five-role/cross-enterprise access, pagination, missing bill, discrepancy warning')
 finally:tx.rollback();print('All acceptance changes rolled back')
engine.dispose()
