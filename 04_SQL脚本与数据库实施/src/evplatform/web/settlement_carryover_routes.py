"""Approved refund debt and later bill collection are separate transactions."""
import json
import os
from decimal import Decimal
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session
from evplatform.web.service_access import values
from evplatform.web.settlement_difference_routes import reader, REGISTER, REVIEW
from evplatform.web.settlement_generation_routes import lock
from evplatform.web.settlement_confirmation_routes import fingerprint
from evplatform.web.settlement_refund_routes import context as refund_context

router=APIRouter()
SCOPE='''(s.assigned_account_id=:actor OR EXISTS(SELECT 1 FROM dbo.SettlementReviewCase q WITH(HOLDLOCK)
    WHERE q.order_id=p.order_id AND q.refund_id=r.refund_id AND q.reason_code='POST_LOCK_REFUND' AND q.assigned_account_id=:actor))'''

def enabled(s):
    return os.getenv('EV_SETTLEMENT_CARRYOVERS_ENABLED')=='1' and s.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'

def ready(s):
    if not enabled(s):raise HTTPException(503,'跨期扣回尚未启用')

def source(s,rid,account,write=False):
    params={'id':rid,'actor':account.account_id,'all':int(account.role_code=='R01')}
    def fetch(hint):
        return s.execute(text(f'''SELECT s.settlement_id,s.station_id,s.assigned_account_id,s.status settlement_status,
            s.period_month,s.confirmed_at,p.order_id,v.station_name,v.payable_amount
            FROM dbo.RefundRecord r JOIN dbo.PaymentRecord p ON p.payment_id=r.payment_id
            JOIN dbo.ChargingOrder o ON o.order_id=p.order_id AND o.order_type='PERSONAL'
            JOIN dbo.SettlementDetail d ON d.order_id=p.order_id
            JOIN dbo.SettlementStatement s {hint} ON s.settlement_id=d.settlement_id
            JOIN dbo.v_SettlementLedger v ON v.settlement_id=s.settlement_id
            WHERE r.refund_id=:id AND (:all=1 OR {SCOPE})'''),params).mappings().one_or_none()
    row=fetch('')
    if row is None:raise HTTPException(404,'原账单或该退款核对事项未分派给当前账号')
    if write:
        s.execute(text('EXEC dbo.usp_LockSettlementRefundOrder :id'),{'id':row['order_id']})
        row=fetch('WITH(UPDLOCK,HOLDLOCK)')
        if row is None:raise HTTPException(404,'原核对事项分派已变化')
    return row

def events(s,cid):
    if cid is None:return []
    rows=s.execute(text("""SELECT l.log_id,l.actor_account_id,a.username actor_name,l.occurred_at,l.action_code,l.after_data
        FROM dbo.OperationLog l WITH(READPAST,ROWLOCK) LEFT JOIN dbo.SysAccount a ON a.account_id=l.actor_account_id
        WHERE l.object_type='CARRYOVER' AND l.object_id=:id AND l.action_code IN ('WEB_CARRY_PROPOSE','WEB_CARRY_REVISE','WEB_CARRY_DECIDE','WEB_CARRY_APPLY')
        ORDER BY l.log_id"""),{'id':str(cid)}).mappings().all()
    return [{**values(r),'data':json.loads(r['after_data'])} for r in rows]

