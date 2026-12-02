"""Personal invoice intake and assigned handling; no tax issuance or historic repair."""
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
import hashlib
import json
import os
import re
from typing import Literal
from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session, require_permission
from evplatform.web.service_access import staff_permission, values
from evplatform.web.settlement_generation_routes import lock

router = APIRouter()
HANDLE = staff_permission('PERSONAL_INVOICE_HANDLE', 'ASSIGNED', 'R03')
MANAGE = staff_permission('ASSIGNMENT_MANAGE', 'ALL', 'R01')


def owner(account=Depends(require_permission('INVOICE_APPLY', 'SELF', roles=('R04',)))):
    if not account.user_id:
        raise HTTPException(403, '需要有效车主身份')
    return account


def enabled(session):
    return os.getenv('EV_PERSONAL_INVOICE_INTAKE_ENABLED') == '1' and session.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'


def digest(value):
    return hashlib.sha256(json.dumps(value, default=str, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


SOURCE = '''SELECT o.order_id,o.user_id,o.order_type,o.status,o.start_time,o.end_time,o.priced_at,o.settled_at,
 o.gross_amount,o.discount_amount,o.paid_amount,o.refund_amount,o.updated_at,
 v.payment_record_count,v.payment_amount,v.payment_refund_amount,v.successful_refund_amount,v.processing_refund_amount,v.refund_record_count,
 (SELECT MAX(p.pay_time) FROM dbo.PaymentRecord p WITH(HOLDLOCK) WHERE p.order_id=o.order_id) latest_pay_time,
 (SELECT COUNT(*) FROM dbo.RefundRecord r WITH(HOLDLOCK) JOIN dbo.PaymentRecord p WITH(HOLDLOCK) ON p.payment_id=r.payment_id
   WHERE p.order_id=o.order_id AND r.status='SUCCESS' AND (r.refunded_at IS NULL OR r.refunded_at>SYSDATETIME())) invalid_refunds,
 a.invoice_application_id,s.station_name
 FROM dbo.ChargingOrder o {hint} JOIN dbo.v_BPaymentRefundTrace v WITH(HOLDLOCK) ON v.order_id=o.order_id
 LEFT JOIN dbo.PersonalInvoiceApplication a WITH(HOLDLOCK) ON a.order_id=o.order_id
 LEFT JOIN dbo.ChargingStation s ON s.station_id=o.opening_station_id '''


def payment_problem(row, now):
    if row['order_type'] != 'PERSONAL': return '企业订单请通过企业账单办理'
    if row['status'] != 'PAID' or not row['settled_at']: return '订单尚未结清'
    if not row['end_time'] or not row['priced_at'] or not row['end_time'] <= row['priced_at'] <= now or not row['end_time'] <= row['settled_at'] <= now:
        return '订单结束、核价或结清时间需要核实'
    if not row['payment_record_count'] or row['payment_amount'] != row['paid_amount'] or row['paid_amount'] != row['gross_amount']-row['discount_amount']:
        return '支付凭据与订单实付金额不一致'
    if not row['latest_pay_time'] or row['latest_pay_time'] > now or row['invalid_refunds']:
        return '支付或退款时间依据需要核实'
    if row['processing_refund_amount'] > 0: return '退款处理中，暂不能办理'
    if row['payment_refund_amount'] != row['refund_amount'] or row['successful_refund_amount'] != row['refund_amount'] or row['refund_amount'] > row['paid_amount']:
        return '退款凭据与订单退款金额不一致'
    if row['paid_amount']-row['refund_amount'] <= 0: return '扣除退款后没有可申请金额'
    return None


def verified_net(row, problem):
    return str(row['paid_amount']-row['refund_amount']) if problem in (None, '扣除退款后没有可申请金额') else None


def source(session, order_id, user=None, write=False):
    row = session.execute(text(SOURCE.format(hint='WITH(UPDLOCK,HOLDLOCK)' if write else '')+
        ' WHERE o.order_id=:id'+(' AND o.user_id=:user AND o.order_type=\'PERSONAL\'' if user else '')),
        {'id': order_id, 'user': user}).mappings().one_or_none()
    if row is None: raise HTTPException(404, '订单不存在或不属于当前车主')
    return dict(row)


def scope(account):
    if account.role_code == 'R04': return 'a.user_id=:user'
    if account.role_code == 'R01': return '1=1'
    return '''EXISTS(SELECT 1 FROM dbo.ServiceCaseAssignment g WITH(HOLDLOCK) WHERE g.case_type='PERSONAL_INVOICE'
        AND g.case_id=a.invoice_application_id AND g.assigned_account_id=:actor AND g.effective_from<=SYSDATETIME()
        AND (g.effective_to IS NULL OR g.effective_to>SYSDATETIME()))'''


APPLICATIONS = '''FROM dbo.PersonalInvoiceApplication a
 JOIN dbo.ChargingOrder o ON o.order_id=a.order_id AND o.order_type='PERSONAL' AND o.user_id=a.user_id '''


def application(session, key, account, write=False):
    args = {'id': key, 'user': account.user_id, 'actor': account.account_id}
    # All invoice mutations lock the order before the application, like refund writers.
    if write:
        order_id = session.execute(text('SELECT a.order_id '+APPLICATIONS+' WHERE a.invoice_application_id=:id AND '+scope(account)), args).scalar_one_or_none()
        if order_id is None: raise HTTPException(404, '申请不存在、未获派或分派已失效')
        source(session, order_id, write=True)
    row = session.execute(text('SELECT a.* '+APPLICATIONS.replace('dbo.PersonalInvoiceApplication a',
        'dbo.PersonalInvoiceApplication a WITH(UPDLOCK,HOLDLOCK)' if write else 'dbo.PersonalInvoiceApplication a')+
        ' WHERE a.invoice_application_id=:id AND '+scope(account)), args).mappings().one_or_none()
    if row is None: raise HTTPException(404, '申请不存在、未获派或分派已失效')
    return dict(row)


def app_hash(row):
    return digest({k: row[k] for k in ('invoice_application_id','order_id','user_id','invoice_amount','status','updated_at')})


def issuance_conflict(row):
    return row['status'] in ('PENDING','PROCESSING') and any(row[k] for k in ('issued_at','invoice_number','invoice_code','invoice_file_url'))


@contextmanager
def writing(session):
    try:
        if not enabled(session): raise HTTPException(503, '个人发票申请与受理尚未启用')
        yield
    except HTTPException:
        session.rollback(); raise
    except DBAPIError as exc:
        session.rollback(); raise HTTPException(409, '未保存，请刷新核对后重试') from exc
    except Exception:
        session.rollback(); raise


def receipt(session, account, action, body, target):
    lock(session, 'personal-invoice-request:'+action+':'+str(body.request_id))
    prior = session.execute(text('''SELECT actor_account_id,after_data FROM dbo.OperationLog WITH(READPAST,ROWLOCK)
        WHERE action_code=:action AND JSON_VALUE(after_data,'$.request_id')=:request'''),
        {'action': action, 'request': str(body.request_id)}).mappings().one_or_none()
    if prior:
        entry = json.loads(prior['after_data'])
        if prior['actor_account_id'] != account.account_id or entry['facts_hash'] != digest(body.model_dump(mode='json')) or entry['target'] != str(target):
            raise HTTPException(409, '请求编号已用于其他内容')
        return {**entry['result'], 'is_idempotent': True}


def finish(session, account, action, body, target, result, changes=None):
    log_operation(session, 'A2', 'PersonalInvoiceApplication', result.get('invoice_application_id', target), action, actor_account_id=account.account_id,
        after_data=json.dumps({'request_id': str(body.request_id), 'target': str(target),
            'facts_hash': digest(body.model_dump(mode='json')), 'result': result, 'changes': changes or {}}, ensure_ascii=False))
    session.commit()
    return {**result, 'is_idempotent': False}


class Wire(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID


class Apply(Wire):
    order_id: int = Field(gt=0, lt=2**63)
    eligibility_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    invoice_title: str = Field(min_length=1, max_length=100)
    recipient_email: str = Field(min_length=3, max_length=254)

    @field_validator('invoice_title','recipient_email')
    @classmethod
    def trim(cls, value):
        value = value.strip()
        if not value or any(ord(c)<32 for c in value): raise ValueError('内容不能为空或包含控制字符')
        return value

    @field_validator('recipient_email')
    @classmethod
    def email(cls, value):
        if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+", value):
            raise ValueError('请填写有效的收票邮箱')
        local, domain = value.rsplit('@',1)
        if local.startswith('.') or local.endswith('.') or '..' in local: raise ValueError('邮箱格式不正确')
        return local+'@'+domain.lower()


@router.get('/personal-invoices/orders')
def orders(page: int=Query(1,ge=1,le=1000000), account=Depends(owner), session=Depends(get_session)):
    args = {'user': account.user_id, 'offset': (page-1)*20}
    total = session.execute(text("SELECT COUNT(*) FROM dbo.ChargingOrder WHERE user_id=:user AND order_type='PERSONAL'"), args).scalar_one()
    rows = session.execute(text(SOURCE.format(hint='')+" WHERE o.user_id=:user AND o.order_type='PERSONAL' ORDER BY o.order_id DESC OFFSET :offset ROWS FETCH NEXT 20 ROWS ONLY"), args).mappings().all()
    now = session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    items = []
    for r in rows:
        problem = payment_problem(r, now)
        items.append({**values({k:r[k] for k in ('order_id','station_name','end_time','status','invoice_application_id')}),
            'net_amount': verified_net(r, problem),
            'can_apply': not problem and not r['invoice_application_id'],
            'reason': '已有申请，请查看申请记录' if r['invoice_application_id'] else problem or '可申请', 'eligibility_hash': digest(dict(r))})
    return {'items': items, 'total': total, 'page': page, 'enabled': enabled(session)}


@router.get('/personal-invoices/orders/{order_id}')
def order_check(order_id: int, account=Depends(owner), session=Depends(get_session)):
    row = source(session, order_id, account.user_id)
    problem = payment_problem(row, session.execute(text('SELECT SYSDATETIME()')).scalar_one())
    return {**values({k:row[k] for k in ('order_id','station_name','end_time','status','invoice_application_id')}),
            'net_amount': verified_net(row, problem),
            'can_apply': not problem and not row['invoice_application_id'],
            'reason': '已有申请，请查看申请记录' if row['invoice_application_id'] else problem or '可申请', 'eligibility_hash': digest(row)}


@router.post('/personal-invoices/applications')
def apply(body: Apply, account=Depends(owner), session=Depends(get_session)):
    with writing(session):
        prior = receipt(session, account, 'WEB_P_INVOICE_APPLY', body, body.order_id)
        # Validate ownership even for a successful retry.
        row = source(session, body.order_id, account.user_id, write=True)
        if prior: return prior
        if row['invoice_application_id']: raise HTTPException(409, '该订单已有申请，请查看原申请的处理记录')
        problem = payment_problem(row, session.execute(text('SELECT SYSDATETIME()')).scalar_one())
        if problem: raise HTTPException(409, problem)
        if digest(row) != body.eligibility_hash: raise HTTPException(409, '支付或退款事实已变化，请重新核对金额')
        key = 'PI'+uuid4().hex[:18].upper()
        amount = row['paid_amount']-row['refund_amount']
        session.execute(text('''INSERT dbo.PersonalInvoiceApplication(invoice_application_id,user_id,order_id,invoice_title,recipient_email,invoice_amount)
            VALUES(:id,:user,:order,:title,:email,:amount)'''),
            {'id': key, 'user': account.user_id, 'order': body.order_id, 'title': body.invoice_title, 'email': body.recipient_email, 'amount': amount})
        return finish(session, account, 'WEB_P_INVOICE_APPLY', body, body.order_id, {'invoice_application_id': key, 'invoice_amount': str(amount)})


def listing(session, account, state, page):
    args = {'user': account.user_id, 'actor': account.account_id, 'state': state, 'offset': (page-1)*20}
    where = ' WHERE '+scope(account)+' AND (:state IS NULL OR a.status=:state)'
    total = session.execute(text('SELECT COUNT(*) '+APPLICATIONS+where), args).scalar_one()
    fields = 'a.invoice_application_id,a.order_id,a.invoice_amount,a.status,a.applied_at,a.updated_at'
    if account.role_code != 'R01': fields += ',a.invoice_title,a.recipient_email,a.reject_reason'
    rows = session.execute(text('SELECT '+fields+' '+APPLICATIONS+where+' ORDER BY a.applied_at DESC,a.invoice_application_id DESC OFFSET :offset ROWS FETCH NEXT 20 ROWS ONLY'), args).mappings()
    return {'items': [{**values(r), 'application_hash': app_hash({**r,'user_id':account.user_id})} if account.role_code=='R04' else values(r) for r in rows],
            'total': total, 'page': page, 'enabled': enabled(session)}


State = Literal['PENDING','PROCESSING','ISSUED','REJECTED','CANCELLED']


@router.get('/personal-invoices/applications')
def own_list(state: State|None=None, page: int=Query(1,ge=1,le=1000000), account=Depends(owner), session=Depends(get_session)):
    return listing(session, account, state, page)


@router.get('/service/personal-invoices')
def staff_list(state: State|None=None, page: int=Query(1,ge=1,le=1000000), account=Depends(HANDLE), session=Depends(get_session)):
    return listing(session, account, state, page)


def detail(session, key, account):
    row = application(session, key, account)
    financial = source(session, row['order_id'])
    problem = payment_problem(financial, session.execute(text('SELECT SYSDATETIME()')).scalar_one())
    # Issued historic tickets may already have red adjustments. Do not diagnose
    # them as wrong by comparing the original application to today's net payment.
    if not problem and row['status'] in ('PENDING','PROCESSING') and row['invoice_amount'] != financial['paid_amount']-financial['refund_amount']:
        problem = '申请金额与当前扣退款后的实付不一致，需核实'
    if issuance_conflict(row): problem = '申请状态与已有票据信息冲突，请先核实'
    public = {k:row[k] for k in ('invoice_application_id','order_id','invoice_amount','status','applied_at','updated_at')}
    if account.role_code != 'R01':
        public.update({k:row[k] for k in ('invoice_title','recipient_email','reject_reason','issued_at','invoice_number')})
    events = session.execute(text('''SELECT action_code,occurred_at FROM dbo.OperationLog WHERE object_type='PersonalInvoiceApplication'
        AND object_id=:id AND action_code IN ('WEB_P_INVOICE_ASSIGN','WEB_P_INVOICE_PROCESS','WEB_P_INVOICE_REJECT') ORDER BY log_id'''), {'id': key}).mappings().all()
    return {'application': values(public), 'application_hash': app_hash(row), 'handling_hash': digest({'application':row,'financial':financial}),
            'current_net_amount': verified_net(financial, payment_problem(financial, session.execute(text('SELECT SYSDATETIME()')).scalar_one())),
            'problem': problem, 'can_process': account.role_code=='R03' and row['status']=='PENDING' and not problem and enabled(session),
            'can_reject': account.role_code=='R03' and row['status'] in ('PENDING','PROCESSING') and not issuance_conflict(row) and enabled(session),
            'events': [values(e) for e in events], 'enabled': enabled(session)}


@router.get('/personal-invoices/applications/{key}')
def own_detail(key: str, account=Depends(owner), session=Depends(get_session)): return detail(session, key, account)


@router.get('/service/personal-invoices/{key}')
def staff_detail(key: str, account=Depends(HANDLE), session=Depends(get_session)): return detail(session, key, account)


class Decision(Wire):
    decision: Literal['PROCESS','REJECT']
    handling_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    reason: str = Field(default='', max_length=300)

    @field_validator('reason')
    @classmethod
    def trim_reason(cls, value): return value.strip()


@router.post('/service/personal-invoices/{key}/decision')
def decide(key: str, body: Decision, account=Depends(HANDLE), session=Depends(get_session)):
    with writing(session):
        # Request lock precedes object locks; mutations share the order -> application order.
        prior = receipt(session, account, 'WEB_P_INVOICE_'+body.decision, body, key)
        row = application(session, key, account, write=True)
        if prior: return prior
        checked = detail(session, key, account)
        if body.handling_hash != checked['handling_hash']: raise HTTPException(409, '申请、支付或退款已变化，请重新核对')
        if row['status'] not in ('PENDING','PROCESSING'): raise HTTPException(409, '申请已办结，不能覆盖原结果')
        if issuance_conflict(row): raise HTTPException(409, '申请状态与已有票据信息冲突，请先核实')
        if body.decision == 'PROCESS':
            if row['status'] != 'PENDING' or checked['problem']: raise HTTPException(409, checked['problem'] or '申请已经受理')
            status = 'PROCESSING'
        else:
            if not body.reason: raise HTTPException(422, '请填写拒绝原因')
            status = 'REJECTED'
        session.execute(text('''UPDATE dbo.PersonalInvoiceApplication SET status=:status,reject_reason=:reason,updated_at=SYSDATETIME()
            WHERE invoice_application_id=:id'''), {'id': key, 'status': status, 'reason': body.reason if status=='REJECTED' else None})
        return finish(session, account, 'WEB_P_INVOICE_'+body.decision, body, key,
            {'invoice_application_id': key, 'status': status}, {'before': row['status'], 'after': status})


STAFF = '''FROM dbo.SysAccount a WITH(HOLDLOCK) JOIN dbo.SysRole r WITH(HOLDLOCK) ON r.role_id=a.role_id
 JOIN dbo.StaffProfile f WITH(HOLDLOCK) ON f.account_id=a.account_id JOIN dbo.RolePermission rp WITH(HOLDLOCK) ON rp.role_id=a.role_id
 JOIN dbo.SysPermission p WITH(HOLDLOCK) ON p.permission_id=rp.permission_id WHERE r.role_code='R03' AND r.status=1 AND a.status=1
 AND f.employment_status='ACTIVE' AND (a.locked_until IS NULL OR a.locked_until<=SYSDATETIME())
 AND rp.status=1 AND p.status=1 AND p.permission_code='PERSONAL_INVOICE_HANDLE' AND rp.data_scope='ASSIGNED' '''


@router.get('/admin/personal-invoice-assignments/options')
def options(account=Depends(MANAGE), session=Depends(get_session)):
    return {'server_time': session.execute(text('SELECT SYSDATETIME()')).scalar_one(), 'enabled': enabled(session),
            'staff': [values(r) for r in session.execute(text('SELECT a.account_id,f.staff_name '+STAFF+' ORDER BY a.account_id')).mappings()]}


@router.get('/admin/personal-invoice-assignments')
def admin_list(state: State|None=None, page: int=Query(1,ge=1,le=1000000), account=Depends(MANAGE), session=Depends(get_session)):
    return listing(session, account, state, page)


@router.get('/admin/personal-invoice-assignments/{key}')
def admin_detail(key: str, account=Depends(MANAGE), session=Depends(get_session)):
    row = application(session, key, account)
    assignments = session.execute(text('''SELECT g.case_assignment_id,f.staff_name,g.effective_from,g.effective_to
        FROM dbo.ServiceCaseAssignment g JOIN dbo.StaffProfile f ON f.account_id=g.assigned_account_id
        WHERE g.case_type='PERSONAL_INVOICE' AND g.case_id=:id ORDER BY g.case_assignment_id DESC'''), {'id': key}).mappings()
    return {'application': values({k:row[k] for k in ('invoice_application_id','order_id','invoice_amount','status','applied_at')}),
            'application_hash': app_hash(row), 'assignments': [values(r) for r in assignments], 'enabled': enabled(session)}


class Assignment(Wire):
    application_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    account_id: int = Field(gt=0,lt=2**63)
    start: datetime
    end: datetime|None = None

    @field_validator('start','end')
    @classmethod
    def local_time(cls, value):
        if value:
            if value.tzinfo is not None: raise ValueError('请使用服务器本地时间')
            return value.replace(microsecond=value.microsecond//1000*1000)
        return value


@router.post('/admin/personal-invoice-assignments/{key}')
def assign(key: str, body: Assignment, account=Depends(MANAGE), session=Depends(get_session)):
    with writing(session):
        prior = receipt(session, account, 'WEB_P_INVOICE_ASSIGN', body, key)
        row = application(session, key, account, write=True)
        if prior: return prior
        lock(session, 'personal-invoice-case:'+key)
        if row['status'] not in ('PENDING','PROCESSING'): raise HTTPException(409, '只能分派待处理或处理中申请')
        if app_hash(row) != body.application_hash: raise HTTPException(409, '申请已变化，请重新核对')
        now = session.execute(text('SELECT SYSDATETIME()')).scalar_one()
        if body.end and (body.end <= body.start or body.end <= now): raise HTTPException(422, '结束时间须晚于开始及当前时间')
        if not session.execute(text('SELECT a.account_id '+STAFF+' AND a.account_id=:id'), {'id': body.account_id}).first(): raise HTTPException(409, '请选择在职且具备个人发票办理权限的专员')
        if session.execute(text('''SELECT case_assignment_id FROM dbo.ServiceCaseAssignment WITH(UPDLOCK,HOLDLOCK)
            WHERE case_type='PERSONAL_INVOICE' AND case_id=:id AND (:end IS NULL OR effective_from<:end)
            AND (effective_to IS NULL OR effective_to>:start)'''), {'id': key, 'start': body.start, 'end': body.end}).first():
            raise HTTPException(409, '已有时间重叠的分派，不能覆盖原负责人')
        case_id = session.execute(text('''INSERT dbo.ServiceCaseAssignment(case_type,case_id,assigned_account_id,assigned_by,effective_from,effective_to)
            OUTPUT inserted.case_assignment_id VALUES('PERSONAL_INVOICE',:id,:staff,:actor,:start,:end)'''),
            {'id': key, 'staff': body.account_id, 'actor': account.account_id, 'start': body.start, 'end': body.end}).scalar_one()
        return finish(session, account, 'WEB_P_INVOICE_ASSIGN', body, key, {'case_assignment_id': str(case_id)})
