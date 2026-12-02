"""Maintenance actions on existing work orders; no implicit device recovery."""
import json
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from evplatform.services import log_operation
from evplatform.workorder_timing import response_state
from evplatform.web.business_routes import ENGINEER_WORKORDER_SCOPE
from evplatform.web.dependencies import get_session, require_permission

router = APIRouter()


def scope(account):
    expected = 'ALL' if account.role_code == 'R01' else 'ASSIGNED'
    if account.scope_for('WORKORDER_VIEW') != expected:
        raise HTTPException(403, '工单查看范围与角色不匹配')
    if account.role_code == 'R02' and not account.staff_id:
        raise HTTPException(403, '员工档案未激活')
    return '1=1' if account.role_code == 'R01' else ENGINEER_WORKORDER_SCOPE


@router.get('/workorders/{work_order_id}')
def detail(work_order_id:int, account=Depends(require_permission('WORKORDER_VIEW','ALL','ASSIGNED',roles=('R01','R02'))), session=Depends(get_session)):
    condition = scope(account)
    row = session.execute(text(f'''
        SELECT CONVERT(varchar(20),w.work_order_id) work_order_id,w.status,w.assigned_at,w.accepted_at,
            w.accept_deadline,w.accept_urged_at,w.accept_urge_deadline,w.arrival_at,w.arrival_deadline,w.arrival_urged_at,w.arrival_urge_deadline,w.repaired_at,w.parts_replaced,w.result,
            w.engineer_staff_id,f.staff_name engineer_name,CONVERT(varchar(20),a.alarm_id) alarm_id,
            a.status alarm_status,d.alarm_name,a.alarm_description,p.pile_id,p.status pile_status,
            a.gun_id,s.station_name,s.address
        FROM dbo.WorkOrder w JOIN dbo.Alarm a ON a.alarm_id=w.alarm_id
        JOIN dbo.AlarmCodeDict d ON d.alarm_code=a.alarm_code
        JOIN dbo.ChargingPile p ON p.pile_id=a.pile_id
        JOIN dbo.ChargingStation s ON s.station_id=p.station_id
        JOIN dbo.StaffProfile f ON f.staff_id=w.engineer_staff_id
        WHERE w.work_order_id=:id AND {condition}
    '''), {'id':work_order_id,'staff':account.staff_id}).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, '工单不存在或不在当前查看范围')
    events = session.execute(text('''
        SELECT action_code,occurred_at,CASE WHEN action_code='REASSIGN' THEN JSON_VALUE(after_data,'$.reason') END reason FROM dbo.OperationLog
        WHERE object_type='WorkOrder' AND object_id=:id ORDER BY occurred_at,log_id
    '''), {'id':str(work_order_id)}).mappings().all()
    reviews=session.execute(text("SELECT r.request_id,r.decision,r.review_evidence,r.device_recovery_evidence,r.reviewed_at,COALESCE(f.staff_name,a.username) reviewer_name FROM dbo.WorkOrderReview r JOIN dbo.SysAccount a ON a.account_id=r.reviewer_account_id LEFT JOIN dbo.StaffProfile f ON f.account_id=a.account_id WHERE r.work_order_id=:id ORDER BY r.review_id"),{'id':work_order_id}).mappings().all()
    review_rows=[]
    for item in reviews:
        value=dict(item)
        evidence=session.execute(text("SELECT after_data FROM dbo.OperationLog WHERE object_type='WorkOrder' AND object_id=:id AND action_code=:action AND JSON_VALUE(after_data,'$.request_id')=:request"),{'id':str(work_order_id),'action':'REVIEW_'+item['decision'],'request':str(item['request_id'])}).scalar_one_or_none()
        value['submission_hash']=json.loads(evidence).get('submission_hash') if evidence else None
        review_rows.append(value)
    now=session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    from evplatform.web.repair_materials import detail as material_detail
    materials=material_detail(session,work_order_id)
    return {'repair_materials':materials,'workorder':dict(row),'events':[dict(r) for r in events],'reviews':review_rows, 'response':response_state(row,now),'server_time':now}


def lock_assigned(session, account, order_id, *, alarm_first=False):
    if not account.staff_id:
        raise HTTPException(403, '员工档案未激活')
    params = {'id':order_id,'staff':account.staff_id}
    if alarm_first:
        alarm_id = session.execute(text(f'SELECT w.alarm_id FROM dbo.WorkOrder w WHERE w.work_order_id=:id AND {ENGINEER_WORKORDER_SCOPE}'),params).scalar_one_or_none()
        if alarm_id is None:
            raise HTTPException(404,'工单不存在或不属于当前工程师')
        session.execute(text('SELECT alarm_id FROM dbo.Alarm WITH (UPDLOCK,HOLDLOCK) WHERE alarm_id=:id'),{'id':alarm_id}).one()
    row = session.execute(text(f'SELECT w.* FROM dbo.WorkOrder w WITH (UPDLOCK,HOLDLOCK) WHERE w.work_order_id=:id AND {ENGINEER_WORKORDER_SCOPE}'), params).mappings().one_or_none()
    if row is None:
        raise HTTPException(404,'工单不存在或不属于当前工程师')
    return row