def context(s,rid,account,write=False):
    origin=source(s,rid,account,write)
    facts=refund_context(s,rid,account,write,_authorized_origin=origin)
    hint='UPDLOCK,HOLDLOCK' if write else 'HOLDLOCK'
    record=s.execute(text(f'SELECT * FROM dbo.SettlementCarryoverAdjustment WITH({hint}) WHERE refund_id=:id'),{'id':rid}).mappings().one_or_none()
    history=events(s,record['carryover_adjustment_id'] if record else None)
    proposals=[e for e in history if e['action_code'] in ('WEB_CARRY_PROPOSE','WEB_CARRY_REVISE')]
    proposal=proposals[-1] if proposals else None
    targets=s.execute(text(f'''SELECT x.settlement_id,x.period_month,x.assigned_account_id,v.payable_amount
        FROM dbo.SettlementStatement x WITH({hint}) JOIN dbo.v_SettlementLedger v ON v.settlement_id=x.settlement_id
        WHERE x.station_id=:station AND x.period_month>:month AND x.status=0 AND (:all=1 OR x.assigned_account_id=:actor)
        ORDER BY x.period_month,x.settlement_id'''),{'station':origin['station_id'],'month':origin['period_month'],
            'all':int(account.role_code=='R01'),'actor':account.account_id}).mappings().all()
    issues=list(facts['issues'])
    if origin['settlement_status'] in (1,2):
        issues=[m for m in issues if m!='原账单已锁定，须走跨期核对']
    else:issues.append('原单尚未锁定，应使用本单退款调整')
    if record:
        issues=[m for m in issues if m!='该退款已占用跨期扣回路径']
    if not origin['confirmed_at'] or not facts['refund']['refunded_at'] or facts['refund']['refunded_at']<=origin['confirmed_at']:
        issues.append('退款须发生在原账单锁定之后')
    if any(d['status'] in (0,1,2) for d in facts['history']):issues.append('该退款已有本单扣回，不能再次跨期扣回')
    own=-record['adjustment_amount'] if record and record['status'] in ('PENDING','APPROVED','APPLIED') else Decimal('0')
    remaining=max(Decimal(facts['income'])-Decimal(facts['deducted'])-Decimal(facts['pending'])-Decimal(facts['carryover_reserved'])+own,Decimal('0'))
    valid_proposal=bool(proposal and record and all(str(record[k])==str(proposal['data']['after'][k]) for k in ('original_settlement_id','refund_id','adjustment_amount','assessment_evidence')))
    revision=proposal['data']['revision_id'] if proposal else None
    decisions=[e for e in history if e['action_code']=='WEB_CARRY_DECIDE' and e['data']['revision_id']==revision]
    approval=decisions[-1] if decisions and decisions[-1]['data']['request']['decision']=='APPROVED' else None
    basis_order={k:facts['order'][k] for k in ('order_id','energy_snapshot','electricity_base','service_base','minimum_adjustment','ended_at_snapshot','settled_at_snapshot','platform_rate','opening_station_id')}
    basis=fingerprint({'order':basis_order,'refund':facts['refund'],'source_id':str(origin['settlement_id'])})
    proof=bool(approval and record and record['approved_by']==int(approval['actor_account_id']) and approval['data']['basis_hash']==basis)
    raw={'facts':facts['context_hash'],'record':dict(record) if record else None,'events':history,'targets':[dict(t) for t in targets]}
    staff=account.role_code=='R03'
    return {'origin':values(origin),'refund':facts['refund'],'income':facts['income'],'remaining':str(remaining),
            'record':values(record) if record else None,'history':history,'targets':[values(t) for t in targets],
            'issues':issues,'context_hash':fingerprint(raw),'basis_hash':basis,'revision_id':revision,
            'can_register':enabled(s) and staff and not issues and record is None and bool(targets) and remaining>0,
            'can_revise':enabled(s) and staff and not issues and record is not None and record['status']!='APPLIED' and valid_proposal,
            'can_review':enabled(s) and account.role_code=='R01' and record is not None and record['status']=='PENDING' and valid_proposal and record['created_by']!=account.account_id,
            'can_apply':enabled(s) and staff and not issues and record is not None and record['status']=='APPROVED' and valid_proposal and proof and bool(targets),
            'approval_current':proof,'enabled':enabled(s)}

