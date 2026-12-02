"""Manual late-paid supplements; approval and receiving-bill posting are separate."""
import json
import os
from contextlib import contextmanager
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from evplatform.services import log_operation
from evplatform.web.dependencies import get_session
from evplatform.web.service_access import values
from evplatform.web.settlement_late_routes import access, detail as late_detail
from evplatform.web.settlement_difference_routes import REGISTER, REVIEW
from evplatform.web.settlement_generation_routes import lock
from evplatform.web.settlement_confirmation_routes import fingerprint

router=APIRouter()


def storage(s):
    return s.execute(text("SELECT CASE WHEN OBJECT_ID('dbo.SettlementSupplement','U') IS NOT NULL AND OBJECT_ID('dbo.v_SettlementOrderIncome','V') IS NOT NULL THEN 1 ELSE 0 END")).scalar_one()==1


def revision_storage(s):
    return s.execute(text("SELECT CASE WHEN COL_LENGTH('dbo.SettlementSupplement','previous_supplement_id') IS NOT NULL AND COL_LENGTH('dbo.SettlementSupplement','return_reason') IS NOT NULL THEN 1 ELSE 0 END")).scalar_one()==1


def revision_ready(s):
    ready(s)
    if not revision_storage(s):raise HTTPException(503,'退回补正尚未启用')


def enabled(s):
    return os.getenv('EV_SETTLEMENT_SUPPLEMENTS_ENABLED')=='1' and storage(s) and s.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'


def ready(s):
    if not enabled(s):raise HTTPException(503,'补结办理尚未启用')


@contextmanager
def writing(s):
    try:yield
    except HTTPException:
        s.rollback();raise
    except DBAPIError as exc:
        s.rollback();raise HTTPException(409,'资料或账单正在变化，本次未保存，请刷新核对') from exc
    except Exception:
        s.rollback();raise


SCOPE="""(:all=1 OR origin.assigned_account_id=:actor OR q.assigned_account_id=:actor
 OR (p.status='APPLIED' AND target.assigned_account_id=:actor))"""
JOINS='''FROM dbo.SettlementSupplement p WITH(HOLDLOCK) JOIN dbo.SettlementStatement origin WITH(HOLDLOCK) ON origin.settlement_id=p.original_settlement_id
 JOIN dbo.SettlementReviewCase q WITH(HOLDLOCK) ON q.review_case_id=p.review_case_id
 LEFT JOIN dbo.SettlementStatement target ON target.settlement_id=p.target_settlement_id
 JOIN dbo.ChargingStation st ON st.station_id=origin.station_id'''


def record(s,key,account):
    if not storage(s):raise HTTPException(503,'补结记录尚未启用')
    row=s.execute(text('''SELECT p.*,origin.station_id,st.station_name,q.assigned_account_id case_assignee,q.status case_status
        '''+JOINS+' WHERE p.supplement_id=:id AND '+SCOPE),
        {'id':str(key),'actor':account.account_id,'all':int(account.role_code=='R01')}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'补结记录不存在或不在本人获派范围内')
    if account.scope_for('SETTLEMENT_VIEW')!=('ALL' if account.role_code=='R01' else 'ASSIGNED'):
        raise HTTPException(403,'缺少对应范围的结算查看权限')
    return dict(row)


