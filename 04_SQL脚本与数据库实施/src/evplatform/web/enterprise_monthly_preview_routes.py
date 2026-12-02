"""Enterprise-owned monthly review. No billing generation or settlement writes."""
from datetime import timedelta
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text

from evplatform.web.dependencies import get_session, require_permission
from evplatform.web.service_access import values
from evplatform.web.settlement_preview_routes import month_bounds

router = APIRouter()
Category = Literal['ALL', 'UNBILLED', 'INCLUDED', 'REVIEW', 'ONGOING']


def owner(account=Depends(require_permission('MONTHLY_BILL_VIEW', 'ENTERPRISE', roles=('R05',)))):
    if not account.enterprise_id or account.scope_for('FLEET_ORDER_VIEW') != 'ENTERPRISE':
        raise HTTPException(403, '需要有效企业身份及本企业车队订单查看权限')
    return account


REASONS = {
    'UNBILLED': '已核价，尚未入账，待人工核对', 'INCLUDED': '已纳入本企业账单',
    'CROSS_BILL': '入账归属需要核实', 'PERIOD_MISMATCH': '已入账，但账期与结束月份不一致',
    'ONGOING': '尚未结束，结束后按结束月份归集', 'END_MISSING': '缺少有效结束时间',
    'SETTLED_UNBILLED': '已记录结清但未入账，需核实历史付款口径',
    'STATUS': '订单状态需要核实', 'NOT_PRICED': '尚未完成核价', 'TIME': '订单起止时间需要核实',
    'RELEASE': '缺少安全停止及设备释放依据', 'ZERO': '零电量订单需要核对零费与计量依据',
    'AMOUNT': '订单金额需要核实', 'REFUND': '存在退款或付款流水，需要核对',
    'BINDING': '订单开始时的绑定或成员资格无效', 'QUOTA': '额度归属或月份不一致',
    'PRICE': '启动价格归属或有效时间不一致', 'FEES': '费用分段与订单核价快照不一致',
}

