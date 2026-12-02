"""Assigned, checked enterprise receivable generation; legacy SQL is never called."""
import json
import os
from decimal import Decimal
from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from evplatform.enterprise_receivables import load_sources, validate_order, financial_snapshot, digest
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session
from evplatform.web.enterprise_bill_assignment_routes import HANDLE, assert_assigned
from evplatform.web.settlement_generation_routes import lock
from evplatform.web.settlement_preview_routes import month_bounds
from evplatform.web.service_access import values

router = APIRouter()
ACTION = 'WEB_ENTERPRISE_BILL_GENERATE'


def enabled(session):
    return os.getenv('EV_ENTERPRISE_MONTHLY_GENERATION_ENABLED') == '1' and session.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'


def provenance(session, key):
    raw = session.execute(text('''SELECT after_data FROM dbo.OperationLog WITH(HOLDLOCK)
        WHERE module_code='A2' AND object_type='EnterpriseSettlement' AND object_id=:id
        AND action_code=:action'''), {'id': key, 'action': ACTION}).scalar_one_or_none()
    return json.loads(raw) if raw else None


def inspect(session, account, enterprise, month):
    assignment = assert_assigned(session, account, enterprise, month)
    start, end = month_bounds(month)
    now = session.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
    existing = session.execute(text('''SELECT enterprise_settlement_id,total_amount,total_order_count FROM dbo.EnterpriseSettlement
        WITH(UPDLOCK,HOLDLOCK) WHERE enterprise_id=:enterprise AND billing_period_start=:start'''), {'enterprise': enterprise, 'start': start}).mappings().one_or_none()
    orders, fees = load_sources(session, enterprise, start, end)
    blockers = []
    if end > now.date():
        blockers.append('账期尚未结束，当月只能预览')
    if existing:
        blockers.append('本月已有账单，不能重复生成；新增漏单须另行补结')
    if not orders:
        blockers.append('本月没有可生成账单的企业订单')
    problems = [validate_order(o, fees.get(o['order_id'], []), enterprise, now) for o in orders]
    if any(problems) and not existing:
        blockers.append(f'{sum(bool(p) for p in problems)}笔订单的核价、归属或付款事实需要核实，请先核对订单')
    # No silent omission: all orders in the month must be verified or this batch is blocked.
    eligible = [o for o, p in zip(orders, problems) if not p]
    amount = sum((o['gross_amount']-o['discount_amount'] for o in eligible), Decimal('0.00'))
    energy = sum((o['energy_kwh'] for o in eligible), Decimal('0.000'))
    if amount > Decimal('9999999999.99') or energy > Decimal('999999999.999'):
        blockers.append('账单汇总超出当前数据库金额或电量容量')
    source_hash = digest(financial_snapshot(orders, fees))
    preview_hash = digest({'enterprise': enterprise, 'month': month, 'assignment': assignment, 'source': source_hash,
                           'existing': dict(existing) if existing else None})
    public = {'period_month': month, 'enterprise_id': enterprise, 'order_count': len(eligible),
              'total_amount': str(amount), 'total_energy_kwh': str(energy), 'preview_hash': preview_hash,
              'blockers': blockers, 'enabled': enabled(session), 'existing_bill': values(existing) if existing else None,
              'issues': [] if existing else list(dict.fromkeys(p for p in problems if p)),
              'can_generate': not blockers and enabled(session)}
    return public, orders, fees, source_hash


@router.get('/service/enterprise-monthly-preview/generation-check')
def check(enterprise_id: str = Query(pattern=r'^[A-Za-z0-9_-]{1,20}$'), period_month: str = Query(pattern=r'^[0-9]{6}$'),
          account=Depends(HANDLE), session=Depends(get_session)):
    return inspect(session, account, enterprise_id, period_month)[0]


class Generation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enterprise_id: str = Field(pattern=r'^[A-Za-z0-9_-]{1,20}$')
    period_month: str = Field(pattern=r'^[0-9]{6}$')
    preview_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    request_id: UUID


@router.post('/service/enterprise-monthly-preview/generate')
def generate(body: Generation, account=Depends(HANDLE), session=Depends(get_session)):
    try:
        if not enabled(session):
            raise HTTPException(503, '企业月结生成尚未启用')
        assert_assigned(session, account, body.enterprise_id, body.period_month)
        lock(session, 'enterprise-bill-generate-request:'+str(body.request_id))
        prior = session.execute(text('''SELECT actor_account_id,after_data FROM dbo.OperationLog WITH(READPAST,ROWLOCK)
            WHERE action_code=:action AND JSON_VALUE(after_data,'$.request_id')=:request'''),
            {'action': ACTION, 'request': str(body.request_id)}).mappings().one_or_none()
        if prior:
            entry = json.loads(prior['after_data'])
            if prior['actor_account_id'] != account.account_id or entry['facts'] != body.model_dump(mode='json'):
                raise HTTPException(409, '请求编号已用于其他内容，请重新核对')
            return {**entry['result'], 'is_idempotent': True}
        lock(session, 'enterprise-bill-case:'+body.enterprise_id+'|'+body.period_month)
        public, orders, fees, source_hash = inspect(session, account, body.enterprise_id, body.period_month)
        if public['blockers']:
            raise HTTPException(409, '；'.join(public['blockers']))
        if public['preview_hash'] != body.preview_hash:
            raise HTTPException(409, '订单、费用或分派已变化，请重新核对后生成')
        now = session.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
        key = 'EB'+uuid4().hex[:18].upper()
        session.execute(text('''INSERT dbo.EnterpriseSettlement(enterprise_settlement_id,enterprise_id,billing_period_start,
            total_order_count,total_energy_kwh,total_amount,generated_at,created_at,updated_at)
            VALUES(:id,:enterprise,:start,:count,:energy,:amount,:now,:now,:now)'''),
            {'id': key, 'enterprise': body.enterprise_id, 'start': month_bounds(body.period_month)[0], 'count': len(orders),
             'energy': Decimal(public['total_energy_kwh']), 'amount': Decimal(public['total_amount']), 'now': now})
        session.execute(text('''INSERT dbo.EnterpriseSettlementDetail(enterprise_settlement_id,order_id,fleet_member_id,vehicle_id,
            payable_amount,energy_kwh,created_at) VALUES(:bill,:order,:member,:vehicle,:amount,:energy,:now)'''),
            [{'bill': key, 'order': o['order_id'], 'member': o['fleet_member_id'], 'vehicle': o['vehicle_id'],
              'amount': o['gross_amount']-o['discount_amount'], 'energy': o['energy_kwh'], 'now': now} for o in orders])
        result = {'enterprise_settlement_id': key, 'total_amount': public['total_amount'], 'order_count': len(orders)}
        log_operation(session, 'A2', 'EnterpriseSettlement', key, ACTION, actor_account_id=account.account_id,
            after_data=json.dumps({'request_id': str(body.request_id), 'facts': body.model_dump(mode='json'),
                                   'result': result, 'source_hash': source_hash}, ensure_ascii=False))
        session.commit()
        return {**result, 'is_idempotent': False}
    except HTTPException:
        session.rollback()
        raise
    except DBAPIError as exc:
        session.rollback()
        raise HTTPException(409, '账单生成未完成，请刷新核对后重试') from exc
    except Exception:
        session.rollback()
        raise
