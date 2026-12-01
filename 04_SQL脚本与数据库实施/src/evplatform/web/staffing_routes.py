"""R01 staffing configuration. Existing rows are never silently overwritten."""
from datetime import datetime
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session, require_permission
router=APIRouter()
ASSIGN=require_permission('STAFF_STATION_MANAGE','ALL',roles=('R01',))
DUTY=require_permission('DUTY_MANAGE','ALL',roles=('R01',))


class PeriodRequest(BaseModel):
    staff_id:str=Field(min_length=1,max_length=20)
    start:datetime
    end:datetime|None=None
    @field_validator('start','end')
    @classmethod
    def local_clock(cls,v):
        if v is not None:
            if v.tzinfo is not None: raise ValueError('请使用与服务器一致的本地时间，不带时区后缀')
            return v.replace(microsecond=v.microsecond//1000*1000)
        return v


class AssignmentRequest(PeriodRequest):
    station_id:str=Field(min_length=1,max_length=20)


class DutyRequest(PeriodRequest):
    accepting_status:Literal['ACCEPTING','UNAVAILABLE']='ACCEPTING'


class AvailabilityRequest(BaseModel):
    accepting_status:Literal['ACCEPTING','UNAVAILABLE']


def valid_period(body,require_end=False):
    if require_end and body.end is None: raise HTTPException(422,'值班必须填写结束时间')
    if body.end is not None and body.end<=body.start: raise HTTPException(422,'结束时间必须晚于开始时间')


def lock_staff(session,staff,engineer=False):
    row=session.execute(text('''SELECT r.role_code FROM dbo.StaffProfile f WITH (UPDLOCK,HOLDLOCK)
        JOIN dbo.SysAccount a ON a.account_id=f.account_id JOIN dbo.SysRole r ON r.role_id=a.role_id
        WHERE f.staff_id=:id AND f.employment_status='ACTIVE' AND a.status=1 AND r.status=1'''),{'id':staff}).scalar_one_or_none()
    if row is None or row not in (('R02',) if engineer else ('R01','R02','R03')):
        raise HTTPException(409,'请选择有效员工' if not engineer else '请选择在职且账号有效的运维工程师')


def employees(session,engineer=False):
    rows=session.execute(text("""SELECT f.staff_id,f.staff_name,r.role_name FROM dbo.StaffProfile f
        JOIN dbo.SysAccount a ON a.account_id=f.account_id JOIN dbo.SysRole r ON r.role_id=a.role_id
        WHERE f.employment_status='ACTIVE' AND a.status=1 AND r.status=1
        AND r.role_code IN ('R01','R02','R03') AND (:engineer=0 OR r.role_code='R02') ORDER BY f.staff_id"""),{'engineer':int(engineer)}).mappings().all()
    return [dict(r) for r in rows]


@router.get('/admin/staff-stations/options')
def assignment_options(account=Depends(ASSIGN),session=Depends(get_session)):
    stations=session.execute(text("SELECT station_id,station_name FROM dbo.ChargingStation WHERE status<>'CLOSED' ORDER BY station_id")).mappings().all()
    return {'staff':employees(session),'stations':[dict(r) for r in stations]}


@router.get('/admin/duties/options')
def duty_options(account=Depends(DUTY),session=Depends(get_session)):
    return {'staff':employees(session,True)}


@router.get('/admin/staff-stations')
def assignments(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(ASSIGN),session=Depends(get_session)):
    total=session.execute(text('SELECT COUNT(*) FROM dbo.StaffStationAssignment')).scalar_one()
    rows=session.execute(text('''SELECT CONVERT(varchar(20),g.assignment_id) id,g.staff_id,f.staff_name,g.station_id,s.station_name,
        g.effective_from start,g.effective_to [end],CASE WHEN g.effective_from>SYSDATETIME() THEN 'PLANNED'
        WHEN g.effective_to IS NOT NULL AND g.effective_to<=SYSDATETIME() THEN 'ENDED' ELSE 'ACTIVE' END state
        FROM dbo.StaffStationAssignment g JOIN dbo.StaffProfile f ON f.staff_id=g.staff_id
        JOIN dbo.ChargingStation s ON s.station_id=g.station_id ORDER BY g.assignment_id DESC
        OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'''),{'offset':(page-1)*size,'size':size}).mappings().all()
    return {'items':[dict(r) for r in rows],'total':total,'page':page,'size':size}


@router.post('/admin/staff-stations')
def create_assignment(body:AssignmentRequest,account=Depends(ASSIGN),session=Depends(get_session)):
    valid_period(body);lock_staff(session,body.staff_id)
    if not session.execute(text("SELECT station_id FROM dbo.ChargingStation WITH (HOLDLOCK) WHERE station_id=:id AND status<>'CLOSED'"),{'id':body.station_id}).first():
        raise HTTPException(409,'场站不存在或已关闭')
    params={'staff':body.staff_id,'station':body.station_id,'start':body.start,'end':body.end}
    prior=session.execute(text('''SELECT assignment_id FROM dbo.StaffStationAssignment WITH (UPDLOCK,HOLDLOCK)
        WHERE staff_id=:staff AND station_id=:station AND effective_from=:start
        AND (effective_to=:end OR (effective_to IS NULL AND :end IS NULL))'''),params).scalar_one_or_none()
    if prior is not None:return {'id':str(prior),'is_idempotent':True}
    overlap=session.execute(text('''SELECT TOP(1) assignment_id FROM dbo.StaffStationAssignment WITH (UPDLOCK,HOLDLOCK)
        WHERE staff_id=:staff AND station_id=:station AND (:end IS NULL OR effective_from<:end)
        AND (effective_to IS NULL OR effective_to>:start)'''),params).first()
    if overlap:raise HTTPException(409,'同一员工在该场站已存在时间重叠的分配，请核对原记录')
    key=session.execute(text('''INSERT dbo.StaffStationAssignment(staff_id,station_id,effective_from,effective_to)
        OUTPUT inserted.assignment_id VALUES(:staff,:station,:start,:end)'''),params).scalar_one()
    log_operation(session,'C','StaffStationAssignment',key,'CREATE',actor_account_id=account.account_id)
    session.commit();return {'id':str(key),'is_idempotent':False}


@router.get('/admin/duties')
def duties(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(DUTY),session=Depends(get_session)):
    total=session.execute(text('SELECT COUNT(*) FROM dbo.EngineerDutySchedule')).scalar_one()
    rows=session.execute(text('''SELECT CONVERT(varchar(20),d.duty_id) id,d.staff_id,f.staff_name,d.duty_start start,d.duty_end [end],
        d.duty_status,d.accepting_status,CASE WHEN d.duty_status='CANCELLED' THEN 'CANCELLED'
        WHEN d.duty_end<=SYSDATETIME() THEN 'ENDED' WHEN d.duty_start>SYSDATETIME() THEN 'PLANNED' ELSE 'ACTIVE' END state
        FROM dbo.EngineerDutySchedule d JOIN dbo.StaffProfile f ON f.staff_id=d.staff_id
        ORDER BY d.duty_start DESC,d.duty_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'''),{'offset':(page-1)*size,'size':size}).mappings().all()
    return {'items':[dict(r) for r in rows],'total':total,'page':page,'size':size}


@router.post('/admin/duties')
def create_duty(body:DutyRequest,account=Depends(DUTY),session=Depends(get_session)):
    valid_period(body,True);lock_staff(session,body.staff_id,True)
    params={'staff':body.staff_id,'start':body.start,'end':body.end,'accept':body.accepting_status}
    prior=session.execute(text('''SELECT duty_id,accepting_status FROM dbo.EngineerDutySchedule WITH (UPDLOCK,HOLDLOCK)
        WHERE staff_id=:staff AND duty_start=:start AND duty_end=:end AND duty_status='ACTIVE' '''),params).mappings().one_or_none()
    if prior:
        if prior['accepting_status']!=body.accepting_status:raise HTTPException(409,'该班次已存在，请通过可接单状态操作调整')
        return {'id':str(prior['duty_id']),'is_idempotent':True}
    if session.execute(text('''SELECT TOP(1) duty_id FROM dbo.EngineerDutySchedule WITH (UPDLOCK,HOLDLOCK)
        WHERE staff_id=:staff AND duty_status='ACTIVE' AND duty_start<:end AND duty_end>:start'''),params).first():
        raise HTTPException(409,'该工程师已有重叠班次，请核对排班')
    key=session.execute(text('''INSERT dbo.EngineerDutySchedule(staff_id,duty_start,duty_end,accepting_status)
        OUTPUT inserted.duty_id VALUES(:staff,:start,:end,:accept)'''),params).scalar_one()
    log_operation(session,'C','EngineerDutySchedule',key,'CREATE',actor_account_id=account.account_id)
    session.commit();return {'id':str(key),'is_idempotent':False}


@router.post('/admin/duties/{duty_id}/availability')
def availability(duty_id:int,body:AvailabilityRequest,account=Depends(DUTY),session=Depends(get_session)):
    staff=session.execute(text('SELECT staff_id FROM dbo.EngineerDutySchedule WHERE duty_id=:id'),{'id':duty_id}).scalar_one_or_none()
    if staff is None:raise HTTPException(404,'班次不存在')
    lock_staff(session,staff,True)
    row=session.execute(text("SELECT accepting_status FROM dbo.EngineerDutySchedule WITH (UPDLOCK,HOLDLOCK) WHERE duty_id=:id AND duty_status='ACTIVE' AND duty_end>SYSDATETIME()"),{'id':duty_id}).scalar_one_or_none()
    if row is None:raise HTTPException(409,'已结束或已取消的班次不可调整')
    if row==body.accepting_status:return {'id':str(duty_id),'is_idempotent':True}
    session.execute(text('UPDATE dbo.EngineerDutySchedule SET accepting_status=:state,updated_at=SYSDATETIME() WHERE duty_id=:id'),{'id':duty_id,'state':body.accepting_status})
    log_operation(session,'C','EngineerDutySchedule',duty_id,'AVAILABILITY_'+body.accepting_status,actor_account_id=account.account_id)
    session.commit();return {'id':str(duty_id),'is_idempotent':False}