@router.post('/workorders/{work_order_id}/arrival')
def arrival(work_order_id:int, account=Depends(require_permission('WORKORDER_UPDATE','ASSIGNED',roles=('R02',))), session=Depends(get_session)):
    row = lock_assigned(session, account, work_order_id)
    if row['arrival_at'] is not None:
        return {'work_order_id':str(work_order_id),'status':row['status'],'is_idempotent':True}
    if row['status'] != 'PENDING_ARRIVAL' or row['accepted_at'] is None:
        raise HTTPException(409,'请先接单，当前状态不能登记到场')
    session.execute(text("UPDATE dbo.WorkOrder SET arrival_at=SYSDATETIME(),status='PROCESSING',updated_at=SYSDATETIME() WHERE work_order_id=:id"),{'id':work_order_id})
    log_operation(session,'C','WorkOrder',work_order_id,'ARRIVAL',actor_account_id=account.account_id)
    session.commit()
    return {'work_order_id':str(work_order_id),'status':'PROCESSING','is_idempotent':False}


class RepairRequest(BaseModel):
    result:str = Field(min_length=1,max_length=1000)
    parts_replaced:str = Field(default='',max_length=300)

    @field_validator('result','parts_replaced')
    @classmethod
    def strip_text(cls, value):
        value = value.strip()
        return value

    @field_validator('result')
    @classmethod
    def nonblank(cls, value):
        if not value:
            raise ValueError('维修结果不能为空')
        return value


def apply_repair(work_order_id:int, body:RepairRequest, account, session):
    row = lock_assigned(session, account, work_order_id, alarm_first=True)
    if row['repaired_at'] is not None:
        if row['result'] == body.result and (row['parts_replaced'] or '') == body.parts_replaced:
            return {'work_order_id':str(work_order_id),'status':row['status'],'is_idempotent':True}
        raise HTTPException(409,'维修结果已提交，不能覆盖；请联系复核人员处理')
    if row['status'] != 'PROCESSING' or row['arrival_at'] is None:
        raise HTTPException(409,'请先登记到场，当前状态不能提交维修结果')
    alarm_status = session.execute(text('SELECT status FROM dbo.Alarm WHERE alarm_id=:id'),{'id':row['alarm_id']}).scalar_one()
    if alarm_status != 'PROCESSING':
        raise HTTPException(409,'关联告警状态已变化，请刷新后联系运营人员核对')
    session.execute(text("UPDATE dbo.WorkOrder SET repaired_at=SYSDATETIME(),result=:result,parts_replaced=:parts,status='PENDING_REVIEW',updated_at=SYSDATETIME() WHERE work_order_id=:id"),{'id':work_order_id,'result':body.result,'parts':body.parts_replaced or None})
    session.execute(text("UPDATE dbo.Alarm SET status='PENDING_REVIEW',updated_at=SYSDATETIME() WHERE alarm_id=:id"),{'id':row['alarm_id']})
    log_operation(session,'C','WorkOrder',work_order_id,'REPAIR_SUBMIT',actor_account_id=account.account_id,after_data=json.dumps({'result':body.result,'parts_replaced':body.parts_replaced},ensure_ascii=False))
    session.commit()
    return {'work_order_id':str(work_order_id),'status':'PENDING_REVIEW','is_idempotent':False}


@router.post('/workorders/{work_order_id}/repair')
def repair(work_order_id:int, body:RepairRequest, account=Depends(require_permission('WORKORDER_UPDATE','ASSIGNED',roles=('R02',))), session=Depends(get_session)):
    from evplatform.web import repair_materials
    row=lock_assigned(session,account,work_order_id,alarm_first=True)
    if row['repaired_at'] is None and (repair_materials.enabled(session) or repair_materials.current(session,work_order_id)):
        raise HTTPException(409,'请使用结构化维修材料表单提交或补正')
    if body.parts_replaced and repair_materials.enabled(session) and account.scope_for('PARTS_REPLACEMENT_RECORD')!='ASSIGNED':
        raise HTTPException(403,'缺少备件更换记录权限')
    return apply_repair(work_order_id,body,account,session)
