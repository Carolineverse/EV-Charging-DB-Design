"""Order-linked refund settlement adjustments; never executes a customer refund."""
import json
import os
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from evplatform.services import log_operation
from evplatform.web.dependencies import get_session
from evplatform.web.service_access import values
from evplatform.web.settlement_difference_routes import REGISTER, REVIEW, reader, header
from evplatform.web.settlement_confirmation_routes import base_income, fingerprint
from evplatform.web.settlement_generation_routes import lock
from evplatform.web.settlement_income import detail_source

router = APIRouter()


def enabled(session):
    return os.getenv('EV_SETTLEMENT_REFUNDS_ENABLED') == '1' and session.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'


def ready(session):
    if not enabled(session):
        raise HTTPException(503, '退款结算调整尚未启用')


def locate(session, refund_id, account):
    row = session.execute(text('''SELECT p.order_id,d.settlement_id FROM dbo.RefundRecord r
        JOIN dbo.PaymentRecord p ON p.payment_id=r.payment_id
        JOIN dbo.ChargingOrder o ON o.order_id=p.order_id AND o.order_type='PERSONAL'
        JOIN dbo.SettlementDetail d ON d.order_id=p.order_id
        JOIN dbo.SettlementStatement s ON s.settlement_id=d.settlement_id
        WHERE r.refund_id=:id AND (:all=1 OR s.assigned_account_id=:actor)'''),
        {'id':refund_id,'actor':account.account_id,'all':int(account.role_code=='R01')}).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, '退款不在本人负责的个人订单结算中')
    return row


