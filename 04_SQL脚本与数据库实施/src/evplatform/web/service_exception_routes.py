import json
from uuid import UUID
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query
from pydantic import BaseModel,Field,field_validator
from sqlalchemy import text
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session
from evplatform.web.service_access import CASE_SCOPE,case_order,values,staff_permission
router=APIRouter()
EXCEPTION=staff_permission('CHARGING_EXCEPTION_HANDLE','ASSIGNED','R03')

@router.get('/service/order-exceptions')
def cases(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(EXCEPTION),session=Depends(get_session)):
    params={'account':account.account_id,'case_type':'ORDER_EXCEPTION','offset':(page-1)*size,'size':size}
    total=session.execute(text(f'SELECT COUNT(*) FROM dbo.ChargingOrder o WHERE {CASE_SCOPE}'),params).scalar_one()
    rows=session.execute(text(f'''SELECT o.order_id,o.gun_id,o.status,o.created_at FROM dbo.ChargingOrder o
        WHERE {CASE_SCOPE} ORDER BY o.order_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'''),params).mappings().all()
    return {'items':[values(r) for r in rows],'total':total,'page':page,'size':size}

@router.get('/orders/{order_id}/exception-context')
def context(order_id:int,account=Depends(EXCEPTION),session=Depends(get_session)):
    order=case_order(session,order_id,account,'ORDER_EXCEPTION')
    commands=session.execute(text('SELECT command_type,status,created_at,deadline_at,confirmed_at,last_error FROM dbo.OrderCommand WHERE order_id=:id ORDER BY command_id'),{'id':order_id}).mappings().all()
    samples=session.execute(text('SELECT TOP(20) sample_id,collected_at,cumulative_kwh,sample_type,validation_status,invalid_reason FROM dbo.ChargingMeterSample WHERE order_id=:id ORDER BY collected_at DESC,sample_id DESC'),{'id':order_id}).mappings().all()
    notes=session.execute(text("""SELECT l.occurred_at,l.after_data,f.staff_name
        FROM dbo.OperationLog l LEFT JOIN dbo.StaffProfile f ON f.account_id=l.actor_account_id
        WHERE l.object_type='ChargingOrder' AND l.object_id=:id AND l.action_code='EXCEPTION_NOTE' ORDER BY l.log_id"""),{'id':str(order_id)}).mappings().all()
    return {'order':values({k:order[k] for k in ('order_id','status','gun_id','start_time','end_time','energy_kwh','priced_at','device_released_at','gross_amount','paid_amount','refund_amount')}),
        'commands':[values(r) for r in commands],'samples':[values(r) for r in samples],
        'notes':[{'at':r['occurred_at'],'staff_name':r['staff_name'],**json.loads(r['after_data'])} for r in notes]}

class NoteRequest(BaseModel):
    request_id:UUID
    category:Literal['DEVICE_TIMEOUT','METERING_MISSING','BILLING_QUESTION','PAYMENT_QUESTION','OTHER']
    opinion:str=Field(min_length=1,max_length=1000)
    evidence:str=Field(default='',max_length=500)
    @field_validator('opinion','evidence')
    @classmethod
    def trim(cls,v):return v.strip()

@router.post('/orders/{order_id}/exception-actions')
def record_note(order_id:int,body:NoteRequest,account=Depends(EXCEPTION),session=Depends(get_session)):
    if not body.opinion:raise HTTPException(422,'请填写处理意见')
    case_order(session,order_id,account,'ORDER_EXCEPTION',True)
    prior=session.execute(text("SELECT after_data FROM dbo.OperationLog WHERE object_type='ChargingOrder' AND object_id=:id AND action_code='EXCEPTION_NOTE' AND actor_account_id=:actor AND JSON_VALUE(after_data,'$.request_id')=:request"),{'id':str(order_id),'actor':account.account_id,'request':str(body.request_id)}).scalar_one_or_none()
    facts=body.model_dump(mode='json')
    if prior:
        if json.loads(prior)!=facts:raise HTTPException(409,'该请求编号已用于不同意见')
        return {'recorded':True,'is_idempotent':True}
    log_operation(session,'B','ChargingOrder',order_id,'EXCEPTION_NOTE',actor_account_id=account.account_id,after_data=json.dumps(facts,ensure_ascii=False))
    session.commit();return {'recorded':True,'is_idempotent':False}
