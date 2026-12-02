"""Approved electricity/price reconciliation. Refund adjustments are separate."""
import json
import os
from decimal import Decimal
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Query,Path
from pydantic import BaseModel,Field,field_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from evplatform.services import log_operation
from evplatform.web.dependencies import current_account,get_session
from evplatform.web.service_access import staff_permission,values
from evplatform.web.settlement_generation_routes import lock

router=APIRouter()
REGISTER=staff_permission('RECONCILIATION_HANDLE','ASSIGNED','R03')
REVIEW=staff_permission('SETTLEMENT_ADJUST_APPROVE','ALL','R01')

def enabled(session):
    return os.getenv('EV_SETTLEMENT_DIFFERENCES_ENABLED')=='1' and session.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'

def ready(session):
    if not enabled(session):raise HTTPException(503,'差异办理尚未启用')

def reader(account=Depends(current_account)):
    valid=(account.role_code=='R01' and account.scope_for('SETTLEMENT_ADJUST_APPROVE')=='ALL') or (account.role_code=='R03' and account.scope_for('RECONCILIATION_HANDLE')=='ASSIGNED')
    if not valid or account.staff_id is None:raise HTTPException(403,'没有结算差异办理权限')
    return account

def header(session,id,account,write=False):
    row=session.execute(text('''SELECT s.settlement_id,s.assigned_account_id,s.status settlement_status,
       s.period_month,v.station_name,v.payable_amount FROM dbo.SettlementStatement s WITH(UPDLOCK,HOLDLOCK)
       JOIN dbo.v_SettlementLedger v ON v.settlement_id=s.settlement_id
       WHERE s.settlement_id=:id AND (:all=1 OR s.assigned_account_id=:actor)'''.replace('UPDLOCK,','' if not write else 'UPDLOCK,')),
       {'id':id,'actor':account.account_id,'all':int(account.role_code=='R01')}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'结算单不存在或不在获派范围内')
    return row

@router.get('/settlement-differences')
def listing(state:Literal['ALL','PENDING','CLOSED','REJECTED']='PENDING',page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(reader),session=Depends(get_session)):
    condition={'ALL':'1=1','PENDING':'d.status IN (0,1)','CLOSED':'d.status=2','REJECTED':'d.status=3'}[state]
    source=f'''FROM dbo.ReconciliationDifference d JOIN dbo.SettlementStatement s ON s.settlement_id=d.settlement_id
       JOIN dbo.ChargingStation st ON st.station_id=s.station_id
       WHERE (:all=1 OR s.assigned_account_id=:actor) AND {condition}'''
    params={'all':int(account.role_code=='R01'),'actor':account.account_id}
    total=session.execute(text('SELECT COUNT(*) '+source),params).scalar_one()
    rows=session.execute(text('''SELECT d.difference_id,d.settlement_id,d.order_id,d.refund_id,d.difference_type,d.difference_amount,
       d.status,d.created_at,s.period_month,st.station_name '''+source+''' ORDER BY d.created_at DESC,d.difference_id DESC
       OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'''),{**params,'offset':(page-1)*size,'size':size}).mappings()
    return {'items':[values(r) for r in rows],'total':total,'page':page,'size':size}

@router.get('/settlement-differences/context')
def context(settlement_id:int=Query(gt=0,lt=2**63),order_id:int=Query(gt=0,lt=2**63),account=Depends(REGISTER),session=Depends(get_session)):
    result=header(session,settlement_id,account)
    order=session.execute(text('''SELECT order_id,energy_snapshot,electricity_base,service_base,minimum_adjustment
       FROM dbo.SettlementDetail WHERE settlement_id=:id AND order_id=:order'''),{'id':settlement_id,'order':order_id}).mappings().one_or_none()
    if order is None:raise HTTPException(404,'订单不在该结算单中')
    return {'summary':values(result),'order':values(order),'registration_enabled':enabled(session)}

