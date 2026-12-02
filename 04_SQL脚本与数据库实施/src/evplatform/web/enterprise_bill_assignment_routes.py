"""Explicit enterprise/month case assignments; generation remains unavailable."""
import json
import os
from datetime import datetime
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session
from evplatform.web.service_access import staff_permission, values
from evplatform.web.settlement_generation_routes import lock
from evplatform.web.settlement_preview_routes import month_bounds
from evplatform.web.enterprise_monthly_preview_routes import preview_data, Category

router = APIRouter()
MANAGE = staff_permission('ASSIGNMENT_MANAGE', 'ALL', 'R01')
HANDLE = staff_permission('ENTERPRISE_BILL_HANDLE', 'ASSIGNED', 'R03')
STAFF = '''FROM dbo.SysAccount a WITH(HOLDLOCK) JOIN dbo.SysRole r WITH(HOLDLOCK) ON r.role_id=a.role_id
    JOIN dbo.StaffProfile f WITH(HOLDLOCK) ON f.account_id=a.account_id
    JOIN dbo.RolePermission rp WITH(HOLDLOCK) ON rp.role_id=a.role_id JOIN dbo.SysPermission p WITH(HOLDLOCK) ON p.permission_id=rp.permission_id
    WHERE a.status=1 AND r.status=1 AND r.role_code='R03' AND f.employment_status='ACTIVE'
    AND (a.locked_until IS NULL OR a.locked_until<=SYSDATETIME())
    AND rp.status=1 AND p.status=1 AND p.permission_code='ENTERPRISE_BILL_HANDLE' AND rp.data_scope='ASSIGNED' '''
ASSIGNMENTS = '''FROM dbo.ServiceCaseAssignment g
    JOIN dbo.EnterpriseProfile e ON g.case_id=e.enterprise_id+'|'+RIGHT(g.case_id,6)
    JOIN dbo.StaffProfile f ON f.account_id=g.assigned_account_id
    WHERE g.case_type='ENTERPRISE_BILL' '''


def enabled(session):
    return os.getenv('EV_ENTERPRISE_BILL_ASSIGNMENTS_ENABLED') == '1' and session.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'


