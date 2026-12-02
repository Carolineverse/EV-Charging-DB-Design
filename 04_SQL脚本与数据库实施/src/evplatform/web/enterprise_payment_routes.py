"""Declared transfers and independently matched receipts. No external money movement."""
import hashlib,json,os
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Query
from pydantic import BaseModel,Field,field_validator,model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from evplatform.enterprise_receivables import ReceivableConflict,validate_bill_sources,settle_verified_bill
from evplatform.web.dependencies import get_session
from evplatform.web.enterprise_fleet_routes import enterprise_permission,begin_write,receipt,finish
from evplatform.web.service_access import staff_permission,values
from evplatform.web.enterprise_bill_routes import detail as bill_detail
router=APIRouter()
RECEIVING_ACCOUNTS=tuple(dict.fromkeys(code.strip().upper() for code in os.environ.get('EV_RECEIVING_ACCOUNT_CODES','CNY_MAIN').split(',') if code.strip()))
VIEW=enterprise_permission('MONTHLY_BILL_VIEW');SUBMIT=enterprise_permission('ENTERPRISE_PAYMENT_SUBMIT');REVIEW=staff_permission('ENTERPRISE_RECEIPT_REVIEW','ALL','R01')
def bill(session,key,account=None,lock=False):
 row=session.execute(text(f"SELECT * FROM dbo.EnterpriseSettlement {'WITH (UPDLOCK,HOLDLOCK)' if lock else ''} WHERE enterprise_settlement_id=:id"+(' AND enterprise_id=:enterprise' if account else '')),{'id':key,'enterprise':account.enterprise_id if account else None}).mappings().one_or_none()
 if row is None:raise HTTPException(404,'账单不存在或不属于当前企业')
 return row
def amount(session,key):
 return session.execute(text("""SELECT COALESCE(SUM(r.received_amount),0) FROM dbo.EnterprisePaymentReview r JOIN dbo.EnterprisePaymentSubmission s ON s.submission_id=r.submission_id WHERE s.enterprise_settlement_id=:id AND r.decision='MATCHED'"""),{'id':key}).scalar_one()
def summary(session,row):
 verified=amount(session,row['enterprise_settlement_id']);legacy=bool(row['paid_at'] and verified==0)
 return {'bill':values(row),'legacy_settled':legacy,'verified_amount':None if legacy else str(verified),'remaining_amount':str(Decimal(0) if row['paid_at'] else max(Decimal(0),row['total_amount']-verified))}
SOURCE='''FROM dbo.EnterprisePaymentSubmission s JOIN dbo.EnterpriseSettlement b ON b.enterprise_settlement_id=s.enterprise_settlement_id
 JOIN dbo.EnterpriseProfile e ON e.enterprise_id=b.enterprise_id LEFT JOIN dbo.EnterprisePaymentReview r ON r.submission_id=s.submission_id'''
COLUMNS='''s.*,e.enterprise_name,b.total_amount,b.confirmed_at,b.paid_at,r.payment_review_id,r.decision,r.opinion,r.reviewed_at,r.received_amount,r.received_date,
 CASE WHEN EXISTS(SELECT 1 FROM dbo.EnterprisePaymentSubmission child WHERE child.replaces_submission_id=s.submission_id) THEN 1 ELSE 0 END has_replacement,
 CASE WHEN r.payment_review_id IS NULL THEN 'PENDING' ELSE r.decision END review_state'''
@router.get('/enterprise/monthly-bills/{key}/payments')
def history(key:str,page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(VIEW),session=Depends(get_session)):
 row=bill(session,key,account)
 args={'id':key,'offset':(page-1)*size,'size':size}
 total=session.execute(text('SELECT COUNT(*) FROM dbo.EnterprisePaymentSubmission WHERE enterprise_settlement_id=:id'),args).scalar_one()
 rows=session.execute(text('SELECT '+COLUMNS+' '+SOURCE+' WHERE b.enterprise_settlement_id=:id ORDER BY s.submission_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'),args).mappings().all()
 today=session.execute(text('SELECT CAST(SYSDATETIME() AS date)')).scalar_one()
 return {**summary(session,row),'items':[values(r) for r in rows],'total':total,'page':page,'size':size,'server_date':today}
class Submission(BaseModel):
 request_id:UUID
 payer_name:str=Field(min_length=1,max_length=100)
 payment_amount:Decimal=Field(gt=0,max_digits=12,decimal_places=2)
 payment_date:date
 payment_reference:str=Field(min_length=1,max_length=100)
 remarks:str=Field(default='',max_length=500)
 bill_amount_snapshot:Decimal=Field(gt=0,max_digits=12,decimal_places=2)
 replaces_submission_id:int|None=Field(default=None,gt=0,lt=2**63)
 @field_validator('payer_name','payment_reference','remarks')
 @classmethod
 def trim(cls,v):return v.strip()
