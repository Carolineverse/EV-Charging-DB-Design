"""Settlement final review: recheck source/refund facts before internal locking."""
import hashlib
import json
import os
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from evplatform.services import log_operation
from evplatform.web.dependencies import get_session
from evplatform.web.service_access import staff_permission, values
from evplatform.web.settlement_detail_routes import ACCESS
from evplatform.web.settlement_generation_routes import lock
from evplatform.web.settlement_income import detail_source

router = APIRouter()
CONFIRM = staff_permission('SETTLEMENT_CONFIRM', 'ALL', 'R01')


def enabled(session):
    return os.getenv('EV_SETTLEMENT_CONFIRMATION_ENABLED') == '1' and session.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, default=str, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def base_income(row, rate):
    service = row['service_base']+row['minimum_adjustment']
    return row['electricity_base']+service-(service*rate).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)


def inspect(session, settlement_id, account, write=False):
    expected = 'ALL' if account.role_code == 'R01' else 'ASSIGNED'
    if account.scope_for('SETTLEMENT_VIEW') != expected:
        raise HTTPException(403, '没有对应范围的结算查看权限')
    params = {'id': settlement_id, 'actor': account.account_id, 'all': int(expected == 'ALL')}
    hint = 'UPDLOCK,HOLDLOCK' if write else 'HOLDLOCK'
    order_source=detail_source(session)
    supplement_column='v.supplement_amount' if order_source=='dbo.v_SettlementOrderIncome' else 'CAST(0 AS decimal(28,2)) supplement_amount'
    header = session.execute(text(f'''SELECT s.*,v.station_name,v.operator_name,v.gross_amount,v.platform_fee,
        v.carryover_amount,v.payable_amount,{supplement_column} FROM dbo.SettlementStatement s WITH({hint})
        JOIN dbo.v_SettlementLedger v ON v.settlement_id=s.settlement_id
        WHERE s.settlement_id=:id AND (:all=1 OR s.assigned_account_id=:actor)'''), params).mappings().one_or_none()
    if header is None:
        raise HTTPException(404, '结算单不存在或不在获派范围内')
    # Refund creation/execution and payments lock ChargingOrder first. Holding
    # these rows stabilizes the facts through the final statement update.
    session.execute(text(f'''SELECT o.order_id FROM dbo.ChargingOrder o WITH({hint})
        JOIN dbo.SettlementDetail d WITH(HOLDLOCK) ON d.order_id=o.order_id
        WHERE d.settlement_id=:id ORDER BY o.order_id'''), params).all()
    orders = session.execute(text(f'''SELECT d.*,v.order_id source_order_id,v.station_id current_station,
        v.energy_kwh current_energy,v.electricity_base current_electricity,v.service_base current_service,
        v.minimum_adjustment current_minimum,v.ended_at current_end,v.settled_at current_settled,
        v.settlement_source current_source,v.eligibility_reason,v.eligibility_status,
        v.payment_amount,v.paid_amount,v.order_refund_amount,v.payment_refund_amount,
        v.successful_refund_amount,v.processing_refund_amount,v.enterprise_receipt_verified
        FROM {order_source} d
        LEFT JOIN dbo.v_OrderSettlementSource v WITH(HOLDLOCK) ON v.order_id=d.order_id
        WHERE d.settlement_id=:id ORDER BY d.order_id'''), params).mappings().all()
    differences = session.execute(text('SELECT * FROM dbo.ReconciliationDifference WITH(HOLDLOCK) WHERE settlement_id=:id ORDER BY difference_id'), params).mappings().all()
    # HOLDLOCK protects empty ranges too: an inserted refund must not slip
    # between the review and confirmation. Orders above serialize B writers.
    refunds = session.execute(text('''SELECT r.*,p.order_id FROM dbo.PaymentRecord p WITH(HOLDLOCK)
        JOIN dbo.RefundRecord r WITH(HOLDLOCK) ON r.payment_id=p.payment_id
        JOIN dbo.SettlementDetail d ON d.order_id=p.order_id
        WHERE d.settlement_id=:id ORDER BY r.refund_id'''), params).mappings().all()
    cases = session.execute(text('''SELECT q.* FROM dbo.SettlementReviewCase q WITH(HOLDLOCK)
        JOIN dbo.SettlementDetail d ON d.order_id=q.order_id WHERE d.settlement_id=:id ORDER BY q.review_case_id'''), params).mappings().all()
    carryovers = session.execute(text('SELECT * FROM dbo.SettlementCarryoverAdjustment WITH(HOLDLOCK) WHERE target_settlement_id=:id OR original_settlement_id=:id ORDER BY carryover_adjustment_id'), params).mappings().all()
    invoices = session.execute(text('SELECT * FROM dbo.SettlementInvoice WITH(HOLDLOCK) WHERE settlement_id=:id ORDER BY invoice_id'), params).mappings().all()
    blockers = []

    def block(code, message, order_id=None, refund_id=None, difference_id=None):
        blockers.append({'code': code, 'message': message, 'order_id': str(order_id) if order_id is not None else None,
                         'refund_id': str(refund_id) if refund_id is not None else None,
                         'difference_id': str(difference_id) if difference_id is not None else None})

    if header['status'] != 0:
        block('STATUS', '账单已确认或结束')
    if account.role_code == 'R01' and header['created_by'] == account.account_id:
        block('SELF_REVIEW', '生成人不能终审本人生成的账单')
    if not orders:
        block('NO_DETAILS', '账单没有订单明细，需先核实来源')
    if header['payable_amount'] < 0:
        block('NEGATIVE', '应结金额不能为负')
    if header['status'] == 0 and invoices:
        block('EARLY_INVOICE', '未确认账单已存在票据，需先核实历史记录')
    supplements=[]
    if session.execute(text("SELECT OBJECT_ID('dbo.SettlementSupplement','U')")).scalar_one() is not None:
        supplements=session.execute(text("SELECT * FROM dbo.SettlementSupplement WITH(HOLDLOCK) WHERE target_settlement_id=:id AND status='APPLIED' ORDER BY supplement_id"),params).mappings().all()
        from evplatform.web.settlement_supplement_routes import approval_proof
        for supplement in supplements:
            order=next((o for o in orders if o['order_id']==supplement['order_id']),None)
            if order is None or not approval_proof(session,supplement) or supplement['supplement_amount']!=base_income(order,supplement['source_platform_rate']):
                block('SUPPLEMENT_PROOF','补结明细与原收益、登记或独立审核依据不一致',supplement['order_id'])
    closed_total = sum((d['difference_amount'] for d in differences if d['status'] == 2), Decimal('0'))
    if header['adjustment_amount'] != closed_total:
        block('ADJUSTMENT_MISMATCH', '账单调整额与已审核差异合计不一致')
    for diff in differences:
        if diff['status'] in (0, 1):
            block('PENDING_DIFFERENCE', f"差异#{diff['difference_id']}尚未处理", diff['order_id'], refund_id=diff['refund_id'], difference_id=diff['difference_id'])
        elif diff['status'] == 2 and (diff['reviewed_by'] is None or diff['reviewed_by'] == diff['created_by']
            or diff['reviewed_at'] is None or not (diff['operator_evidence'] or '').strip() or not (diff['resolution'] or '').strip()):
            block('DIFFERENCE_EVIDENCE', f"差异#{diff['difference_id']}审核依据不完整", diff['order_id'])
    pairs = [('energy_snapshot','current_energy'), ('electricity_base','current_electricity'),
             ('service_base','current_service'), ('minimum_adjustment','current_minimum'),
             ('ended_at_snapshot','current_end'), ('settled_at_snapshot','current_settled'), ('settlement_source','current_source')]
    for row in orders:
        oid = row['order_id']
        income = base_income(row, row['platform_rate'])
        deducted = sum((-d['difference_amount'] for d in differences if d['order_id']==oid and d['difference_type']==4 and d['status']==2), Decimal('0'))
        if deducted < 0 or deducted > income:
            block('REFUND_LIMIT', '退款扣回超过本单原订单运营商收益或金额方向异常', oid)
        if row['source_order_id'] is None:
            block('SOURCE_MISSING', '订单当前费用来源缺失', oid)
        elif row['current_station'] != header['station_id'] or any(row[a] != row[b] for a, b in pairs):
            block('SOURCE_CHANGED', '订单费用、时间或归属与入单快照不一致，需核实', oid)
        elif row['eligibility_status'] == 'INELIGIBLE' and row['eligibility_reason'] not in ('REFUND_PROCESSING', 'PRE_SETTLE_REFUND'):
            block('SOURCE_INVALID', '订单当前收款、核价或结清依据未通过核对', oid)
        if row['settlement_source'] == 'ENTERPRISE':
            # Existing source contract explicitly requires a separate enterprise
            # refund check; an absence of personal refunds is not evidence.
            block('ENTERPRISE_CHECK', '企业退款核验尚无完整接入，暂不开放该订单终审', oid)
        for case in cases:
            if case['order_id'] == oid and case['reason_code'] == 'ENTERPRISE_REFUND' and case['status'] == 'PENDING':
                block('ENTERPRISE_REFUND', f"企业退款复核#{case['review_case_id']}未完成", oid)
    refund_items = []
    refund_by_id = {r['refund_id']:r for r in refunds}
    for diff in differences:
        if diff['difference_type']==4 and diff['status']==2:
            refund = refund_by_id.get(diff['refund_id'])
            if refund is None or refund['status']!='SUCCESS' or refund['order_id']!=diff['order_id'] or diff['difference_amount']>=0:
                block('REFUND_PROOF', '已计入的退款扣回缺少对应成功退款', diff['order_id'], diff['refund_id'])
    for refund in refunds:
        handled = [d for d in differences if d['refund_id'] == refund['refund_id'] and d['order_id'] == refund['order_id']
                   and d['difference_type'] == 4 and d['status'] == 2 and d['difference_amount'] < 0
                   and d['reviewed_by'] is not None and d['reviewed_by'] != d['created_by'] and d['reviewed_at'] is not None
                   and (d['operator_evidence'] or '').strip() and (d['resolution'] or '').strip()]
        if refund['status'] == 'PROCESSING':
            block('REFUND_PROCESSING', '退款仍在处理中', refund['order_id'], refund['refund_id'])
        elif refund['status'] == 'SUCCESS':
            if len(handled) != 1:
                block('REFUND_UNRESOLVED', '成功退款尚无唯一、已审核的本单扣回记录', refund['order_id'], refund['refund_id'])
            if any(c['refund_id'] == refund['refund_id'] and c['status'] in ('PENDING','APPROVED','APPLIED') for c in carryovers):
                block('REFUND_DUPLICATED', '该退款同时占用跨期扣回，需核实重复处理', refund['order_id'], refund['refund_id'])
        refund_items.append({**values(refund), 'handled': len(handled) == 1})
    facts = {'actor':account.account_id, 'header':dict(header), 'orders':[dict(r) for r in orders],
             'differences':[dict(r) for r in differences], 'refunds':[dict(r) for r in refunds],
             'cases':[dict(r) for r in cases], 'carryovers':[dict(r) for r in carryovers], 'invoices':[dict(r) for r in invoices],
             'supplements':[dict(p) for p in supplements]}
    summary = {**values(header), 'total_adjustment':str(header['adjustment_amount']+header['carryover_amount'])}
    return {'summary':summary, 'order_count':len(orders), 'pending_difference_count':sum(d['status'] in (0,1) for d in differences),
            'refunds':refund_items, 'blockers':blockers, 'review_hash':fingerprint(facts),
            'confirmation_enabled':enabled(session),
            'can_confirm':account.role_code=='R01' and account.staff_id is not None and account.scope_for('SETTLEMENT_CONFIRM')=='ALL' and not blockers and enabled(session)}