@router.get('/settlement-differences/{difference_id}')
def detail(difference_id:int=Path(gt=0,lt=2**63),account=Depends(reader),session=Depends(get_session)):
    row=session.execute(text('SELECT * FROM dbo.ReconciliationDifference WHERE difference_id=:id'),{'id':difference_id}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'差异不存在或不在获派范围内')
    summary=header(session,row['settlement_id'],account)
    audit=session.execute(text("""SELECT after_data FROM dbo.OperationLog WITH(READPAST,ROWLOCK)
       WHERE object_type='DIFFERENCE' AND object_id=:id AND action_code='WEB_DIFF_REGISTER'"""),{'id':str(difference_id)}).scalar_one_or_none()
    reason=json.loads(audit).get('reason') if audit else None
    return {'difference':values(row),'summary':values(summary),'registration_reason':reason,'proposed_payable':str(summary['payable_amount']+row['difference_amount']),
       'can_review':enabled(session) and account.role_code=='R01' and row['status'] in (0,1)
       and row['difference_type'] in (1,2) and summary['settlement_status']==0 and row['created_by']!=account.account_id}

class Registration(BaseModel):
    settlement_id:int=Field(gt=0,lt=2**63)
    order_id:int=Field(gt=0,lt=2**63)
    difference_type:Literal[1,2]
    amount:Decimal=Field(max_digits=12,decimal_places=2)
    reason:str=Field(min_length=1,max_length=500)
    request_id:UUID
    @field_validator('amount')
    @classmethod
    def nonzero(cls,v):
        if v==0:raise ValueError('调整金额不能为0')
        return v.quantize(Decimal('.01'))
    @field_validator('reason')
    @classmethod
    def meaningful(cls,v):
        if not v.strip():raise ValueError('请填写登记原因')
        return v.strip()

@router.post('/settlement-differences')
def register(body:Registration,account=Depends(REGISTER),session=Depends(get_session)):
    ready(session);lock(session,'difference-request:'+str(body.request_id))
    payload=body.model_dump(mode='json')
    prior=session.execute(text("""SELECT object_id,actor_account_id,after_data FROM dbo.OperationLog WITH(READPAST,ROWLOCK)
       WHERE action_code='WEB_DIFF_REGISTER' AND JSON_VALUE(CASE WHEN ISJSON(after_data)=1 THEN after_data ELSE N'{}' END,'$.request_id')=:uuid"""),{'uuid':str(body.request_id)}).mappings().one_or_none()
    if prior:
        if prior['actor_account_id']!=account.account_id or json.loads(prior['after_data'])!=payload:raise HTTPException(409,'请求编号已用于其他内容，请刷新')
        detail(int(prior['object_id']),account,session)
        return {'difference_id':prior['object_id'],'is_idempotent':True}
    summary=header(session,body.settlement_id,account,True)
    if summary['settlement_status']!=0:raise HTTPException(409,'仅待对账结算单可以登记差异')
    if session.execute(text('SELECT order_id FROM dbo.SettlementDetail WHERE settlement_id=:id AND order_id=:order'),{'id':body.settlement_id,'order':body.order_id}).first() is None:raise HTTPException(404,'订单不在该结算单中')
    if session.execute(text('''SELECT difference_id FROM dbo.ReconciliationDifference WITH(UPDLOCK,HOLDLOCK)
        WHERE settlement_id=:id AND order_id=:order AND difference_type=:type AND status IN (0,1)'''),{'id':body.settlement_id,'order':body.order_id,'type':body.difference_type}).first():raise HTTPException(409,'该订单同类差异正在审核，请先处理已有记录')
    try:
        key=session.execute(text('''DECLARE @id bigint; EXEC dbo.usp_RegisterDifference
           @settlement_id=:settlement,@order_id=:order,@difference_type=:type,@difference_amount=:amount,
           @refund_id=NULL,@created_by=:actor,@difference_id=@id OUTPUT; SELECT @id;'''),
           {'settlement':body.settlement_id,'order':body.order_id,'type':body.difference_type,'amount':body.amount,'actor':account.account_id}).scalar_one()
        log_operation(session,'D','DIFFERENCE',key,'WEB_DIFF_REGISTER',actor_account_id=account.account_id,after_data=json.dumps(payload,ensure_ascii=False))
        session.commit()
    except DBAPIError as exc:
        session.rollback();raise HTTPException(409,'登记未完成，请刷新结算状态后重试') from exc
    return {'difference_id':str(key),'is_idempotent':False}

