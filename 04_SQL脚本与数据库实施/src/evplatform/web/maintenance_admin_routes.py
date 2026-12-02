"""R01 dispatch and independent review; caller owns the transaction."""
import json
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from typing import Literal
from uuid import UUID
from sqlalchemy import text
from evplatform.services import log_operation
from evplatform.stations import update_device_status
from evplatform.web.dependencies import get_session, require_permission

router=APIRouter()
ADMIN_DISPATCH=require_permission('WORKORDER_DISPATCH','ALL',roles=('R01',))
ADMIN_REVIEW=require_permission('WORKORDER_REVIEW','ALL',roles=('R01',))
ELIGIBLE="""f.employment_status='ACTIVE' AND EXISTS(
    SELECT 1 FROM dbo.EngineerDutySchedule d WITH (HOLDLOCK) WHERE d.staff_id=f.staff_id AND d.duty_status='ACTIVE'
    AND d.accepting_status='ACCEPTING' AND d.duty_start<=SYSDATETIME() AND d.duty_end>SYSDATETIME())
    AND EXISTS(SELECT 1 FROM dbo.StaffStationAssignment g WITH (HOLDLOCK) WHERE g.staff_id=f.staff_id AND g.station_id=:station
    AND g.effective_from<=SYSDATETIME() AND (g.effective_to IS NULL OR g.effective_to>SYSDATETIME()))
    AND EXISTS(SELECT 1 FROM dbo.SysAccount x JOIN dbo.SysRole r ON r.role_id=x.role_id
    WHERE x.account_id=f.account_id AND x.status=1 AND r.role_code='R02' AND r.status=1)"""


def alarm_info(session, alarm_id, lock=False):
    hint='WITH (UPDLOCK,HOLDLOCK)' if lock else ''
    row=session.execute(text(f'''SELECT a.*,p.station_id FROM dbo.Alarm a {hint}
        JOIN dbo.ChargingPile p ON p.pile_id=a.pile_id WHERE a.alarm_id=:id'''),{'id':alarm_id}).mappings().one_or_none()
    if row is None: raise HTTPException(404,'告警不存在')
    return row


@router.get('/alarms/{alarm_id}/dispatch-candidates')
def candidates(alarm_id:int,account=Depends(ADMIN_DISPATCH),session=Depends(get_session)):
    alarm=alarm_info(session,alarm_id)
    rows=session.execute(text(f'SELECT f.staff_id,f.staff_name FROM dbo.StaffProfile f WHERE {ELIGIBLE} ORDER BY f.staff_id'),{'station':alarm['station_id']}).mappings().all()
    return {'items':[dict(r) for r in rows]}


class DispatchRequest(BaseModel):
    engineer_staff_id:str=Field(min_length=1,max_length=20)


@router.post('/alarms/{alarm_id}/dispatch')
def dispatch(alarm_id:int,body:DispatchRequest,account=Depends(ADMIN_DISPATCH),session=Depends(get_session)):
    if not account.staff_id: raise HTTPException(403,'管理员员工档案未激活')
    alarm=alarm_info(session,alarm_id,True)
    previous=session.execute(text("""SELECT TOP(1) work_order_id,engineer_staff_id FROM dbo.WorkOrder WITH (UPDLOCK,HOLDLOCK)
        WHERE alarm_id=:id AND status IN ('PENDING_ACCEPT','PENDING_ARRIVAL','PROCESSING','PENDING_REVIEW')"""),{'id':alarm_id}).mappings().one_or_none()
    if previous:
        if previous['engineer_staff_id']!=body.engineer_staff_id: raise HTTPException(409,'已有在办工单，请使用转派流程')
        return {'work_order_id':str(previous['work_order_id']),'is_idempotent':True}
    if alarm['status'] not in ('PENDING','PENDING_VERIFY'): raise HTTPException(409,'当前告警状态不能首次派单')
    eligible=session.execute(text(f'SELECT f.staff_id FROM dbo.StaffProfile f WITH (HOLDLOCK) WHERE f.staff_id=:staff AND {ELIGIBLE}'),{'station':alarm['station_id'],'staff':body.engineer_staff_id}).first()
    if eligible is None: raise HTTPException(409,'工程师须在岗、可接单且有该场站有效分配')
    session.execute(text('EXEC dbo.usp_DispatchWorkOrder @alarm_id=:alarm,@engineer_staff_id=:staff,@dispatcher_account_id=:actor'),{'alarm':alarm_id,'staff':body.engineer_staff_id,'actor':account.account_id})
    order_id=session.execute(text("SELECT TOP(1) work_order_id FROM dbo.WorkOrder WHERE alarm_id=:id ORDER BY work_order_id DESC"),{'id':alarm_id}).scalar_one()
    session.commit()
    return {'work_order_id':str(order_id),'is_idempotent':False}