@router.post('/enterprise/monthly-bills/{key}/payments')
def create(key:str,body:Submission,account=Depends(SUBMIT),session=Depends(get_session)):
 now=begin_write(session,account);row=bill(session,key,account,True)
 prior=receipt(session,account,'ENTERPRISE_PAYMENT_DECLARE',body,key)
 if prior:return prior
 if not body.payer_name or not body.payment_reference:raise HTTPException(422,'付款人和转账参考号不能为空')
 if body.payment_date>now.date():raise HTTPException(422,'付款日期不能晚于服务器当天')
 if row['confirmed_at'] is None or row['paid_at'] is not None or row['total_amount']<=0:raise HTTPException(409,'仅已确认且尚未结清的正金额账单可申报')
 if row['total_amount']!=body.bill_amount_snapshot:raise HTTPException(409,'账单金额已变化，请刷新核对')
 if not bill_detail(key,1,1,account,session)['consistent']:raise HTTPException(409,'账单明细存在差异，请先核查')
 if body.replaces_submission_id:
  original=session.execute(text("""SELECT s.submission_id FROM dbo.EnterprisePaymentSubmission s JOIN dbo.EnterprisePaymentReview r ON r.submission_id=s.submission_id AND r.decision='RETURNED'
   WHERE s.submission_id=:previous AND s.enterprise_settlement_id=:id"""),{'previous':body.replaces_submission_id,'id':key}).first()
  if not original:raise HTTPException(409,'只能补充本账单已退回的申报')
 try:
  args=body.model_dump();args.update({'request_id':str(body.request_id),'bill':key,'actor':account.account_id,'now':now})
  sid=session.execute(text('''SET NOCOUNT ON; DECLARE @ids TABLE(id bigint); INSERT dbo.EnterprisePaymentSubmission(request_id,enterprise_settlement_id,submitted_by_account_id,payer_name,payment_amount,payment_date,payment_reference,remarks,bill_amount_snapshot,replaces_submission_id,submitted_at)
   OUTPUT inserted.submission_id INTO @ids VALUES(:request_id,:bill,:actor,:payer_name,:payment_amount,:payment_date,:payment_reference,:remarks,:bill_amount_snapshot,:replaces_submission_id,:now); SELECT id FROM @ids; SET NOCOUNT OFF;'''),args).scalar_one()
  return finish(session,account,'ENTERPRISE_PAYMENT_DECLARE','EnterpriseSettlement',key,body,{'submission_id':str(sid)})
 except IntegrityError as exc:session.rollback();raise HTTPException(409,'请求或补充记录已存在，请刷新核对') from exc
@router.get('/admin/enterprise-payment-submissions')
def queue(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),state:Literal['PENDING','MATCHED','RETURNED']|None=None,account=Depends(REVIEW),session=Depends(get_session)):
 condition=" WHERE (:state IS NULL OR (:state='PENDING' AND r.payment_review_id IS NULL) OR r.decision=:state)"
 args={'state':state,'offset':(page-1)*size,'size':size}
 total=session.execute(text('SELECT COUNT(*) '+SOURCE+condition),args).scalar_one()
 rows=session.execute(text('SELECT '+COLUMNS+',r.receiving_account_code,r.bank_transaction_no '+SOURCE+condition+' ORDER BY s.submission_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'),args).mappings().all()
 today=session.execute(text('SELECT CAST(SYSDATETIME() AS date)')).scalar_one()
 return {'items':[values(r) for r in rows],'total':total,'page':page,'size':size,'server_date':today,'receiving_accounts':RECEIVING_ACCOUNTS}
class Review(BaseModel):
 request_id:UUID
 decision:Literal['MATCHED','RETURNED']
 opinion:str=Field(min_length=1,max_length=1000)
 received_amount:Decimal|None=Field(default=None,gt=0,max_digits=12,decimal_places=2)
 received_date:date|None=None
 receiving_account_code:str|None=Field(default=None,min_length=1,max_length=50,pattern=r'^[A-Za-z0-9_-]+$')
 bank_transaction_no:str|None=Field(default=None,min_length=1,max_length=100)
 @field_validator('opinion','bank_transaction_no')
 @classmethod
 def trim(cls,v):return v.strip() if v is not None else None
 @field_validator('receiving_account_code')
 @classmethod
 def account_code(cls,v):return v.upper() if v is not None else None
 @model_validator(mode='after')
 def fields(self):
  bank=(self.received_amount,self.received_date,self.receiving_account_code,self.bank_transaction_no)
  if not self.opinion:raise ValueError('核验意见不能为空')
  if self.decision=='MATCHED' and not all(bank):raise ValueError('匹配须完整填写银行金额日期及交易标识')
  if self.decision=='RETURNED' and any(v is not None for v in bank):raise ValueError('退回不登记到账金额或银行交易')
  return self
