"""Owner feedback, explicit staff assignment and evidence-checked final replies.

No schema changes, historic repair, automatic alarms or device status writes.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from evplatform.services import log_operation
from evplatform.web.dependencies import current_account, get_session, require_permission
from evplatform.web.service_access import staff_permission, values
from evplatform.web.settlement_generation_routes import lock

router = APIRouter()
HANDLE = staff_permission('FEEDBACK_HANDLE', 'ASSIGNED', 'R03')
MANAGE = staff_permission('ASSIGNMENT_MANAGE', 'ALL', 'R01')
Kind = Literal['FAULT_REPORT', 'COMPLAINT', 'REVIEW']
State = Literal['SUBMITTED', 'ASSIGNED', 'PROCESSING', 'CLOSED']
SUBMIT = {'FAULT_REPORT': 'FAULT_REPORT', 'COMPLAINT': 'COMPLAINT_SUBMIT', 'REVIEW': 'SERVICE_REVIEW'}


def owner(account=Depends(require_permission('FEEDBACK_VIEW', 'SELF', roles=('R04',)))):
    if not account.user_id:
        raise HTTPException(403, '需要有效车主身份')
    return account


def digest(value):
    return hashlib.sha256(json.dumps(value, default=str, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def enabled(session):
    return os.getenv('EV_CUSTOMER_FEEDBACK_ENABLED') == '1' and session.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'


@contextmanager
def writing(session):
    try:
        if not enabled(session):
            raise HTTPException(503, '服务反馈办理尚未启用')
        yield
    except HTTPException:
        session.rollback()
        raise
    except DBAPIError as exc:
        session.rollback()
        raise HTTPException(409, '未保存，请刷新核对后重试') from exc
    except Exception:
        session.rollback()
        raise


class Wire(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID


class Submission(Wire):
    feedback_type: Kind
    station_id: str | None = Field(default=None, min_length=1, max_length=20)
    pile_id: str | None = Field(default=None, min_length=1, max_length=20)
    gun_id: str | None = Field(default=None, min_length=1, max_length=20)
    order_id: int | None = Field(default=None, gt=0, lt=2**63)
    rating: int | None = Field(default=None, strict=True, ge=1, le=5)
    content: str = Field(min_length=1, max_length=1000)

    @field_validator('content')
    @classmethod
    def nonempty(cls, value):
        value = value.strip()
        if not value or any(ord(c) < 32 and c not in '\r\n\t' for c in value):
            raise ValueError('请填写有效的反馈内容')
        return value

    @model_validator(mode='after')
    def shape(self):
        if self.feedback_type == 'REVIEW' and (self.order_id is None or self.rating is None):
            raise ValueError('评价需要本人订单和1～5星评分')
        if self.feedback_type != 'REVIEW' and self.rating is not None:
            raise ValueError('报障和投诉不填写评分')
        return self


class Checked(Wire):
    feedback_hash: str = Field(pattern=r'^[0-9a-f]{64}$')


class Assignment(Checked):
    staff_id: str = Field(min_length=1, max_length=20)


class Link(Checked):
    alarm_id: int = Field(gt=0, lt=2**63)
    reason: str = Field(min_length=1, max_length=500)
    _reason = field_validator('reason')(Submission.nonempty.__func__)


class Reply(Checked):
    evidence_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    reply_content: str = Field(min_length=1, max_length=1000)
    _reply = field_validator('reply_content')(Submission.nonempty.__func__)


class ManualAlarm(Checked):
    alarm_code: str = Field(min_length=1, max_length=20)
    definition_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    description: str = Field(min_length=1, max_length=500)
    reason: str = Field(min_length=1, max_length=500)
    _text = field_validator('description', 'reason')(Submission.nonempty.__func__)


def receipt(session, account, action, body, target):
    lock(session, 'feedback-request:' + action + ':' + str(body.request_id))
    prior = session.execute(text('''SELECT actor_account_id,after_data FROM dbo.OperationLog WITH(READPAST,ROWLOCK)
        WHERE action_code=:action AND JSON_VALUE(after_data,'$.request_id')=:request'''),
        {'action': action, 'request': str(body.request_id)}).mappings().one_or_none()
    if prior:
        entry = json.loads(prior['after_data'])
        if prior['actor_account_id'] != account.account_id or entry['facts_hash'] != digest(body.model_dump(mode='json')) or entry['target'] != str(target):
            raise HTTPException(409, '请求编号已用于其他内容')
        return {**entry['result'], 'is_idempotent': True}


def finish(session, account, action, body, target, result, changes=None):
    log_operation(session, 'C', 'CustomerFeedback', result['feedback_id'], action, actor_account_id=account.account_id,
        after_data=json.dumps({'request_id': str(body.request_id), 'target': str(target),
            'facts_hash': digest(body.model_dump(mode='json')), 'result': result, 'changes': changes or {}}, ensure_ascii=False))
    session.commit()
    return {**result, 'is_idempotent': False}


def review_problem(order, now):
    if order['status'] in ('CREATED', 'CHARGING') or not order['end_time']:
        return '订单尚未结束，暂不能评价'
    if not order['start_time'] or not order['start_time'] <= order['end_time'] <= now:
        return '订单起止时间需要核实'
    return None


def context(session, body, account):
    """Validate ownership before returning any order context. Never trust client hierarchy."""
    station, pile, gun = body.station_id, body.pile_id, body.gun_id
    if body.order_id is not None:
        row = session.execute(text('''SELECT o.order_id,o.start_time,o.end_time,o.status,o.opening_station_id,
            o.gun_id,g.pile_id,p.station_id FROM dbo.ChargingOrder o WITH(UPDLOCK,HOLDLOCK)
            JOIN dbo.ChargingGun g WITH(HOLDLOCK) ON g.gun_id=o.gun_id
            JOIN dbo.ChargingPile p WITH(HOLDLOCK) ON p.pile_id=g.pile_id
            WHERE o.order_id=:id AND o.user_id=:user'''), {'id': body.order_id, 'user': account.user_id}).mappings().one_or_none()
        if row is None:
            raise HTTPException(404, '订单不存在或不属于当前车主')
        if row['opening_station_id'] != row['station_id']:
            raise HTTPException(409, '订单原场站与设备档案不一致，请先核实')
        if any(value is not None and value != row[key] for value, key in ((station, 'station_id'), (pile, 'pile_id'), (gun, 'gun_id'))):
            raise HTTPException(409, '所选设备与订单不一致')
        station, pile, gun = row['station_id'], row['pile_id'], row['gun_id']
        if body.feedback_type == 'REVIEW':
            problem = review_problem(row, session.execute(text('SELECT SYSDATETIME()')).scalar_one())
            if problem:
                raise HTTPException(409, problem)
            if session.execute(text("SELECT feedback_id FROM dbo.CustomerFeedback WITH(UPDLOCK,HOLDLOCK) WHERE order_id=:id AND feedback_type='REVIEW'"), {'id': body.order_id}).first():
                raise HTTPException(409, '该订单已有评价，请查看原评价')
    if gun:
        parent = session.execute(text('SELECT pile_id FROM dbo.ChargingGun WITH(HOLDLOCK) WHERE gun_id=:id'), {'id': gun}).scalar_one_or_none()
        if parent is None or not pile or parent != pile:
            raise HTTPException(409, '请选择该充电桩下的充电枪')
    if pile:
        parent = session.execute(text('SELECT station_id FROM dbo.ChargingPile WITH(HOLDLOCK) WHERE pile_id=:id'), {'id': pile}).scalar_one_or_none()
        if parent is None or not station or parent != station:
            raise HTTPException(409, '请选择该场站下的充电桩')
    if station and not session.execute(text('SELECT station_id FROM dbo.ChargingStation WITH(HOLDLOCK) WHERE station_id=:id'), {'id': station}).first():
        raise HTTPException(404, '场站不存在')
    if body.feedback_type == 'FAULT_REPORT' and not pile:
        raise HTTPException(422, '报障至少需要选择场站和充电桩')
    return station, pile, gun


@router.get('/feedback/options')
def options(station_id: str | None = None, pile_id: str | None = None, order_query: str = Query('', max_length=20),
            page: int = Query(1, ge=1, le=1000000), account=Depends(owner), session=Depends(get_session)):
    stations = session.execute(text('SELECT station_id,station_name FROM dbo.ChargingStation ORDER BY station_name,station_id')).mappings().all()
    piles = session.execute(text('SELECT pile_id FROM dbo.ChargingPile WHERE station_id=:station ORDER BY pile_id'), {'station': station_id}).mappings().all()
    guns = session.execute(text('''SELECT g.gun_id,g.gun_sequence FROM dbo.ChargingGun g JOIN dbo.ChargingPile p ON p.pile_id=g.pile_id
        WHERE g.pile_id=:pile AND p.station_id=:station ORDER BY g.gun_sequence'''), {'pile': pile_id, 'station': station_id}).mappings().all()
    args = {'user': account.user_id, 'query': order_query, 'offset': (page-1)*20}
    source = '''FROM dbo.ChargingOrder o JOIN dbo.ChargingStation s ON s.station_id=o.opening_station_id
        JOIN dbo.ChargingGun g ON g.gun_id=o.gun_id JOIN dbo.ChargingPile p ON p.pile_id=g.pile_id
        WHERE o.user_id=:user AND (:query='' OR CONVERT(varchar(20),o.order_id)=:query)'''
    total = session.execute(text('SELECT COUNT(*) ' + source), args).scalar_one()
    rows = session.execute(text('''SELECT o.order_id,o.status,o.start_time,o.end_time,o.opening_station_id station_id,
        s.station_name,o.gun_id,g.pile_id,p.station_id current_station_id,
        (SELECT COUNT(*) FROM dbo.CustomerFeedback f WHERE f.order_id=o.order_id AND f.feedback_type='REVIEW') review_count ''' + source +
        ' ORDER BY o.order_id DESC OFFSET :offset ROWS FETCH NEXT 20 ROWS ONLY'), args).mappings().all()
    now = session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    return {'stations': [values(r) for r in stations], 'piles': [values(r) for r in piles], 'guns': [values(r) for r in guns],
        'orders': [{**values(r), 'review_problem': '已有评价' if r['review_count'] else review_problem(r, now),
                    'context_problem': '设备档案与原场站不一致' if r['station_id'] != r['current_station_id'] else None} for r in rows],
        'total': total, 'page': page, 'enabled': enabled(session),
        'types': [kind for kind, code in SUBMIT.items() if account.scope_for(code) == 'SELF']}


@router.post('/feedback')
def submit(body: Submission, account=Depends(current_account), session=Depends(get_session)):
    if account.role_code != 'R04' or not account.user_id or account.scope_for(SUBMIT[body.feedback_type]) != 'SELF':
        raise HTTPException(403, '没有提交此类反馈的权限')
    with writing(session):
        prior = receipt(session, account, 'WEB_FEEDBACK_SUBMIT', body, account.user_id)
        if prior:
            record(session, int(prior['feedback_id']), account)
            return prior
        if body.feedback_type == 'REVIEW':
            lock(session, 'feedback-review-order:' + str(body.order_id))
        station, pile, gun = context(session, body, account)
        state = 'CLOSED' if body.feedback_type == 'REVIEW' else 'SUBMITTED'
        key = session.execute(text('''INSERT dbo.CustomerFeedback(user_id,feedback_type,station_id,pile_id,gun_id,order_id,rating,content,status,closed_at)
            OUTPUT inserted.feedback_id VALUES(:user,:kind,:station,:pile,:gun,:order,:rating,:content,:state,
            CASE WHEN :state='CLOSED' THEN SYSDATETIME() END)'''), {'user': account.user_id, 'kind': body.feedback_type,
            'station': station, 'pile': pile, 'gun': gun, 'order': body.order_id, 'rating': body.rating, 'content': body.content, 'state': state}).scalar_one()
        return finish(session, account, 'WEB_FEEDBACK_SUBMIT', body, account.user_id, {'feedback_id': str(key), 'status': state})


def scoped(account):
    if account.role_code == 'R04':
        return 'f.user_id=:user'
    if account.role_code == 'R03':
        return 'f.assigned_staff_id=:staff'
    return "f.feedback_type IN ('FAULT_REPORT','COMPLAINT')"


def record(session, key, account, write=False):
    hint = 'WITH(UPDLOCK,HOLDLOCK)' if write else ''
    row = session.execute(text(f'SELECT f.* FROM dbo.CustomerFeedback f {hint} WHERE f.feedback_id=:id AND ' + scoped(account)),
        {'id': key, 'user': account.user_id, 'staff': account.staff_id}).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, '反馈不存在或不在当前账号办理范围')
    return dict(row)


def check(row, body):
    if digest(row) != body.feedback_hash:
        raise HTTPException(409, '反馈已有变化，请刷新后重新核对')


def history_problem(row):
    if row['feedback_type'] != 'REVIEW' and row['status'] in ('ASSIGNED', 'PROCESSING', 'CLOSED') and not row['assigned_staff_id']:
        return '历史记录缺少处理人员，需另行核实'
    if row['closed_at'] or row['reply_content'] or row['replied_at']:
        if row['status'] != 'CLOSED':
            return '记录已有回复或结束信息，请先核实'
    if row['status'] == 'CLOSED' and not row['closed_at']:
        return '历史记录缺少结束时间'
    if row['feedback_type'] != 'REVIEW' and row['status'] == 'CLOSED' and not (row['reply_content'] and row['replied_at']):
        return '历史记录缺少最终回复依据'
    return None


def listing(session, account, state, page):
    args = {'user': account.user_id, 'staff': account.staff_id, 'state': state, 'offset': (page-1)*20}
    source = ' FROM dbo.CustomerFeedback f LEFT JOIN dbo.ChargingStation s ON s.station_id=f.station_id WHERE ' + scoped(account) + ' AND (:state IS NULL OR f.status=:state)'
    total = session.execute(text('SELECT COUNT(*)' + source), args).scalar_one()
    fields = 'f.feedback_id,f.feedback_type,f.station_id,s.station_name,f.pile_id,f.gun_id,f.status,f.created_at,f.assigned_staff_id'
    if account.role_code != 'R01':
        fields += ',f.order_id,f.rating,f.content,f.reply_content,f.replied_at,f.closed_at'
    rows = session.execute(text('SELECT ' + fields + source + ' ORDER BY f.created_at DESC,f.feedback_id DESC OFFSET :offset ROWS FETCH NEXT 20 ROWS ONLY'), args).mappings().all()
    return {'items': [values(r) for r in rows], 'total': total, 'page': page, 'enabled': enabled(session)}


@router.get('/feedback')
def own_list(state: State | None = None, page: int = Query(1, ge=1, le=1000000), account=Depends(owner), session=Depends(get_session)):
    return listing(session, account, state, page)


@router.get('/service/feedback')
def staff_list(state: State | None = None, page: int = Query(1, ge=1, le=1000000), account=Depends(HANDLE), session=Depends(get_session)):
    return listing(session, account, state, page)


@router.get('/admin/feedback-assignments')
def admin_list(state: State | None = None, page: int = Query(1, ge=1, le=1000000), account=Depends(MANAGE), session=Depends(get_session)):
    return listing(session, account, state, page)


def active_station(session, account, station):
    return account.scope_for('ALARM_VIEW') == 'ASSIGNED' and bool(session.execute(text('''SELECT 1 FROM dbo.StaffStationAssignment WITH(HOLDLOCK)
        WHERE staff_id=:staff AND station_id=:station AND effective_from<=SYSDATETIME()
        AND (effective_to IS NULL OR effective_to>SYSDATETIME())'''), {'staff': account.staff_id, 'station': station}).first())


def alarm_matches(row, alarm):
    return bool(row['pile_id'] and row['pile_id'] == alarm['pile_id'] and row['station_id'] == alarm['station_id']
        and (not row['gun_id'] or not alarm['gun_id'] or row['gun_id'] == alarm['gun_id']))


def recovery_problem(alarm, work, now):
    if alarm['status'] == 'CLOSED_UNCONFIRMED':
        return '尚未接通可核验的核查关闭记录，不能仅凭状态结束报障'
    if alarm['status'] != 'RECOVERED':
        return '关联告警尚未完成恢复复核'
    if not alarm['recovered_at'] or not alarm['occurred_at'] <= alarm['recovered_at'] <= now:
        return '缺少有效的告警恢复时间'
    if not work or work['status'] != 'COMPLETED' or work['decision'] != 'APPROVED':
        return '缺少已完成工单的通过复核记录'
    if not work['review_evidence'] or not work['review_evidence'].strip() or not work['device_recovery_evidence'] or not work['device_recovery_evidence'].strip():
        return '缺少维修复核或恢复核验依据'
    if not work['repaired_at'] or not work['reviewed_at'] or not alarm['occurred_at'] <= work['repaired_at'] <= work['reviewed_at'] <= alarm['recovered_at']:
        return '维修、复核与恢复时间需要核实'
    if work['submitter'] is None or work['submitter'] == work['reviewer_account_id']:
        return '缺少独立维修复核依据'
    return None


def alarm_recovery_evidence(session, alarm, now):
    work = session.execute(text('''SELECT TOP(1) w.work_order_id,w.status,w.repaired_at,r.decision,r.reviewed_at,r.reviewer_account_id,
        r.review_evidence,r.device_recovery_evidence,
        (SELECT TOP(1) actor_account_id FROM dbo.OperationLog WITH(HOLDLOCK) WHERE object_type='WorkOrder'
          AND object_id=CONVERT(varchar(50),w.work_order_id) AND action_code='REPAIR_SUBMIT' ORDER BY log_id DESC) submitter
        FROM dbo.WorkOrder w WITH(HOLDLOCK) OUTER APPLY(SELECT TOP(1) * FROM dbo.WorkOrderReview rr WITH(HOLDLOCK)
          WHERE rr.work_order_id=w.work_order_id ORDER BY rr.review_id DESC) r
        WHERE w.alarm_id=:id ORDER BY w.work_order_id DESC'''), {'id': alarm['alarm_id']}).mappings().one_or_none()
    verification = None
    if alarm['status']=='CLOSED_UNCONFIRMED' and os.getenv('EV_ALARM_CHECKS_ENABLED')=='1' and session.execute(text("SELECT OBJECT_ID('dbo.AlarmVerificationReview','U')")).scalar_one() is not None:
        verification = session.execute(text('''SELECT TOP(1) v.*,r.decision,r.review_opinion,r.reviewed_at,r.closure_confirmed_at,r.reviewer_account_id
            FROM dbo.AlarmVerification v WITH(HOLDLOCK) LEFT JOIN dbo.AlarmVerificationReview r WITH(HOLDLOCK) ON r.verification_id=v.verification_id
            WHERE v.alarm_id=:id ORDER BY v.verification_id DESC'''),{'id':alarm['alarm_id']}).mappings().one_or_none()
    issue = recovery_problem(alarm, work, now)
    if verification:
        v=verification
        closed=v['closure_confirmed_at']
        valid=(v['conclusion']=='NO_FAULT' and v['decision']=='APPROVED' and closed is not None and closed==v['reviewed_at']==alarm['updated_at']
            and alarm['recovered_at'] is None and alarm['occurred_at']<=v['checked_at']<=v['created_at']<=closed<=now
            and v['checker_account_id']!=v['reviewer_account_id'] and v['inspection_evidence'].strip()
            and (v['function_test_evidence'] or '').strip() and (v['review_opinion'] or '').strip())
        active=session.execute(text("SELECT COUNT(*) FROM dbo.WorkOrder WITH(HOLDLOCK) WHERE alarm_id=:id AND status IN ('PENDING_ACCEPT','PENDING_ARRIVAL','PROCESSING','PENDING_REVIEW')"),{'id':alarm['alarm_id']}).scalar_one()
        proof=session.execute(text("""SELECT after_data FROM dbo.OperationLog WITH(HOLDLOCK) WHERE action_code='WEB_ALARM_CHECK_REVIEW'
            AND JSON_VALUE(after_data,'$.result.verification_id')=:id AND JSON_VALUE(after_data,'$.result.decision')='APPROVED'"""),{'id':str(v['verification_id'])}).scalar_one_or_none()
        definition=session.execute(text('SELECT * FROM dbo.AlarmCodeDict WITH(HOLDLOCK) WHERE alarm_code=:code'),{'code':alarm['alarm_code']}).mappings().one()
        proof_result=json.loads(proof)['result'] if proof else {}
        valid=valid and proof_result.get('closed_alarm_hash')==digest(dict(alarm)) and proof_result.get('definition_hash')==digest(dict(definition))
        if valid and not active:issue=None
        else:issue='核查关闭记录、独立复核或告警状态需要重新核实'
    return issue, work, verification


def evidence(session, row, account, write=False):
    links = session.execute(text('SELECT alarm_id,created_at FROM dbo.FeedbackAlarm WITH(HOLDLOCK) WHERE feedback_id=:id ORDER BY alarm_id'), {'id': row['feedback_id']}).mappings().all()
    now = session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    items, facts = [], []
    problem = history_problem(row)
    if row['created_at'] > now:
        problem = problem or '反馈创建时间需要核实'
    if row['feedback_type'] == 'FAULT_REPORT' and not links:
        problem = problem or '请先核实并关联对应告警'
    for link in links:
        alarm = session.execute(text('SELECT a.*,p.station_id FROM dbo.Alarm a ' + ('WITH(UPDLOCK,HOLDLOCK)' if write else 'WITH(HOLDLOCK)') +
            ' JOIN dbo.ChargingPile p WITH(HOLDLOCK) ON p.pile_id=a.pile_id WHERE a.alarm_id=:id'), {'id': link['alarm_id']}).mappings().one()
        if not alarm_matches(row, alarm) or not active_station(session, account, alarm['station_id']):
            problem = problem or '关联告警设备或办理范围需要核实'
            facts.append({'id': link['alarm_id'], 'unavailable': True})
            continue
        issue, work, verification = alarm_recovery_evidence(session, alarm, now)
        problem = problem or issue
        items.append({**values({k: alarm[k] for k in ('alarm_id', 'status', 'occurred_at', 'recovered_at')}), 'problem': issue,
            'resolution': 'NO_FAULT' if not issue and alarm['status']=='CLOSED_UNCONFIRMED' else 'RECOVERED' if not issue else None})
        facts.append({'link': dict(link), 'alarm': dict(alarm), 'work': dict(work) if work else None,'verification':dict(verification) if verification else None})
    return items, problem, digest({'feedback': row, 'evidence': facts})


def detail(session, key, account):
    row = record(session, key, account)
    public = {k: v for k, v in row.items() if k not in ('user_id', 'assigned_staff_id')}
    events = session.execute(text("SELECT action_code,occurred_at FROM dbo.OperationLog WHERE object_type='CustomerFeedback' AND object_id=:id AND action_code LIKE 'WEB_FEEDBACK_%' ORDER BY log_id"), {'id': str(key)}).mappings().all()
    # Linking is an internal check; owners receive status/final reply, not alarm data.
    result = {'feedback': values(public), 'problem': history_problem(row), 'events': [values(e) for e in events if account.role_code != 'R04' or e['action_code'] not in ('WEB_FEEDBACK_LINK','WEB_FEEDBACK_MANUAL_ALARM')], 'enabled': enabled(session)}
    if account.role_code == 'R03':
        alarms, problem, token = evidence(session, row, account)
        result.update(feedback_hash=digest(row), evidence_hash=token, alarms=alarms, problem=problem,
            can_receive=row['status'] == 'ASSIGNED' and not history_problem(row) and enabled(session),
            can_reply=row['status'] == 'PROCESSING' and row['feedback_type'] != 'REVIEW' and not problem and enabled(session),
            can_link=row['status'] == 'PROCESSING' and row['feedback_type'] != 'REVIEW' and bool(row['pile_id']) and active_station(session, account, row['station_id']) and enabled(session))
    return result


@router.get('/feedback/{key}')
def own_detail(key: int, account=Depends(owner), session=Depends(get_session)):
    return detail(session, key, account)


@router.get('/service/feedback/{key}')
def staff_detail(key: int, account=Depends(HANDLE), session=Depends(get_session)):
    return detail(session, key, account)


STAFF = '''SELECT DISTINCT f.staff_id,f.staff_name FROM dbo.StaffProfile f WITH(HOLDLOCK)
    JOIN dbo.SysAccount a WITH(HOLDLOCK) ON a.account_id=f.account_id
    JOIN dbo.SysRole r WITH(HOLDLOCK) ON r.role_id=a.role_id
    JOIN dbo.RolePermission rp WITH(HOLDLOCK) ON rp.role_id=r.role_id AND rp.status=1 AND rp.data_scope='ASSIGNED'
    JOIN dbo.SysPermission p WITH(HOLDLOCK) ON p.permission_id=rp.permission_id AND p.status=1 AND p.permission_code='FEEDBACK_HANDLE'
    WHERE f.employment_status='ACTIVE' AND a.status=1 AND (a.locked_until IS NULL OR a.locked_until<=SYSDATETIME())
    AND r.role_code='R03' AND r.status=1'''


def candidates(session, row):
    extra = ''' AND EXISTS(SELECT 1 FROM dbo.StaffStationAssignment g WITH(HOLDLOCK) WHERE g.staff_id=f.staff_id
        AND g.station_id=:station AND g.effective_from<=SYSDATETIME() AND (g.effective_to IS NULL OR g.effective_to>SYSDATETIME()))
        AND EXISTS(SELECT 1 FROM dbo.RolePermission rp2 WITH(HOLDLOCK) JOIN dbo.SysPermission p2 WITH(HOLDLOCK)
          ON p2.permission_id=rp2.permission_id AND p2.status=1 AND p2.permission_code='ALARM_VIEW'
          WHERE rp2.role_id=r.role_id AND rp2.status=1 AND rp2.data_scope='ASSIGNED')''' if row['feedback_type'] == 'FAULT_REPORT' else ''
    return session.execute(text(STAFF + extra + ' ORDER BY f.staff_id'), {'station': row['station_id']}).mappings().all()


@router.get('/admin/feedback-assignments/{key}')
def admin_detail(key: int, account=Depends(MANAGE), session=Depends(get_session)):
    row = record(session, key, account)
    fields = ('feedback_id', 'feedback_type', 'station_id', 'pile_id', 'gun_id', 'status', 'created_at', 'assigned_staff_id')
    return {'feedback': values({k: row[k] for k in fields}), 'feedback_hash': digest(row),
        'staff': [values(r) for r in candidates(session, row)], 'problem': history_problem(row),
        'can_assign': row['status'] == 'SUBMITTED' and not row['assigned_staff_id'] and not history_problem(row) and enabled(session)}


@router.post('/admin/feedback-assignments/{key}')
def assign(key: int, body: Assignment, account=Depends(MANAGE), session=Depends(get_session)):
    with writing(session):
        prior = receipt(session, account, 'WEB_FEEDBACK_ASSIGN', body, key)
        row = record(session, key, account, True)
        if prior:
            return prior
        check(row, body)
        if row['status'] != 'SUBMITTED' or row['assigned_staff_id'] or history_problem(row):
            raise HTTPException(409, '仅可首次分派完整的待受理反馈，不覆盖原负责人')
        if body.staff_id not in {r['staff_id'] for r in candidates(session, row)}:
            raise HTTPException(409, '请选择在职且具有反馈处理权限的客服')
        if row['feedback_type'] == 'FAULT_REPORT':
            station_access = session.execute(text('''SELECT 1 FROM dbo.StaffStationAssignment WITH(HOLDLOCK) WHERE staff_id=:staff
                AND station_id=:station AND effective_from<=SYSDATETIME() AND (effective_to IS NULL OR effective_to>SYSDATETIME())'''),
                {'staff': body.staff_id, 'station': row['station_id']}).first()
            if not station_access:
                raise HTTPException(409, '报障请分派给负责该场站的客服，以便核对告警')
        session.execute(text("UPDATE dbo.CustomerFeedback SET assigned_staff_id=:staff,status='ASSIGNED' WHERE feedback_id=:id"), {'staff': body.staff_id, 'id': key})
        return finish(session, account, 'WEB_FEEDBACK_ASSIGN', body, key, {'feedback_id': str(key), 'status': 'ASSIGNED'}, {'from': row['assigned_staff_id'], 'to': body.staff_id})


@router.post('/service/feedback/{key}/receive')
def receive(key: int, body: Checked, account=Depends(HANDLE), session=Depends(get_session)):
    with writing(session):
        prior = receipt(session, account, 'WEB_FEEDBACK_RECEIVE', body, key)
        row = record(session, key, account, True)
        if prior:
            return prior
        check(row, body)
        if row['status'] != 'ASSIGNED' or row['feedback_type'] == 'REVIEW' or history_problem(row):
            raise HTTPException(409, '当前记录不能受理，请核实状态和历史信息')
        session.execute(text("UPDATE dbo.CustomerFeedback SET status='PROCESSING' WHERE feedback_id=:id"), {'id': key})
        return finish(session, account, 'WEB_FEEDBACK_RECEIVE', body, key, {'feedback_id': str(key), 'status': 'PROCESSING'})


@router.get('/service/feedback/{key}/alarm-options')
def alarm_options(key: int, page: int = Query(1, ge=1, le=1000000), account=Depends(HANDLE), session=Depends(get_session)):
    row = record(session, key, account)
    if not row['pile_id'] or not active_station(session, account, row['station_id']):
        raise HTTPException(403, '需要该场站的有效分配及告警查看权限')
    where = '''FROM dbo.Alarm a JOIN dbo.ChargingPile p ON p.pile_id=a.pile_id WHERE a.pile_id=:pile AND p.station_id=:station
        AND (:gun IS NULL OR a.gun_id IS NULL OR a.gun_id=:gun)
        AND NOT EXISTS(SELECT 1 FROM dbo.FeedbackAlarm f WHERE f.feedback_id=:id AND f.alarm_id=a.alarm_id)'''
    args = {'pile': row['pile_id'], 'station': row['station_id'], 'gun': row['gun_id'], 'id': key, 'offset': (page-1)*20}
    total = session.execute(text('SELECT COUNT(*) ' + where), args).scalar_one()
    items = session.execute(text('SELECT a.alarm_id,a.alarm_code,a.alarm_description,a.status,a.occurred_at ' + where + ' ORDER BY a.alarm_id DESC OFFSET :offset ROWS FETCH NEXT 20 ROWS ONLY'), args).mappings().all()
    return {'items': [values(r) for r in items], 'total': total, 'page': page}


@router.post('/service/feedback/{key}/alarms')
def link_alarm(key: int, body: Link, account=Depends(HANDLE), session=Depends(get_session)):
    with writing(session):
        prior = receipt(session, account, 'WEB_FEEDBACK_LINK', body, key)
        row = record(session, key, account, True)
        if prior:
            return prior
        check(row, body)
        if row['status'] != 'PROCESSING' or row['feedback_type'] == 'REVIEW' or history_problem(row):
            raise HTTPException(409, '仅可为处理中报障或投诉追加核实后的告警')
        alarm = session.execute(text('SELECT a.*,p.station_id FROM dbo.Alarm a WITH(UPDLOCK,HOLDLOCK) JOIN dbo.ChargingPile p WITH(HOLDLOCK) ON p.pile_id=a.pile_id WHERE a.alarm_id=:id'), {'id': body.alarm_id}).mappings().one_or_none()
        if not alarm or not alarm_matches(row, alarm) or not active_station(session, account, row['station_id']):
            raise HTTPException(404, '告警不匹配反馈设备或不在当前办理范围')
        if session.execute(text('SELECT 1 FROM dbo.FeedbackAlarm WITH(UPDLOCK,HOLDLOCK) WHERE feedback_id=:id AND alarm_id=:alarm'), {'id': key, 'alarm': body.alarm_id}).first():
            raise HTTPException(409, '已关联此告警，请刷新核对')
        session.execute(text('INSERT dbo.FeedbackAlarm(feedback_id,alarm_id) VALUES(:id,:alarm)'), {'id': key, 'alarm': body.alarm_id})
        return finish(session, account, 'WEB_FEEDBACK_LINK', body, key, {'feedback_id': str(key), 'status': row['status']}, {'alarm_id': str(body.alarm_id), 'reason': body.reason})


@router.post('/service/feedback/{key}/reply')
def reply(key: int, body: Reply, account=Depends(HANDLE), session=Depends(get_session)):
    with writing(session):
        prior = receipt(session, account, 'WEB_FEEDBACK_REPLY', body, key)
        row = record(session, key, account, True)
        if prior:
            return prior
        check(row, body)
        if row['status'] != 'PROCESSING' or row['feedback_type'] == 'REVIEW':
            raise HTTPException(409, '仅可对处理中报障或投诉填写一次最终回复')
        _, problem, token = evidence(session, row, account, True)
        if problem:
            raise HTTPException(409, problem)
        if token != body.evidence_hash:
            raise HTTPException(409, '告警或复核依据已变化，请刷新后重新核对')
        session.execute(text("UPDATE dbo.CustomerFeedback SET reply_content=:reply,replied_at=SYSDATETIME(),closed_at=SYSDATETIME(),status='CLOSED' WHERE feedback_id=:id"), {'reply': body.reply_content, 'id': key})
        return finish(session, account, 'WEB_FEEDBACK_REPLY', body, key, {'feedback_id': str(key), 'status': 'CLOSED'}, {'evidence_hash': token})


@router.get('/service/feedback/{key}/manual-alarm-options')
def manual_options(key: int, account=Depends(HANDLE), session=Depends(get_session)):
    row = record(session, key, account)
    if account.scope_for('ALARM_CREATE_MANUAL') != 'ASSIGNED' or not active_station(session, account, row['station_id']):
        raise HTTPException(403, '需要人工告警登记权限及该场站有效分配')
    if not row['pile_id'] or row['feedback_type'] == 'REVIEW':
        raise HTTPException(409, '当前反馈未定位设备或不是报障投诉')
    items = session.execute(text('''SELECT d.* FROM dbo.AlarmCodeDict d JOIN dbo.AlarmLevelPolicy p ON p.alarm_level=d.default_level
        WHERE d.status='ACTIVE' AND (:gun IS NOT NULL OR d.target_type<>'GUN') ORDER BY d.alarm_code'''), {'gun': row['gun_id']}).mappings().all()
    return {'items': [{**values(r), 'definition_hash': digest(dict(r))} for r in items], 'enabled': enabled(session) and os.getenv('EV_MANUAL_FEEDBACK_ALARMS_ENABLED') == '1'}


@router.post('/service/feedback/{key}/manual-alarm')
def create_manual_alarm(key: int, body: ManualAlarm, account=Depends(HANDLE), session=Depends(get_session)):
    with writing(session):
        if os.getenv('EV_MANUAL_FEEDBACK_ALARMS_ENABLED') != '1':
            raise HTTPException(503, '人工告警登记尚未启用')
        if account.scope_for('ALARM_CREATE_MANUAL') != 'ASSIGNED':
            raise HTTPException(403, '没有人工告警登记权限')
        prior = receipt(session, account, 'WEB_FEEDBACK_MANUAL_ALARM', body, key)
        initial = record(session, key, account)
        if prior:
            return prior
        # Same device-before-alarm locking order as charging and repair review.
        if not initial['pile_id']:
            raise HTTPException(409, '请先核实反馈设备')
        session.execute(text('SELECT gun_id FROM dbo.ChargingGun WITH(UPDLOCK,HOLDLOCK) WHERE pile_id=:pile ORDER BY gun_id'), {'pile': initial['pile_id']}).all()
        pile = session.execute(text('SELECT station_id FROM dbo.ChargingPile WITH(UPDLOCK,HOLDLOCK) WHERE pile_id=:pile'), {'pile': initial['pile_id']}).scalar_one()
        row = record(session, key, account, True)
        check(row, body)
        if row['status'] != 'PROCESSING' or row['feedback_type'] == 'REVIEW' or history_problem(row):
            raise HTTPException(409, '仅为处理中且记录完整的设备报障或投诉登记告警')
        if row['station_id'] != pile or not active_station(session, account, pile):
            raise HTTPException(409, '设备归属或场站分配已变化，请重新核实')
        if row['gun_id'] and not session.execute(text('SELECT 1 FROM dbo.ChargingGun WHERE gun_id=:gun AND pile_id=:pile'), {'gun': row['gun_id'], 'pile': row['pile_id']}).first():
            raise HTTPException(409, '反馈枪桩归属需要核实')
        code = session.execute(text('''SELECT d.* FROM dbo.AlarmCodeDict d WITH(HOLDLOCK)
            JOIN dbo.AlarmLevelPolicy p WITH(HOLDLOCK) ON p.alarm_level=d.default_level
            WHERE d.alarm_code=:code AND d.status='ACTIVE' '''), {'code': body.alarm_code}).mappings().one_or_none()
        if not code or code['target_type'] == 'GUN' and not row['gun_id']:
            raise HTTPException(409, '请选择与反馈设备层级匹配的有效告警类别')
        if digest(dict(code)) != body.definition_hash:
            raise HTTPException(409, '告警类别或阻断配置已变化，请重新核对')
        gun = None if code['target_type'] == 'PILE' else row['gun_id']
        existing = session.execute(text('''SELECT TOP(1) alarm_id FROM dbo.Alarm WITH(UPDLOCK,HOLDLOCK)
            WHERE pile_id=:pile AND alarm_code=:code AND status NOT IN ('RECOVERED','CLOSED_UNCONFIRMED')
            AND (gun_id IS NULL OR :gun IS NULL OR gun_id=:gun)'''), {'pile': row['pile_id'], 'gun': gun, 'code': body.alarm_code}).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(409, '已有相同类别的未关闭告警，请核实并使用关联告警入口')
        alarm = session.execute(text('''INSERT dbo.Alarm(pile_id,gun_id,alarm_code,alarm_level,alarm_description,alarm_source,occurred_at,status)
            OUTPUT inserted.alarm_id VALUES(:pile,:gun,:code,:level,:description,'MANUAL_ENTRY',SYSDATETIME(),'PENDING_VERIFY')'''),
            {'pile': row['pile_id'], 'gun': gun, 'code': body.alarm_code, 'level': code['default_level'], 'description': body.description}).scalar_one()
        session.execute(text('INSERT dbo.FeedbackAlarm(feedback_id,alarm_id) VALUES(:feedback,:alarm)'), {'feedback': key, 'alarm': alarm})
        return finish(session, account, 'WEB_FEEDBACK_MANUAL_ALARM', body, key,
            {'feedback_id': str(key), 'alarm_id': str(alarm), 'status': row['status'], 'blocks_new_order': bool(code['blocks_new_order'])},
            {'reason': body.reason, 'alarm_source': 'MANUAL_ENTRY', 'alarm_status': 'PENDING_VERIFY', 'occurred_at_basis': 'registration_time'})