def context(session, refund_id, account, write=False, *, _authorized_origin=None):
    # Internal reuse only: carryover callers first authorize the original bill
    # or the specific refund review case. No HTTP input can set this argument.
    key = locate(session, refund_id, account) if _authorized_origin is None else _authorized_origin
    if write:
        session.execute(text('EXEC dbo.usp_LockSettlementRefundOrder :id'), {'id':key['order_id']})
    summary = header(session, key['settlement_id'], account, write) if _authorized_origin is None else _authorized_origin
    args = {'oid':key['order_id'],'sid':key['settlement_id']}
    hint = 'UPDLOCK,HOLDLOCK' if write else 'HOLDLOCK'
    order = session.execute(text(f'''SELECT o.order_id,o.status,o.paid_amount,o.refund_amount,o.energy_kwh,
        o.opening_station_id,o.settled_at,d.energy_snapshot,d.electricity_base,d.service_base,d.minimum_adjustment,
        d.ended_at_snapshot,d.settled_at_snapshot,d.platform_rate,o.end_time
        FROM dbo.ChargingOrder o WITH({hint}) JOIN {detail_source(session)} d ON d.order_id=o.order_id
        JOIN dbo.SettlementStatement s ON s.settlement_id=d.settlement_id
        WHERE o.order_id=:oid AND d.settlement_id=:sid'''),args).mappings().one()
    payments = session.execute(text('SELECT * FROM dbo.PaymentRecord WITH(HOLDLOCK) WHERE order_id=:oid ORDER BY payment_id'),args).mappings().all()
    refunds = session.execute(text('''SELECT r.* FROM dbo.RefundRecord r WITH(HOLDLOCK)
        JOIN dbo.PaymentRecord p ON p.payment_id=r.payment_id WHERE p.order_id=:oid ORDER BY r.refund_id'''),args).mappings().all()
    refund = next(r for r in refunds if r['refund_id']==refund_id)
    differences = session.execute(text('SELECT * FROM dbo.ReconciliationDifference WITH(HOLDLOCK) WHERE order_id=:oid ORDER BY difference_id'),args).mappings().all()
    carryovers = session.execute(text('''SELECT c.* FROM dbo.SettlementCarryoverAdjustment c WITH(HOLDLOCK)
        JOIN dbo.RefundRecord r ON r.refund_id=c.refund_id JOIN dbo.PaymentRecord p ON p.payment_id=r.payment_id
        WHERE p.order_id=:oid ORDER BY c.carryover_adjustment_id'''),args).mappings().all()
    source = session.execute(text('''SELECT order_id,station_id,energy_kwh,electricity_base,service_base,minimum_adjustment,
        ended_at,settled_at,eligibility_reason,eligibility_status,settlement_source
        FROM dbo.v_OrderSettlementSource WITH(HOLDLOCK) WHERE order_id=:oid'''),args).mappings().one_or_none()
    history = [d for d in differences if d['difference_type']==4 and d['refund_id']==refund_id]
    latest = history[-1] if history else None
    income = base_income(order, order['platform_rate'])
    closed = sum((-d['difference_amount'] for d in differences if d['difference_type']==4 and d['status']==2), Decimal('0'))
    pending = sum((-d['difference_amount'] for d in differences if d['difference_type']==4 and d['status'] in (0,1)), Decimal('0'))
    reserved = sum((-r['adjustment_amount'] for r in carryovers if r['status'] in ('PENDING','APPROVED','APPLIED')), Decimal('0'))
    own_pending = -latest['difference_amount'] if latest and latest['status'] in (0,1) else Decimal('0')
    remaining = max(income-closed-pending-reserved, Decimal('0'))
    review_limit = max(income-closed-pending-reserved+own_pending, Decimal('0'))
    issues = []
    if summary['settlement_status']!=0: issues.append('原账单已锁定，须走跨期核对')
    if refund['status']!='SUCCESS': issues.append('退款尚未成功')
    if not refund['refunded_at']: issues.append('缺少退款成功时间')
    if order['status']!='PAID': issues.append('原订单未结清')
    pairs = [('energy_snapshot','energy_kwh'),('electricity_base','electricity_base'),('service_base','service_base'),
             ('minimum_adjustment','minimum_adjustment'),('ended_at_snapshot','ended_at'),('settled_at_snapshot','settled_at')]
    if source is None or source['station_id']!=order['opening_station_id'] or source['settlement_source']!='PERSONAL' or any(order[a]!=source[b] for a,b in pairs):
        issues.append('费用来源或归属与原快照不一致')
    elif source['eligibility_status']=='INELIGIBLE' and source['eligibility_reason'] not in ('PRE_SETTLE_REFUND','REFUND_PROCESSING'):
        issues.append('订单当前收款及费用依据未核清')
    if sum((p['pay_amount'] for p in payments),Decimal('0'))!=order['paid_amount'] or sum((r['refund_amount'] for r in refunds if r['status']=='SUCCESS'),Decimal('0'))!=order['refund_amount'] or sum((p['refund_amount'] for p in payments),Decimal('0'))!=order['refund_amount']:
        issues.append('退款流水、支付流水与订单金额不一致')
    if any(c['refund_id']==refund_id and c['status'] in ('PENDING','APPROVED','APPLIED') for c in carryovers):
        issues.append('该退款已占用跨期扣回路径')
    active = latest is not None and latest['status'] in (0,1,2)
    if closed<0 or pending<0 or reserved<0 or income<closed+pending+reserved:
        issues.append('历史扣回金额方向或累计金额异常')
    raw = {'actor':account.account_id,'summary':dict(summary),'order':dict(order),'payments':[dict(p) for p in payments],
           'refunds':[dict(r) for r in refunds],'differences':[dict(d) for d in differences],
           'carryovers':[dict(c) for c in carryovers],'source':dict(source) if source else None}
    receipts = session.execute(text('''SELECT object_id,after_data FROM dbo.OperationLog WITH(READPAST,ROWLOCK)
        WHERE object_type='DIFFERENCE' AND action_code='WEB_REFUND_REGISTER'
          AND object_id IN (SELECT CONVERT(varchar(50),difference_id) FROM dbo.ReconciliationDifference WHERE refund_id=:id)'''),{'id':refund_id}).mappings().all()
    assessments = {r['object_id']:json.loads(r['after_data'])['assessment'] for r in receipts}
    return {'summary':values(summary),'order':values(order),'refund':values(refund),
            'income':str(income),'deducted':str(closed),'pending':str(pending),'carryover_reserved':str(reserved),
            'registration_limit':str(min(remaining,max(summary['payable_amount'],Decimal('0')))),
            'review_limit':str(min(review_limit,max(summary['payable_amount'],Decimal('0')))),
            'proposed_payable':str(summary['payable_amount']-own_pending) if own_pending else None,
            'issues':issues,'context_hash':fingerprint(raw),
            'history':[{**values(d),'assessment':assessments.get(str(d['difference_id']))} for d in history],
            'can_register':enabled(session) and account.role_code=='R03' and not issues and not active and remaining>0 and summary['payable_amount']>0,
            'can_review':enabled(session) and account.role_code=='R01' and latest is not None and latest['status'] in (0,1)
                and latest['created_by']!=account.account_id and summary['settlement_status']==0,
            'enabled':enabled(session)}


