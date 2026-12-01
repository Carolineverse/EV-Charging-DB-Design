"""Response reminders and opt-in escalation; caller owns the transaction."""
import hashlib
import json
from datetime import timedelta
from fastapi import HTTPException
from sqlalchemy import text
from evplatform.services import log_operation
from evplatform.workorder_timing import response_state
from evplatform.web.reassignment_routes import lookup


def clock(session):
    return session.execute(text('SELECT SYSDATETIME()')).scalar_one()


def event_key(order,kind,phase):
    cycle=f"{order['work_order_id']}:{order['assigned_at'].isoformat()}:{order['engineer_staff_id']}"
    return f'{kind}_{phase}_'+hashlib.sha256(cycle.encode()).hexdigest()[:16]


def notify(session,order,recipient,event,content,now):
    session.execute(text('''INSERT dbo.NotificationLog(business_type,business_id,recipient_account_id,event_code,content,delivery_status,sent_at)
        SELECT 'WORKORDER',:id,:recipient,:event,:content,'SENT',:now WHERE NOT EXISTS(
        SELECT 1 FROM dbo.NotificationLog WITH (UPDLOCK,HOLDLOCK) WHERE business_type='WORKORDER'
        AND business_id=:id AND recipient_account_id=:recipient AND event_code=:event)'''),
        {'id':order['work_order_id'],'recipient':recipient,'event':event,'content':content,'now':now})


def urge(session,order_id,account,body):
    order=lookup(session,order_id,True)
    now=clock(session)
    if order['engineer_staff_id']!=body.engineer_staff_id or order['assigned_at']!=body.assigned_at:
        raise HTTPException(409,'工单负责人或派单轮次已变化，请刷新')
    state=response_state(order,now)
    if state['phase']!=body.phase:raise HTTPException(409,'工单处理阶段已变化，请刷新')
    if state['state']=='UNKNOWN':raise HTTPException(409,'缺少该阶段截止时间，请核对历史记录')
    if state['state']!='OVERDUE':raise HTTPException(409,'尚未超过该阶段截止时间')
    prefix='accept' if body.phase=='ACCEPT' else 'arrival'
    if order[prefix+'_urged_at'] is not None:
        return {'work_order_id':str(order_id),'is_idempotent':True}
    recipient=session.execute(text('''SELECT a.account_id FROM dbo.StaffProfile f JOIN dbo.SysAccount a ON a.account_id=f.account_id
        WHERE f.staff_id=:staff AND f.employment_status='ACTIVE' AND a.status=1'''),{'staff':order['engineer_staff_id']}).scalar_one_or_none()
    if recipient is None:raise HTTPException(409,'负责人账号不可用，请先核对或转派')
    grace=order['accept_urge_deadline']
    if body.phase=='ACCEPT':
        minutes=session.execute(text('SELECT accept_urge_grace_minutes FROM dbo.AlarmLevelPolicy WHERE alarm_level=:level'),{'level':order['alarm_level']}).scalar_one()
        grace=grace or order['accept_deadline']+timedelta(minutes=minutes)
        session.execute(text('UPDATE dbo.WorkOrder SET accept_urged_at=:now,accept_urge_deadline=:grace,updated_at=:now WHERE work_order_id=:id'),{'id':order_id,'now':now,'grace':grace})
    else:
        # Do not invent or overwrite an arrival grace period.
        session.execute(text('UPDATE dbo.WorkOrder SET arrival_urged_at=:now,updated_at=:now WHERE work_order_id=:id'),{'id':order_id,'now':now})
    event=event_key(order,'URGE',body.phase)
    label='接单' if body.phase=='ACCEPT' else '到场'
    notify(session,order,recipient,event,f'工单 {order_id} 已超过{label}截止，请及时处理；原截止时间保持不变。',now)
    log_operation(session,'C','WorkOrder',order_id,'URGE_'+body.phase,actor_account_id=account.account_id,
        after_data=json.dumps({'request_id':str(body.request_id),'event':event,'deadline':state['deadline'],'grace_deadline':grace if body.phase=='ACCEPT' else order['arrival_urge_deadline']},default=str))
    return {'work_order_id':str(order_id),'is_idempotent':False}


def escalate(session,order_id,now=None):
    order=lookup(session,order_id,True);now=now or clock(session)
    state=response_state(order,now)
    if state['state']!='OVERDUE':return False
    threshold=state['deadline']
    if state['phase']=='ACCEPT':
        minutes=session.execute(text('SELECT accept_urge_grace_minutes FROM dbo.AlarmLevelPolicy WHERE alarm_level=:level'),{'level':order['alarm_level']}).scalar_one()
        threshold=order['accept_urge_deadline'] or threshold+timedelta(minutes=minutes)
    if now<threshold:return False
    event=event_key(order,'ESC',state['phase'])
    prior=session.execute(text("SELECT TOP(1) log_id FROM dbo.OperationLog WHERE object_type='WorkOrder' AND object_id=:id AND action_code=:action AND JSON_VALUE(after_data,'$.event')=:event"),{'id':str(order_id),'action':'ESCALATE_'+state['phase'],'event':event}).first()
    if prior:return False
    recipient=session.execute(text('''SELECT a.account_id FROM dbo.ChargingStation s JOIN dbo.SysAccount a ON a.account_id=s.workorder_notice_account_id
        WHERE s.station_id=:station AND a.status=1'''),{'station':order['station_id']}).scalar_one_or_none()
    if recipient is None:raise RuntimeError('场站工单通知负责人未配置或账号不可用')
    notify(session,order,recipient,event,f"工单 {order_id} {'接单' if state['phase']=='ACCEPT' else '到场'}超时未响应，已升级至负责人跟进。请核对人员和现场情况。",now)
    log_operation(session,'C','WorkOrder',order_id,'ESCALATE_'+state['phase'],actor_type='SYSTEM',
        after_data=json.dumps({'event':event,'deadline':state['deadline'],'threshold':threshold,'recipient_account_id':recipient},default=str))
    if state['phase']=='ACCEPT':
        session.execute(text('UPDATE dbo.WorkOrder SET accept_timeout_processed_at=:now WHERE work_order_id=:id'),{'id':order_id,'now':now})
    # This records response escalation, not a new device fault severity.
    session.flush()
    return True