def source(s,sid,oid,account):
    access(account)
    view=late_detail(sid,oid,account,s)
    origin=s.execute(text('''SELECT settlement_id,station_id,period_month,platform_rate,confirmed_at
        FROM dbo.SettlementStatement WITH(HOLDLOCK) WHERE settlement_id=:id'''),{'id':sid}).mappings().one()
    raw=s.execute(text('SELECT * FROM dbo.v_OrderSettlementSource WITH(HOLDLOCK) WHERE order_id=:id'),{'id':oid}).mappings().one()
    basis={'origin':dict(origin),'source':{k:v for k,v in raw.items() if k!='eligibility_checked_at'}}
    for name,query in (
        ('payments','SELECT * FROM dbo.PaymentRecord WITH(HOLDLOCK) WHERE order_id=:id ORDER BY payment_id'),
        ('refunds','SELECT r.* FROM dbo.RefundRecord r WITH(HOLDLOCK) JOIN dbo.PaymentRecord p ON p.payment_id=r.payment_id WHERE p.order_id=:id ORDER BY r.refund_id'),
        ('fees','SELECT * FROM dbo.OrderFeeDetail WITH(HOLDLOCK) WHERE order_id=:id ORDER BY order_fee_detail_id')):
        basis[name]=[dict(r) for r in s.execute(text(query),{'id':oid}).mappings().all()]
    issues=list(view['order']['issues'])
    if any(raw[k] is None or raw[k]!=raw[k].quantize(Decimal('.01')) for k in ('electricity_base','service_base','minimum_adjustment')):
        issues.append('上游费用尚未核定到分，请先完成计费复核')
    if Decimal(view['order']['estimated_income'] or '0')<=0:issues.append('零收益结案需要单独核定依据，当前不能登记正额补结')
    view.update(basis_hash=fingerprint(basis),basis=basis,issues=issues)
    return view


def receipt(s,action,body,account):
    lock(s,'supplement-request:'+str(body.request_id))
    payload=body.model_dump(mode='json')
    row=s.execute(text('''SELECT actor_account_id,object_id,after_data FROM dbo.OperationLog WITH(READPAST,ROWLOCK)
        WHERE action_code=:action AND JSON_VALUE(CASE WHEN ISJSON(after_data)=1 THEN after_data ELSE N'{}' END,'$.request_id')=:id'''),
        {'action':action,'id':str(body.request_id)}).mappings().one_or_none()
    if row:
        data=json.loads(row['after_data'])
        if row['actor_account_id']!=account.account_id or data['request']!=payload:raise HTTPException(409,'请求编号已用于其他内容')
        record(s,row['object_id'],account)
        return {**data['result'],'is_idempotent':True}
    return None


def save_receipt(s,key,action,body,account,result):
    log_operation(s,'D','SUPPLEMENT',key,action,actor_account_id=account.account_id,
        after_data=json.dumps({'request_id':str(body.request_id),'request':body.model_dump(mode='json'),'result':result},default=str,ensure_ascii=False))
    s.commit()
    return {**result,'is_idempotent':False}


def targets(s,row,account):
    now=s.execute(text('SELECT SYSDATETIME()')).scalar_one()
    return [values(r) for r in s.execute(text('''SELECT x.settlement_id,x.period_month,v.payable_amount
        FROM dbo.SettlementStatement x JOIN dbo.v_SettlementLedger v ON v.settlement_id=x.settlement_id
        WHERE x.station_id=:station AND x.period_month>:month AND x.period_month<:current AND x.status=0
        AND (:all=1 OR x.assigned_account_id=:actor) ORDER BY x.period_month,x.settlement_id'''),
        {'station':row['station_id'],'month':row['source_period_month'],'current':now.strftime('%Y%m'),
            'all':int(account.role_code=='R01'),'actor':account.account_id}).mappings().all()]


def approval_proof(s,row):
    events=s.execute(text("""SELECT actor_account_id,action_code,after_data FROM dbo.OperationLog WITH(READPAST,ROWLOCK)
        WHERE object_type='SUPPLEMENT' AND object_id=:id AND action_code IN ('WEB_SUP_REGISTER','WEB_SUP_RESUBMIT','WEB_SUP_DECIDE')"""),{'id':str(row['supplement_id'])}).mappings().all()
    snapshot=json.loads(row['source_snapshot']);registration=False;approval=False
    key=str(UUID(str(row['supplement_id'])))
    for event in events:
        data=json.loads(event['after_data']);body=data['request'];result=data['result']
        if event['action_code'] in ('WEB_SUP_REGISTER','WEB_SUP_RESUBMIT'):
            registration=registration or (event['actor_account_id']==row['created_by'] and body['basis_hash']==snapshot['basis_hash'] and result['supplement_id']==key)
        elif result['status']=='APPROVED':
            approval=approval or (event['actor_account_id']==row['reviewed_by'] and body['evidence']==row['review_evidence'] and body['opinion']==row['review_opinion'] and body['supplement_id']==key)
    return registration and approval and row['reviewed_by']!=row['created_by']