@router.get('/settlements/{settlement_id}/confirmation')
def preview(settlement_id:int=Path(gt=0,lt=2**63), account=Depends(ACCESS), session=Depends(get_session)):
    try:
        return inspect(session, settlement_id, account)
    except DBAPIError as exc:
        session.rollback()
        raise HTTPException(503, '账单正在办理或核对暂不可用，请稍后刷新') from exc


class Confirmation(BaseModel):
    evidence:str=Field(min_length=1,max_length=500)
    review_hash:str=Field(pattern=r'^[a-f0-9]{64}$')
    request_id:UUID

    @field_validator('evidence')
    @classmethod
    def meaningful(cls, value):
        if not value.strip():
            raise ValueError('请填写运营商确认依据')
        return value.strip()


@router.post('/settlements/{settlement_id}/confirmation')
def confirm(body:Confirmation, settlement_id:int=Path(gt=0,lt=2**63), account=Depends(CONFIRM), session=Depends(get_session)):
    if not enabled(session):
        raise HTTPException(503, '结算终审尚未启用')
    lock(session, 'settlement-confirm-request:'+str(body.request_id))
    payload = {**body.model_dump(mode='json'), 'settlement_id':str(settlement_id)}
    prior = session.execute(text('''SELECT actor_account_id,after_data FROM dbo.OperationLog WITH(READPAST,ROWLOCK)
        WHERE action_code='WEB_SETTLEMENT_CONFIRM' AND JSON_VALUE(CASE WHEN ISJSON(after_data)=1 THEN after_data ELSE N'{}' END,'$.request_id')=:uuid'''), {'uuid':str(body.request_id)}).mappings().one_or_none()
    if prior:
        stored = json.loads(prior['after_data'])
        if prior['actor_account_id'] != account.account_id or stored['request'] != payload:
            raise HTTPException(409, '该请求编号已经用于其他确认内容')
        return {**stored['result'], 'is_idempotent':True}
    try:
        result = inspect(session, settlement_id, account, True)
    except DBAPIError as exc:
        session.rollback()
        raise HTTPException(409, '账单或订单正在办理，请稍后刷新核对') from exc
    if result['blockers']:
        raise HTTPException(409, '终审核对未通过，请先处理页面列出的事项')
    if result['review_hash'] != body.review_hash:
        raise HTTPException(409, '账单或核对依据已变化，请刷新后重新确认')
    try:
        session.execute(text('EXEC dbo.usp_ConfirmSettlement :id,:actor,:evidence'), {'id':settlement_id,'actor':account.account_id,'evidence':body.evidence})
        actual = session.execute(text('SELECT status,confirmed_by,confirmed_at,completed_at,confirmation_evidence FROM dbo.SettlementStatement WHERE settlement_id=:id'), {'id':settlement_id}).mappings().one()
        expected = 2 if Decimal(result['summary']['payable_amount']) == 0 else 1
        if actual['status'] != expected or actual['confirmed_by'] != account.account_id or actual['confirmation_evidence'] != body.evidence:
            session.rollback()
            raise HTTPException(409, '终审结果不一致，本次未保存')
        answer = {'settlement_id':str(settlement_id), 'status':actual['status']}
        # The legacy procedure logs status=1 even for zero bills. Preserve its
        # record; this receipt records the actual resulting status accurately.
        log_operation(session, 'D', 'SETTLEMENT', settlement_id, 'WEB_SETTLEMENT_CONFIRM', actor_account_id=account.account_id,
                      after_data=json.dumps({'request_id':str(body.request_id),'request':payload,'result':answer}, ensure_ascii=False))
        session.commit()
    except DBAPIError as exc:
        session.rollback()
        raise HTTPException(409, '终审未完成，请刷新账单后重试') from exc
    return {**answer, 'is_idempotent':False}