@router.post('/admin/enterprise-payment-submissions/{sid}/review')
def review(sid:int,body:Review,account=Depends(REVIEW),session=Depends(get_session)):
 key=session.execute(text('SELECT enterprise_settlement_id FROM dbo.EnterprisePaymentSubmission WHERE submission_id=:id'),{'id':sid}).scalar_one_or_none()
 if key is None:raise HTTPException(404,'付款申报不存在')
 row=bill(session,key,lock=True)
 sub=session.execute(text('SELECT * FROM dbo.EnterprisePaymentSubmission WITH (UPDLOCK,HOLDLOCK) WHERE submission_id=:id'),{'id':sid}).mappings().one()
 prior=receipt(session,account,'ENTERPRISE_RECEIPT_REVIEW',body,sid)
 if prior:return prior
 if session.execute(text('SELECT payment_review_id FROM dbo.EnterprisePaymentReview WHERE submission_id=:id'),{'id':sid}).first():raise HTTPException(409,'申报已核验，不能覆盖原结果')
 now=session.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
 bank_hash=None;verified=amount(session,key);new_flow=None;settled_orders=0
 if body.decision=='MATCHED':
  if body.receiving_account_code not in RECEIVING_ACCOUNTS:raise HTTPException(409,'收款账户编号未配置，请核对平台收款账户')
  if row['confirmed_at'] is None or row['paid_at'] is not None or sub['bill_amount_snapshot']!=row['total_amount']:raise HTTPException(409,'账单未确认、已经结清或金额已变化')
  if body.received_date>now.date():raise HTTPException(422,'银行入账日期不能在未来')
  if body.received_amount!=sub['payment_amount'] or verified+body.received_amount>row['total_amount']:raise HTTPException(409,'到账金额与申报不符或超过待付金额，请退回核查')
  # The bill's snapshot must reconcile before receipt matching.
  from types import SimpleNamespace
  if not bill_detail(key,1,1,SimpleNamespace(enterprise_id=row['enterprise_id']),session)['consistent']:raise HTTPException(409,'账单明细存在差异，请先核查')
  from evplatform.web.enterprise_monthly_generation_routes import provenance,enabled
  new_flow=provenance(session,key)
  if new_flow:
   if not enabled(session):raise HTTPException(503,'新企业月结收款回写尚未启用')
   try:validate_bill_sources(session,row,new_flow,now)
   except ReceivableConflict as exc:raise HTTPException(409,str(exc)) from exc
  bank_hash=hashlib.sha256(json.dumps([body.receiving_account_code,body.received_date.isoformat(),body.bank_transaction_no],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
 try:
  args=body.model_dump();args.update({'request_id':str(body.request_id),'sid':sid,'actor':account.account_id,'now':now,'hash':bank_hash})
  rid=session.execute(text('''SET NOCOUNT ON; DECLARE @ids TABLE(id bigint); INSERT dbo.EnterprisePaymentReview(request_id,submission_id,decision,reviewed_by_account_id,reviewed_at,opinion,received_amount,received_date,receiving_account_code,bank_transaction_no,bank_identity_hash)
   OUTPUT inserted.payment_review_id INTO @ids VALUES(:request_id,:sid,:decision,:actor,:now,:opinion,:received_amount,:received_date,:receiving_account_code,:bank_transaction_no,:hash); SELECT id FROM @ids; SET NOCOUNT OFF;'''),args).scalar_one()
  if body.decision=='MATCHED' and verified+body.received_amount==row['total_amount']:
   if new_flow:
    from evplatform.services import log_operation
    settled_orders=settle_verified_bill(session,row,new_flow,now)
    log_operation(session,'B','EnterpriseSettlement',key,'WEB_ENTERPRISE_BILL_SETTLE',actor_account_id=account.account_id,
     after_data=json.dumps({'payment_review_id':str(rid),'order_count':settled_orders,'source_hash':new_flow['source_hash'],'verified_amount':str(verified+body.received_amount)}))
   session.execute(text('UPDATE dbo.EnterpriseSettlement SET paid_at=:now,payment_reference=:reference,updated_at=:now WHERE enterprise_settlement_id=:id'),{'id':key,'now':now,'reference':'RCPTSET:'+key})
  return finish(session,account,'ENTERPRISE_RECEIPT_REVIEW','EnterprisePaymentSubmission',sid,body,{'payment_review_id':str(rid),'decision':body.decision,'settled_order_count':settled_orders})
 except IntegrityError as exc:session.rollback();raise HTTPException(409,'该银行交易已被核销或请求重复，请核对原记录') from exc
 except ReceivableConflict as exc:session.rollback();raise HTTPException(409,str(exc)) from exc
 except Exception:
  session.rollback();raise
