"""Approved reassignment before arrival, preserving the original facts in audit."""
import json
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session, require_permission
from evplatform.web.maintenance_admin_routes import ELIGIBLE
router=APIRouter()
REASSIGN=require_permission('WORKORDER_REASSIGN','ALL',roles=('R01',))


class ReassignRequest(BaseModel):
    request_id:UUID
    engineer_staff_id:str=Field(min_length=1,max_length=20)
    expected_engineer_staff_id:str=Field(min_length=1,max_length=20)
    reason:str=Field(min_length=1,max_length=500)
    @field_validator('reason')
    @classmethod
    def nonblank(cls,value):
        value=value.strip()
        if not value:raise ValueError('请填写转派原因')
        return value


def lookup(session,key,lock=False):
    info=session.execute(text('''SELECT w.alarm_id FROM dbo.WorkOrder w WHERE w.work_order_id=:id'''),{'id':key}).scalar_one_or_none()
    if info is None:raise HTTPException(404,'工单不存在')
    hint='WITH (UPDLOCK,HOLDLOCK)' if lock else ''
    alarm=session.execute(text(f'SELECT alarm_id FROM dbo.Alarm {hint} WHERE alarm_id=:id'),{'id':info}).first()
    row=session.execute(text(f'''SELECT w.*,p.station_id,a.alarm_level,a.status alarm_status
        FROM dbo.WorkOrder w {hint} JOIN dbo.Alarm a ON a.alarm_id=w.alarm_id
        JOIN dbo.ChargingPile p ON p.pile_id=a.pile_id WHERE w.work_order_id=:id'''),{'id':key}).mappings().one()
    return row


def before_arrival(order):
    if order['status'] not in ('PENDING_ACCEPT','PENDING_ARRIVAL') or order['arrival_at'] is not None or order['repaired_at'] is not None:
        raise HTTPException(409,'仅未到场的待接单、待到场工单可转派；现场维修须先安排交接')
    if order['alarm_status']!='PROCESSING':raise HTTPException(409,'告警状态与工单不一致，请先核对')


@router.get('/workorders/{order_id}/reassign-candidates')
def candidates(order_id:int,account=Depends(REASSIGN),session=Depends(get_session)):
    order=lookup(session,order_id);before_arrival(order)
    rows=session.execute(text(f'''SELECT f.staff_id,f.staff_name FROM dbo.StaffProfile f
        WHERE f.staff_id<>:old AND {ELIGIBLE} ORDER BY f.staff_id'''),{'old':order['engineer_staff_id'],'station':order['station_id']}).mappings().all()
    return {'items':[dict(r) for r in rows]}


@router.post('/workorders/{order_id}/reassign')
def reassign(order_id:int,body:ReassignRequest,account=Depends(REASSIGN),session=Depends(get_session)):
    if not account.staff_id:raise HTTPException(403,'管理员员工档案未激活')
    acquired=session.execute(text("DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=:key,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=5000; SELECT @r;"),{'key':f'workorder-reassign:{account.account_id}:{body.request_id}'}).scalar_one()
    if acquired<0:raise HTTPException(409,'相同转派请求正在处理，请稍后刷新')
    order=lookup(session,order_id,True)
    prior=session.execute(text("""SELECT object_id,after_data FROM dbo.OperationLog WHERE action_code='REASSIGN'
        AND object_type='WorkOrder' AND actor_account_id=:actor AND JSON_VALUE(after_data,'$.request_id')=:request"""),{'actor':account.account_id,'request':str(body.request_id)}).mappings().first()
    if prior:
        facts=json.loads(prior['after_data'])
        if prior['object_id']!=str(order_id) or (facts['engineer_staff_id'],facts['expected_engineer_staff_id'],facts['reason'])!=(body.engineer_staff_id,body.expected_engineer_staff_id,body.reason):
            raise HTTPException(409,'该请求编号已用于其他转派内容')
        return {'work_order_id':str(order_id),'status':order['status'],'is_idempotent':True}
    before_arrival(order)
    if order['engineer_staff_id']!=body.expected_engineer_staff_id:raise HTTPException(409,'负责人已变化，请刷新后重新确认')
    if order['engineer_staff_id']==body.engineer_staff_id:raise HTTPException(409,'目标工程师与当前负责人相同')
    eligible=session.execute(text(f'SELECT f.staff_id FROM dbo.StaffProfile f WITH (HOLDLOCK) WHERE f.staff_id=:staff AND {ELIGIBLE}'),{'staff':body.engineer_staff_id,'station':order['station_id']}).first()
    if eligible is None:raise HTTPException(409,'目标工程师须在岗、可接单且有该场站有效分配')
    minutes=session.execute(text('SELECT accept_timeout_minutes FROM dbo.AlarmLevelPolicy WITH (HOLDLOCK) WHERE alarm_level=:level'),{'level':order['alarm_level']}).scalar_one()
    now=session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    before={k:v for k,v in order.items() if k not in ('station_id','alarm_level','alarm_status')}
    session.execute(text("""UPDATE dbo.WorkOrder SET engineer_staff_id=:staff,dispatcher_staff_id=:dispatcher,
        assigned_at=:now,accept_deadline=DATEADD(minute,:minutes,:now),status='PENDING_ACCEPT',
        accepted_at=NULL,accept_urged_at=NULL,accept_urge_deadline=NULL,arrival_at=NULL,arrival_deadline=NULL,
        arrival_urged_at=NULL,arrival_urge_deadline=NULL,accept_timeout_processed_at=NULL,updated_at=:now
        WHERE work_order_id=:id"""),{'id':order_id,'staff':body.engineer_staff_id,'dispatcher':account.staff_id,'now':now,'minutes':minutes})
    log_operation(session,'C','WorkOrder',order_id,'REASSIGN',actor_account_id=account.account_id,
        after_data=json.dumps({'request_id':str(body.request_id),'engineer_staff_id':body.engineer_staff_id,
        'expected_engineer_staff_id':body.expected_engineer_staff_id,'reason':body.reason,'before':before,'assigned_at':now},default=str,ensure_ascii=False))
    session.commit()
    return {'work_order_id':str(order_id),'status':'PENDING_ACCEPT','is_idempotent':False}
