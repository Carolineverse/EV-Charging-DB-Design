from datetime import datetime
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query
from pydantic import BaseModel,Field,field_validator
from sqlalchemy import text
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session
from evplatform.web.service_access import values,staff_permission
router=APIRouter()
MANAGE=staff_permission('ASSIGNMENT_MANAGE','ALL','R01')
class AssignmentRequest(BaseModel):
    case_type:Literal['ORDER_EXCEPTION','REFUND']
    order_id:int=Field(gt=0,lt=2**63)
    account_id:int=Field(gt=0,lt=2**63)
    start:datetime
    end:datetime|None=None
    @field_validator('start','end')
    @classmethod
    def local_time(cls,v):
        if v is not None:
            if v.tzinfo is not None:raise ValueError('请使用服务器本地时间')
            return v.replace(microsecond=v.microsecond//1000*1000)
        return v

@router.get('/admin/service-assignments/options')
def options(account=Depends(MANAGE),session=Depends(get_session)):
    rows=session.execute(text("SELECT a.account_id,f.staff_name FROM dbo.SysAccount a JOIN dbo.SysRole r ON r.role_id=a.role_id JOIN dbo.StaffProfile f ON f.account_id=a.account_id WHERE a.status=1 AND r.role_code='R03' AND r.status=1 AND f.employment_status='ACTIVE' ORDER BY a.account_id")).mappings().all()
    return {'staff':[values(r) for r in rows]}

@router.get('/admin/service-assignments')
def assignments(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(MANAGE),session=Depends(get_session)):
    total=session.execute(text("SELECT COUNT(*) FROM dbo.ServiceCaseAssignment WHERE case_type IN ('ORDER_EXCEPTION','REFUND')")).scalar_one()
    rows=session.execute(text("""SELECT g.case_assignment_id,g.case_type,g.case_id order_id,g.assigned_account_id account_id,f.staff_name,g.effective_from start,g.effective_to [end]
        FROM dbo.ServiceCaseAssignment g JOIN dbo.StaffProfile f ON f.account_id=g.assigned_account_id
        WHERE g.case_type IN ('ORDER_EXCEPTION','REFUND') ORDER BY g.case_assignment_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY"""),{'offset':(page-1)*size,'size':size}).mappings().all()
    return {'items':[values(r) for r in rows],'total':total,'page':page,'size':size}

@router.post('/admin/service-assignments')
def create(body:AssignmentRequest,account=Depends(MANAGE),session=Depends(get_session)):
    if body.end and body.end<=body.start:raise HTTPException(422,'结束时间必须晚于开始时间')
    order=session.execute(text('SELECT order_type FROM dbo.ChargingOrder WITH (UPDLOCK,HOLDLOCK) WHERE order_id=:id'),{'id':body.order_id}).scalar_one_or_none()
    if order is None:raise HTTPException(404,'订单不存在，请核对订单号')
    if body.case_type=='REFUND' and order!='PERSONAL':raise HTTPException(409,'本阶段仅支持个人订单余额退款')
    permission='REFUND_HANDLE' if body.case_type=='REFUND' else 'CHARGING_EXCEPTION_HANDLE'
    valid=session.execute(text("""SELECT a.account_id FROM dbo.SysAccount a JOIN dbo.SysRole r ON r.role_id=a.role_id
        JOIN dbo.StaffProfile f ON f.account_id=a.account_id JOIN dbo.RolePermission rp ON rp.role_id=r.role_id
        JOIN dbo.SysPermission p ON p.permission_id=rp.permission_id WHERE a.account_id=:id AND a.status=1 AND r.status=1
        AND r.role_code='R03' AND f.employment_status='ACTIVE' AND p.permission_code=:permission AND p.status=1 AND rp.status=1 AND rp.data_scope='ASSIGNED'"""),{'id':body.account_id,'permission':permission}).first()
    if valid is None:raise HTTPException(409,'请选择具有该事项处理权限的有效客服')
    args={'type':body.case_type,'case':str(body.order_id),'actor':account.account_id,'account':body.account_id,'start':body.start,'end':body.end}
    prior=session.execute(text("""SELECT case_assignment_id,assigned_account_id FROM dbo.ServiceCaseAssignment WITH (UPDLOCK,HOLDLOCK)
        WHERE case_type=:type AND case_id=:case AND effective_from=:start AND (effective_to=:end OR (effective_to IS NULL AND :end IS NULL))"""),args).mappings().one_or_none()
    if prior and prior['assigned_account_id']==body.account_id:return {'case_assignment_id':str(prior['case_assignment_id']),'is_idempotent':True}
    conflict=session.execute(text("""SELECT TOP(1) case_assignment_id FROM dbo.ServiceCaseAssignment WITH (UPDLOCK,HOLDLOCK)
        WHERE case_type=:type AND case_id=:case AND (:end IS NULL OR effective_from<:end) AND (effective_to IS NULL OR effective_to>:start)"""),args).first()
    if conflict:raise HTTPException(409,'该事项已有时间重叠的分派，请先核对原记录')
    key=session.execute(text("""INSERT dbo.ServiceCaseAssignment(case_type,case_id,assigned_account_id,assigned_by,effective_from,effective_to)
        OUTPUT inserted.case_assignment_id VALUES(:type,:case,:account,:actor,:start,:end)"""),args).scalar_one()
    log_operation(session,'R','ServiceCaseAssignment',key,'CREATE',actor_account_id=account.account_id)
    session.commit();return {'case_assignment_id':str(key),'is_idempotent':False}