CTE = '''WITH raw AS (
    SELECT o.order_id,o.start_time,o.end_time,o.status,o.priced_at,o.energy_kwh,o.gross_amount,o.discount_amount,o.minimum_adjustment,
        o.paid_amount,o.settled_at,o.refund_amount,o.device_released_at,v.vehicle_model,m.member_no,
        CASE WHEN m.fleet_member_id IS NOT NULL AND m.enterprise_id=:enterprise AND m.user_id=o.user_id
            AND v.vehicle_id IS NOT NULL AND v.enterprise_id=:enterprise AND v.user_id IS NULL THEN 1 ELSE 0 END scope_ok,
        b.effective_start_at,b.effective_end_at,m.joined_at,m.left_at,
        q.enterprise_quota_id,q.fleet_member_id quota_member,q.quota_month,b.fleet_member_id,
        rv.rule_version_id,rv.station_id price_station,rv.enterprise_id price_enterprise,rv.effective_from,rv.effective_to,
        o.opening_station_id,d.order_id included_order,es.enterprise_id bill_enterprise,es.billing_period_start,
        CASE WHEN es.enterprise_id=:enterprise THEN es.enterprise_settlement_id END linked_bill_id,
        f.segment_count,f.fee_energy,f.fee_amount,f.invalid_segments
    FROM dbo.ChargingOrder o WITH(HOLDLOCK) JOIN dbo.EnterpriseCardBinding b WITH(HOLDLOCK) ON b.binding_id=o.binding_id
    JOIN dbo.EnterpriseCard c WITH(HOLDLOCK) ON c.enterprise_card_id=b.enterprise_card_id
    LEFT JOIN dbo.FleetMember m WITH(HOLDLOCK) ON m.fleet_member_id=b.fleet_member_id
    LEFT JOIN dbo.Vehicle v WITH(HOLDLOCK) ON v.vehicle_id=b.vehicle_id
    LEFT JOIN dbo.EnterpriseQuota q WITH(HOLDLOCK) ON q.enterprise_quota_id=o.enterprise_quota_id
    LEFT JOIN dbo.BillingRuleVersion rv WITH(HOLDLOCK) ON rv.rule_version_id=o.startup_rule_version_id
    LEFT JOIN dbo.EnterpriseSettlementDetail d WITH(HOLDLOCK) ON d.order_id=o.order_id
    LEFT JOIN dbo.EnterpriseSettlement es WITH(HOLDLOCK) ON es.enterprise_settlement_id=d.enterprise_settlement_id
    OUTER APPLY (SELECT COUNT(*) segment_count,SUM(x.segment_energy_kwh) fee_energy,SUM(x.fee_amount) fee_amount,
        SUM(x.invalid_segment) invalid_segments FROM (SELECT fd.segment_energy_kwh,
        ROUND(fd.segment_energy_kwh*r.electricity_price,2)+ROUND(fd.segment_energy_kwh*r.service_price,2)-fd.free_service_fee fee_amount,
        CASE WHEN r.billing_rule_id IS NULL OR ver.rule_version_id IS NULL OR ver.station_id<>o.opening_station_id
            OR (ver.enterprise_id IS NOT NULL AND ver.enterprise_id<>:enterprise)
            OR fd.segment_start<ver.effective_from OR (ver.effective_to IS NOT NULL AND fd.segment_end>ver.effective_to)
            OR fd.segment_start<o.start_time OR fd.segment_end>o.end_time THEN 1 ELSE 0 END invalid_segment
        FROM dbo.OrderFeeDetail fd WITH(HOLDLOCK) LEFT JOIN dbo.BillingRule r WITH(HOLDLOCK) ON r.billing_rule_id=fd.billing_rule_id
        LEFT JOIN dbo.BillingRuleVersion ver WITH(HOLDLOCK) ON ver.rule_version_id=r.rule_version_id WHERE fd.order_id=o.order_id) x) f
    WHERE c.enterprise_id=:enterprise AND o.order_type='ENTERPRISE'
      AND ((o.end_time>=:start AND o.end_time<:end) OR (o.end_time IS NULL AND o.start_time>=:start AND o.start_time<:end))
), checked AS (SELECT *,
    CASE WHEN scope_ok=0 THEN 'HIDDEN'
        WHEN included_order IS NOT NULL AND (bill_enterprise IS NULL OR bill_enterprise<>:enterprise) THEN 'CROSS_BILL'
        WHEN included_order IS NOT NULL AND (end_time IS NULL OR billing_period_start<>DATEFROMPARTS(YEAR(end_time),MONTH(end_time),1)) THEN 'PERIOD_MISMATCH'
        WHEN included_order IS NOT NULL THEN 'INCLUDED'
        WHEN end_time IS NULL AND status IN ('CREATED','CHARGING') THEN 'ONGOING'
        WHEN end_time IS NULL THEN 'END_MISSING'
        WHEN status='PAID' OR settled_at IS NOT NULL OR paid_amount<>0 THEN 'SETTLED_UNBILLED'
        WHEN status<>'PENDING_PAYMENT' THEN 'STATUS'
        WHEN priced_at IS NULL OR priced_at>:now THEN 'NOT_PRICED'
        WHEN start_time IS NULL OR end_time<start_time OR (end_time=start_time AND energy_kwh>0) THEN 'TIME'
        WHEN device_released_at IS NULL OR device_released_at<end_time THEN 'RELEASE'
        WHEN energy_kwh<=0 THEN 'ZERO'
        WHEN gross_amount<discount_amount THEN 'AMOUNT'
        WHEN refund_amount<>0 OR EXISTS(SELECT 1 FROM dbo.PaymentRecord p WITH(HOLDLOCK) WHERE p.order_id=raw.order_id) THEN 'REFUND'
        WHEN start_time<effective_start_at OR (effective_end_at IS NOT NULL AND start_time>=effective_end_at)
            OR start_time<joined_at OR (left_at IS NOT NULL AND start_time>=left_at) THEN 'BINDING'
        WHEN enterprise_quota_id IS NULL OR quota_member<>fleet_member_id
            OR quota_month<>DATEFROMPARTS(YEAR(start_time),MONTH(start_time),1) THEN 'QUOTA'
        WHEN rule_version_id IS NULL OR price_station<>opening_station_id OR (price_enterprise IS NOT NULL AND price_enterprise<>:enterprise)
            OR start_time<effective_from OR (effective_to IS NOT NULL AND start_time>=effective_to) THEN 'PRICE'
        WHEN segment_count=0 OR fee_energy<>energy_kwh OR invalid_segments<>0
            OR fee_amount+minimum_adjustment<>gross_amount THEN 'FEES'
        ELSE 'UNBILLED' END reason_code FROM raw
), classified AS (SELECT *,CASE WHEN reason_code IN ('HIDDEN','INCLUDED','UNBILLED','ONGOING') THEN reason_code ELSE 'REVIEW' END category FROM checked)
'''


