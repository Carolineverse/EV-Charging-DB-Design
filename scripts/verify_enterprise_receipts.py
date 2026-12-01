"""Receipt workflow acceptance: all business writes roll back, no legacy suite."""
import secrets
from uuid import uuid4
from unittest.mock import patch
from sqlalchemy.exc import DBAPIError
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
  owner=auth('B_DEMO_ENT01');admin=auth('demo_admin_r01');other=auth('BLK_ENT_01')
  def req(method,path,h=owner,body=None,status=200):
   r=client.request(method,'/api'+path,headers=h,json=body);assert r.status_code==status,(path,r.status_code,r.text);return r.json()
  source=c.execute(text("SELECT TOP(1) o.*,b.fleet_member_id,b.vehicle_id FROM dbo.ChargingOrder o JOIN dbo.EnterpriseCardBinding b ON b.binding_id=o.binding_id WHERE b.fleet_member_id='FA_M04' AND o.status='PAID' ORDER BY o.order_id DESC")).mappings().one()
  month=source['end_time'].date().replace(day=1);bid='RP'+uuid4().hex[:18]
  c.execute(text('''INSERT dbo.EnterpriseSettlement(enterprise_settlement_id,enterprise_id,billing_period_start,total_order_count,total_energy_kwh,total_amount,generated_at)
   VALUES(:id,'B_DEMO_ENT01',:month,1,:energy,80,DATEADD(minute,-2,SYSDATETIME()))'''),{'id':bid,'month':month,'energy':source['energy_kwh']})
  c.execute(text('INSERT dbo.EnterpriseSettlementDetail(enterprise_settlement_id,order_id,fleet_member_id,vehicle_id,payable_amount,energy_kwh) VALUES(:id,:order,:member,:vehicle,80,:energy)'),{'id':bid,'order':source['order_id'],'member':source['fleet_member_id'],'vehicle':source['vehicle_id'],'energy':source['energy_kwh']})
  path=f'/enterprise/monthly-bills/{bid}/payments';today=req('GET',path)['server_date']
  def declare(amount='48.00',previous=None):return {'request_id':str(uuid4()),'payer_name':'京北城市配送有限公司','payment_amount':amount,'payment_date':today,'payment_reference':'TRANSFER-'+str(uuid4()),'bill_amount_snapshot':'80.00','replaces_submission_id':previous}
  req('POST',path,body=declare(),status=409)
  req('POST',f'/enterprise/monthly-bills/{bid}/confirm')
  req('GET',path,other,status=404)
  req('POST',path,other,declare(),404)
  for name in ('B_DEMO_USER01','demo_engineer_r02','demo_settlement_r03'):req('GET','/admin/enterprise-payment-submissions',auth(name),status=403)
  req('POST',path,body={**declare(),'payment_amount':'0.001'},status=422)
  req('POST',path,body={**declare(),'payer_name':'  '},status=422)
  req('POST',path,body={**declare(),'payment_date':'2099-01-01'},status=422)
  req('POST',path,body={**declare(),'bill_amount_snapshot':'81.00'},status=409)
  excessive=req('POST',path,body=declare('80.01'))['submission_id']
  req('POST',f'/admin/enterprise-payment-submissions/{excessive}/review',admin,{'request_id':str(uuid4()),'decision':'MATCHED','opinion':'超额核验应被阻止','received_amount':'80.01','received_date':today,'receiving_account_code':'CNY_MAIN','bank_transaction_no':'OVER-'+str(uuid4())},409)
  initial=declare('1.00');sid=req('POST',path,body=initial)['submission_id']
  assert req('POST',path,body=initial)['is_idempotent']
  req('POST',path,body={**initial,'payment_amount':'2.00'},status=409)
  end=f'/admin/enterprise-payment-submissions/{sid}/review'
  returned={'request_id':str(uuid4()),'decision':'RETURNED','opinion':'转账参考不完整，请补充准确金额及流水号。'}
  req('POST',end,owner,returned,403);req('POST',end,admin,returned)
  assert req('POST',end,admin,returned)['is_idempotent']
  body=declare(previous=int(sid));sid1=req('POST',path,body=body)['submission_id']
  req('POST',path,body=declare(previous=int(sid)),status=409)
  def match(sid,amount,bank):return {'request_id':str(uuid4()),'decision':'MATCHED','opinion':'核对银行流水日期、付款方及金额一致。','received_amount':amount,'received_date':today,'receiving_account_code':'CNY_MAIN','bank_transaction_no':bank}
  bank='BANK-'+str(uuid4());m=match(sid1,'48.00',bank);end1=f'/admin/enterprise-payment-submissions/{sid1}/review'
  req('POST',end1,admin,{**m,'received_amount':'47.99'},409)
  req('POST',end1,admin,{**m,'receiving_account_code':'UNREGISTERED'},409)
  req('POST',end1,admin,m);assert req('POST',end1,admin,m)['is_idempotent']
  state=req('GET',path);assert state['verified_amount']=='48.00' and state['remaining_amount']=='32.00' and state['bill']['paid_at'] is None
  sid2=req('POST',path,body=declare('32.00'))['submission_id'];end2=f'/admin/enterprise-payment-submissions/{sid2}/review'
  req('POST',end2,admin,match(sid2,'32.00',bank),409)
  assert req('GET',path)['remaining_amount']=='32.00'
  m2=match(sid2,'32.00','BANK-'+str(uuid4()))
  with patch('evplatform.web.enterprise_payment_routes.finish',side_effect=RuntimeError('injected audit failure')):
   try:req('POST',end2,admin,m2)
   except RuntimeError:pass
   else:raise AssertionError('Expected injected failure')
  rollback_state=req('GET',path);assert rollback_state['bill']['paid_at'] is None and rollback_state['remaining_amount']=='32.00'
  req('POST',end2,admin,m2)
  state=req('GET',path);assert state['verified_amount']=='80.00' and state['remaining_amount']=='0' and state['bill']['paid_at'] is not None
  timestamp=state['bill']['paid_at'];assert req('POST',end2,admin,m2)['is_idempotent'];assert req('GET',path)['bill']['paid_at']==timestamp
  req('POST',path,body=declare('1.00'),status=409)
  old=req('GET','/enterprise/monthly-bills/B_DEMO_ES01/payments');assert old['legacy_settled'] and old['items']==[]
  print('PASS own enterprise, roles, confirmed bill guard, precision/date checks, correction history, partial/full matching, duplicate bank rejection, retry once, legacy settlement preserved')
 finally:tx.rollback();print('All receipt workflow writes rolled back')