def successor(s,key):
    return s.execute(text('SELECT supplement_id FROM dbo.SettlementSupplement WITH(HOLDLOCK) WHERE previous_supplement_id=:id'),{'id':str(key)}).scalar_one_or_none()


def return_proof(s,row):
    event=s.execute(text("""SELECT actor_account_id,after_data FROM dbo.OperationLog WITH(READPAST,ROWLOCK)
        WHERE object_type='SUPPLEMENT' AND object_id=:id AND action_code='WEB_SUP_RETURN'"""),{'id':str(row['supplement_id'])}).mappings().one_or_none()
    if not event:return False
    data=json.loads(event['after_data'])
    return event['actor_account_id']==row['returned_by'] and data['request']['reason']==row['return_reason'] and data['result']['status']=='RETURNED'


def history(s,row,account):
    args={'case':row['review_case_id'],'actor':account.account_id,'all':int(account.role_code=='R01')}
    rows=s.execute(text('SELECT p.* '+JOINS+' WHERE p.review_case_id=:case AND '+SCOPE+' ORDER BY p.created_at,p.supplement_id'),args).mappings().all()
    events=[]
    def add(at,title,actor,content,number):
        events.append({'at':at,'title':title,'actor_id':actor,'content':content,'submission_number':number})
    for item in rows:
        number=item.get('submission_number',1)
        add(item['created_at'],'提交审核',item['created_by'],json.loads(item['source_snapshot']).get('evidence',''),number)
        if item['reviewed_at']:
            title='审核驳回' if item['status']=='REJECTED' else '审核通过'
            add(item['reviewed_at'],title,item['reviewed_by'],item['review_evidence']+'；'+item['review_opinion'],number)
        if item.get('returned_at'):add(item['returned_at'],'退回补正',item['returned_by'],item['return_reason'],number)
        if item['applied_at']:add(item['applied_at'],'计入账单',item['applied_by'],'承接账单 #'+str(item['target_settlement_id']),number)
    events.sort(key=lambda x:(x['at'],x['submission_number']))
    actors={}
    for event in events:
        actor=event.pop('actor_id')
        if actor not in actors:
            actors[actor]=s.execute(text('''SELECT COALESCE(f.staff_name,a.username) FROM dbo.SysAccount a
                LEFT JOIN dbo.StaffProfile f ON f.account_id=a.account_id WHERE a.account_id=:id'''),{'id':actor}).scalar_one()
        event['actor']=actors[actor]
    return [values(item) for item in events]