class ReviewRequest(BaseModel):
    request_id:UUID
    submission_hash:str|None=Field(default=None,pattern=r'^[a-f0-9]{64}$')
    decision:Literal['APPROVED','RETURNED']
    review_evidence:str=Field(min_length=1,max_length=1000)
    device_recovery_evidence:str=Field(default='',max_length=1000)
    @field_validator('review_evidence','device_recovery_evidence')
    @classmethod
    def trim(cls,v):return v.strip()


def recover_if_safe(session,alarm):
    # Device rows were locked before alarm/workorder, matching the charging lock order.
    parent=session.execute(text('SELECT status FROM dbo.ChargingPile WHERE pile_id=:id'),{'id':alarm['pile_id']}).scalar_one()
    if parent in ('OFFLINE','UNKNOWN'):
        return
    targets=[alarm['gun_id']] if alarm['gun_id'] else session.execute(text('SELECT gun_id FROM dbo.ChargingGun WHERE pile_id=:id'),{'id':alarm['pile_id']}).scalars().all()
    for gun in targets:
        status=session.execute(text('SELECT status FROM dbo.ChargingGun WHERE gun_id=:id'),{'id':gun}).scalar_one()
        blockers=session.execute(text("""SELECT COUNT(*) FROM dbo.Alarm a JOIN dbo.AlarmCodeDict d ON d.alarm_code=a.alarm_code
            WHERE a.pile_id=:pile AND (a.gun_id IS NULL OR a.gun_id=:gun) AND d.blocks_new_order=1
            AND a.status NOT IN ('RECOVERED','CLOSED_UNCONFIRMED')"""),{'pile':alarm['pile_id'],'gun':gun}).scalar_one()
        active=session.execute(text("""SELECT COUNT(*) FROM dbo.ChargingOrder WHERE gun_id=:id AND
            (status IN ('CREATED','CHARGING') OR (status='ABNORMAL' AND device_released_at IS NULL))"""),{'id':gun}).scalar_one()
        if status=='FAULT' and not blockers and not active:
            update_device_status(session,gun_id=gun,new_status='IDLE',change_source='REPAIR_REVIEW',change_reason='独立复核通过并有恢复核验依据')
    pile=session.execute(text('SELECT status FROM dbo.ChargingPile WHERE pile_id=:id'),{'id':alarm['pile_id']}).scalar_one()
    statuses=session.execute(text('SELECT status FROM dbo.ChargingGun WHERE pile_id=:id'),{'id':alarm['pile_id']}).scalars().all()
    blockers=session.execute(text("""SELECT COUNT(*) FROM dbo.Alarm a JOIN dbo.AlarmCodeDict d ON d.alarm_code=a.alarm_code
        WHERE a.pile_id=:id AND d.blocks_new_order=1 AND a.status NOT IN ('RECOVERED','CLOSED_UNCONFIRMED')"""),{'id':alarm['pile_id']}).scalar_one()
    active=session.execute(text("""SELECT COUNT(*) FROM dbo.ChargingOrder o JOIN dbo.ChargingGun g ON g.gun_id=o.gun_id WHERE g.pile_id=:id
        AND (o.status IN ('CREATED','CHARGING') OR (o.status='ABNORMAL' AND o.device_released_at IS NULL))"""),{'id':alarm['pile_id']}).scalar_one()
    if pile=='FAULT' and not blockers and not active and statuses and all(s=='IDLE' for s in statuses):
        update_device_status(session,pile_id=alarm['pile_id'],new_status='IDLE',change_source='REPAIR_REVIEW',change_reason='复核后确认全部枪位正常且无阻断告警或占用')


