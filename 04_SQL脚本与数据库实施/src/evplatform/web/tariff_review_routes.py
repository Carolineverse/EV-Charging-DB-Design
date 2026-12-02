"""Immutable price review snapshots. Approval never publishes a rate."""
import hashlib
import json
import os
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session, require_permission
from evplatform.web.tariff_routes import Draft, comparison

router=APIRouter()
SUBMIT=require_permission('TARIFF_MANAGE','ALL',roles=('R01',))
REVIEW=require_permission('PRICE_ADJUST_APPROVE','ALL',roles=('R01',))


def ready(session):
    return os.getenv('EV_TARIFF_REVIEWS_ENABLED')=='1' and session.execute(text("SELECT CASE WHEN OBJECT_ID('dbo.TariffReviewRequest','U') IS NOT NULL AND OBJECT_ID('dbo.TariffReviewDecision','U') IS NOT NULL THEN 1 ELSE 0 END")).scalar_one()==1


def require_ready(session):
    if not ready(session):raise HTTPException(503,'价格审核尚未启用')


def encoded(value):
    def convert(v):
        if isinstance(v,(date,datetime,time)):return v.isoformat()
        if isinstance(v,Decimal):return str(v)
        if isinstance(v,bytes):return v.hex()
        if isinstance(v,UUID):return str(v)
        raise TypeError(type(v).__name__)
    return json.dumps(value,default=convert,sort_keys=True,ensure_ascii=False,separators=(',',':'))


def baseline_hash(session,body):
    until=datetime.combine(body.end_date+timedelta(days=1),time())
    params={'station':body.station_id,'start':body.effective_from,'until':until}
    condition="v.station_id=:station AND v.enterprise_id IS NULL AND v.status='ACTIVE' AND v.effective_from<=:until AND (v.effective_to IS NULL OR v.effective_to>:start)"
    versions=session.execute(text('SELECT v.* FROM dbo.BillingRuleVersion v WITH (HOLDLOCK) WHERE '+condition+' ORDER BY v.rule_version_id'),params).mappings().all()
    rates=session.execute(text('SELECT r.* FROM dbo.BillingRule r WITH (HOLDLOCK) JOIN dbo.BillingRuleVersion v WITH (HOLDLOCK) ON v.rule_version_id=r.rule_version_id WHERE '+condition+' ORDER BY r.billing_rule_id'),params).mappings().all()
    status=session.execute(text('SELECT status FROM dbo.ChargingStation WITH (HOLDLOCK) WHERE station_id=:station'),params).scalar_one()
    return hashlib.sha256(encoded({'versions':[dict(v) for v in versions],'rates':[dict(r) for r in rates],'station_status':status}).encode()).hexdigest()


def checked(session,draft_id,account):
    value=comparison(draft_id,account,session)
    blockers=[m for m in value['errors'] if m not in value['publication_warnings']]
    if blockers:raise HTTPException(409,'方案暂不能审核：'+'；'.join(blockers))
    return value


def current_state(session,row):
    if session.execute(text("SELECT OBJECT_ID('dbo.PublicTariffPublication','U')")).scalar_one() is not None:
        if session.execute(text('SELECT 1 FROM dbo.PublicTariffPublication WHERE request_id=:id'),{'id':str(row['request_id'])}).first():return 'PUBLISHED'
    draft=session.execute(text('SELECT draft_revision=revision,draft_payload FROM dbo.PublicTariffDraft WHERE draft_id=:id'),{'id':str(row['draft_id'])}).mappings().one_or_none()
    if draft is None or bytes(draft['draft_revision'])!=bytes(row['draft_revision']):return 'STALE'
    body=Draft.model_validate_json(row['draft_payload'])
    if any(p.period_type is None for p in body.periods):return 'STALE'
    if body.effective_from<=session.execute(text('SELECT SYSDATETIME()')).scalar_one():return 'STALE'
    if baseline_hash(session,body)!=row['baseline_hash']:return 'STALE'
    return row['decision'] or 'PENDING'