def context(s,key,account):
    row=record(s,key,account)
    issues=[];current=None
    revisions=revision_storage(s)
    next_id=successor(s,key) if revisions else None
    if row['status'] not in ('APPLIED','REJECTED','RETURNED'):
        try:
            current=source(s,row['original_settlement_id'],row['order_id'],account)
            issues.extend(current['issues'])
            if current['basis_hash']!=json.loads(row['source_snapshot'])['basis_hash']:issues.append('登记后的订单、收款或原账单依据已变化')
        except HTTPException as exc:
            if exc.status_code!=404:raise
            issues.append('订单已不符合原迟到核对范围，请先核实')
    active=enabled(s)
    if row['status']=='APPROVED' and not approval_proof(s,row):issues.append('缺少可追溯的登记及独立审核记录')
    is_staff=account.role_code=='R03' and row['case_assignee']==account.account_id
    resubmission=None
    if revisions and row['status']=='RETURNED' and not next_id and is_staff and row['case_status']=='PENDING':
        try:
            fresh=source(s,row['original_settlement_id'],row['order_id'],account)
            resubmission={'order':fresh['order'],'basis_hash':fresh['basis_hash'],'issues':fresh['issues'],
                'can_submit':active and not fresh['issues'] and return_proof(s,row)}
        except HTTPException as exc:
            if exc.status_code!=404:raise
            resubmission={'order':None,'basis_hash':None,'issues':['订单已不符合补结条件，请先完成来源核查'],'can_submit':False}
    return {'record':values(row),'issues':issues,'current':current['order'] if current else None,
        'history':history(s,row,account),'successor_id':str(next_id) if next_id else None,'resubmission':resubmission,
        'targets':targets(s,row,account),'context_hash':fingerprint({'record':row,'current_hash':current['basis_hash'] if current else None,'issues':issues}),
        'can_review':active and account.role_code=='R01' and row['status']=='PENDING' and row['created_by']!=account.account_id and not issues,
        'can_reject':active and account.role_code=='R01' and row['status']=='PENDING' and row['created_by']!=account.account_id,
        'can_return':active and revisions and account.role_code=='R01' and row['status'] in ('PENDING','APPROVED') and row['case_status']=='PENDING' and row['created_by']!=account.account_id,
        'can_prepare_apply':active and is_staff and row['case_status']=='PENDING' and row['status']=='APPROVED' and not issues,'enabled':active}


@router.get('/settlement-supplements')
def listing(state:Literal['ALL','PENDING','APPROVED','REJECTED','APPLIED','RETURNED']='ALL',page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(access),session=Depends(get_session)):
    if not storage(session):return {'items':[],'total':0,'page':page,'enabled':False}
    query=JOINS+' WHERE '+SCOPE+('' if state=='ALL' else ' AND p.status=:state')
    revisions=revision_storage(session)
    if revisions:query+=' AND NOT EXISTS(SELECT 1 FROM dbo.SettlementSupplement child WHERE child.previous_supplement_id=p.supplement_id)'
    args={'all':int(account.role_code=='R01'),'actor':account.account_id,'state':state,'offset':(page-1)*size,'size':size}
    count=session.execute(text('SELECT COUNT(*) '+query),args).scalar_one()
    version='p.submission_number' if revisions else '1 AS submission_number'
    rows=session.execute(text('''SELECT p.supplement_id,p.review_case_id,p.order_id,p.source_period_month,p.supplement_amount,p.status,'''+version+''',
        p.target_settlement_id,st.station_name,p.created_at '''+query+' ORDER BY p.created_at DESC,p.supplement_id OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'),args).mappings().all()
    return {'items':[values(r) for r in rows],'total':count,'page':page,'enabled':enabled(session)}


@router.get('/settlement-supplements/preview')
def preview(settlement_id:int=Query(gt=0,lt=2**63),order_id:int=Query(gt=0,lt=2**63),account=Depends(access),session=Depends(get_session)):
    view=source(session,settlement_id,order_id,account)
    view.pop('basis')
    active=enabled(session)
    if storage(session) and session.execute(text("SELECT supplement_id FROM dbo.SettlementSupplement WHERE order_id=:id AND status<>'REJECTED'"),{'id':order_id}).first():
        view['issues'].append('已有有效补结申请，请查看补结记录')
    view['can_register']=active and account.role_code=='R03' and not view['issues']
    view['enabled']=active
    return view


@router.get('/settlement-supplements/{key}')
def detail(key:UUID,account=Depends(access),session=Depends(get_session)):
    return context(session,key,account)


class Wire(BaseModel):
    model_config=ConfigDict(extra='forbid')
    request_id:UUID