@router.get('/settlement-carryovers')
def listing(state:Literal['NEW','PENDING','APPROVED','APPLIED','REJECTED','ALL']='NEW',page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(reader),session=Depends(get_session)):
    eligibility="r.status='SUCCESS' AND s.status IN (1,2) AND r.refunded_at>s.confirmed_at"
    condition=f'c.carryover_adjustment_id IS NULL AND {eligibility}' if state=='NEW' else (f'(c.carryover_adjustment_id IS NOT NULL OR ({eligibility}))' if state=='ALL' else 'c.status=:state')
    query=f'''FROM dbo.RefundRecord r JOIN dbo.PaymentRecord p ON p.payment_id=r.payment_id
        JOIN dbo.ChargingOrder o ON o.order_id=p.order_id AND o.order_type='PERSONAL'
        JOIN dbo.SettlementDetail d ON d.order_id=p.order_id JOIN dbo.SettlementStatement s ON s.settlement_id=d.settlement_id
        JOIN dbo.ChargingStation st ON st.station_id=s.station_id
        LEFT JOIN dbo.SettlementCarryoverAdjustment c ON c.refund_id=r.refund_id
        WHERE (:all=1 OR {SCOPE}) AND ({condition})'''
    params={'state':state,'all':int(account.role_code=='R01'),'actor':account.account_id}
    total=session.execute(text('SELECT COUNT(*) '+query),params).scalar_one()
    rows=session.execute(text('''SELECT r.refund_id,r.refund_no,r.refund_amount,p.order_id,s.settlement_id original_settlement_id,
        s.period_month,st.station_name,c.carryover_adjustment_id,c.adjustment_amount,c.status,c.target_period_month '''+query+
        ' ORDER BY r.refund_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'),{**params,'offset':(page-1)*size,'size':size}).mappings()
    return {'items':[values(r) for r in rows],'total':total,'page':page}

@router.get('/settlement-carryovers/refunds/{refund_id}')
def detail(refund_id:int=Path(gt=0,lt=2**63),account=Depends(reader),session=Depends(get_session)):
    return context(session,refund_id,account)

class Proposal(BaseModel):
    amount:Decimal=Field(gt=0,max_digits=18,decimal_places=2)
    evidence:str=Field(min_length=1,max_length=500)
    context_hash:str=Field(pattern=r'^[a-f0-9]{64}$')
    request_id:UUID
    @field_validator('amount')
    @classmethod
    def money(cls,v):return v.quantize(Decimal('.01'))
    @field_validator('evidence')
    @classmethod
    def meaningful(cls,v):
        if not v.strip():raise ValueError('请填写双方核定依据')
        return v.strip()

class Registration(Proposal):
    target_settlement_id:int=Field(gt=0,lt=2**63)

class Revision(Proposal):
    reason:str=Field(min_length=1,max_length=500)
    @field_validator('reason')
    @classmethod
    def meaningful_reason(cls,v):
        if not v.strip():raise ValueError('请填写修订原因')
        return v.strip()

class Decision(BaseModel):
    decision:Literal['APPROVED','REJECTED']
    evidence:str=Field(min_length=1,max_length=500)
    opinion:str=Field(min_length=1,max_length=500)
    context_hash:str=Field(pattern=r'^[a-f0-9]{64}$')
    @field_validator('evidence','opinion')
    @classmethod
    def meaningful(cls,v):
        if not v.strip():raise ValueError('请填写审批依据和结论')
        return v.strip()

class Application(BaseModel):
    target_settlement_id:int=Field(gt=0,lt=2**63)
    context_hash:str=Field(pattern=r'^[a-f0-9]{64}$')
    request_id:UUID

def record_refund(s,cid):
    rid=s.execute(text('SELECT refund_id FROM dbo.SettlementCarryoverAdjustment WHERE carryover_adjustment_id=:id'),{'id':cid}).scalar_one_or_none()
    if rid is None:raise HTTPException(404,'跨期核定不存在')
    return rid

def current_row(s,cid):
    return values(s.execute(text('SELECT * FROM dbo.SettlementCarryoverAdjustment WHERE carryover_adjustment_id=:id'),{'id':cid}).mappings().one())

def audit(s,cid,action,account,data):
    log_operation(s,'D','CARRYOVER',cid,action,actor_account_id=account.account_id,after_data=json.dumps(data,ensure_ascii=False,default=str))

def prior(s,body,action,account,rid):
    lock(s,'carryover-request:'+str(body.request_id))
    payload={**body.model_dump(mode='json'),'refund_id':str(rid)}
    row=s.execute(text('''SELECT object_id,actor_account_id,after_data FROM dbo.OperationLog WITH(READPAST,ROWLOCK)
        WHERE action_code=:action AND JSON_VALUE(CASE WHEN ISJSON(after_data)=1 THEN after_data ELSE N'{}' END,'$.request_id')=:uuid'''),{'action':action,'uuid':str(body.request_id)}).mappings().one_or_none()
    if row:
        source(s,rid,account)
        if row['actor_account_id']!=account.account_id or json.loads(row['after_data'])['request']!=payload:raise HTTPException(409,'请求编号已用于其他内容')
        return payload,{'carryover_id':row['object_id'],'is_idempotent':True}
    return payload,None