@router.get('/enterprise/monthly-preview/options')
def options(account=Depends(owner), session=Depends(get_session)):
    now = session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    return {'server_time': now, 'current_month': now.strftime('%Y%m'),
            'default_month': (now.date().replace(day=1)-timedelta(days=1)).strftime('%Y%m')}


@router.get('/enterprise/monthly-preview')
def preview(period_month: str = Query(pattern=r'^[0-9]{6}$'), category: Category = 'ALL',
            page: int = Query(1, ge=1, le=1000000), size: int = Query(20, ge=1, le=100),
            account=Depends(owner), session=Depends(get_session)):
    return preview_data(session, account.enterprise_id, period_month, category, page, size)


def preview_data(session, enterprise_id, period_month, category='ALL', page=1, size=20):
    start, end = month_bounds(period_month)
    now = session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    params = {'enterprise': enterprise_id, 'start': start, 'end': end, 'now': now,
              'offset': (page-1)*size, 'size': size, 'category': category}
    existing = session.execute(text('''SELECT enterprise_settlement_id,billing_period_start,total_order_count,total_amount,
        total_energy_kwh,confirmed_at,paid_at FROM dbo.EnterpriseSettlement WITH(HOLDLOCK)
        WHERE enterprise_id=:enterprise AND billing_period_start=:start'''), params).mappings().one_or_none()
    grouped = session.execute(text(CTE+'''SELECT category,COUNT(*) count,
        SUM(CASE WHEN category='UNBILLED' THEN gross_amount-discount_amount ELSE 0 END) amount,
        SUM(CASE WHEN category='UNBILLED' THEN energy_kwh ELSE 0 END) energy FROM classified GROUP BY category'''), params).mappings().all()
    groups = {r['category']: r for r in grouped}
    where = "WHERE category<>'HIDDEN'" if category == 'ALL' else 'WHERE category=:category'
    rows = session.execute(text(CTE+'''SELECT order_id,member_no,vehicle_model,start_time,end_time,status,energy_kwh,
        CASE WHEN priced_at IS NOT NULL THEN gross_amount-discount_amount END priced_amount,
        category,reason_code,linked_bill_id FROM classified '''+where+'''
        ORDER BY COALESCE(end_time,start_time),order_id OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'''), params).mappings().all()
    counts = {key: groups.get(key, {}).get('count', 0) for key in ('UNBILLED','INCLUDED','REVIEW','ONGOING')}
    pending = groups.get('UNBILLED', {})
    return {'period_month': period_month, 'checked_at': now, 'is_closed_month': end <= now.date(),
            'existing_bill': values(existing) if existing else None, 'counts': counts,
            'review_amount': str(pending.get('amount', Decimal('0.00'))),
            'review_energy': str(pending.get('energy', Decimal('0.000'))),
            'hidden_count': groups.get('HIDDEN', {}).get('count', 0),
            'items': [{**values(r), 'reason': REASONS[r['reason_code']]} for r in rows],
            'total': sum(counts.values()) if category == 'ALL' else counts[category],
            'page': page, 'size': size, 'generation_enabled': False}
