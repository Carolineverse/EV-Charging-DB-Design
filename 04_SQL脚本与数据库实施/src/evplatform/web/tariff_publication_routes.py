"""Future public-price publication. Reading a plan never changes effective prices."""
from datetime import datetime,time,timedelta
import json
import os
from contextlib import contextmanager
from uuid import UUID,uuid4
from fastapi import APIRouter,Depends,HTTPException
from pydantic import Field,field_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from evplatform.services import log_operation
from evplatform.tariff_versions import allocate_public_pair
from evplatform.web.dependencies import get_session,require_permission
from evplatform.web.feedback_routes import Wire,digest
from evplatform.web.settlement_generation_routes import lock
from evplatform.web.service_access import values
from evplatform.web.tariff_routes import Draft,Period,validate_coverage,comparison
from evplatform.web.tariff_review_routes import request_row,current_state,require_ready,encoded

router=APIRouter()


def access(account=Depends(require_permission('TARIFF_MANAGE','ALL',roles=('R01',)))):
    if account.scope_for('PRICE_ADJUST_APPROVE')!='ALL':raise HTTPException(403,'缺少价格审核权限')
    return account


def storage(session):
    return session.execute(text("SELECT CASE WHEN OBJECT_ID('dbo.PublicTariffPublication','U') IS NOT NULL AND OBJECT_ID('dbo.PublicTariffVersionSequence','SO') IS NOT NULL THEN 1 ELSE 0 END")).scalar_one()==1


def enabled(session):
    return storage(session) and os.getenv('EV_PUBLIC_TARIFF_PUBLICATION_ENABLED')=='1' and session.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'


@contextmanager
def writing(session):
    try:yield
    except HTTPException:
        session.rollback();raise
    except DBAPIError as exc:
        session.rollback();raise HTTPException(409,'发布未保存，请刷新核对后重试') from exc
    except Exception:
        session.rollback();raise


def existing(session,key):
    if not storage(session):return None
    row=session.execute(text('SELECT * FROM dbo.PublicTariffPublication WHERE request_id=:id'),{'id':str(key)}).mappings().one_or_none()
    return dict(row) if row else None