class Registration(Wire):
    original_settlement_id:int=Field(gt=0,lt=2**63)
    order_id:int=Field(gt=0,lt=2**63)
    basis_hash:str=Field(pattern=r'^[a-f0-9]{64}$')
    evidence:str=Field(min_length=1,max_length=500)
    @field_validator('evidence')
    @classmethod
    def meaningful(cls,v):
        if not v.strip():raise ValueError('请填写订单及收款核对依据')
        return v.strip()


@router.post('/settlement-supplements')
def register(body:Registration,account=Depends(REGISTER),session=Depends(get_session)):
    ready(session)
    with writing(session):
        prior=receipt(session,'WEB_SUP_REGISTER',body,account)
        if prior:return prior
        lock(session,'supplement-order:'+str(body.order_id))
        session.execute(text('SELECT order_id FROM dbo.ChargingOrder WITH(UPDLOCK,HOLDLOCK) WHERE order_id=:id'),{'id':body.order_id}).one_or_none()
        view=source(session,body.original_settlement_id,body.order_id,account)
        if view['issues']:raise HTTPException(409,'；'.join(view['issues']))
        if view['basis_hash']!=body.basis_hash:raise HTTPException(409,'订单或原账单依据已变化，请重新核对')
        if session.execute(text("SELECT supplement_id FROM dbo.SettlementSupplement WITH(UPDLOCK,HOLDLOCK) WHERE order_id=:id AND status<>'REJECTED'"),{'id':body.order_id}).first():raise HTTPException(409,'该订单已有有效补结申请')
        case=session.execute(text("SELECT * FROM dbo.SettlementReviewCase WITH(UPDLOCK,HOLDLOCK) WHERE order_id=:id AND period_month=:month AND reason_code='LATE_PAID'"),{'id':body.order_id,'month':view['order']['source_period_month']}).mappings().all()
        if len(case)>1 or case and (case[0]['assigned_account_id']!=account.account_id or case[0]['status']!='PENDING'):
            raise HTTPException(409,'已有迟到核对事项需由原负责人核实，不能覆盖或重新开启')
        if case:case_id=case[0]['review_case_id']
        else:
            case_id=session.execute(text("""INSERT dbo.SettlementReviewCase(order_id,period_month,reason_code,assigned_account_id,status)
                OUTPUT inserted.review_case_id VALUES(:id,:month,'LATE_PAID',:actor,'PENDING')"""),
                {'id':body.order_id,'month':view['order']['source_period_month'],'actor':account.account_id}).scalar_one()
        row=view['order'];key=str(uuid4())
        session.execute(text('''INSERT dbo.SettlementSupplement(supplement_id,request_id,review_case_id,order_id,original_settlement_id,
            source_period_month,source_gross_amount,source_platform_fee,source_platform_rate,supplement_amount,source_snapshot,created_by)
            VALUES(:key,:request,:case,:order,:origin,:month,:gross,:fee,:rate,:amount,:snapshot,:actor)'''),
            {'key':key,'request':str(body.request_id),'case':case_id,'order':body.order_id,'origin':body.original_settlement_id,
                'month':row['source_period_month'],'gross':row['gross_amount'],'fee':row['platform_fee'],'rate':row['platform_rate'],
                'amount':row['estimated_income'],'snapshot':json.dumps({'basis_hash':view['basis_hash'],'basis':view['basis'],'order':row,'evidence':body.evidence},default=str,ensure_ascii=False),'actor':account.account_id})
        return save_receipt(session,key,'WEB_SUP_REGISTER',body,account,{'supplement_id':key,'status':'PENDING'})


class Decision(Wire):
    supplement_id:UUID
    context_hash:str=Field(pattern=r'^[a-f0-9]{64}$')
    decision:Literal['APPROVED','REJECTED']
    evidence:str=Field(min_length=1,max_length=500)
    opinion:str=Field(min_length=1,max_length=500)
    @field_validator('evidence','opinion')
    @classmethod
    def meaningful(cls,v):
        if not v.strip():raise ValueError('请填写确认依据和审核意见')
        return v.strip()


