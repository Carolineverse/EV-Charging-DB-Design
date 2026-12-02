"""Shared public tariff drafts and read-only preview. Never publishes or mutates rates."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import os
import json
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import text
from evplatform.web.dependencies import get_session, require_permission
from evplatform.services import log_operation
from evplatform.tariff_comparison import UnitRate, compare_rates

router = APIRouter()
ACCESS = require_permission('TARIFF_MANAGE', 'ALL', roles=('R01',))


class Period(BaseModel):
    period_type: Literal["峰", "平", "谷"] | None = None
    start: time
    end: time
    electricity: Decimal = Field(ge=0, max_digits=10, decimal_places=4)
    service: Decimal = Field(ge=0, max_digits=10, decimal_places=4)
    end_of_day: bool = False

    @model_validator(mode='before')
    @classmethod
    def midnight_label(cls, value):
        if isinstance(value,dict) and value.get('end') in ('24:00','24:00:00'):
            return {**value,'end':'00:00:00','end_of_day':True}
        return value

    @model_validator(mode='after')
    def midnight_valid(self):
        if self.end_of_day and self.end != time():
            raise ValueError('24:00仅表示当天结束')
        return self

    @field_validator('start', 'end')
    @classmethod
    def whole_seconds(cls, value):
        if value.tzinfo is not None or value.microsecond:
            raise ValueError('时段须为不带时区的整秒时刻')
        return value


class Draft(BaseModel):
    station_id: str = Field(min_length=1, max_length=20)
    effective_from: datetime
    start_date: date | None = None
    end_date: date | None = None
    free_minutes: int = Field(ge=0, le=1440)
    minimum_amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    reason: str = Field(min_length=1, max_length=1000)
    periods: list[Period] = Field(min_length=1, max_length=48)

    @model_validator(mode='after')
    def calendar_dates(self):
        if self.start_date is not None:
            if self.effective_from != datetime.combine(self.start_date,time()):
                raise ValueError('起始日期必须对应当天00:00')
            if self.end_date is not None and (self.end_date < self.start_date or self.end_date == date.max):
                raise ValueError('结束日期不得早于开始日期，且须能计算次日边界')
        elif self.end_date is not None:
            raise ValueError('请选择开始日期')
        return self

    @field_validator('effective_from')
    @classmethod
    def local_time(cls, value):
        if value.tzinfo is not None or value.microsecond % 1000:
            raise ValueError('请使用本地时间，最多三位毫秒')
        return value

    @field_validator('reason')
    @classmethod
    def meaningful_reason(cls, value):
        if not value.strip():
            raise ValueError('请填写调价原因')
        return value.strip()


def validate_coverage(periods):
    def second(t):
        return t.hour * 3600 + t.minute * 60 + t.second
    events = {0: 0, 86400: 0}
    for period in periods:
        a, b = second(period.start), 86400 if period.end_of_day else second(period.end)
        if a == b:
            return ['开始和结束不能相同；全天价格请选择00:00至24:00']
        intervals = [(a, b)] if a < b else [(a, 86400), (0, b)]
        for left, right in intervals:
            events[left] = events.get(left, 0) + 1
            events[right] = events.get(right, 0) - 1
    active = 0
    points = sorted(events)
    for index, point in enumerate(points[:-1]):
        active += events[point]
        if points[index+1] > point and active != 1:
            return ['每天24小时必须恰好覆盖一次，当前存在断档或重叠']
    return []


@router.get('/admin/tariffs/options')
def options(account=Depends(ACCESS), session=Depends(get_session)):
    from evplatform.web.tariff_review_routes import ready
    now = session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    stations = session.execute(text("SELECT station_id,station_name,status FROM dbo.ChargingStation ORDER BY station_id")).mappings().all()
    return {'server_time': now, 'stations': [dict(r) for r in stations], 'draft_storage_enabled': storage_ready(session),'review_enabled':ready(session)}


def storage_ready(session):
    return os.getenv('EV_TARIFF_DRAFTS_ENABLED') == '1' and session.execute(text("SELECT OBJECT_ID('dbo.PublicTariffDraft','U')")).scalar_one() is not None


def require_storage(session):
    if not storage_ready(session):
        raise HTTPException(503, '共享草稿保存尚未启用')


class SaveDraftRequest(BaseModel):
    draft: Draft
    revision: str | None = Field(default=None, pattern=r'^[0-9A-F]{16}$')


def saved_row(row):
    return {'draft_id':str(row['draft_id']), 'draft':json.loads(row['draft_payload']),
            'revision':bytes(row['revision']).hex().upper(), 'updated_at':row['updated_at']}


@router.get('/admin/tariffs/drafts')
def list_drafts(page:int=Query(1,ge=1), size:int=Query(20,ge=1,le=100),
                account=Depends(ACCESS), session=Depends(get_session)):
    from evplatform.web.tariff_review_routes import ready,request_row,current_state
    require_storage(session)
    total=session.execute(text('SELECT COUNT(*) FROM dbo.PublicTariffDraft')).scalar_one()
    rows=session.execute(text("""SELECT d.draft_id,d.revision current_revision,s.station_name,d.updated_at,a.username updated_by,
        JSON_VALUE(d.draft_payload,'$.effective_from') effective_from,
        JSON_VALUE(d.draft_payload,'$.start_date') start_date,JSON_VALUE(d.draft_payload,'$.end_date') end_date
        FROM dbo.PublicTariffDraft d JOIN dbo.ChargingStation s ON s.station_id=d.station_id
        JOIN dbo.SysAccount a ON a.account_id=d.updated_by
        ORDER BY d.updated_at DESC,d.draft_id OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY"""),
        {'offset':(page-1)*size,'size':size}).mappings().all()
    reviews_on=ready(session)
    items=[]
    for row in rows:
        item={**dict(row),'draft_id':str(row['draft_id']),'review_state':'DRAFT'}
        item.pop('current_revision',None)
        if reviews_on:
            latest=session.execute(text('SELECT TOP(1) request_id FROM dbo.TariffReviewRequest WHERE draft_id=:id ORDER BY submitted_at DESC,request_id DESC'),{'id':str(row['draft_id'])}).scalar_one_or_none()
            if latest is not None:
                review=request_row(session,latest)
                item['review_state']=current_state(session,review)
                if item['review_state']=='PUBLISHED' and bytes(row['current_revision'])!=bytes(review['draft_revision']):item['review_state']='STALE'
        items.append(item)
    return {'total':total,'items':items}


@router.get('/admin/tariffs/drafts/{draft_id}')
def get_draft(draft_id:UUID, account=Depends(ACCESS), session=Depends(get_session)):
    require_storage(session)
    row=session.execute(text('SELECT * FROM dbo.PublicTariffDraft WHERE draft_id=:id'),{'id':str(draft_id)}).mappings().one_or_none()
    if row is None: raise HTTPException(404,'草稿不存在')
    return saved_row(row)


@router.post('/admin/tariffs/drafts/{draft_id}')
def save_draft(draft_id:UUID, body:SaveDraftRequest, account=Depends(ACCESS), session=Depends(get_session)):
    require_storage(session)
    if body.draft.start_date is None:
        raise HTTPException(422,'旧草稿请重新选择适用日期，不自动转换原生效时刻')
    coverage=validate_coverage(body.draft.periods)
    if coverage: raise HTTPException(422,coverage[0])
    station=session.execute(text('SELECT station_id FROM dbo.ChargingStation WHERE station_id=:id'),{'id':body.draft.station_id}).first()
    if station is None: raise HTTPException(404,'场站不存在')
    payload=body.draft.model_dump_json()
    args={'id':str(draft_id),'station':body.draft.station_id,'payload':payload,'actor':account.account_id}
    row=session.execute(text('SELECT * FROM dbo.PublicTariffDraft WITH (UPDLOCK,HOLDLOCK) WHERE draft_id=:id'),args).mappings().one_or_none()
    if row is None:
        if body.revision is not None: raise HTTPException(409,'原草稿已不存在，请返回列表核对')
        session.execute(text('''INSERT dbo.PublicTariffDraft(draft_id,station_id,draft_payload,created_by,updated_by)
            VALUES(:id,:station,:payload,:actor,:actor)'''),args)
        action='TARIFF_DRAFT_CREATE'
    else:
        if row['draft_payload']==payload and row['updated_by']==account.account_id:
            return saved_row(row)  # A lost response may be retried without changing revision/audit.
        if body.revision is None or body.revision != bytes(row['revision']).hex().upper():
            raise HTTPException(409,'草稿已被其他人修改，本次未覆盖。请返回列表重新打开；当前填写内容仍保留。')
        session.execute(text('''UPDATE dbo.PublicTariffDraft SET station_id=:station,draft_payload=:payload,
            updated_by=:actor,updated_at=SYSDATETIME() WHERE draft_id=:id'''),args)
        action='TARIFF_DRAFT_UPDATE'
    log_operation(session,'B','PublicTariffDraft',draft_id,action,actor_account_id=account.account_id,
                  after_data=json.dumps({'station_id':body.draft.station_id,'publication':False}))
    session.flush()
    saved=session.execute(text('SELECT * FROM dbo.PublicTariffDraft WHERE draft_id=:id'),args).mappings().one()
    result=saved_row(saved)
    session.commit()
    return result


@router.post('/admin/tariffs/preview')
def preview(body: Draft, account=Depends(ACCESS), session=Depends(get_session)):
    now = session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    station = session.execute(text('SELECT status FROM dbo.ChargingStation WHERE station_id=:id'), {'id': body.station_id}).scalar_one_or_none()
    if station is None:
        raise HTTPException(404, '场站不存在')
    errors = validate_coverage(body.periods)
    if body.start_date is None:
        errors.append('旧草稿请重新选择适用日期，不自动转换原生效时刻')
    if body.effective_from <= now:
        errors.append('生效时间须晚于服务器当前时间')
    if station != 'OPERATING':
        errors.append('场站当前非营业状态')
    versions = session.execute(text("""SELECT CONVERT(varchar(20),rule_version_id) rule_version_id,
        effective_from,effective_to,free_minutes,minimum_amount FROM dbo.BillingRuleVersion
        WHERE station_id=:id AND enterprise_id IS NULL AND status='ACTIVE'
        AND (effective_to IS NULL OR effective_to>:at) ORDER BY effective_from"""), {'id': body.station_id, 'at': body.effective_from}).mappings().all()
    replacing = [dict(v) for v in versions if v['effective_from'] < body.effective_from and (v['effective_to'] is None or v['effective_to'] > body.effective_from)]
    window_end = datetime.combine(body.end_date+timedelta(days=1),time()) if body.end_date else None
    future = [dict(v) for v in versions if v['effective_from'] >= body.effective_from and (window_end is None or v['effective_from'] < window_end)]
    if len(replacing) > 1:
        errors.append('已有公共版本重叠，须先人工核实')
    if future:
        errors.append('已有同时或更晚生效的版本，不能直接覆盖其发布计划')
    publication_warnings=[]
    if window_end and len([v for v in versions if v['effective_from']==window_end and (v['effective_to'] is None or v['effective_to']>window_end)]) != 1:
        publication_warnings.append('结束日期之后尚无唯一接续价格计划；可保存草稿，发布前须补齐')
        errors.extend(publication_warnings)
    charging = session.execute(text("SELECT COUNT(*) FROM dbo.ChargingOrder WHERE opening_station_id=:id AND status='CHARGING'"), {'id':body.station_id}).scalar_one()
    return {'server_time':now, 'effective_to':window_end, 'errors':errors, 'publication_warnings':publication_warnings, 'validation_passed':not errors,
            'replacing_versions':replacing, 'scheduled_versions':future, 'currently_charging_orders':charging,
            'publication_enabled':False,
            'notice':'此处仅预览，不保存或发布。生效后的新订单及仍在充电订单的后续费用段使用新单价；免费时长和起步金额沿用各订单启动规则。当前充电数量为查询快照，不能预测届时实际数量。'}


@router.get('/admin/tariffs/drafts/{draft_id}/comparison')
def comparison(draft_id:UUID, account=Depends(ACCESS), session=Depends(get_session)):
    from evplatform.web.tariff_review_routes import baseline_hash
    require_storage(session)
    row=session.execute(text('SELECT * FROM dbo.PublicTariffDraft WITH (HOLDLOCK) WHERE draft_id=:id'),{'id':str(draft_id)}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'草稿不存在')
    try:
        body=Draft.model_validate_json(row['draft_payload'])
    except ValueError as exc:
        raise HTTPException(422,'草稿格式需要更新，请先继续编辑并保存') from exc
    if body.start_date is None or body.end_date is None:
        raise HTTPException(422,'请先补齐适用日期并保存草稿')
    errors=validate_coverage(body.periods)
    if errors:raise HTTPException(422,errors[0])
    # The baseline is the original public plan for the first day, not a claim
    # about every day in the proposed range or a frozen version for live orders.
    versions=session.execute(text('''SELECT * FROM dbo.BillingRuleVersion WITH (HOLDLOCK)
        WHERE station_id=:station AND enterprise_id IS NULL AND status='ACTIVE'
        AND effective_from<:day_end AND (effective_to IS NULL OR effective_to>:start)'''),
        {'station':body.station_id,'start':body.effective_from,'day_end':body.effective_from+timedelta(days=1)}).mappings().all()
    baseline=None;baseline_issue=None;rows=[]
    if len(versions)!=1 or versions[0]['effective_from']>body.effective_from or (versions[0]['effective_to'] is not None and versions[0]['effective_to']<body.effective_from+timedelta(days=1)):
        baseline_issue='开始日没有唯一覆盖全天的公共价格版本，无法直接对比；请先核实原价格计划。'
    else:
        baseline=versions[0]
        old=session.execute(text('SELECT * FROM dbo.BillingRule WITH (HOLDLOCK) WHERE rule_version_id=:id'),{'id':baseline['rule_version_id']}).mappings().all()
        rows=compare_rates(tuple(UnitRate(r['period_start_time'],r['period_end_time'],r['electricity_price'],r['service_price'],period_type=r['period_type'].strip()) for r in old),
                           tuple(UnitRate(p.start,p.end,p.electricity,p.service,p.end_of_day,p.period_type) for p in body.periods))
    station=session.execute(text('SELECT station_name FROM dbo.ChargingStation WHERE station_id=:id'),{'id':body.station_id}).scalar_one()
    checks=preview(body,account,session)
    comparison_errors=list(checks['errors'])
    if any(p.period_type is None for p in body.periods):comparison_errors.append('请补齐每段峰、平、谷类型，保存后重新提交审核')
    if baseline_issue:comparison_errors.append(baseline_issue)
    comparison_errors.extend(f"{r['start']}—{r['end']}：{r['issue']}" for r in rows if r['issue'])
    return {'draft_id':str(draft_id),'revision':bytes(row['revision']).hex().upper(),'baseline_hash':baseline_hash(session,body),'station_name':station,
            'start_date':body.start_date,'end_date':body.end_date,'reason':body.reason,'checked_at':checks['server_time'],
            'baseline_version':str(baseline['rule_version_id']) if baseline else None,'baseline_issue':baseline_issue,
            'rows':rows,'fees':{'old_free_minutes':baseline['free_minutes'] if baseline else None,
              'old_minimum':str(baseline['minimum_amount']) if baseline else None,'new_free_minutes':body.free_minutes,'new_minimum':str(body.minimum_amount)},
            'errors':comparison_errors,'publication_warnings':checks['publication_warnings'],'validation_passed':not comparison_errors,'publication_enabled':False}
