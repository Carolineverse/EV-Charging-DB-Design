"""New enterprise receivables: validate priced facts; never reprice or commit.

Historical bills and the legacy charge-end settlement helper are untouched.
"""
import hashlib
import json
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from sqlalchemy import text


class ReceivableConflict(ValueError):
    pass


def encoded(value):
    return json.dumps(value, default=str, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


CONTEXT = '''FROM dbo.ChargingOrder o WITH(UPDLOCK,HOLDLOCK)
 JOIN dbo.EnterpriseCardBinding b WITH(HOLDLOCK) ON b.binding_id=o.binding_id
 JOIN dbo.EnterpriseCard c WITH(HOLDLOCK) ON c.enterprise_card_id=b.enterprise_card_id
 LEFT JOIN dbo.FleetMember m WITH(HOLDLOCK) ON m.fleet_member_id=b.fleet_member_id
 LEFT JOIN dbo.Vehicle v WITH(HOLDLOCK) ON v.vehicle_id=b.vehicle_id
 LEFT JOIN dbo.EnterpriseQuota q WITH(HOLDLOCK) ON q.enterprise_quota_id=o.enterprise_quota_id
 LEFT JOIN dbo.BillingRuleVersion rv WITH(HOLDLOCK) ON rv.rule_version_id=o.startup_rule_version_id
 WHERE c.enterprise_id=:enterprise AND o.order_type='ENTERPRISE'
 AND ((o.end_time>=:start AND o.end_time<:end) OR (o.end_time IS NULL AND o.start_time>=:start AND o.start_time<:end)) '''


def load_sources(session, enterprise, start, end):
    args = {'enterprise': enterprise, 'start': start, 'end': end}
    orders = [dict(r) for r in session.execute(text('''SELECT o.order_id,o.user_id,o.binding_id,o.enterprise_quota_id,
        o.gun_id,o.start_time,o.end_time,o.status,o.priced_at,o.energy_kwh,o.gross_amount,o.discount_amount,
        o.minimum_adjustment,o.paid_amount,o.settled_at,o.refund_amount,o.device_released_at,o.opening_station_id,
        o.startup_rule_version_id,b.fleet_member_id,b.vehicle_id,m.enterprise_id member_enterprise,m.user_id member_user,
        v.enterprise_id vehicle_enterprise,v.user_id vehicle_user,b.effective_start_at,b.effective_end_at,m.joined_at,m.left_at,
        q.fleet_member_id quota_member,q.quota_month,q.reserved_amount,
        rv.station_id price_station,rv.enterprise_id price_enterprise,rv.effective_from,rv.effective_to,rv.minimum_amount,rv.free_minutes,
        (SELECT COUNT(*) FROM dbo.BillingRuleVersion candidate WITH(HOLDLOCK) WHERE candidate.station_id=o.opening_station_id
         AND candidate.enterprise_id=:enterprise AND candidate.status='ACTIVE' AND candidate.effective_from<=o.start_time
         AND (candidate.effective_to IS NULL OR candidate.effective_to>o.start_time)) private_matches,
        (SELECT COUNT(*) FROM dbo.PaymentRecord p WITH(HOLDLOCK) WHERE p.order_id=o.order_id) payments,
        (SELECT COUNT(*) FROM dbo.EnterpriseSettlementDetail d WITH(HOLDLOCK) WHERE d.order_id=o.order_id) included,
        (SELECT COUNT(*) FROM dbo.OrderCommand cmd WITH(HOLDLOCK) WHERE cmd.order_id=o.order_id AND cmd.status IN ('PENDING','SENT')) active_commands '''+CONTEXT+' ORDER BY o.order_id'), args).mappings()]
    fees = [dict(r) for r in session.execute(text('''SELECT fd.order_id,fd.order_fee_detail_id,fd.billing_rule_id,
        fd.segment_start,fd.segment_end,fd.segment_energy_kwh,fd.free_service_fee,
        r.electricity_price,r.service_price,r.period_start_time,r.period_end_time,r.period_type,
        ver.station_id,ver.enterprise_id,ver.effective_from,ver.effective_to,
        (SELECT COUNT(*) FROM dbo.BillingRuleVersion candidate WITH(HOLDLOCK) WHERE candidate.station_id=ver.station_id
         AND candidate.enterprise_id=:enterprise AND candidate.status='ACTIVE' AND candidate.effective_from<fd.segment_end
         AND (candidate.effective_to IS NULL OR candidate.effective_to>fd.segment_start)) private_matches
        FROM dbo.OrderFeeDetail fd WITH(HOLDLOCK)
        LEFT JOIN dbo.BillingRule r WITH(HOLDLOCK) ON r.billing_rule_id=fd.billing_rule_id
        LEFT JOIN dbo.BillingRuleVersion ver WITH(HOLDLOCK) ON ver.rule_version_id=r.rule_version_id
        WHERE fd.order_id IN (SELECT o.order_id '''+CONTEXT+''') ORDER BY fd.order_id,fd.segment_start,fd.order_fee_detail_id'''), args).mappings()]
    grouped = {}
    for f in fees:
        grouped.setdefault(f['order_id'], []).append(f)
    return orders, grouped


def validate_order(o, fees, enterprise, now, *, included=False):
    """Check current facts without silently repairing any historical input."""
    if o['member_enterprise'] != enterprise or o['member_user'] != o['user_id'] or o['vehicle_enterprise'] != enterprise or o['vehicle_user'] is not None:
        return '订单的成员或车辆归属不一致'
    if o['included'] != int(included):
        return '订单已入账或账单明细关联不一致'
    if o['status'] != 'PENDING_PAYMENT' or o['paid_amount'] != 0 or o['settled_at'] is not None or o['payments'] or o['refund_amount']:
        return '存在历史付款、退款或不适用的订单状态'
    start, end = o['start_time'], o['end_time']
    if not start or not end or end <= start or end > now or not o['priced_at'] or not end <= o['priced_at'] <= now:
        return '缺少有效的结束时间或核价时间'
    if not o['device_released_at'] or not end <= o['device_released_at'] <= now or o['active_commands']:
        return '设备释放或待执行指令需要核查'
    if not o['effective_start_at'] or start < o['effective_start_at'] or (o['effective_end_at'] and start >= o['effective_end_at']) or not o['joined_at'] or start < o['joined_at'] or (o['left_at'] and start >= o['left_at']):
        return '订单启动时的绑定或成员资格无效'
    if o['quota_member'] != o['fleet_member_id'] or o['quota_month'] != start.date().replace(day=1):
        return '额度的成员或月份不一致'
    if o['reserved_amount'] != 0:
        return '存在尚未核清的额度预占'
    if o['price_station'] != o['opening_station_id'] or o['price_enterprise'] not in (None, enterprise) or not o['effective_from'] or start < o['effective_from'] or (o['effective_to'] and start >= o['effective_to']):
        return '启动价格的归属或有效期不一致'
    if o['private_matches'] > 1 or (o['private_matches'] and o['price_enterprise'] is None):
        return '企业专属价格存在冲突或未按优先规则使用'
    if not fees or o['energy_kwh'] <= 0 or o['gross_amount'] - o['discount_amount'] <= 0:
        return '零电量或零应付订单需单独核对'
    electricity = service = energy = Decimal(0)
    cursor = start
    for f in fees:
        a, b = f['segment_start'], f['segment_end']
        if a != cursor or b <= a or b > end:
            return '费用时段存在断档、重叠或越界'
        if f['station_id'] != o['opening_station_id'] or f['enterprise_id'] not in (None, enterprise) or not f['effective_from'] or a < f['effective_from'] or (f['effective_to'] and b > f['effective_to']):
            return '费用段价格的归属或有效期不一致'
        if f['private_matches'] > 1 or (f['private_matches'] and f['enterprise_id'] is None):
            return '费用段未按企业专属价格优先规则核价'
        if f['period_start_time'] is None or f['period_end_time'] is None or f['period_type'] not in ('峰','平','谷'):
            return '费用段缺少分时价格依据'
        period_start = datetime.combine(a.date(), f['period_start_time'])
        if a < period_start:
            period_start -= timedelta(days=1)
        period_end = datetime.combine(period_start.date(), f['period_end_time'])
        if period_end <= period_start:
            period_end += timedelta(days=1)
        if b > period_end:
            return '费用段越过了所引用的分时时段'
        def rounded(v):
            return v.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
        raw_service = rounded(f['segment_energy_kwh'] * f['service_price'])
        if f['free_service_fee'] < 0 or f['free_service_fee'] > raw_service:
            return '免费服务费超过该段服务费'
        if f['free_service_fee'] and (not o['free_minutes'] or a >= start+timedelta(minutes=o['free_minutes'])):
            return '免费服务费缺少对应的免费时长依据'
        electricity += rounded(f['segment_energy_kwh'] * f['electricity_price'])
        service += raw_service - f['free_service_fee']
        energy += f['segment_energy_kwh']
        cursor = b
    minimum = max(Decimal(0), o['minimum_amount'] - electricity - service)
    if cursor != end or energy != o['energy_kwh'] or o['minimum_adjustment'] != minimum or o['gross_amount'] != electricity + service + minimum or not 0 <= o['discount_amount'] <= service + minimum:
        return '费用分段与核价电量、金额或优惠范围不一致'
    return None


def financial_snapshot(orders, grouped):
    """Exclude mutable present-day membership end dates; revalidate them separately."""
    fields = ('order_id','user_id','binding_id','enterprise_quota_id','gun_id','start_time','end_time','status',
              'priced_at','energy_kwh','gross_amount','discount_amount','minimum_adjustment','paid_amount',
              'settled_at','refund_amount','device_released_at','opening_station_id','startup_rule_version_id',
              'fleet_member_id','vehicle_id','minimum_amount','free_minutes')
    fee_fields = ('order_fee_detail_id','billing_rule_id','segment_start','segment_end','segment_energy_kwh',
                  'free_service_fee','electricity_price','service_price','period_start_time','period_end_time','period_type')
    return [{'order': {k: o[k] for k in fields},
             'fees': [{k: f[k] for k in fee_fields} for f in grouped.get(o['order_id'], [])]} for o in orders]


def validate_bill_sources(session, bill, provenance, now):
    """Validate the saved receivable and its current B facts without updating them."""
    start = bill['billing_period_start']
    end = (start.replace(day=28)+timedelta(days=4)).replace(day=1)
    orders, fees = load_sources(session, bill['enterprise_id'], start, end)
    details = [dict(r) for r in session.execute(text('''SELECT order_id,fleet_member_id,vehicle_id,payable_amount,energy_kwh
        FROM dbo.EnterpriseSettlementDetail WITH(UPDLOCK,HOLDLOCK) WHERE enterprise_settlement_id=:id ORDER BY order_id'''), {'id': bill['enterprise_settlement_id']}).mappings()]
    by_id = {o['order_id']: o for o in orders}
    selected = [by_id[d['order_id']] for d in details if d['order_id'] in by_id]
    if len(selected) != len(details) or len(details) != bill['total_order_count'] or sum((d['payable_amount'] for d in details), Decimal(0)) != bill['total_amount'] or sum((d['energy_kwh'] for d in details), Decimal(0)) != bill['total_energy_kwh']:
        raise ReceivableConflict('账单汇总、明细或订单归属已变化')
    if provenance['source_hash'] != digest(financial_snapshot(selected, fees)):
        raise ReceivableConflict('账单生成后的订单或费用依据发生变化，须先核对')
    for o, d in zip(selected, details):
        problem = validate_order(o, fees.get(o['order_id'], []), bill['enterprise_id'], now, included=True)
        if problem or d['fleet_member_id'] != o['fleet_member_id'] or d['vehicle_id'] != o['vehicle_id'] or d['payable_amount'] != o['gross_amount']-o['discount_amount'] or d['energy_kwh'] != o['energy_kwh']:
            raise ReceivableConflict(problem or '订单与原账单快照不一致')
    return details


def settle_verified_bill(session, bill, provenance, now):
    """B writeback for new provenanced bills, in the receipt review transaction."""
    details = validate_bill_sources(session, bill, provenance, now)
    for d in details:
        result = session.execute(text('''UPDATE dbo.ChargingOrder SET status='PAID',paid_amount=:amount,settled_at=:now,updated_at=:now
            WHERE order_id=:id AND status='PENDING_PAYMENT' AND paid_amount=0 AND settled_at IS NULL'''),
            {'amount': d['payable_amount'], 'now': now, 'id': d['order_id']})
        if result.rowcount != 1:
            raise ReceivableConflict('订单状态已变化，结清回写已取消')
    return len(details)