@router.post('/workorders/{order_id}/review')
def review(order_id:int,body:ReviewRequest,account=Depends(ADMIN_REVIEW),session=Depends(get_session)):
    if not body.review_evidence: raise HTTPException(422,'请填写复核依据')
    if body.decision=='APPROVED' and not body.device_recovery_evidence: raise HTTPException(422,'通过复核须填写设备恢复核验依据')
    info=session.execute(text('SELECT a.* FROM dbo.WorkOrder w JOIN dbo.Alarm a ON a.alarm_id=w.alarm_id WHERE w.work_order_id=:id'),{'id':order_id}).mappings().one_or_none()
    if info is None: raise HTTPException(404,'工单不存在')
    # Serialize device recovery against charging and other recovery actions.
    session.execute(text('SELECT gun_id FROM dbo.ChargingGun WITH (UPDLOCK,HOLDLOCK) WHERE pile_id=:id ORDER BY gun_id'),{'id':info['pile_id']}).all()
    session.execute(text('SELECT pile_id FROM dbo.ChargingPile WITH (UPDLOCK,HOLDLOCK) WHERE pile_id=:id'),{'id':info['pile_id']}).one()
    alarm=alarm_info(session,info['alarm_id'],True)
    order=session.execute(text('SELECT * FROM dbo.WorkOrder WITH (UPDLOCK,HOLDLOCK) WHERE work_order_id=:id'),{'id':order_id}).mappings().one()
    prior=session.execute(text('SELECT * FROM dbo.WorkOrderReview WITH (UPDLOCK,HOLDLOCK) WHERE request_id=:id'),{'id':str(body.request_id)}).mappings().one_or_none()
    if prior:
        if (prior['work_order_id'],prior['reviewer_account_id'],prior['decision'],prior['review_evidence'],prior['device_recovery_evidence'] or '')!=(order_id,account.account_id,body.decision,body.review_evidence,body.device_recovery_evidence):
            raise HTTPException(409,'复核请求编号已用于不同内容')
        if body.submission_hash:
            proof=session.execute(text("SELECT after_data FROM dbo.OperationLog WHERE object_type='WorkOrder' AND object_id=:id AND action_code=:action AND JSON_VALUE(after_data,'$.request_id')=:request"),{'id':str(order_id),'action':'REVIEW_'+body.decision,'request':str(body.request_id)}).scalar_one_or_none()
            if not proof or json.loads(proof).get('submission_hash')!=body.submission_hash:raise HTTPException(409,'复核请求编号对应的维修材料不同')
        return {'work_order_id':str(order_id),'status':order['status'],'is_idempotent':True}
    if order['status']!='PENDING_REVIEW' or alarm['status']!='PENDING_REVIEW' or order['repaired_at'] is None:
        raise HTTPException(409,'工单及告警须处于待复核且具有维修提交记录')
    from evplatform.web.repair_materials import verify_review
    verify_review(session,order,body.submission_hash)
    actor=session.execute(text("SELECT TOP(1) actor_account_id FROM dbo.OperationLog WHERE object_type='WorkOrder' AND object_id=:id AND action_code='REPAIR_SUBMIT' ORDER BY log_id DESC"),{'id':str(order_id)}).scalar_one_or_none()
    if actor is None: raise HTTPException(409,'缺少可核验的维修提交人，需先核对历史记录')
    if actor==account.account_id: raise HTTPException(409,'维修提交人不能复核自己的工单')
    session.execute(text('''INSERT dbo.WorkOrderReview(work_order_id,request_id,reviewer_account_id,decision,review_evidence,device_recovery_evidence)
        VALUES(:order,:request,:actor,:decision,:evidence,:device)'''),{'order':order_id,'request':str(body.request_id),'actor':account.account_id,'decision':body.decision,'evidence':body.review_evidence,'device':body.device_recovery_evidence or None})
    if body.decision=='RETURNED':
        session.execute(text("UPDATE dbo.WorkOrder SET status='PROCESSING',repaired_at=NULL,updated_at=SYSDATETIME() WHERE work_order_id=:id"),{'id':order_id})
        session.execute(text("UPDATE dbo.Alarm SET status='PROCESSING',updated_at=SYSDATETIME() WHERE alarm_id=:id"),{'id':alarm['alarm_id']})
        state='PROCESSING'
    else:
        session.execute(text("UPDATE dbo.WorkOrder SET status='COMPLETED',updated_at=SYSDATETIME() WHERE work_order_id=:id"),{'id':order_id})
        session.execute(text("UPDATE dbo.Alarm SET status='RECOVERED',recovered_at=SYSDATETIME(),updated_at=SYSDATETIME() WHERE alarm_id=:id"),{'id':alarm['alarm_id']})
        recover_if_safe(session,alarm)
        state='COMPLETED'
    log_operation(session,'C','WorkOrder',order_id,'REVIEW_'+body.decision,actor_account_id=account.account_id,after_data=json.dumps({'request_id':str(body.request_id),'submission_hash':body.submission_hash,'review_evidence':body.review_evidence,'device_recovery_evidence':body.device_recovery_evidence},ensure_ascii=False))
    session.commit()
    return {'work_order_id':str(order_id),'status':state,'is_idempotent':False}