@router.get('/settlement-refunds')
def listing(state:Literal['UNRESOLVED','PENDING','HANDLED','ALL']='UNRESOLVED',page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(reader),session=Depends(get_session)):
    condition={'UNRESOLVED':"r.status='SUCCESS' AND s.status=0 AND (a.status IS NULL OR a.status=3)",
               'PENDING':'a.status IN (0,1)','HANDLED':'a.status=2','ALL':'1=1'}[state]
    query=f'''FROM dbo.RefundRecord r JOIN dbo.PaymentRecord p ON p.payment_id=r.payment_id
        JOIN dbo.ChargingOrder o ON o.order_id=p.order_id AND o.order_type='PERSONAL'
        JOIN dbo.SettlementDetail d ON d.order_id=o.order_id JOIN dbo.SettlementStatement s ON s.settlement_id=d.settlement_id
        JOIN dbo.ChargingStation st ON st.station_id=s.station_id
        OUTER APPLY(SELECT TOP(1) x.status,x.difference_id FROM dbo.ReconciliationDifference x
            WHERE x.refund_id=r.refund_id AND x.difference_type=4 ORDER BY x.difference_id DESC) a
        WHERE (:all=1 OR s.assigned_account_id=:actor) AND {condition}'''
    params={'all':int(account.role_code=='R01'),'actor':account.account_id}
    count=session.execute(text('SELECT COUNT(*) '+query),params).scalar_one()
    rows=session.execute(text('''SELECT r.refund_id,r.refund_no,r.refund_amount,r.status refund_status,p.order_id,
        s.settlement_id,s.period_month,s.status settlement_status,st.station_name,a.status adjustment_status,a.difference_id '''+query+
        ' ORDER BY r.refund_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'),{**params,'offset':(page-1)*size,'size':size}).mappings()
    return {'items':[values(r) for r in rows],'total':count,'page':page}


@router.get('/settlement-refunds/{refund_id}')
def detail(refund_id:int=Path(gt=0,lt=2**63),account=Depends(reader),session=Depends(get_session)):
    return context(session,refund_id,account)


class Registration(BaseModel):
    amount:Decimal=Field(gt=0,max_digits=12,decimal_places=2)
    assessment:str=Field(min_length=1,max_length=500)
    context_hash:str=Field(pattern=r'^[a-f0-9]{64}$')
    request_id:UUID

    @field_validator('amount')
    @classmethod
    def money(cls,v): return v.quantize(Decimal('.01'))

    @field_validator('assessment')
    @classmethod
    def meaningful(cls,v):
        if not v.strip(): raise ValueError('请填写双方核定依据')
        return v.strip()


@router.post('/settlement-refunds/{refund_id}/adjustments')
def register(body:Registration,refund_id:int=Path(gt=0,lt=2**63),account=Depends(REGISTER),session=Depends(get_session)):
    ready(session)
    lock(session,'refund-adjustment-request:'+str(body.request_id))
    payload={**body.model_dump(mode='json'),'refund_id':str(refund_id)}
    prior=session.execute(text('''SELECT object_id,actor_account_id,after_data FROM dbo.OperationLog WITH(READPAST,ROWLOCK)
        WHERE action_code='WEB_REFUND_REGISTER' AND JSON_VALUE(CASE WHEN ISJSON(after_data)=1 THEN after_data ELSE N'{}' END,'$.request_id')=:uuid'''),{'uuid':str(body.request_id)}).mappings().one_or_none()
    if prior:
        locate(session,refund_id,account)
        if prior['actor_account_id']!=account.account_id or json.loads(prior['after_data'])!=payload:
            raise HTTPException(409,'请求编号已用于其他核定内容')
        return {'difference_id':prior['object_id'],'is_idempotent':True}
    try:
        info=context(session,refund_id,account,True)
        if not info['can_register']: raise HTTPException(409,'该退款当前不可登记，请核对状态、原账单和已有扣回')
        if info['context_hash']!=body.context_hash: raise HTTPException(409,'核对依据已变化，请刷新')
        if body.amount>Decimal(info['registration_limit']): raise HTTPException(409,'核定金额超过原订单剩余收益或本单可扣金额')
        did=session.execute(text('''DECLARE @id bigint; EXEC dbo.usp_RegisterDifference @settlement_id=:sid,@order_id=:oid,
            @difference_type=4,@difference_amount=:amount,@refund_id=:rid,@created_by=:actor,@difference_id=@id OUTPUT; SELECT @id;'''),
            {'sid':int(info['summary']['settlement_id']),'oid':int(info['order']['order_id']),'amount':-body.amount,'rid':refund_id,'actor':account.account_id}).scalar_one()
        log_operation(session,'D','DIFFERENCE',did,'WEB_REFUND_REGISTER',actor_account_id=account.account_id,after_data=json.dumps(payload,ensure_ascii=False))
        session.commit()
    except DBAPIError as exc:
        session.rollback()
        raise HTTPException(409,'退款核定未保存，请刷新后重试') from exc
    return {'difference_id':str(did),'is_idempotent':False}


