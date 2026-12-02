"""Record verified invoices; never issue invoices through a tax channel."""
import json
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from evplatform.services import log_operation
from evplatform.web.dependencies import get_session
from evplatform.web.service_access import staff_permission, values
from evplatform.web.settlement_generation_routes import lock
from evplatform.web.settlement_invoice_routes import context, enabled

router = APIRouter()
BLUE = staff_permission('INVOICE_ISSUE', 'ASSIGNED', 'R03')
RED = staff_permission('INVOICE_RED_FLUSH', 'ASSIGNED', 'R03')
REVIEW = staff_permission('INVOICE_RED_APPROVE', 'ALL', 'R01')


class Request(BaseModel):
    model_config = ConfigDict(extra='forbid')
    context_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    request_id: UUID
    evidence: str = Field(min_length=1, max_length=500)

    @field_validator('evidence')
    @classmethod
    def evidence_required(cls, value):
        if not value.strip():
            raise ValueError('请填写核验或申请依据')
        return value.strip()


def actual_time(value):
    if value is not None:
        if value.tzinfo is not None:
            raise ValueError('请使用服务器本地票面时间')
        return value.replace(microsecond=value.microsecond//1000*1000)
    return value


class BlueReceipt(Request):
    invoice_no: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9/_-]{0,49}$')
    invoice_title: str = Field(min_length=1, max_length=100)
    tax_number: str = Field(pattern=r'^[A-Za-z0-9]{1,30}$')
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    issued_at: datetime
    verified: Literal[True]

    @field_validator('invoice_title')
    @classmethod
    def title_required(cls, value):
        value = value.strip()
        if not value or len(value.encode('utf-16-le')) > 200:
            raise ValueError('购方抬头必填且不可超过100个数据库字符')
        return value

    @field_validator('amount')
    @classmethod
    def money(cls, value):
        return value.quantize(Decimal('.01'))

    _local_time = field_validator('issued_at')(actual_time)


class RedApplication(Request):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator('reason')
    @classmethod
    def reason_required(cls, value):
        value = value.strip()
        if not value or len(value.encode('utf-16-le')) > 1000:
            raise ValueError('红冲原因必填且不可超过500个数据库字符')
        return value


class RedDecision(Request):
    decision: Literal['APPROVED', 'REJECTED']
    opinion: str = Field(min_length=1, max_length=500)
    invoice_no: str | None = Field(default=None, pattern=r'^[A-Za-z0-9][A-Za-z0-9/_-]{0,49}$')
    issued_at: datetime | None = None
    verified: Literal[True] | None = None
    _local_time = field_validator('issued_at')(actual_time)

    @field_validator('opinion')
    @classmethod
    def opinion_required(cls, value):
        if not value.strip():
            raise ValueError('请填写审核意见')
        return value.strip()

    @model_validator(mode='after')
    def actual_red_receipt(self):
        if self.decision == 'APPROVED' and (not self.invoice_no or not self.issued_at or self.verified is not True):
            raise ValueError('登记成功必须提供真实红票号、开具时间和核验确认')
        if self.decision == 'REJECTED' and any(v is not None for v in (self.invoice_no, self.issued_at, self.verified)):
            raise ValueError('驳回时不应提交红票开具信息')
        return self


def current_invoice(session, key):
    return values(session.execute(text('SELECT * FROM dbo.SettlementInvoice WHERE invoice_id=:id'), {'id': key}).mappings().one())


def audit(session, key, action, actor, data):
    log_operation(session, 'D', 'INVOICE_WEB', key, action, actor_account_id=actor.account_id,
                  after_data=json.dumps(data, ensure_ascii=False, default=str))