def request_row(session,id,lock=False):
    hint='WITH (UPDLOCK,HOLDLOCK)' if lock else ''
    row=session.execute(text(f'''SELECT q.*,d.decision,d.opinion,d.reviewed_by,d.reviewed_at,a.username submitted_by_name,
        reviewer.username reviewed_by_name FROM dbo.TariffReviewRequest q {hint}
        JOIN dbo.SysAccount a ON a.account_id=q.submitted_by
        LEFT JOIN dbo.TariffReviewDecision d ON d.request_id=q.request_id
        LEFT JOIN dbo.SysAccount reviewer ON reviewer.account_id=d.reviewed_by WHERE q.request_id=:id'''),{'id':str(id)}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'审核记录不存在')
    return row


class Submission(BaseModel):
    revision:str=Field(pattern=r'^[0-9A-F]{16}$')
    comparison_hash:str=Field(pattern=r'^[0-9a-f]{64}$')


@router.post('/admin/tariffs/drafts/{draft_id}/submit-review')
def submit(draft_id:UUID,body:Submission,account=Depends(SUBMIT),session=Depends(get_session)):
    require_ready(session)
    draft=session.execute(text('SELECT * FROM dbo.PublicTariffDraft WITH (UPDLOCK,HOLDLOCK) WHERE draft_id=:id'),{'id':str(draft_id)}).mappings().one_or_none()
    if draft is None:raise HTTPException(404,'草稿不存在')
    if bytes(draft['revision']).hex().upper()!=body.revision:raise HTTPException(409,'草稿已变化，请刷新价格对比再提交')
    snapshot=checked(session,draft_id,account)
    digest=snapshot['baseline_hash']
    if body.comparison_hash!=digest:raise HTTPException(409,'原价格计划已变化，请刷新价格对比后重新提交')
    prior=session.execute(text('''SELECT request_id FROM dbo.TariffReviewRequest WITH (UPDLOCK,HOLDLOCK)
        WHERE draft_id=:draft AND draft_revision=:rev AND baseline_hash=:hash'''),{'draft':str(draft_id),'rev':bytes(draft['revision']),'hash':digest}).scalar_one_or_none()
    if prior:return {'request_id':str(UUID(str(prior))),'is_idempotent':True}
    id=uuid4()
    session.execute(text('''INSERT dbo.TariffReviewRequest(request_id,draft_id,draft_revision,draft_payload,comparison_payload,baseline_hash,submitted_by)
        VALUES(:id,:draft,:rev,:payload,:comparison,:hash,:actor)'''),{'id':str(id),'draft':str(draft_id),'rev':bytes(draft['revision']),
            'payload':draft['draft_payload'],'comparison':encoded(snapshot),'hash':digest,'actor':account.account_id})
    log_operation(session,'B','TariffReviewRequest',id,'TARIFF_REVIEW_SUBMIT',actor_account_id=account.account_id)
    session.commit()
    return {'request_id':str(id),'is_idempotent':False}


@router.get('/admin/price-reviews')
def listing(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(REVIEW),session=Depends(get_session)):
    require_ready(session)
    total=session.execute(text('SELECT COUNT(*) FROM dbo.TariffReviewRequest')).scalar_one()
    ids=session.execute(text('SELECT request_id FROM dbo.TariffReviewRequest ORDER BY submitted_at DESC,request_id OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'),{'offset':(page-1)*size,'size':size}).scalars().all()
    items=[]
    for id in ids:
        row=request_row(session,id);snap=json.loads(row['comparison_payload'])
        items.append({'request_id':str(UUID(str(id))),'station_name':snap['station_name'],'start_date':snap['start_date'],'end_date':snap['end_date'],
            'submitted_by':row['submitted_by_name'],'submitted_at':row['submitted_at'],'state':current_state(session,row)})
    return {'total':total,'items':items}


