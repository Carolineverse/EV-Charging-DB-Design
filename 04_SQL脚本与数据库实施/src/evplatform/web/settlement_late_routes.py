"""Read-only late-paid order evidence; never creates cases or changes statements."""
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy import text

from evplatform.web.dependencies import current_account, get_session
from evplatform.web.service_access import values
from evplatform.web.settlement_preview_routes import REASONS, month_bounds

router = APIRouter()


def access(account=Depends(current_account)):
    scope = 'ALL' if account.role_code == 'R01' else 'ASSIGNED'
    permission = 'SETTLEMENT_VIEW' if account.role_code == 'R01' else 'RECONCILIATION_HANDLE'
    if (account.role_code not in ('R01', 'R03') or account.staff_id is None
            or account.scope_for(permission) != scope
            or account.scope_for('SETTLEMENT_VIEW') != scope):
        raise HTTPException(403, '没有对应范围的结算核对权限')
    return account


SOURCE = '''FROM dbo.v_OrderSettlementSource v
 JOIN dbo.SettlementStatement s ON s.station_id=v.station_id
   AND s.period_month=CONVERT(char(6),v.ended_at,112)
 JOIN dbo.ChargingStation st ON st.station_id=s.station_id
 WHERE s.status IN (1,2) AND s.confirmed_at IS NOT NULL
   AND v.settled_at>s.confirmed_at AND v.settled_at<=:now
   AND NOT EXISTS(SELECT 1 FROM dbo.SettlementDetail d WHERE d.order_id=v.order_id)
   AND (:all=1 OR s.assigned_account_id=:actor OR EXISTS(
       SELECT 1 FROM dbo.SettlementReviewCase q WHERE q.order_id=v.order_id
       AND q.period_month=s.period_month AND q.reason_code='LATE_PAID'
       AND q.assigned_account_id=:actor))'''

COLUMNS = '''s.settlement_id original_settlement_id,s.station_id,st.station_name,
 s.period_month source_period_month,s.confirmed_at,s.platform_rate,
 v.order_id,v.ended_at,v.settled_at,v.energy_kwh,v.electricity_base,v.service_base,
 v.minimum_adjustment,v.settlement_source,v.is_settleable,v.unsettleable_reason,
 v.payment_amount,v.paid_amount,v.successful_refund_amount,v.processing_refund_amount'''

READY = '''v.is_settleable=1 AND v.settlement_source='PERSONAL'
 AND v.ended_at<=v.settled_at AND v.electricity_base>=0 AND v.service_base>=0
 AND v.minimum_adjustment>=0 AND s.platform_rate BETWEEN 0 AND 1'''


def present(row):
    result = values(row)
    for key in ('electricity_base', 'service_base', 'minimum_adjustment', 'payment_amount', 'paid_amount', 'successful_refund_amount', 'processing_refund_amount'):
        if row[key] is not None:
            result[key] = str(row[key].quantize(Decimal('.01'), rounding=ROUND_HALF_UP))
    issues = []
    if not row['is_settleable']:
        reason = row['unsettleable_reason']
        issues.append(REASONS.get(reason, reason if reason and not reason.isascii() else '订单收款、退款或核价依据需核实'))
    if row['settlement_source'] != 'PERSONAL':
        issues.append('企业来源需完成独立退款核验')
    if row['ended_at'] > row['settled_at']:
        issues.append('结清时间早于充电结束时间')
    bases = [row[k] for k in ('electricity_base', 'service_base', 'minimum_adjustment')]
    valid = all(v is not None and v >= 0 for v in bases) and Decimal('0') <= row['platform_rate'] <= Decimal('1')
    if not valid:
        issues.append('费用基数或原账单分成费率需核实')
    gross = sum(bases, Decimal('0')) if valid else None
    fee = ((bases[1]+bases[2])*row['platform_rate']).quantize(Decimal('.01'), rounding=ROUND_HALF_UP) if valid else None
    result.update(issues=issues, category='BLOCKED' if issues else 'READY',
                  service_total=str((bases[1]+bases[2]).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)) if valid else None,
                  gross_amount=str(gross.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)) if gross is not None else None,
                  platform_fee=str(fee) if fee is not None else None,
                  estimated_income=str((gross-fee).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)) if gross is not None else None)
    return result


@router.get('/settlement-late-orders')
def listing(category: Literal['ALL', 'READY', 'BLOCKED'] = 'ALL',
            period_month: str | None = Query(None, min_length=6, max_length=6),
            page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
            account=Depends(access), session=Depends(get_session)):
    if period_month is not None:
        month_bounds(period_month)
    now = session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    params = {'now': now, 'all': int(account.role_code == 'R01'), 'actor': account.account_id,
              'month': period_month, 'category': category, 'offset': (page-1)*size, 'size': size}
    source = SOURCE + ' AND (:month IS NULL OR s.period_month=:month)'
    cte = f"WITH evidence AS (SELECT {COLUMNS},CASE WHEN {READY} THEN 'READY' ELSE 'BLOCKED' END category {source}) "
    counts = dict(session.execute(text(cte+'SELECT category,COUNT(*) FROM evidence GROUP BY category'), params).all())
    condition = '' if category == 'ALL' else ' WHERE category=:category'
    rows = session.execute(text(cte+'SELECT * FROM evidence'+condition+
        ' ORDER BY settled_at DESC,order_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'), params).mappings().all()
    return {'items': [present(r) for r in rows], 'counts': {k: counts.get(k, 0) for k in ('READY', 'BLOCKED')},
            'total': sum(counts.values()) if category == 'ALL' else counts.get(category, 0),
            'page': page, 'size': size, 'server_time': now, 'writes_enabled': False}


@router.get('/settlement-late-orders/{settlement_id}/{order_id}')
def detail(settlement_id: int = Path(gt=0, lt=2**63), order_id: int = Path(gt=0, lt=2**63),
           account=Depends(access), session=Depends(get_session)):
    now = session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    params = {'now': now, 'all': int(account.role_code == 'R01'), 'actor': account.account_id,
              'id': settlement_id, 'order': order_id}
    row = session.execute(text('SELECT '+COLUMNS+' '+SOURCE+' AND s.settlement_id=:id AND v.order_id=:order'), params).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, '订单不属于当前可核对的迟到入账范围')
    targets = session.execute(text('''SELECT s.settlement_id,s.period_month,v.payable_amount
        FROM dbo.SettlementStatement s JOIN dbo.v_SettlementLedger v ON v.settlement_id=s.settlement_id
        WHERE s.station_id=:station AND s.period_month>:month AND s.period_month<:current
          AND s.status=0 AND (:all=1 OR s.assigned_account_id=:actor)
        ORDER BY s.period_month,s.settlement_id'''), {**params, 'station': row['station_id'],
            'month': row['source_period_month'], 'current': now.strftime('%Y%m')}).mappings().all()
    cases = session.execute(text('''SELECT review_case_id,status,resolution,created_at,resolved_at
        FROM dbo.SettlementReviewCase WHERE order_id=:order AND period_month=:month AND reason_code='LATE_PAID'
          AND (:all=1 OR assigned_account_id=:actor) ORDER BY review_case_id'''),
        {**params, 'month': row['source_period_month']}).mappings().all()
    from evplatform.web.settlement_supplement_routes import enabled
    return {'order': present(row), 'targets': [values(t) for t in targets],
            'cases': [values(q) for q in cases], 'writes_enabled': enabled(session), 'server_time': now}
