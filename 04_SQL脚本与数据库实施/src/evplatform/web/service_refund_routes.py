from dataclasses import asdict
from decimal import Decimal
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Query
from pydantic import BaseModel,Field,field_validator
from sqlalchemy import text
from evplatform.payments import PaymentError,request_refund,complete_refund
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session
from evplatform.web.service_access import CASE_SCOPE,case_order,values,staff_permission
router=APIRouter()
REFUND=staff_permission('REFUND_HANDLE','ASSIGNED','R03')

@router.get('/service/refund-orders')
def orders(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(REFUND),session=Depends(get_session)):
    args={'account':account.account_id,'case_type':'REFUND','offset':(page-1)*size,'size':size}
    total=session.execute(text(f'SELECT COUNT(*) FROM dbo.ChargingOrder o WHERE {CASE_SCOPE}'),args).scalar_one()
    rows=session.execute(text(f'''SELECT o.order_id,o.status,o.gross_amount,o.paid_amount,o.refund_amount FROM dbo.ChargingOrder o
        WHERE {CASE_SCOPE} ORDER BY o.order_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'''),args).mappings().all()
    return {'items':[values(r) for r in rows],'total':total,'page':page,'size':size}

@router.get('/orders/{order_id}/refund-context')
def context(order_id:int,account=Depends(REFUND),session=Depends(get_session)):
    order=case_order(session,order_id,account,'REFUND')
    payments=session.execute(text('''SELECT p.payment_id,p.pay_channel,p.pay_amount,p.refund_amount,p.pay_time,
        p.pay_amount-p.refund_amount-COALESCE((SELECT SUM(r.refund_amount) FROM dbo.RefundRecord r WHERE r.payment_id=p.payment_id AND r.status='PROCESSING'),0) refundable_amount
        FROM dbo.PaymentRecord p WHERE p.order_id=:id ORDER BY p.payment_id'''),{'id':order_id}).mappings().all()
    refunds=session.execute(text('''SELECT r.refund_id,r.payment_id,r.refund_no,r.refund_amount,r.status,r.reason,r.created_at,r.refunded_at
        FROM dbo.RefundRecord r JOIN dbo.PaymentRecord p ON p.payment_id=r.payment_id WHERE p.order_id=:id ORDER BY r.refund_id DESC'''),{'id':order_id}).mappings().all()
    return {'order':values({k:order[k] for k in ('order_id','status','order_type','gross_amount','paid_amount','refund_amount')}),'payments':[values(r) for r in payments],'refunds':[values(r) for r in refunds]}

class RefundRequest(BaseModel):
    request_id:UUID
    payment_id:int=Field(gt=0,lt=2**63)
    amount:Decimal=Field(gt=0,max_digits=12,decimal_places=2)
    reason:str=Field(min_length=1,max_length=255)
    @field_validator('reason')
    @classmethod
    def trim(cls,v):
        if not v.strip():raise ValueError('请填写退款原因')
        return v.strip()

@router.post('/orders/{order_id}/refunds')
def create(order_id:int,body:RefundRequest,account=Depends(REFUND),session=Depends(get_session)):
    order=case_order(session,order_id,account,'REFUND',True)
    if order['order_type']!='PERSONAL' or order['status']!='PAID':raise HTTPException(409,'仅已结清个人订单可办理余额退款')
    payment=session.execute(text('SELECT pay_channel FROM dbo.PaymentRecord WHERE payment_id=:payment AND order_id=:order'),{'payment':body.payment_id,'order':order_id}).scalar_one_or_none()
    if payment is None:raise HTTPException(404,'支付记录不属于该订单')
    if payment!='BALANCE':raise HTTPException(409,'外部支付退款通道尚未接入，不可在此执行')
    number='WEB-RFD-'+str(body.request_id)
    prior=session.execute(text('SELECT reason FROM dbo.RefundRecord WHERE refund_no=:no'),{'no':number}).first()
    if prior and prior.reason!=body.reason:raise HTTPException(409,'该退款请求编号已用于不同原因')
    try:
        result=request_refund(session,payment_id=body.payment_id,refund_no=number,refund_amount=body.amount,reason=body.reason)
        if not result.is_idempotent:
            session.execute(text('UPDATE dbo.RefundRecord SET created_by=:actor WHERE refund_id=:id AND created_by IS NULL'),{'actor':account.account_id,'id':result.refund_id})
            log_operation(session,'B','RefundRecord',result.refund_id,'BALANCE_REFUND_REQUEST',actor_account_id=account.account_id)
        session.commit()
    except PaymentError as exc:
        session.rollback();raise HTTPException(409,'退款登记失败：金额超过可退余额、订单状态变化或请求内容冲突') from exc
    return values(asdict(result))

@router.post('/refunds/{refund_id}/execute')
def execute(refund_id:int,account=Depends(REFUND),session=Depends(get_session)):
    key=session.execute(text('SELECT p.order_id FROM dbo.RefundRecord r JOIN dbo.PaymentRecord p ON p.payment_id=r.payment_id WHERE r.refund_id=:id'),{'id':refund_id}).scalar_one_or_none()
    if key is None:raise HTTPException(404,'退款事项不存在或未获分派')
    order=case_order(session,key,account,'REFUND',True)
    payment=session.execute(text('SELECT p.pay_channel FROM dbo.RefundRecord r JOIN dbo.PaymentRecord p ON p.payment_id=r.payment_id WHERE r.refund_id=:id'),{'id':refund_id}).scalar_one()
    if order['order_type']!='PERSONAL' or payment!='BALANCE':raise HTTPException(409,'仅原平台钱包退款可在此执行')
    try:
        result=complete_refund(session,refund_id=refund_id,final_status='SUCCESS')
        if not result.is_idempotent:log_operation(session,'B','RefundRecord',refund_id,'BALANCE_REFUND_EXECUTE',actor_account_id=account.account_id)
        session.commit()
    except PaymentError as exc:
        session.rollback();raise HTTPException(409,'退款未执行，请核对钱包状态、可退金额和退款处理状态') from exc
    return values(asdict(result))