# Exercise the two immutable-history triggers on fresh rollback-owned rows only.
for table,error in [('EnterprisePaymentSubmission','52946'),('EnterprisePaymentReview','52947')]:
 with engine.connect() as c:
  tx=c.begin();request_id=str(uuid4())
  try:
   sid=c.execute(text("""SET NOCOUNT ON; DECLARE @ids TABLE(id bigint); INSERT dbo.EnterprisePaymentSubmission(request_id,enterprise_settlement_id,submitted_by_account_id,payer_name,payment_amount,payment_date,payment_reference,bill_amount_snapshot)
    OUTPUT inserted.submission_id INTO @ids SELECT :request,'B_DEMO_ES01',a.account_id,N'回滚保护验收',1,CAST(SYSDATETIME() AS date),'ROLLBACK',5 FROM dbo.SysAccount a WHERE a.username='B_DEMO_ENT01'; SELECT id FROM @ids; SET NOCOUNT OFF;"""),{'request':request_id}).scalar_one()
   if table=='EnterprisePaymentReview':
    c.execute(text("INSERT dbo.EnterprisePaymentReview(request_id,submission_id,decision,reviewed_by_account_id,opinion) SELECT :request,:sid,'RETURNED',account_id,N'回滚保护验收' FROM dbo.SysAccount WHERE username='demo_admin_r01'"),{'request':str(uuid4()),'sid':sid})
   column='remarks' if table=='EnterprisePaymentSubmission' else 'opinion'
   try:c.execute(text(f"UPDATE dbo.{table} SET {column}=N'禁止改写' WHERE submission_id=:id"),{'id':sid})
   except DBAPIError as exc:assert error in str(exc),str(exc)
   else:raise AssertionError('Immutable history trigger did not reject write')
  finally:tx.rollback()
  c.rollback()
  assert c.execute(text('SELECT COUNT(*) FROM dbo.EnterprisePaymentSubmission WHERE request_id=:id'),{'id':request_id}).scalar_one()==0
print('PASS both immutable triggers and post-rollback absence')
engine.dispose()