class Decision(BaseModel):
    decision:Literal['APPROVED','REJECTED']
    evidence:str=Field(min_length=1,max_length=500)
    opinion:str=Field(min_length=1,max_length=500)
    expected_payable:Decimal=Field(max_digits=28,decimal_places=2)
    @field_validator('evidence','opinion')
    @classmethod
    def meaningful(cls,v):
        if not v.strip():raise ValueError('请填写确认依据和审核结论')
        return v.strip()

@router.post('/settlement-differences/{difference_id}/decision')
def decide(body:Decision,difference_id:int=Path(gt=0,lt=2**63),account=Depends(REVIEW),session=Depends(get_session)):
    ready(session)
    raw=session.execute(text('SELECT settlement_id FROM dbo.ReconciliationDifference WHERE difference_id=:id'),{'id':difference_id}).scalar_one_or_none()
    if raw is None:raise HTTPException(404,'差异不存在')
    summary=header(session,raw,account,True)
    row=session.execute(text('SELECT * FROM dbo.ReconciliationDifference WITH(UPDLOCK,HOLDLOCK) WHERE difference_id=:id'),{'id':difference_id}).mappings().one()
    if row['created_by']==account.account_id:raise HTTPException(403,'不能审核本人登记的差异')
    if row['difference_type'] not in (1,2):raise HTTPException(409,'支付和退款事项须走专门核对流程')
    target=2 if body.decision=='APPROVED' else 3
    if row['status'] in (2,3):
        if row['status']==target and row['reviewed_by']==account.account_id and row['resolution']==body.opinion and row['operator_evidence']==body.evidence:return {'difference_id':str(difference_id),'is_idempotent':True}
        raise HTTPException(409,'已有审核结果，不能覆盖')
    if summary['settlement_status']!=0:raise HTTPException(409,'结算单已确认，不能办理本单调整')
    if summary['payable_amount']!=body.expected_payable:raise HTTPException(409,'结算金额已变化，请刷新后重新审核')
    if target==2 and summary['payable_amount']+row['difference_amount']<0:raise HTTPException(409,'调整后应结金额不能为负')
    try:
        if target==2:
            session.execute(text('EXEC dbo.usp_CloseDifference :id,:actor,:evidence,:opinion'),{'id':difference_id,'actor':account.account_id,'evidence':body.evidence,'opinion':body.opinion})
        else:
            session.execute(text('''UPDATE dbo.ReconciliationDifference SET status=3,operator_evidence=:evidence,
                resolution=:opinion,reviewed_by=:actor,reviewed_at=SYSDATETIME() WHERE difference_id=:id'''),{'id':difference_id,'actor':account.account_id,'evidence':body.evidence,'opinion':body.opinion})
        log_operation(session,'D','DIFFERENCE',difference_id,'WEB_DIFF_DECISION',actor_account_id=account.account_id,after_data=json.dumps(body.model_dump(mode='json'),ensure_ascii=False))
        session.commit()
    except DBAPIError as exc:
        session.rollback();raise HTTPException(409,'审核未完成，请刷新状态后重试') from exc
    return {'difference_id':str(difference_id),'is_idempotent':False}

@router.get('/settlement-review-cases')
def review_cases(state:Literal['ALL','PENDING','RESOLVED']='PENDING',page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(REGISTER),session=Depends(get_session)):
    condition='' if state=='ALL' else ' AND q.status=:state'
    source='FROM dbo.SettlementReviewCase q WHERE q.assigned_account_id=:actor'+condition
    params={'actor':account.account_id,'state':state}
    total=session.execute(text('SELECT COUNT(*) '+source),params).scalar_one()
    rows=session.execute(text('SELECT q.review_case_id,q.order_id,q.period_month,q.reason_code,q.refund_id,q.status,q.resolution,q.created_at,q.resolved_at '+source+' ORDER BY q.created_at DESC,q.review_case_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'),{**params,'offset':(page-1)*size,'size':size}).mappings()
    return {'items':[values(r) for r in rows],'total':total,'page':page,'size':size}