def unchanged(info,hash):
    if info['context_hash']!=hash:raise HTTPException(409,'核对事实或账单金额已变化，请刷新')

@router.post('/settlement-carryovers/refunds/{refund_id}')
def register(body:Registration,refund_id:int=Path(gt=0,lt=2**63),account=Depends(REGISTER),session=Depends(get_session)):
    ready(session);payload,retry=prior(session,body,'WEB_CARRY_PROPOSE',account,refund_id)
    if retry:return retry
    try:
        info=context(session,refund_id,account,True);unchanged(info,body.context_hash)
        if not info['can_register']:raise HTTPException(409,'当前退款不可新建跨期核定')
        if body.amount>Decimal(info['remaining']):raise HTTPException(409,'超过原订单剩余可冲回收益')
        if not any(int(t['settlement_id'])==body.target_settlement_id for t in info['targets']):raise HTTPException(404,'计划账单须为本人负责的同站后期待对账单')
        cid=session.execute(text('''DECLARE @id bigint; EXEC dbo.usp_RegisterCarryover @settlement_id=:source,@refund_id=:refund,
            @target_settlement_id=:target,@adjustment_amount=:amount,@assessment_evidence=:evidence,@created_by=:actor,@carryover_id=@id OUTPUT; SELECT @id;'''),
            {'source':int(info['origin']['settlement_id']),'refund':refund_id,'target':body.target_settlement_id,'amount':-body.amount,'evidence':body.evidence,'actor':account.account_id}).scalar_one()
        audit(session,cid,'WEB_CARRY_PROPOSE',account,{'request_id':str(body.request_id),'request':payload,'revision_id':str(body.request_id),'before':None,'after':current_row(session,cid)})
        session.commit()
    except DBAPIError as exc:
        session.rollback();raise HTTPException(409,'跨期核定未保存，请刷新重试') from exc
    return {'carryover_id':str(cid),'is_idempotent':False}

@router.post('/settlement-carryovers/{carryover_id}/revise')
def revise(body:Revision,carryover_id:int=Path(gt=0,lt=2**63),account=Depends(REGISTER),session=Depends(get_session)):
    ready(session);rid=record_refund(session,carryover_id);payload,retry=prior(session,body,'WEB_CARRY_REVISE',account,rid)
    if retry:return retry
    try:
        info=context(session,rid,account,True);unchanged(info,body.context_hash)
        if not info['can_revise']:raise HTTPException(409,'已扣回或缺少完整版本依据，不能修订')
        if body.amount>Decimal(info['remaining']):raise HTTPException(409,'超过原订单剩余可冲回收益')
        if info['record']['status']!='REJECTED' and Decimal(info['record']['adjustment_amount'])==-body.amount and info['record']['assessment_evidence']==body.evidence:raise HTTPException(409,'核定金额和依据均未修改，无需重提；仅改承接账单可在扣回时直接选择')
        before=info['record']
        session.execute(text('''UPDATE dbo.SettlementCarryoverAdjustment SET adjustment_amount=:amount,assessment_evidence=:evidence,
            status='PENDING',approved_by=NULL,approved_at=NULL WHERE carryover_adjustment_id=:id'''),{'amount':-body.amount,'evidence':body.evidence,'id':carryover_id})
        audit(session,carryover_id,'WEB_CARRY_REVISE',account,{'request_id':str(body.request_id),'request':payload,'revision_id':str(body.request_id),'before':before,'after':current_row(session,carryover_id)})
        session.commit()
    except DBAPIError as exc:
        session.rollback();raise HTTPException(409,'修订未保存，请刷新重试') from exc
    return {'carryover_id':str(carryover_id),'is_idempotent':False}

