"""Read-only public tariff drafting and preview. Never publishes or mutates rates."""
from datetime import datetime, time
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from evplatform.web.dependencies import get_session, require_permission

router = APIRouter()
ACCESS = require_permission('TARIFF_MANAGE', 'ALL', roles=('R01',))


class Period(BaseModel):
    start: time
    end: time
    electricity: Decimal = Field(ge=0, max_digits=10, decimal_places=4)
    service: Decimal = Field(ge=0, max_digits=10, decimal_places=4)

    @field_validator('start', 'end')
    @classmethod
    def whole_seconds(cls, value):
        if value.tzinfo is not None or value.microsecond:
            raise ValueError('时段须为不带时区的整秒时刻')
        return value


class Draft(BaseModel):
    station_id: str = Field(min_length=1, max_length=20)
    effective_from: datetime
    free_minutes: int = Field(ge=0, le=1440)
    minimum_amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    reason: str = Field(min_length=1, max_length=1000)
    periods: list[Period] = Field(min_length=1, max_length=48)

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
        a, b = second(period.start), second(period.end)
        if a == b:
            return ['开始和结束不能相同；全天价格请拆为两个时段']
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
    now = session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    stations = session.execute(text("SELECT station_id,station_name,status FROM dbo.ChargingStation ORDER BY station_id")).mappings().all()
    return {'server_time': now, 'stations': [dict(r) for r in stations]}


@router.post('/admin/tariffs/preview')
def preview(body: Draft, account=Depends(ACCESS), session=Depends(get_session)):
    now = session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    station = session.execute(text('SELECT status FROM dbo.ChargingStation WHERE station_id=:id'), {'id': body.station_id}).scalar_one_or_none()
    if station is None:
        raise HTTPException(404, '场站不存在')
    errors = validate_coverage(body.periods)
    if body.effective_from <= now:
        errors.append('生效时间须晚于服务器当前时间')
    if station != 'OPERATING':
        errors.append('场站当前非营业状态')
    versions = session.execute(text("""SELECT CONVERT(varchar(20),rule_version_id) rule_version_id,
        effective_from,effective_to,free_minutes,minimum_amount FROM dbo.BillingRuleVersion
        WHERE station_id=:id AND enterprise_id IS NULL AND status='ACTIVE'
        AND (effective_to IS NULL OR effective_to>:at) ORDER BY effective_from"""), {'id': body.station_id, 'at': body.effective_from}).mappings().all()
    replacing = [dict(v) for v in versions if v['effective_from'] < body.effective_from and (v['effective_to'] is None or v['effective_to'] > body.effective_from)]
    future = [dict(v) for v in versions if v['effective_from'] >= body.effective_from]
    if len(replacing) > 1:
        errors.append('已有公共版本重叠，须先人工核实')
    if future:
        errors.append('已有同时或更晚生效的版本，不能直接覆盖其发布计划')
    charging = session.execute(text("SELECT COUNT(*) FROM dbo.ChargingOrder WHERE opening_station_id=:id AND status='CHARGING'"), {'id':body.station_id}).scalar_one()
    return {'server_time':now, 'errors':errors, 'validation_passed':not errors,
            'replacing_versions':replacing, 'scheduled_versions':future, 'currently_charging_orders':charging,
            'publication_enabled':False,
            'notice':'此处仅预览，不保存或发布。生效后的新订单及仍在充电订单的后续费用段使用新单价；免费时长和起步金额沿用各订单启动规则。当前充电数量为查询快照，不能预测届时实际数量。'}
