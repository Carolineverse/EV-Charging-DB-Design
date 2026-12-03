"""Assigned marketing tasks. Existing campaigns are never adopted implicitly."""
import hashlib
import json
import os
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text

from evplatform.services import log_operation
from evplatform.web.dependencies import current_account, get_session
from evplatform.web.service_access import values

router = APIRouter()
CONTENT = ('promotion_name', 'promotion_type', 'face_value', 'min_spend', 'issue_start_at',
           'issue_end_at', 'valid_start_at', 'valid_end_at', 'issue_quantity',
           'member_level_scope', 'target_audience', 'redemption_rule')


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      default=lambda item: item.isoformat() if isinstance(item, datetime) else str(item))


def digest(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def authorize(account, code, role, scope):
    if account.role_code != role or account.scope_for(code) != scope or not account.staff_id:
        raise HTTPException(403, '没有办理此营销事项的权限')


def ready(session):
    if os.getenv('EV_MARKETING_ENABLED') != '1' or session.execute(text('SELECT DB_NAME()')).scalar_one() != 'EV_WEB_TEST':
        raise HTTPException(503, '营销办理尚未开放')
    definition = session.execute(text("SELECT definition FROM sys.check_constraints WHERE name='CK_ServiceCaseAssignment_type' AND is_disabled=0 AND is_not_trusted=0")).scalar_one_or_none()
    if not definition or "'PROMOTION'" not in definition:
        raise HTTPException(503, '营销分派尚未完成验收')


def lock(session):
    result = session.execute(text("""DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource='A2:Marketing',
        @LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=10000; SELECT @r;""")).scalar_one()
    if result < 0:
        raise HTTPException(409, '营销事项正在办理，请稍后重试')
    return session.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()


def event(session, key, action):
    row = session.execute(text('''SELECT TOP(1) log_id,actor_account_id,after_data,occurred_at FROM dbo.OperationLog
        WHERE object_type='Promotion' AND object_id=:key AND action_code=:action
        ORDER BY log_id DESC'''), {'key': key, 'action': action}).mappings().one_or_none()
    if row is None:
        return None
    try:
        return {**dict(row), 'data': json.loads(row['after_data'])}
    except (ValueError, TypeError):
        raise HTTPException(409, '活动办理依据不完整，请管理员核查')


def audit(session, account, key, action, data):
    log_operation(session, 'A2', 'Promotion', key, action, actor_account_id=account.account_id, after_data=encoded(data))
    session.flush()


def task(session, key, account):
    origin = event(session, key, 'PROMOTION_TASK_CREATE')
    if origin is None:
        raise HTTPException(404, '营销任务不存在或不在本次办理范围')
    if account.role_code == 'R01':
        if not (account.scope_for('ASSIGNMENT_MANAGE') == 'ALL' or account.scope_for('PROMOTION_REVIEW') == 'ALL') or not account.staff_id:
            raise HTTPException(403, '没有查看营销任务的权限')
    else:
        if account.role_code != 'R03' or not account.staff_id or not any(account.scope_for(p) == 'ASSIGNED' for p in ('PROMOTION_CREATE', 'PROMOTION_ISSUE')):
            raise HTTPException(403, '没有查看营销任务的权限')
        if session.execute(text('''SELECT 1 FROM dbo.ServiceCaseAssignment WHERE case_type='PROMOTION' AND case_id=:id
            AND assigned_account_id=:actor AND effective_from<=SYSDATETIME() AND (effective_to IS NULL OR effective_to>SYSDATETIME())'''), {'id': key, 'actor': account.account_id}).first() is None:
            raise HTTPException(404, '任务未分派给本人或分派已失效')
    return origin


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Assignment(Input):
    request_id: UUID
    title: str = Field(min_length=1, max_length=100)
    account_id: int = Field(gt=0, lt=2**63)
    start: datetime | None = None
    end: datetime | None = None

    @field_validator('start', 'end')
    @classmethod
    def local(cls, value):
        return local_time(value)


def local_time(value):
    if value is not None and (value.tzinfo is not None or value.microsecond % 1000):
        raise ValueError('请选择服务器本地时间，最多三位毫秒')
    return value


class Draft(Input):
    promotion_type: Literal['GENERAL', 'NEW_USER'] = 'GENERAL'
    promotion_name: str = Field(min_length=1, max_length=100)
    face_value: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    min_spend: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    issue_start_at: datetime
    issue_end_at: datetime
    valid_start_at: datetime
    valid_end_at: datetime
    issue_quantity: int = Field(gt=0, le=2147483647, strict=True)
    station_ids: list[str] = Field(min_length=1, max_length=1000)
    member_level_scope: Literal['ALL', 'SPECIFIED'] = 'ALL'
    member_level_ids: list[str] = Field(default_factory=list, max_length=1000)
    redemption_rule: str = Field(min_length=1, max_length=500)

    @field_validator('issue_start_at', 'issue_end_at', 'valid_start_at', 'valid_end_at')
    @classmethod
    def local(cls, value):
        return local_time(value)

    @field_validator('face_value', 'min_spend')
    @classmethod
    def money(cls, value):
        return value.quantize(Decimal('.01'))

    @field_validator('station_ids', 'member_level_ids')
    @classmethod
    def identifiers(cls, value):
        if any(not key or len(key) > 20 or key != key.strip() for key in value):
            raise ValueError('范围编号无效')
        if len(set(value)) != len(value):
            raise ValueError('适用范围不能重复选择')
        return sorted(value)

    @model_validator(mode='after')
    def windows(self):
        if self.issue_end_at <= self.issue_start_at:
            raise ValueError('发放结束时间须晚于开始时间')
        if self.valid_end_at <= self.valid_start_at:
            raise ValueError('使用结束时间须晚于开始时间')
        if self.issue_end_at > self.valid_end_at:
            raise ValueError('发放结束不能晚于优惠券使用截止时间')
        if self.member_level_scope == 'ALL' and self.member_level_ids:
            raise ValueError('全部会员无需选择指定等级')
        if self.member_level_scope == 'SPECIFIED' and not self.member_level_ids:
            raise ValueError('请至少选择一个会员等级')
        return self


class Save(Input):
    request_id: UUID
    baseline_hash: str = Field(pattern='^[0-9a-f]{64}$')
    draft: Draft


class Review(Input):
    request_id: UUID
    submission_id: UUID
    content_hash: str = Field(pattern='^[0-9a-f]{64}$')
    decision: Literal['APPROVED', 'REJECTED']
    opinion: str = Field(min_length=1, max_length=500)


class Submission(Input):
    request_id: UUID
    content_hash: str = Field(pattern='^[0-9a-f]{64}$')


class Transition(Submission):
    status: Literal['ACTIVE', 'PAUSED', 'ENDED']
    reason: str = Field(min_length=1, max_length=300)


class Issuance(Submission):
    username: str = Field(min_length=1, max_length=50, pattern='^[A-Za-z0-9_-]+$')


def snapshot(session, key):
    row = session.execute(text('SELECT * FROM dbo.Promotion WHERE promotion_id=:key'), {'key': key}).mappings().one_or_none()
    if row is None:
        return {'draft': None, 'hash': digest(None)}
    stations = session.execute(text('SELECT station_id FROM dbo.PromotionStation WHERE promotion_id=:key ORDER BY station_id'), {'key': key}).scalars().all()
    levels = session.execute(text('SELECT member_level_id FROM dbo.PromotionMemberLevel WHERE promotion_id=:key ORDER BY member_level_id'), {'key': key}).scalars().all()
    payload = {k: row[k] for k in CONTENT}
    payload.update(station_ids=stations, member_level_ids=levels)
    return {'draft': payload, 'hash': digest(payload), 'row': row}


def scope_errors(session, body, now):
    errors = []
    if body.promotion_type == 'NEW_USER' and os.getenv('EV_NEWCOMER_ENABLED') != '1':
        errors.append('新人券办理尚未开放')
    if body.issue_end_at <= now or body.valid_end_at <= now:
        errors.append('发放或使用窗口已经结束，请调整日期')
    for key in body.station_ids:
        if not session.execute(text("SELECT 1 FROM dbo.ChargingStation WHERE station_id=:id AND status='OPERATING'"), {'id': key}).first():
            errors.append('所选场站已停用或不存在，请重新选择'); break
    for key in body.member_level_ids:
        if not session.execute(text("SELECT 1 FROM dbo.MemberLevel WHERE member_level_id=:id AND status='ACTIVE'"), {'id': key}).first():
            errors.append('所选会员等级已停用或不存在，请重新选择'); break
    return errors


def as_draft(payload):
    return Draft.model_validate({k: v for k, v in payload.items() if k != 'target_audience'})


def pending_submission(session, key, snap):
    submitted = event(session, key, 'PROMOTION_SUBMIT')
    saved = event(session, key, 'PROMOTION_SAVE')
    decision = event(session, key, 'PROMOTION_REVIEW')
    if not submitted or not saved or submitted['log_id'] <= saved['log_id'] or (decision and submitted['log_id'] <= decision['log_id']):
        return None
    return submitted if submitted['data']['result']['content_hash'] == snap['hash'] else None


def approved_content(session, key, snap):
    decision = event(session, key, 'PROMOTION_REVIEW')
    return bool(decision and decision['data']['result'].get('decision') == 'APPROVED'
                and decision['data']['result'].get('content_hash') == snap['hash'])


def replay(session, key, action, body, account):
    rows = session.execute(text('''SELECT after_data,actor_account_id FROM dbo.OperationLog WHERE object_type='Promotion'
        AND object_id=:key AND action_code=:action ORDER BY log_id DESC'''), {'key': key, 'action': action}).mappings().all()
    for row in rows:
        data = json.loads(row['after_data'])
        if data.get('request_id') == str(body.request_id):
            if row['actor_account_id'] != account.account_id or data.get('request_hash') != digest(body.model_dump(mode='json')):
                raise HTTPException(409, '同一请求编号的内容不同，请重新核对')
            return {**data.get('result', {}), 'is_idempotent': True}
    return None


def receipt(session, key, action, body, account, result):
    audit(session, account, key, action, {'request_id': str(body.request_id), 'request_hash': digest(body.model_dump(mode='json')), 'result': result})
    session.commit()
    return {**result, 'is_idempotent': False}


@router.get('/marketing/options')
def options(account=Depends(current_account), session=Depends(get_session)):
    if account.role_code == 'R01':
        if not account.staff_id or not any(account.scope_for(code) == 'ALL' for code in ('ASSIGNMENT_MANAGE', 'PROMOTION_REVIEW')):
            raise HTTPException(403, '没有查看营销选项的权限')
    else:
        if account.role_code != 'R03' or not account.staff_id or not any(account.scope_for(code) == 'ASSIGNED' for code in ('PROMOTION_CREATE', 'PROMOTION_ISSUE')):
            raise HTTPException(403, '没有查看营销选项的权限')
    ready(session)
    staff = session.execute(text('''SELECT a.account_id,f.staff_name FROM dbo.SysAccount a JOIN dbo.SysRole r ON r.role_id=a.role_id
        JOIN dbo.StaffProfile f ON f.account_id=a.account_id WHERE a.status=1 AND r.status=1 AND r.role_code='R03'
        AND f.employment_status='ACTIVE' AND (a.locked_until IS NULL OR a.locked_until<=SYSDATETIME())
        AND 2=(SELECT COUNT(DISTINCT p.permission_code) FROM dbo.RolePermission rp JOIN dbo.SysPermission p ON p.permission_id=rp.permission_id
          WHERE rp.role_id=r.role_id AND rp.status=1 AND p.status=1 AND rp.data_scope='ASSIGNED' AND p.permission_code IN ('PROMOTION_CREATE','PROMOTION_ISSUE'))
        ORDER BY f.staff_name,a.account_id''')).mappings().all() if account.role_code == 'R01' and account.scope_for('ASSIGNMENT_MANAGE') == 'ALL' else []
    return {'staff': [values(r) for r in staff], 'stations': [dict(r) for r in session.execute(text("SELECT station_id,station_name FROM dbo.ChargingStation WHERE status='OPERATING' ORDER BY station_name,station_id")).mappings()],
            'levels': [dict(r) for r in session.execute(text("SELECT member_level_id,level_name FROM dbo.MemberLevel WHERE status='ACTIVE' ORDER BY level_sort")).mappings()],
            'server_time': session.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()}


@router.post('/admin/marketing/tasks')
def assign(body: Assignment, account=Depends(current_account), session=Depends(get_session)):
    authorize(account, 'ASSIGNMENT_MANAGE', 'R01', 'ALL'); ready(session); now = lock(session)
    key = 'PM' + hashlib.sha256(f'{account.account_id}:{body.request_id}'.encode()).hexdigest()[:18]
    prior = replay(session, key, 'PROMOTION_TASK_CREATE', body, account)
    if prior: return prior
    start = body.start or now
    if body.end is not None and body.end <= max(start, now):
        raise HTTPException(422, '分派结束时间须晚于开始时间和当前时间')
    valid = options(account, session)['staff']
    if not any(int(row['account_id']) == body.account_id for row in valid):
        raise HTTPException(409, '请选择在职且具备活动维护、发券权限的客服')
    if session.execute(text('SELECT 1 FROM dbo.Promotion WHERE promotion_id=:id'), {'id': key}).first():
        raise HTTPException(409, '营销编号冲突，请重新提交')
    session.execute(text("""INSERT dbo.ServiceCaseAssignment(case_type,case_id,assigned_account_id,assigned_by,effective_from,effective_to)
        VALUES('PROMOTION',:id,:target,:actor,:start,:end)"""), {'id': key, 'target': body.account_id, 'actor': account.account_id, 'start': start, 'end': body.end})
    return receipt(session, key, 'PROMOTION_TASK_CREATE', body, account, {'promotion_id': key, 'title': body.title})


@router.get('/marketing/tasks')
def listing(page: int = Query(1, ge=1, le=1000000), account=Depends(current_account), session=Depends(get_session)):
    if account.role_code == 'R01':
        if not account.staff_id or not any(account.scope_for(code) == 'ALL' for code in ('ASSIGNMENT_MANAGE', 'PROMOTION_REVIEW')):
            raise HTTPException(403, '没有查看营销任务的权限')
        scope = '1=1'
    else:
        if account.role_code != 'R03' or not account.staff_id or not any(account.scope_for(code) == 'ASSIGNED' for code in ('PROMOTION_CREATE', 'PROMOTION_ISSUE')):
            raise HTTPException(403, '没有查看营销任务的权限')
        scope = 'g.assigned_account_id=:actor AND g.effective_from<=SYSDATETIME() AND (g.effective_to IS NULL OR g.effective_to>SYSDATETIME())'
    ready(session)
    source = "FROM dbo.ServiceCaseAssignment g JOIN dbo.StaffProfile f ON f.account_id=g.assigned_account_id LEFT JOIN dbo.Promotion p ON p.promotion_id=g.case_id WHERE g.case_type='PROMOTION' AND " + scope
    args = {'actor': account.account_id, 'offset': (page-1)*20}
    total = session.execute(text('SELECT COUNT(*) ' + source), args).scalar_one()
    rows = session.execute(text('''SELECT g.case_id promotion_id,f.staff_name,g.effective_from,g.effective_to,p.status,p.review_result,
        p.promotion_name,p.face_value,p.issue_quantity,p.issue_start_at,p.issue_end_at,
        (SELECT COUNT(*) FROM dbo.UserCoupon c WHERE c.promotion_id=g.case_id) issued_quantity,
        (SELECT COUNT(*) FROM dbo.CouponRedemption r JOIN dbo.UserCoupon c ON c.user_coupon_id=r.user_coupon_id WHERE c.promotion_id=g.case_id) redeemed_quantity ''' + source +
        ' ORDER BY g.case_assignment_id DESC OFFSET :offset ROWS FETCH NEXT 20 ROWS ONLY'), args).mappings().all()
    items = []
    for row in rows:
        origin = event(session, row['promotion_id'], 'PROMOTION_TASK_CREATE')
        if origin is None: raise HTTPException(409, '营销分派缺少原始办理依据，请管理员核查')
        snap = snapshot(session, row['promotion_id'])
        items.append({**values(row), 'title': origin['data']['result']['title'], 'pending_review': bool(pending_submission(session, row['promotion_id'], snap))})
    return {'items': items, 'total': total, 'page': page, 'size': 20}


@router.get('/marketing/activities/{key}')
def detail(key: str, account=Depends(current_account), session=Depends(get_session)):
    ready(session); origin = task(session, key, account); snap = snapshot(session, key)
    issued = session.execute(text('SELECT COUNT(*) FROM dbo.UserCoupon WHERE promotion_id=:id'), {'id': key}).scalar_one()
    submitted = pending_submission(session, key, snap)
    row = snap.get('row')
    history = session.execute(text('''SELECT l.action_code,l.occurred_at,f.staff_name,l.after_data FROM dbo.OperationLog l
        LEFT JOIN dbo.StaffProfile f ON f.account_id=l.actor_account_id WHERE l.object_type='Promotion' AND l.object_id=:id
        ORDER BY l.log_id DESC'''), {'id': key}).mappings().all()
    return {'title': origin['data']['result']['title'], 'draft': json.loads(encoded(snap['draft'])), 'content_hash': snap['hash'], 'issued_quantity': issued,
            'status': row['status'] if row else None, 'review_result': row['review_result'] if row else None,
            'pending_review': bool(row and row['review_result'] is None and submitted and submitted['data']['result']['content_hash'] == snap['hash']),
            'submission_id': submitted['data']['request_id'] if submitted else None,
            'history': [{'action': r['action_code'], 'at': r['occurred_at'], 'staff_name': r['staff_name'],
                         'result': json.loads(r['after_data']).get('result', {})} for r in history]}


@router.post('/service/marketing/activities/{key}/validate')
def validate(key: str, body: Draft, account=Depends(current_account), session=Depends(get_session)):
    authorize(account, 'PROMOTION_CREATE', 'R03', 'ASSIGNED'); ready(session); task(session, key, account)
    now = session.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
    errors = scope_errors(session, body, now)
    return {'valid': not errors, 'issues': errors, 'server_time': now}


@router.post('/service/marketing/activities/{key}/save')
def save(key: str, body: Save, account=Depends(current_account), session=Depends(get_session)):
    authorize(account, 'PROMOTION_CREATE', 'R03', 'ASSIGNED'); ready(session); now = lock(session); task(session, key, account)
    prior = replay(session, key, 'PROMOTION_SAVE', body, account)
    if prior: return prior
    snap = snapshot(session, key)
    if snap['hash'] != body.baseline_hash: raise HTTPException(409, '活动已被修改，请刷新后再编辑')
    if session.execute(text('SELECT 1 FROM dbo.UserCoupon WHERE promotion_id=:id'), {'id': key}).first():
        raise HTTPException(409, '活动已发券，使用条件不能再修改，请新建活动')
    if snap.get('row') and snap['row']['status'] not in ('DRAFT', 'PAUSED'):
        raise HTTPException(409, '请先暂停活动；已结束活动不能修改')
    errors = scope_errors(session, body.draft, now)
    if errors: raise HTTPException(422, '；'.join(errors))
    args = body.draft.model_dump(exclude={'station_ids', 'member_level_ids'})
    args.update(key=key, target_audience='ALL' if body.draft.member_level_scope == 'ALL' else 'MEMBER', now=now)
    if snap['draft'] is None:
        session.execute(text('INSERT dbo.Promotion(promotion_id,' + ','.join(CONTENT) + ') VALUES(:key,' + ','.join(':'+k for k in CONTENT) + ')'), args)
    else:
        session.execute(text('UPDATE dbo.Promotion SET ' + ','.join(k+'=:'+k for k in CONTENT) + ",status='DRAFT',reviewed_by=NULL,reviewed_at=NULL,review_result=NULL,updated_at=:now WHERE promotion_id=:key"), args)
        session.execute(text('DELETE FROM dbo.PromotionStation WHERE promotion_id=:key'), args)
        session.execute(text('DELETE FROM dbo.PromotionMemberLevel WHERE promotion_id=:key'), args)
    for station in body.draft.station_ids:
        session.execute(text('INSERT dbo.PromotionStation(promotion_id,station_id) VALUES(:key,:id)'), {'key': key, 'id': station})
    for level in body.draft.member_level_ids:
        session.execute(text('INSERT dbo.PromotionMemberLevel(promotion_id,member_level_id) VALUES(:key,:id)'), {'key': key, 'id': level})
    new = snapshot(session, key)
    return receipt(session, key, 'PROMOTION_SAVE', body, account, {'content_hash': new['hash'], 'draft': new['draft']})


@router.post('/service/marketing/activities/{key}/submit')
def submit(key: str, body: Submission, account=Depends(current_account), session=Depends(get_session)):
    authorize(account, 'PROMOTION_CREATE', 'R03', 'ASSIGNED'); ready(session); now = lock(session); task(session, key, account)
    prior = replay(session, key, 'PROMOTION_SUBMIT', body, account)
    if prior: return prior
    snap = snapshot(session, key)
    if not snap['draft'] or snap['hash'] != body.content_hash: raise HTTPException(409, '请先保存当前方案，再核对提交')
    if snap['row']['status'] != 'DRAFT' or snap['row']['review_result'] == 'APPROVED': raise HTTPException(409, '当前活动不在待提交状态')
    errors = scope_errors(session, as_draft(snap['draft']), now)
    if errors: raise HTTPException(409, '；'.join(errors))
    session.execute(text('UPDATE dbo.Promotion SET reviewed_by=NULL,reviewed_at=NULL,review_result=NULL WHERE promotion_id=:id'), {'id': key})
    return receipt(session, key, 'PROMOTION_SUBMIT', body, account, {'content_hash': snap['hash'], 'draft': snap['draft']})


@router.post('/admin/marketing/activities/{key}/review')
def review(key: str, body: Review, account=Depends(current_account), session=Depends(get_session)):
    authorize(account, 'PROMOTION_REVIEW', 'R01', 'ALL'); ready(session); now = lock(session); task(session, key, account)
    prior = replay(session, key, 'PROMOTION_REVIEW', body, account)
    if prior: return prior
    snap = snapshot(session, key); submitted = pending_submission(session, key, snap)
    if not snap['draft'] or not submitted or submitted['data']['request_id'] != str(body.submission_id) or body.content_hash != snap['hash']:
        raise HTTPException(409, '方案已变化或尚未提交，请刷新后重新审核')
    if submitted['actor_account_id'] == account.account_id:
        raise HTTPException(409, '不能审核本人提交的活动')
    if snap['row']['review_result'] is not None or snap['row']['status'] != 'DRAFT':
        raise HTTPException(409, '活动已处理，不能重复审核')
    if body.decision == 'APPROVED':
        errors = scope_errors(session, as_draft(snap['draft']), now)
        if errors: raise HTTPException(409, '；'.join(errors))
    session.execute(text('''UPDATE dbo.Promotion SET review_result=:decision,reviewed_by=:actor,reviewed_at=:now,
        status=:status,updated_at=:now WHERE promotion_id=:id'''), {'decision': body.decision, 'actor': account.account_id, 'now': now, 'status': 'ACTIVE' if body.decision == 'APPROVED' else 'DRAFT', 'id': key})
    return receipt(session, key, 'PROMOTION_REVIEW', body, account, {'decision': body.decision, 'opinion': body.opinion, 'content_hash': snap['hash']})


@router.post('/service/marketing/activities/{key}/status')
def transition(key: str, body: Transition, account=Depends(current_account), session=Depends(get_session)):
    authorize(account, 'PROMOTION_CREATE', 'R03', 'ASSIGNED'); ready(session); now = lock(session); task(session, key, account)
    prior = replay(session, key, 'PROMOTION_STATUS', body, account)
    if prior: return prior
    snap = snapshot(session, key)
    if not snap['draft'] or snap['hash'] != body.content_hash or snap['row']['review_result'] != 'APPROVED' or not approved_content(session, key, snap): raise HTTPException(409, '活动尚未审核通过或内容已变化')
    if snap['row']['status'] == 'ENDED': raise HTTPException(409, '已结束活动不能重新启用，请新建活动')
    if body.status == 'ACTIVE' and scope_errors(session, as_draft(snap['draft']), now): raise HTTPException(409, '活动范围已停用或窗口已结束，不能恢复发放')
    session.execute(text('UPDATE dbo.Promotion SET status=:status,updated_at=:now WHERE promotion_id=:id'), {'status': body.status, 'now': now, 'id': key})
    return receipt(session, key, 'PROMOTION_STATUS', body, account, {'status': body.status, 'reason': body.reason})


def issuance_check(session, key, body, now):
    snap = snapshot(session, key)
    if not snap['draft'] or snap['hash'] != body.content_hash: raise HTTPException(409, '活动已变化，请刷新再发券')
    row = snap['row']
    if row['promotion_type'] != 'GENERAL':
        raise HTTPException(409, '新人券由通过资格核验的车主本人领取')
    if row['status'] != 'ACTIVE' or row['review_result'] != 'APPROVED' or not approved_content(session, key, snap) or not row['issue_start_at'] <= now <= row['issue_end_at'] or now > row['valid_end_at']:
        raise HTTPException(409, '活动未启用、已暂停或不在发放时间内')
    errors = scope_errors(session, as_draft(snap['draft']), now)
    if errors: raise HTTPException(409, '；'.join(errors))
    target = session.execute(text('''SELECT u.user_id FROM dbo.UserProfile u JOIN dbo.SysAccount a ON a.account_id=u.account_id
        JOIN dbo.SysRole r ON r.role_id=a.role_id WHERE a.username=:name AND a.status=1 AND r.status=1 AND r.role_code='R04'
        AND u.status='ACTIVE' AND (a.locked_until IS NULL OR a.locked_until<=:now)'''), {'name': body.username, 'now': now}).scalar_one_or_none()
    if target is None: raise HTTPException(409, '无法发放，请核对完整车主账号及其可用状态')
    if row['member_level_scope'] == 'SPECIFIED' and not session.execute(text('''SELECT 1 FROM dbo.UserMemberLevel u JOIN dbo.PromotionMemberLevel p ON p.member_level_id=u.member_level_id
        WHERE u.user_id=:user AND p.promotion_id=:id'''), {'user': target, 'id': key}).first():
        raise HTTPException(409, '该用户不在本活动会员范围内')
    issued = session.execute(text('SELECT COUNT(*) FROM dbo.UserCoupon WHERE promotion_id=:id'), {'id': key}).scalar_one()
    if issued >= row['issue_quantity']: raise HTTPException(409, '活动发行名额已用完')
    previous = session.execute(text('SELECT COUNT(*) FROM dbo.UserCoupon WHERE promotion_id=:id AND user_id=:user'), {'id': key, 'user': target}).scalar_one()
    return snap, target, {'username': body.username, 'already_received': previous, 'remaining': row['issue_quantity']-issued,
                          'face_value': str(row['face_value']), 'min_spend': str(row['min_spend']), 'valid_start_at': row['valid_start_at'], 'valid_end_at': row['valid_end_at']}


@router.post('/service/marketing/activities/{key}/issue-preview')
def issue_preview(key: str, body: Issuance, account=Depends(current_account), session=Depends(get_session)):
    authorize(account, 'PROMOTION_ISSUE', 'R03', 'ASSIGNED'); ready(session); task(session, key, account)
    now = session.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
    return issuance_check(session, key, body, now)[2]


@router.post('/service/marketing/activities/{key}/issue')
def issue(key: str, body: Issuance, account=Depends(current_account), session=Depends(get_session)):
    authorize(account, 'PROMOTION_ISSUE', 'R03', 'ASSIGNED'); ready(session); now = lock(session); task(session, key, account)
    prior = replay(session, key, 'PROMOTION_ISSUE', body, account)
    if prior: return prior
    snap, target, preview = issuance_check(session, key, body, now)
    coupon = 'UC' + uuid4().hex[:18]; row = snap['row']
    session.execute(text('''INSERT dbo.UserCoupon(user_coupon_id,promotion_id,user_id,coupon_code,face_value,min_spend,issued_at,valid_start_at,valid_end_at)
        VALUES(:coupon,:promo,:user,:code,:face,:min,:now,:start,:end)'''), {'coupon': coupon, 'promo': key, 'user': target, 'code': uuid4().hex, 'face': row['face_value'], 'min': row['min_spend'], 'now': now, 'start': row['valid_start_at'], 'end': row['valid_end_at']})
    return receipt(session, key, 'PROMOTION_ISSUE', body, account, {'user_coupon_id': coupon, 'username': body.username, 'face_value': preview['face_value']})