class Assignment(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enterprise_id: str = Field(pattern=r'^[A-Za-z0-9_-]{1,20}$')
    period_month: str = Field(pattern=r'^[0-9]{6}$')
    account_id: int = Field(gt=0, lt=2**63)
    start: datetime
    end: datetime | None = None
    request_id: UUID

    @field_validator('start', 'end')
    @classmethod
    def local_time(cls, value):
        if value is not None:
            if value.tzinfo is not None:
                raise ValueError('请使用服务器本地时间')
            return value.replace(microsecond=value.microsecond//1000*1000)
        return value


@router.get('/admin/enterprise-bill-assignments/options')
def options(account=Depends(MANAGE), session=Depends(get_session)):
    return {'server_time': session.execute(text('SELECT SYSDATETIME()')).scalar_one(), 'enabled': enabled(session),
            'enterprises': [values(r) for r in session.execute(text("SELECT enterprise_id,enterprise_name FROM dbo.EnterpriseProfile WHERE status='ACTIVE' ORDER BY enterprise_name")).mappings()],
            'staff': [values(r) for r in session.execute(text('SELECT a.account_id,f.staff_name '+STAFF+' ORDER BY a.account_id')).mappings()]}


@router.get('/admin/enterprise-bill-assignments')
def listing(page: int = Query(1, ge=1, le=1000000), account=Depends(MANAGE), session=Depends(get_session)):
    total = session.execute(text('SELECT COUNT(*) '+ASSIGNMENTS)).scalar_one()
    rows = session.execute(text('''SELECT g.case_assignment_id,e.enterprise_name,RIGHT(g.case_id,6) period_month,
        f.staff_name,g.effective_from start,g.effective_to [end],
        CASE WHEN g.effective_from>SYSDATETIME() THEN 'SCHEDULED'
             WHEN g.effective_to IS NOT NULL AND g.effective_to<=SYSDATETIME() THEN 'EXPIRED' ELSE 'ACTIVE' END state '''+
        ASSIGNMENTS+' ORDER BY g.case_assignment_id DESC OFFSET :offset ROWS FETCH NEXT 20 ROWS ONLY'), {'offset': (page-1)*20}).mappings()
    return {'items': [values(r) for r in rows], 'total': total, 'page': page}


@router.post('/admin/enterprise-bill-assignments')
def assign(body: Assignment, account=Depends(MANAGE), session=Depends(get_session)):
    try:
        if not enabled(session):
            raise HTTPException(503, '企业月结分派尚未启用')
        month_bounds(body.period_month)
        facts = body.model_dump(mode='json')
        lock(session, 'enterprise-bill-request:'+str(body.request_id))
        previous = session.execute(text("""SELECT actor_account_id,after_data FROM dbo.OperationLog WHERE action_code='WEB_ENT_BILL_ASSIGN'
            AND JSON_VALUE(after_data,'$.request_id')=:id"""), {'id': str(body.request_id)}).mappings().one_or_none()
        if previous:
            stored = json.loads(previous['after_data'])
            if previous['actor_account_id'] != account.account_id or stored['facts'] != facts:
                raise HTTPException(409, '请求编号已用于其他分派内容')
            return {'case_assignment_id': stored['case_assignment_id'], 'is_idempotent': True}
        now = session.execute(text('SELECT SYSDATETIME()')).scalar_one()
        if body.period_month > now.strftime('%Y%m'):
            raise HTTPException(422, '当前只分派当月及历史账期')
        if body.end and (body.end <= body.start or body.end <= now):
            raise HTTPException(422, '结束时间须晚于开始时间及当前时间')
        key = body.enterprise_id+'|'+body.period_month
        lock(session, 'enterprise-bill-case:'+key)
        if session.execute(text("SELECT enterprise_id FROM dbo.EnterpriseProfile WITH(HOLDLOCK) WHERE enterprise_id=:id AND status='ACTIVE'"), {'id': body.enterprise_id}).first() is None:
            raise HTTPException(404, '企业不存在或已停用')
        if session.execute(text('SELECT a.account_id '+STAFF+' AND a.account_id=:id'), {'id': body.account_id}).first() is None:
            raise HTTPException(409, '请选择在岗且具备企业月结办理权限的专员')
        if session.execute(text('''SELECT case_assignment_id FROM dbo.ServiceCaseAssignment WITH(UPDLOCK,HOLDLOCK)
            WHERE case_type='ENTERPRISE_BILL' AND case_id=:key AND (:end IS NULL OR effective_from<:end)
            AND (effective_to IS NULL OR effective_to>:start)'''), {'key': key, 'start': body.start, 'end': body.end}).first():
            raise HTTPException(409, '该企业账期已有时间重叠的分派，不能覆盖原负责人')
        result = session.execute(text('''INSERT dbo.ServiceCaseAssignment(case_type,case_id,assigned_account_id,assigned_by,effective_from,effective_to)
            OUTPUT inserted.case_assignment_id VALUES('ENTERPRISE_BILL',:key,:staff,:actor,:start,:end)'''),
            {'key': key, 'staff': body.account_id, 'actor': account.account_id, 'start': body.start, 'end': body.end}).scalar_one()
        log_operation(session, 'R', 'ServiceCaseAssignment', result, 'WEB_ENT_BILL_ASSIGN', actor_account_id=account.account_id,
                      after_data=json.dumps({'request_id': str(body.request_id), 'facts': facts, 'case_assignment_id': str(result)}, ensure_ascii=False))
        session.commit()
        return {'case_assignment_id': str(result), 'is_idempotent': False}
    except HTTPException:
        session.rollback()
        raise
    except DBAPIError as exc:
        session.rollback()
        raise HTTPException(409, '分派未保存，请刷新核对后重试') from exc
    except Exception:
        session.rollback()
        raise


@router.get('/service/enterprise-monthly-preview/options')
def assigned(account=Depends(HANDLE), session=Depends(get_session)):
    rows = session.execute(text('''SELECT DISTINCT e.enterprise_id,e.enterprise_name,RIGHT(g.case_id,6) period_month '''+
        ASSIGNMENTS+''' AND e.status='ACTIVE' AND g.assigned_account_id=:actor AND g.effective_from<=SYSDATETIME()
        AND (g.effective_to IS NULL OR g.effective_to>SYSDATETIME()) ORDER BY e.enterprise_name,period_month DESC'''), {'actor': account.account_id}).mappings()
    return {'items': [values(r) for r in rows]}


@router.get('/service/enterprise-monthly-preview')
def assigned_preview(enterprise_id: str = Query(pattern=r'^[A-Za-z0-9_-]{1,20}$'), period_month: str = Query(pattern=r'^[0-9]{6}$'),
                     category: Category = 'ALL', page: int = Query(1, ge=1, le=1000000), size: int = Query(20, ge=1, le=100),
                     account=Depends(HANDLE), session=Depends(get_session)):
    assert_assigned(session, account, enterprise_id, period_month)
    result = preview_data(session, enterprise_id, period_month, category, page, size)
    # Assigned-month preview does not authorize the enterprise portal's bill API.
    result['can_open_bill'] = False
    for row in result['items']:
        row['linked_bill_id'] = None
    return result


def assert_assigned(session, account, enterprise_id, period_month):
    month_bounds(period_month)
    allowed = session.execute(text('''SELECT g.case_assignment_id,g.assigned_account_id,g.effective_from,g.effective_to FROM dbo.ServiceCaseAssignment g WITH(HOLDLOCK)
        JOIN dbo.EnterpriseProfile e WITH(HOLDLOCK) ON g.case_id=e.enterprise_id+'|'+:month
        WHERE g.case_type='ENTERPRISE_BILL' AND e.enterprise_id=:enterprise AND e.status='ACTIVE'
        AND g.assigned_account_id=:actor AND g.effective_from<=SYSDATETIME()
        AND (g.effective_to IS NULL OR g.effective_to>SYSDATETIME())'''),
        {'enterprise': enterprise_id, 'month': period_month, 'actor': account.account_id}).first()
    if allowed is None:
        raise HTTPException(404, '该企业账期未分派给当前账号或分派已失效')
    return dict(allowed._mapping)