class Decision(BaseModel):
    decision:Literal['APPROVED','REJECTED']
    evidence:str=Field(min_length=1,max_length=500)
    opinion:str=Field(min_length=1,max_length=500)
    context_hash:str=Field(pattern=r'^[a-f0-9]{64}$')

    @field_validator('evidence','opinion')
    @classmethod
    def meaningful(cls,v):
        if not v.strip(): raise ValueError('请填写审核依据和结论')
        return v.strip()


@router.post('/settlement-refund-adjustments/{difference_id}/decision')
def decide(body:Decision,difference_id:int=Path(gt=0,lt=2**63),account=Depends(REVIEW),session=Depends(get_session)):
    ready(session)
    raw=session.execute(text('SELECT refund_id,order_id FROM dbo.ReconciliationDifference WHERE difference_id=:id AND difference_type=4'),{'id':difference_id}).mappings().one_or_none()
    if raw is None: raise HTTPException(404,'退款核定记录不存在')
    try:
        session.execute(text('EXEC dbo.usp_LockSettlementRefundOrder :id'),{'id':raw['order_id']})
        info=context(session,raw['refund_id'],account,True)
        row=session.execute(text('SELECT * FROM dbo.ReconciliationDifference WITH(UPDLOCK,HOLDLOCK) WHERE difference_id=:id'),{'id':difference_id}).mappings().one()
        if row['created_by']==account.account_id: raise HTTPException(403,'不能审核本人登记的核定')
        target=2 if body.decision=='APPROVED' else 3
        if row['status'] in (2,3):
            receipt=session.execute(text("SELECT after_data FROM dbo.OperationLog WITH(READPAST,ROWLOCK) WHERE object_type='DIFFERENCE' AND object_id=:id AND action_code='WEB_REFUND_DECISION'"),{'id':str(difference_id)}).scalar_one_or_none()
            if row['status']==target and row['reviewed_by']==account.account_id and receipt and json.loads(receipt)==body.model_dump(mode='json'):
                return {'difference_id':str(difference_id),'is_idempotent':True}
            raise HTTPException(409,'已有审核结果，不能覆盖')
        if info['summary']['settlement_status']!=0: raise HTTPException(409,'原账单已锁定')
        if info['context_hash']!=body.context_hash: raise HTTPException(409,'核对依据已变化，请刷新后重新审核')
        if target==2:
            if info['issues'] or -row['difference_amount']>Decimal(info['review_limit']) or row['difference_amount']>=0:
                raise HTTPException(409,'退款或累计扣回核对未通过，请先核实')
            if not info['history'] or int(info['history'][-1]['difference_id'])!=difference_id:
                raise HTTPException(409,'当前核定记录已变化，请刷新')
            session.execute(text('EXEC dbo.usp_CloseDifference :id,:actor,:evidence,:opinion'),{'id':difference_id,'actor':account.account_id,'evidence':body.evidence,'opinion':body.opinion})
        else:
            session.execute(text('''UPDATE dbo.ReconciliationDifference SET status=3,operator_evidence=:evidence,resolution=:opinion,
                reviewed_by=:actor,reviewed_at=SYSDATETIME() WHERE difference_id=:id'''),{'id':difference_id,'actor':account.account_id,'evidence':body.evidence,'opinion':body.opinion})
        log_operation(session,'D','DIFFERENCE',difference_id,'WEB_REFUND_DECISION',actor_account_id=account.account_id,after_data=json.dumps(body.model_dump(mode='json'),ensure_ascii=False))
        session.commit()
    except DBAPIError as exc:
        session.rollback()
        raise HTTPException(409,'退款核定审核未完成，请刷新后重试') from exc
    return {'difference_id':str(difference_id),'is_idempotent':False}