@router.post('/settlement-supplements/decision')
def decide(body:Decision,account=Depends(REVIEW),session=Depends(get_session)):
    ready(session)
    with writing(session):
        prior=receipt(session,'WEB_SUP_DECIDE',body,account)
        if prior:return prior
        lock(session,'supplement-record:'+str(body.supplement_id))
        row=record(session,body.supplement_id,account)
        session.execute(text('SELECT order_id FROM dbo.ChargingOrder WITH(UPDLOCK,HOLDLOCK) WHERE order_id=:id'),{'id':row['order_id']}).one()
        value=context(session,body.supplement_id,account)
        if row['created_by']==account.account_id:raise HTTPException(403,'不能审核本人登记的补结')
        if row['status']!='PENDING':raise HTTPException(409,'已有审核结果，不能覆盖')
        if value['context_hash']!=body.context_hash:raise HTTPException(409,'核对资料已变化，请刷新')
        if body.decision=='APPROVED' and value['issues']:raise HTTPException(409,'；'.join(value['issues']))
        session.execute(text('''UPDATE dbo.SettlementSupplement SET status=:state,reviewed_by=:actor,reviewed_at=SYSDATETIME(),
            review_evidence=:evidence,review_opinion=:opinion WHERE supplement_id=:id'''),
            {'state':body.decision,'actor':account.account_id,'evidence':body.evidence,'opinion':body.opinion,'id':str(body.supplement_id)})
        return save_receipt(session,body.supplement_id,'WEB_SUP_DECIDE',body,account,{'supplement_id':str(body.supplement_id),'status':body.decision})


class ReturnRequest(Wire):
    context_hash:str=Field(pattern=r'^[a-f0-9]{64}$')
    reason:str=Field(min_length=1,max_length=500)
    @field_validator('reason')
    @classmethod
    def meaningful(cls,v):
        if not v.strip():raise ValueError('请填写需要补正的内容')
        return v.strip()


@router.post('/settlement-supplements/{key}/return')
def return_submission(key:UUID,body:ReturnRequest,account=Depends(REVIEW),session=Depends(get_session)):
    revision_ready(session)
    with writing(session):
        prior=receipt(session,'WEB_SUP_RETURN',body,account)
        if prior:
            if prior['supplement_id']!=str(key):raise HTTPException(409,'请求编号已用于另一份申请')
            return prior
        lock(session,'supplement-record:'+str(key))
        row=record(session,key,account)
        value=context(session,key,account)
        if row['created_by']==account.account_id:raise HTTPException(403,'不能退回本人提交的申请')
        if not value['can_return']:raise HTTPException(409,'只有尚未计入的待审核或已批准申请可以退回')
        if value['context_hash']!=body.context_hash:raise HTTPException(409,'申请状态或核对资料已变化，请刷新')
        session.execute(text("""UPDATE dbo.SettlementSupplement SET status='RETURNED',returned_by=:actor,
            returned_at=SYSDATETIME(),return_reason=:reason WHERE supplement_id=:id"""),
            {'actor':account.account_id,'reason':body.reason,'id':str(key)})
        return save_receipt(session,key,'WEB_SUP_RETURN',body,account,
            {'supplement_id':str(key),'status':'RETURNED','previous_status':row['status']})


class Resubmission(Registration):
    context_hash:str=Field(pattern=r'^[a-f0-9]{64}$')