def perform(session, sid, iid, body, action, account):
    try:
        if not enabled(session):
            raise HTTPException(503, '票据登记尚未启用')
        lock(session, 'invoice-request:'+str(body.request_id))
        payload = {**body.model_dump(mode='json'), 'settlement_id': str(sid), 'invoice_id': str(iid) if iid else None, 'action': action}
        previous = session.execute(text('''SELECT object_id,actor_account_id,after_data FROM dbo.OperationLog
            WHERE object_type='INVOICE_WEB' AND JSON_VALUE(CASE WHEN ISJSON(after_data)=1 THEN after_data ELSE N'{}' END,'$.request_id')=:uuid'''),
            {'uuid': str(body.request_id)}).mappings().one_or_none()
        lock(session, 'invoice-statement:'+str(sid))
        info = context(session, sid, account, True)
        if previous:
            if previous['actor_account_id'] != account.account_id or json.loads(previous['after_data'])['request'] != payload:
                raise HTTPException(409, '请求编号已用于其他内容')
            return {'invoice_id': previous['object_id'], 'is_idempotent': True}
        if info['context_hash'] != body.context_hash:
            raise HTTPException(409, '账单、票据或核验依据已变化，请刷新后重新核对')
        before_row = next((r for r in info['items'] if int(r['invoice_id']) == iid), None) if iid else None
        if iid and before_row is None:
            raise HTTPException(404, '票据不属于当前结算单')
        before = {k: info[k] for k in ('summary', 'effective_amount', 'invoice_balance')}
        before['invoice'] = current_invoice(session, iid) if iid else None
        expected = Decimal(info['effective_amount'])
        now = info['server_time']
        if isinstance(body, (BlueReceipt, RedDecision)) and body.issued_at is not None:
            if body.issued_at > now:
                raise HTTPException(422, '票面开具时间不能晚于服务器当前时间')
            lock(session, 'invoice-number:'+body.invoice_no.upper())
            if session.execute(text('SELECT invoice_id FROM dbo.SettlementInvoice WITH(UPDLOCK,HOLDLOCK) WHERE invoice_no=:no'), {'no': body.invoice_no}).first():
                raise HTTPException(409, '该票号已登记，不能重复使用')
        if action == 'WEB_INVOICE_BLUE':
            if not info['can_register_blue']:
                raise HTTPException(409, '当前账单不允许登记蓝票，请先核对状态及历史依据')
            if body.amount > Decimal(info['invoice_balance']):
                raise HTTPException(409, '蓝票金额超过当前待补票余额')
            session.execute(text('''EXEC dbo.usp_RegisterInvoice @settlement_id=:sid,@invoice_no=:no,@invoice_title=:title,
                @tax_number=:tax,@amount=:amount,@created_by=:actor'''),
                {'sid': sid, 'no': body.invoice_no, 'title': body.invoice_title, 'tax': body.tax_number, 'amount': body.amount, 'actor': account.account_id})
            key = session.execute(text('SELECT invoice_id FROM dbo.SettlementInvoice WHERE invoice_no=:no AND settlement_id=:sid'), {'no': body.invoice_no, 'sid': sid}).scalar_one()
            session.execute(text('UPDATE dbo.SettlementInvoice SET issued_at=:at WHERE invoice_id=:id'), {'at': body.issued_at, 'id': key})
            stored = current_invoice(session, key)
            if any(stored[k] != getattr(body, k) for k in ('invoice_no', 'invoice_title', 'tax_number')):
                raise HTTPException(409, '票面字段保存不一致，本次未登记')
            expected += body.amount
        elif action == 'WEB_INVOICE_RED_REQUEST':
            if not before_row['can_request_red']:
                raise HTTPException(409, '原票尚有待审或有效红冲，或缺少核验依据，不能重复申请')
            session.execute(text('EXEC dbo.usp_ApplyRedFlush @original_invoice_id=:id,@red_reason=:reason,@created_by=:actor'),
                            {'id': iid, 'reason': body.reason, 'actor': account.account_id})
            key = session.execute(text('SELECT invoice_id FROM dbo.SettlementInvoice WHERE original_invoice_id=:id AND status=0'), {'id': iid}).scalar_one()
        else:
            if int(before_row['created_by']) == account.account_id:
                raise HTTPException(403, '不能审核本人提交的红冲')
            if not before_row['can_review']:
                raise HTTPException(409, '当前红冲不可审核，或缺少完整核验依据')
            key = iid
            if body.decision == 'APPROVED':
                original = next(r for r in info['items'] if r['invoice_id'] == before_row['original_invoice_id'])
                if body.issued_at < original['issued_at']:
                    raise HTTPException(422, '红票开具时间不能早于原蓝票')
                session.execute(text('EXEC dbo.usp_ApproveRedFlush @red_application_id=:id,@red_invoice_no=:no,@approved_by=:actor'),
                                {'id': key, 'no': body.invoice_no, 'actor': account.account_id})
                session.execute(text('UPDATE dbo.SettlementInvoice SET issued_at=:at WHERE invoice_id=:id'), {'at': body.issued_at, 'id': key})
                expected += Decimal(before_row['amount'])
            else:
                session.execute(text('''UPDATE dbo.SettlementInvoice SET status=3,approved_by=:actor,approved_at=SYSDATETIME()
                    WHERE invoice_id=:id AND status=0'''), {'id': key, 'actor': account.account_id})
        after = context(session, sid, account, True)
        if after['issues'] or after['summary']['payable_amount'] != before['summary']['payable_amount'] or Decimal(after['effective_amount']) != expected:
            raise HTTPException(409, '票据金额核对未通过，本次未保存')
        audit(session, key, action, account, {'settlement_id': str(sid), 'request_id': str(body.request_id), 'request': payload,
            'before': before, 'after': {**{k: after[k] for k in ('summary', 'effective_amount', 'invoice_balance')}, 'invoice': current_invoice(session, key)}})
        session.commit()
        return {'invoice_id': str(key), 'is_idempotent': False}
    except HTTPException:
        session.rollback()
        raise
    except DBAPIError as exc:
        session.rollback()
        raise HTTPException(409, '票据办理未保存，请刷新核对后重试') from exc
    except Exception:
        session.rollback()
        raise


@router.post('/settlement-invoices/{settlement_id}/blue')
def blue(body: BlueReceipt, settlement_id: int = Path(gt=0, lt=2**63), account=Depends(BLUE), session=Depends(get_session)):
    return perform(session, settlement_id, None, body, 'WEB_INVOICE_BLUE', account)


@router.post('/settlement-invoices/{settlement_id}/blue/{invoice_id}/red')
def request_red(body: RedApplication, settlement_id: int = Path(gt=0, lt=2**63), invoice_id: int = Path(gt=0, lt=2**63), account=Depends(RED), session=Depends(get_session)):
    return perform(session, settlement_id, invoice_id, body, 'WEB_INVOICE_RED_REQUEST', account)


@router.post('/settlement-invoices/{settlement_id}/red/{invoice_id}/decision')
def decide_red(body: RedDecision, settlement_id: int = Path(gt=0, lt=2**63), invoice_id: int = Path(gt=0, lt=2**63), account=Depends(REVIEW), session=Depends(get_session)):
    return perform(session, settlement_id, invoice_id, body, 'WEB_INVOICE_RED_DECIDE', account)