@router.get('/admin/price-reviews/{request_id}')
def detail(request_id:UUID,account=Depends(REVIEW),session=Depends(get_session)):
    require_ready(session)
    row=request_row(session,request_id)
    return {'request_id':str(request_id),'snapshot':json.loads(row['comparison_payload']),'state':current_state(session,row),
        'submitted_by':row['submitted_by_name'],'submitted_at':row['submitted_at'],'opinion':row['opinion'],
        'decision':row['decision'],'reviewed_by':row['reviewed_by_name'],'reviewed_at':row['reviewed_at'],
        'can_review':row['submitted_by']!=account.account_id,'publication_check_enabled':True,'publication_enabled':False}


class Decision(BaseModel):
    decision:Literal['APPROVED','REJECTED']
    opinion:str=Field(min_length=1,max_length=1000)
    @field_validator('opinion')
    @classmethod
    def meaningful(cls,value):
        if not value.strip():raise ValueError('请填写审核意见')
        return value.strip()


@router.get('/admin/price-reviews/{request_id}/publication-check')
def publication_check(request_id:UUID,account=Depends(REVIEW),session=Depends(get_session)):
    require_ready(session)
    row=request_row(session,request_id)
    session.execute(text('SELECT draft_id FROM dbo.PublicTariffDraft WITH (HOLDLOCK) WHERE draft_id=:id'),{'id':str(row['draft_id'])}).one()
    state=current_state(session,row)
    current=comparison(row['draft_id'],account,session)
    checks=[{'label':'审核已通过且仍有效','passed':state=='APPROVED'},
            {'label':'草稿与审核版本一致','passed':current['revision']==bytes(row['draft_revision']).hex().upper()},
            {'label':'相关原价计划未变化','passed':current['baseline_hash']==row['baseline_hash']},
            {'label':'日期、时段及价格计划检查通过','passed':not current['errors']}]
    return {'checks':checks,'issues':current['errors'],'conditions_met':all(c['passed'] for c in checks),
            'checked_at':current['checked_at'],'publication_enabled':False,
            'notice':'检查仅反映当前状态。正式发布尚未开放，不会改价；发布时仍须在同一事务中重新核验。'}


@router.post('/admin/price-reviews/{request_id}/decision')
def decide(request_id:UUID,body:Decision,account=Depends(REVIEW),session=Depends(get_session)):
    require_ready(session)
    first=request_row(session,request_id)
    session.execute(text('SELECT draft_id FROM dbo.PublicTariffDraft WITH (UPDLOCK,HOLDLOCK) WHERE draft_id=:id'),{'id':str(first['draft_id'])}).one()
    row=request_row(session,request_id,True)
    if row['submitted_by']==account.account_id:raise HTTPException(403,'不能审核本人提交的方案，请由另一位管理员审核')
    if row['decision']:
        if row['reviewed_by']==account.account_id and row['decision']==body.decision and row['opinion']==body.opinion:
            return {'state':current_state(session,row),'is_idempotent':True,'publication_enabled':False}
        raise HTTPException(409,'已有审核结论，不能覆盖')
    if current_state(session,row)=='STALE':raise HTTPException(409,'草稿、原价或适用日期已变化，请重新提交审核')
    checked(session,row['draft_id'],account)
    session.execute(text('''INSERT dbo.TariffReviewDecision(request_id,decision,opinion,reviewed_by)
        VALUES(:id,:decision,:opinion,:actor)'''),{'id':str(request_id),'decision':body.decision,'opinion':body.opinion,'actor':account.account_id})
    log_operation(session,'B','TariffReviewRequest',request_id,'TARIFF_REVIEW_'+body.decision,actor_account_id=account.account_id,
                  after_data=encoded({'decision':body.decision,'publication':False}))
    session.commit()
    return {'state':body.decision,'is_idempotent':False,'publication_enabled':False}