@router.post('/settlement-supplements/{key}/resubmit')
def resubmit(key:UUID,body:Resubmission,account=Depends(REGISTER),session=Depends(get_session)):
    revision_ready(session)
    with writing(session):
        prior=receipt(session,'WEB_SUP_RESUBMIT',body,account)
        if prior:
            if prior['previous_supplement_id']!=str(key):raise HTTPException(409,'请求编号已用于另一份补正')
            return prior
        lock(session,'supplement-record:'+str(key))
        row=record(session,key,account)
        lock(session,'supplement-order:'+str(row['order_id']))
        session.execute(text('SELECT order_id FROM dbo.ChargingOrder WITH(UPDLOCK,HOLDLOCK) WHERE order_id=:id'),{'id':row['order_id']}).one()
        if row['case_assignee']!=account.account_id:raise HTTPException(403,'只有当前获派该事项的专员可以补正')
        if row['status']!='RETURNED' or row['case_status']!='PENDING' or successor(session,key):raise HTTPException(409,'该提交已补正或不能继续办理，请查看最新记录')
        if body.original_settlement_id!=row['original_settlement_id'] or body.order_id!=row['order_id']:
            raise HTTPException(409,'补正不能更换原订单或原账单')
        value=context(session,key,account)
        if value['context_hash']!=body.context_hash:raise HTTPException(409,'事项状态已变化，请刷新')
        fresh=source(session,row['original_settlement_id'],row['order_id'],account)
        if fresh['issues']:raise HTTPException(409,'；'.join(fresh['issues']))
        if fresh['basis_hash']!=body.basis_hash:raise HTTPException(409,'订单或收款依据已变化，请重新核对')
        if not return_proof(session,row):raise HTTPException(409,'退回记录缺少可追溯的办理依据')
        if session.execute(text("SELECT supplement_id FROM dbo.SettlementSupplement WITH(UPDLOCK,HOLDLOCK) WHERE order_id=:id AND status NOT IN ('REJECTED','RETURNED')"),{'id':row['order_id']}).first():
            raise HTTPException(409,'该订单已有其他有效申请')
        item=fresh['order'];new_key=str(uuid4())
        session.execute(text('''INSERT dbo.SettlementSupplement(supplement_id,request_id,review_case_id,order_id,original_settlement_id,
            source_period_month,source_gross_amount,source_platform_fee,source_platform_rate,supplement_amount,source_snapshot,created_by,
            previous_supplement_id,submission_number)
            VALUES(:key,:request,:case,:order,:origin,:month,:gross,:fee,:rate,:amount,:snapshot,:actor,:previous,:number)'''),
            {'key':new_key,'request':str(body.request_id),'case':row['review_case_id'],'order':row['order_id'],'origin':row['original_settlement_id'],
                'month':row['source_period_month'],'gross':item['gross_amount'],'fee':item['platform_fee'],'rate':item['platform_rate'],
                'amount':item['estimated_income'],'snapshot':json.dumps({'basis_hash':fresh['basis_hash'],'basis':fresh['basis'],'order':item,'evidence':body.evidence},default=str,ensure_ascii=False),
                'actor':account.account_id,'previous':str(key),'number':row['submission_number']+1})
        return save_receipt(session,new_key,'WEB_SUP_RESUBMIT',body,account,
            {'supplement_id':new_key,'previous_supplement_id':str(key),'status':'PENDING'})


def application(s,key,target_id,account,write=False):
    row=record(s,key,account)
    if account.role_code!='R03' or row['case_assignee']!=account.account_id:raise HTTPException(403,'只有获派该迟到事项的专员可以计入')
    hint='UPDLOCK,HOLDLOCK' if write else 'HOLDLOCK'
    target=s.execute(text(f'''SELECT x.*,v.payable_amount FROM dbo.SettlementStatement x WITH({hint})
        JOIN dbo.v_SettlementLedger v ON v.settlement_id=x.settlement_id
        WHERE x.settlement_id=:id AND x.assigned_account_id=:actor'''),{'id':target_id,'actor':account.account_id}).mappings().one_or_none()
    if target is None:raise HTTPException(404,'后期账单不在本人获派范围内')
    if write:s.execute(text('SELECT order_id FROM dbo.ChargingOrder WITH(UPDLOCK,HOLDLOCK) WHERE order_id=:id'),{'id':row['order_id']}).one()
    value=context(s,key,account)
    if row['status']!='APPROVED' or row['case_status']!='PENDING' or value['issues']:raise HTTPException(409,'补结未获批准、事项已结案或来源已变化，请重新核实')
    if target['status']!=0 or target['station_id']!=row['station_id'] or target['period_month']<=row['source_period_month']:
        raise HTTPException(409,'请选择同站、更晚且待对账的账单')
    if target['period_month']>=s.execute(text('SELECT CONVERT(char(6),SYSDATETIME(),112)')).scalar_one():raise HTTPException(409,'目标账期须已经结束')
    if row['reviewed_by']==row['created_by'] or not row['review_evidence'] or not row['review_opinion']:raise HTTPException(409,'独立审核依据不完整')
    return {'record':row,'target':dict(target),'preview_hash':fingerprint({'context':value['context_hash'],'target':dict(target)}),
        'current_payable':str(target['payable_amount']),'supplement_amount':str(row['supplement_amount']),
        'result_payable':str(target['payable_amount']+row['supplement_amount'])}