def plan(session,key,account,write=False):
    require_ready(session)
    row=request_row(session,key)
    draft_hint='WITH(UPDLOCK,HOLDLOCK)' if write else 'WITH(HOLDLOCK)'
    session.execute(text('SELECT draft_id FROM dbo.PublicTariffDraft '+draft_hint+' WHERE draft_id=:id'),{'id':str(row['draft_id'])}).one()
    row=request_row(session,key,write)
    try:body=Draft.model_validate_json(row['draft_payload'])
    except ValueError as exc:raise HTTPException(409,'审核快照格式需要更新，请重新保存并提交审核') from exc
    if body.start_date is None or body.end_date is None:raise HTTPException(409,'请补齐适用日期并重新审核')
    end=datetime.combine(body.end_date+timedelta(days=1),time())
    station=session.execute(text('SELECT station_id,station_name,status FROM dbo.ChargingStation '+draft_hint+' WHERE station_id=:id'),{'id':body.station_id}).mappings().one()
    versions=session.execute(text('''SELECT * FROM dbo.BillingRuleVersion WITH(HOLDLOCK) WHERE station_id=:id AND enterprise_id IS NULL
        AND status='ACTIVE' AND (effective_to IS NULL OR effective_to>:start) ORDER BY effective_from,rule_version_id'''),{'id':body.station_id,'start':body.effective_from}).mappings().all()
    issues=[]
    if current_state(session,row)!='APPROVED':issues.append('审核尚未通过或草稿、原价已变化')
    if row['reviewed_by']==row['submitted_by']:issues.append('提交人与审核人必须独立')
    if station['status']!='OPERATING':issues.append('场站当前非营业状态')
    if body.effective_from<=session.execute(text('SELECT SYSDATETIME()')).scalar_one():issues.append('仅支持未来日期生效')
    issues.extend(validate_coverage(body.periods))
    if any(p.period_type is None for p in body.periods):issues.append('每个时段都需要峰、平或谷标签')
    baseline=versions[0] if len(versions)==1 and versions[0]['effective_from']<body.effective_from and versions[0]['effective_to'] is None else None
    if baseline is None:issues.append('首版发布需要唯一长期常规价且没有其他未来计划；请先核实现有安排')
    rates=[]
    if baseline:
        rates=session.execute(text('SELECT * FROM dbo.BillingRule WITH(HOLDLOCK) WHERE rule_version_id=:id ORDER BY period_start_time,billing_rule_id'),{'id':baseline['rule_version_id']}).mappings().all()
        if not rates:issues.append('常规价没有分时时段')
        else:
            old=[Period(start=r['period_start_time'],end=r['period_end_time'],electricity=r['electricity_price'],service=r['service_price'],period_type=r['period_type'].strip()) for r in rates]
            issues.extend(validate_coverage(old))
        affected=session.execute(text('''SELECT COUNT(*) FROM dbo.OrderFeeDetail f JOIN dbo.BillingRule r ON r.billing_rule_id=f.billing_rule_id
            WHERE r.rule_version_id=:id AND f.segment_end>:start'''),{'id':baseline['rule_version_id'],'start':body.effective_from}).scalar_one()
        future_start=session.execute(text('SELECT COUNT(*) FROM dbo.ChargingOrder WHERE startup_rule_version_id=:id AND start_time>=:start'),{'id':baseline['rule_version_id'],'start':body.effective_from}).scalar_one()
        if affected or future_start:issues.append('生效边界之后已有引用原价的订单或费用明细，须先核实，不能直接切换')
    current=comparison(row['draft_id'],account,session)
    issues.extend(e for e in current['errors'] if e not in current['publication_warnings'])
    token=digest({'review':dict(row),'draft':body.model_dump(mode='json'),'versions':[dict(v) for v in versions],'rates':[dict(r) for r in rates],'station':dict(station)})
    fallback=digest({'version':dict(baseline) if baseline else None,'rates':[dict(r) for r in rates]})
    public={'request_id':str(key),'station_name':station['station_name'],'start_date':body.start_date,'end_date':body.end_date,
        'continuation_from':end,'issues':list(dict.fromkeys(issues)),'plan_hash':token,'continuation_hash':fallback,
        'baseline_version':str(baseline['rule_version_id']) if baseline else None,
        'continuation':{'free_minutes':baseline['free_minutes'],'minimum_amount':str(baseline['minimum_amount']),
            'periods':[values(r) for r in rates]} if baseline else None,'publication_enabled':enabled(session),
        'can_publish':not issues and enabled(session),'state':current_state(session,row)}
    return public,row,body,baseline,rates


@router.get('/admin/price-reviews/{key}/publication-plan')
def publication_plan(key:UUID,account=Depends(access),session=Depends(get_session)):
    prior=existing(session,key)
    if prior:
        evidence=json.loads(prior['evidence_payload'])
        return {'state':'PUBLISHED','publication':values({k:v for k,v in prior.items() if k!='evidence_payload'}),'can_publish':False,
            'continuation_from':datetime.fromisoformat(evidence['draft']['end_date'])+timedelta(days=1)}
    return plan(session,key,account)[0]


class Publish(Wire):
    plan_hash:str=Field(pattern=r'^[0-9a-f]{64}$')
    continuation_hash:str=Field(pattern=r'^[0-9a-f]{64}$')
    baseline_version:int=Field(gt=0,lt=2**63)
    confirm_continuation:bool

    @field_validator('confirm_continuation',mode='before')
    @classmethod
    def confirmed(cls,v):
        if v is not True:raise ValueError('请先核对到期接续价格')
        return v


def add_version(session,key,station,start,end,free,minimum):
    session.execute(text('''INSERT dbo.BillingRuleVersion(rule_version_id,station_id,effective_from,effective_to,free_minutes,minimum_amount,status)
        VALUES(:id,:station,:start,:end,:free,:minimum,'ACTIVE')'''),{'id':key,'station':station,'start':start,'end':end,'free':free,'minimum':minimum})