@router.post('/settlement-carryovers/{carryover_id}/decision')
def decide(body:Decision,carryover_id:int=Path(gt=0,lt=2**63),account=Depends(REVIEW),session=Depends(get_session)):
    ready(session);rid=record_refund(session,carryover_id)
    try:
        info=context(session,rid,account,True);row=info['record']
        target='APPROVED' if body.decision=='APPROVED' else 'REJECTED'
        if int(row['created_by'])==account.account_id:raise HTTPException(403,'不能审批本人登记的核定')
        if row['status'] in ('APPROVED','REJECTED'):
            last=next((e for e in reversed(info['history']) if e['action_code']=='WEB_CARRY_DECIDE' and e['data']['revision_id']==info['revision_id']),None)
            if row['status']==target and last and int(last['actor_account_id'])==account.account_id and last['data']['request']==body.model_dump(mode='json'):return {'carryover_id':str(carryover_id),'is_idempotent':True}
            raise HTTPException(409,'已有审批结论，不能覆盖')
        if not info['can_review']:raise HTTPException(409,'当前核定不可审批')
        unchanged(info,body.context_hash)
        if target=='APPROVED':
            if info['issues'] or -Decimal(row['adjustment_amount'])>Decimal(info['remaining']):raise HTTPException(409,'退款或收益依据未通过核对')
            session.execute(text('EXEC dbo.usp_ApproveCarryover :id,:actor'),{'id':carryover_id,'actor':account.account_id})
        else:session.execute(text("UPDATE dbo.SettlementCarryoverAdjustment SET status='REJECTED' WHERE carryover_adjustment_id=:id"),{'id':carryover_id})
        audit(session,carryover_id,'WEB_CARRY_DECIDE',account,{'request':body.model_dump(mode='json'),'revision_id':info['revision_id'],'basis_hash':info['basis_hash'],'before':row,'after':current_row(session,carryover_id)})
        session.commit()
    except DBAPIError as exc:
        session.rollback();raise HTTPException(409,'审批未完成，请刷新重试') from exc
    return {'carryover_id':str(carryover_id),'is_idempotent':False}

@router.post('/settlement-carryovers/{carryover_id}/apply')
def apply(body:Application,carryover_id:int=Path(gt=0,lt=2**63),account=Depends(REGISTER),session=Depends(get_session)):
    ready(session);rid=record_refund(session,carryover_id);payload,retry=prior(session,body,'WEB_CARRY_APPLY',account,rid)
    if retry:return retry
    try:
        info=context(session,rid,account,True);unchanged(info,body.context_hash)
        if not info['can_apply']:raise HTTPException(409,'须有有效审批、当前核定依据及本人负责的承接账单')
        selected=next((t for t in info['targets'] if int(t['settlement_id'])==body.target_settlement_id),None)
        if selected is None:raise HTTPException(404,'承接账单须为本人负责的同站后期待对账单')
        amount=Decimal(info['record']['adjustment_amount'])
        if Decimal(selected['payable_amount'])+amount<0:raise HTTPException(409,'承接账单金额不足，保持已批准待扣回，可改选其他账单')
        if -amount>Decimal(info['remaining']):raise HTTPException(409,'原订单可冲回收益已变化')
        before=info['record'];old_source=info['origin']['payable_amount']
        # Selecting another later period is execution, not a change to approved
        # liability. Update plan month and apply atomically for legacy SQL.
        session.execute(text('UPDATE dbo.SettlementCarryoverAdjustment SET target_period_month=:month WHERE carryover_adjustment_id=:id'),{'month':selected['period_month'],'id':carryover_id})
        session.execute(text('EXEC dbo.usp_ApplyCarryover :id,:target,:actor'),{'id':carryover_id,'target':body.target_settlement_id,'actor':account.account_id})
        target_amount=session.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':body.target_settlement_id}).scalar_one()
        source_amount=session.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':int(info['origin']['settlement_id'])}).scalar_one()
        if target_amount!=Decimal(selected['payable_amount'])+amount or str(source_amount)!=str(old_source):
            session.rollback();raise HTTPException(409,'扣回结果不一致，本次未保存')
        audit(session,carryover_id,'WEB_CARRY_APPLY',account,{'request_id':str(body.request_id),'request':payload,'revision_id':info['revision_id'],
            'before':before,'after':current_row(session,carryover_id),'target_before':selected['payable_amount'],'target_after':str(target_amount)})
        session.commit()
    except DBAPIError as exc:
        session.rollback();raise HTTPException(409,'扣回未完成，请刷新核对账单与退款后重试') from exc
    return {'carryover_id':str(carryover_id),'is_idempotent':False}
