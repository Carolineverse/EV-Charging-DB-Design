"""Validate permanent scenario behavior without consuming/resetting the scenarios."""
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
  app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'),auth_secret=secrets.token_urlsafe(48))
  account=c.execute(text("SELECT account_id FROM dbo.SysAccount WHERE username='B_DEMO_ENT01'")).scalar_one()
  token,_=app.state.token_service.create(account);client=TestClient(app,headers={'Authorization':f'Bearer {token}'})
  def post(path,status=200,body=None):
   r=client.post('/api/enterprise/'+path,json=body or {'request_id':str(uuid4())});assert r.status_code==status,(path,r.status_code,r.text);return r.json()
  def binding(member):return c.execute(text('SELECT binding_id FROM dbo.EnterpriseCardBinding WHERE fleet_member_id=:id AND effective_end_at IS NULL'),{'id':member}).scalar_one()
  opts=client.get('/api/enterprise/quotas/options').json();ids={m['fleet_member_id'] for m in opts['members']}
  assert {'FA_M01','FA_M02','FA_M03','FA_M05'}<=ids and not ids.intersection({'FA_M04','FA_M06','FA_M07'})
  post(f'vehicle-bindings/{binding("FA_M02")}/end',409);post('fleet-members/FA_M02/leave',409)
  b=binding('FA_M01');post('fleet-members/FA_M01/leave',409);post(f'vehicle-bindings/{b}/end');post('fleet-members/FA_M01/leave')
  body={'request_id':str(uuid4()),'enterprise_card_id':'FA_C03','vehicle_id':'FA_V03','fleet_member_id':'FA_M03'}
  post('vehicle-bindings',body=body);post('vehicle-bindings',409,{**body,'request_id':str(uuid4())})
  q=next(r for r in client.get('/api/enterprise/quotas').json()['items'] if r['enterprise_quota_id']=='FA_Q05')
  edit={'request_id':str(uuid4()),'quota_amount':'99.99','expected_amount':q['quota_amount'],'expected_updated_at':q['updated_at']}
  post('quotas/FA_Q05/adjust',409,edit);post('quotas/FA_Q05/adjust',body={**edit,'quota_amount':'100.00'})
  assert not next(r for r in client.get('/api/enterprise/quotas').json()['items'] if r['enterprise_quota_id']=='FA_Q04')['editable']
  print('PASS all seven scenario visibility and action boundaries')
 finally:tx.rollback();print('All scenario verification actions rolled back; scenarios remain available')
engine.dispose()