def add_rate(session,key,kind,start,end,electricity,service):
    # SQL's existing constraint forbids equal endpoints. Represent all-day as two exact halves.
    pairs=[(time(),time(12)),(time(12),time())] if start==end==time() else [(start,end)]
    for left,right in pairs:
        session.execute(text('''INSERT dbo.BillingRule(rule_version_id,period_type,period_start_time,period_end_time,electricity_price,service_price)
            VALUES(:id,:kind,:start,:end,:electricity,:service)'''),{'id':key,'kind':kind,'start':left,'end':right,'electricity':electricity,'service':service})


@router.post('/admin/price-reviews/{key}/publish')
def publish(key:UUID,body:Publish,account=Depends(access),session=Depends(get_session)):
    with writing(session):
        if not enabled(session):raise HTTPException(503,'正式价格发布尚未启用')
        lock(session,'public-tariff-publication:'+str(key))
        prior=existing(session,key)
        if prior:
            evidence=json.loads(prior['evidence_payload'])
            if evidence['actor']!=account.account_id or evidence['body_hash']!=digest(body.model_dump(mode='json')):raise HTTPException(409,'该审核方案已发布，不能重复或覆盖')
            return {'publication_id':str(prior['publication_id']),'new_version_id':str(prior['new_version_id']),
                'continuation_version_id':str(prior['continuation_version_id']),'state':'PUBLISHED','is_idempotent':True}
        # Review/decision writers also lock draft then review then versions.
        first=request_row(session,key)
        session.execute(text('SELECT draft_id FROM dbo.PublicTariffDraft WITH(UPDLOCK,HOLDLOCK) WHERE draft_id=:id'),{'id':str(first['draft_id'])}).one()
        request_row(session,key,True)
        session.execute(text('SELECT rule_version_id FROM dbo.BillingRuleVersion WITH(TABLOCKX,HOLDLOCK)')).all()
        value,row,draft,baseline,rates=plan(session,key,account,True)
        if value['issues']:raise HTTPException(409,'；'.join(value['issues']))
        if body.plan_hash!=value['plan_hash'] or body.continuation_hash!=value['continuation_hash'] or body.baseline_version!=baseline['rule_version_id']:
            raise HTTPException(409,'价格计划或接续依据已变化，请重新核对')
        new_id,continuation_id=allocate_public_pair(session)
        end=datetime.combine(draft.end_date+timedelta(days=1),time())
        session.execute(text('UPDATE dbo.BillingRuleVersion SET effective_to=:end,updated_at=SYSDATETIME() WHERE rule_version_id=:id'),{'end':draft.effective_from,'id':baseline['rule_version_id']})
        add_version(session,new_id,draft.station_id,draft.effective_from,end,draft.free_minutes,draft.minimum_amount)
        for p in draft.periods:add_rate(session,new_id,p.period_type,p.start,p.end,p.electricity,p.service)
        add_version(session,continuation_id,draft.station_id,end,None,baseline['free_minutes'],baseline['minimum_amount'])
        for r in rates:add_rate(session,continuation_id,r['period_type'],r['period_start_time'],r['period_end_time'],r['electricity_price'],r['service_price'])
        publication=uuid4()
        evidence={'actor':account.account_id,'body_hash':digest(body.model_dump(mode='json')),'body':body.model_dump(mode='json'),
            'review':dict(row),'original_version':dict(baseline),'original_rates':[dict(r) for r in rates],
            'new_version_id':new_id,'continuation_version_id':continuation_id,'draft':draft.model_dump(mode='json')}
        session.execute(text('''INSERT dbo.PublicTariffPublication(publication_id,request_id,published_by,new_version_id,continuation_version_id,evidence_payload)
            VALUES(:id,:request,:actor,:new,:continuation,:evidence)'''),{'id':str(publication),'request':str(key),'actor':account.account_id,
                'new':new_id,'continuation':continuation_id,'evidence':encoded(evidence)})
        log_operation(session,'B','PublicTariffPublication',publication,'TARIFF_PUBLISH',actor_account_id=account.account_id,after_data=encoded({'request_id':str(key),'new_version_id':new_id,'continuation_version_id':continuation_id}))
        session.commit()
        return {'publication_id':str(publication),'new_version_id':str(new_id),'continuation_version_id':str(continuation_id),'state':'PUBLISHED','is_idempotent':False}