@router.get('/settlement-supplements/{key}/application')
def prepare(key:UUID,target_id:int=Query(gt=0,lt=2**63),account=Depends(REGISTER),session=Depends(get_session)):
    value=application(session,key,target_id,account)
    return {k:v for k,v in value.items() if k not in ('record','target')}


class Application(Wire):
    supplement_id:UUID
    target_settlement_id:int=Field(gt=0,lt=2**63)
    preview_hash:str=Field(pattern=r'^[a-f0-9]{64}$')


@router.post('/settlement-supplements/apply')
def apply(body:Application,account=Depends(REGISTER),session=Depends(get_session)):
    ready(session)
    with writing(session):
        prior=receipt(session,'WEB_SUP_APPLY',body,account)
        if prior:return prior
        lock(session,'supplement-record:'+str(body.supplement_id))
        value=application(session,body.supplement_id,body.target_settlement_id,account,True)
        if value['preview_hash']!=body.preview_hash:raise HTTPException(409,'账单金额或核对资料已变化，请重新预览')
        row=value['record']
        session.execute(text('''INSERT dbo.SettlementDetail(settlement_id,order_id,ended_at_snapshot,settled_at_snapshot,energy_snapshot,
            electricity_base,service_base,minimum_adjustment,settlement_source,refund_state_snapshot,eligibility_checked_at)
            SELECT :target,order_id,ended_at,settled_at,energy_kwh,electricity_base,service_base,minimum_adjustment,
                settlement_source,refund_state_snapshot,eligibility_checked_at FROM dbo.v_OrderSettlementSource WHERE order_id=:order'''),
            {'target':body.target_settlement_id,'order':row['order_id']})
        session.execute(text('''UPDATE dbo.SettlementSupplement SET status='APPLIED',target_settlement_id=:target,
            applied_by=:actor,applied_at=SYSDATETIME() WHERE supplement_id=:id'''),
            {'target':body.target_settlement_id,'actor':account.account_id,'id':str(body.supplement_id)})
        updated=session.execute(text('''UPDATE dbo.SettlementReviewCase SET status='RESOLVED',resolved_at=SYSDATETIME(),resolution=:resolution
            WHERE review_case_id=:id AND assigned_account_id=:actor AND status='PENDING' '''),
            {'id':row['review_case_id'],'actor':account.account_id,'resolution':'补结 '+str(body.supplement_id)+' 已计入账单 #'+str(body.target_settlement_id)})
        if updated.rowcount!=1:raise HTTPException(409,'事项状态或负责人已变化，本次未保存')
        actual=session.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':body.target_settlement_id}).scalar_one()
        if actual!=Decimal(value['result_payable']):raise HTTPException(409,'计入结果与核定金额不一致，本次已回滚')
        return save_receipt(session,body.supplement_id,'WEB_SUP_APPLY',body,account,{'supplement_id':str(body.supplement_id),
            'status':'APPLIED','target_settlement_id':str(body.target_settlement_id),'payable_amount':str(actual)})
