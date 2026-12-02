"""Routine inspection evidence; submitting a check never repairs a device."""
import json
import os
from uuid import UUID
from pydantic import BaseModel,ConfigDict,Field
from fastapi import APIRouter,Depends,HTTPException,Query
from sqlalchemy import text
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session
from evplatform.web.service_access import staff_permission,values
from evplatform.web.inspection_contracts import InspectionSubmission,validate_occurrence
from evplatform.web.settlement_generation_routes import lock
from evplatform.web.settlement_supplement_routes import writing
from evplatform.web.feedback_routes import alarm_recovery_evidence,digest

router=APIRouter()
ENGINEER=staff_permission('INSPECTION_RECORD','ASSIGNED','R02')
SCOPE='''EXISTS(SELECT 1 FROM dbo.StaffStationAssignment g WITH(HOLDLOCK)
 WHERE g.staff_id=:staff AND g.station_id=p.station_id AND g.effective_from<=SYSDATETIME()
 AND (g.effective_to IS NULL OR g.effective_to>SYSDATETIME()))'''


def storage(s):
    return s.execute(text("SELECT CASE WHEN OBJECT_ID('dbo.DeviceInspectionEvidence','U') IS NOT NULL AND OBJECT_ID('dbo.DeviceInspectionAlarm','U') IS NOT NULL THEN 1 ELSE 0 END")).scalar_one()==1


def enabled(s):
    return os.getenv('EV_INSPECTIONS_ENABLED')=='1' and storage(s) and s.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'


@router.get('/engineer/inspections/options')
def options(account=Depends(ENGINEER),session=Depends(get_session)):
    rows=session.execute(text('''SELECT p.pile_id,s.station_name,g.gun_id FROM dbo.ChargingPile p
        JOIN dbo.ChargingStation s ON s.station_id=p.station_id LEFT JOIN dbo.ChargingGun g ON g.pile_id=p.pile_id
        WHERE '''+SCOPE+' ORDER BY s.station_name,p.pile_id,g.gun_id'),{'staff':account.staff_id}).mappings().all()
    return {'items':[dict(r) for r in rows],'server_time':session.execute(text('SELECT SYSDATETIME()')).scalar_one(),'write_enabled':enabled(session)}


@router.get('/engineer/inspections')
def listing(page:int=Query(1,ge=1,le=1000000),account=Depends(ENGINEER),session=Depends(get_session)):
    if not storage(session):return {'items':[],'total':0,'page':page,'storage_ready':False}
    source='''FROM dbo.DeviceInspectionEvidence e JOIN dbo.DeviceAssetCase c ON c.asset_case_id=e.asset_case_id
        JOIN dbo.ChargingPile p ON p.pile_id=c.pile_id JOIN dbo.ChargingStation s ON s.station_id=p.station_id
        WHERE c.case_type='INSPECTION' AND c.submitted_by=:actor AND '''+SCOPE
    args={'staff':account.staff_id,'actor':account.account_id,'offset':(page-1)*20}
    count=session.execute(text('SELECT COUNT(*) '+source),args).scalar_one()
    rows=session.execute(text('''SELECT c.asset_case_id,c.pile_id,c.gun_id,s.station_name,c.submitted_at,c.details,
        e.inspected_at,e.inspection_result,e.reason,
        CASE WHEN EXISTS(SELECT 1 FROM dbo.OperationLog l WHERE l.object_type='Inspection'
            AND l.object_id=CONVERT(varchar(30),c.asset_case_id) AND l.action_code='INSPECTION_CLOSE') THEN 1 ELSE 0 END has_closure,
        (SELECT COUNT(*) FROM dbo.DeviceInspectionAlarm a WHERE a.asset_case_id=c.asset_case_id) linked_alarms '''+
        source+' ORDER BY c.submitted_at DESC,c.asset_case_id DESC OFFSET :offset ROWS FETCH NEXT 20 ROWS ONLY'),args).mappings().all()
    return {'items':[values(r) for r in rows],'total':count,'page':page,'storage_ready':True}


class Submission(InspectionSubmission):
    request_id:UUID


@router.post('/engineer/inspections')
def submit(body:Submission,account=Depends(ENGINEER),session=Depends(get_session)):
    if not enabled(session):raise HTTPException(503,'巡检提交尚未启用')
    with writing(session):
        lock(session,'inspection-request:'+str(body.request_id))
        session.execute(text('SELECT pile_id FROM dbo.ChargingPile WITH(UPDLOCK,HOLDLOCK) WHERE pile_id=:pile'),{'pile':body.pile_id}).one_or_none()
        pile=session.execute(text('SELECT p.pile_id FROM dbo.ChargingPile p WHERE p.pile_id=:pile AND '+SCOPE),{'pile':body.pile_id,'staff':account.staff_id}).scalar_one_or_none()
        if pile is None:raise HTTPException(404,'设备不存在或不在本人负责场站')
        if body.gun_id and not session.execute(text('SELECT gun_id FROM dbo.ChargingGun WITH(HOLDLOCK) WHERE gun_id=:gun AND pile_id=:pile'),{'gun':body.gun_id,'pile':body.pile_id}).first():
            raise HTTPException(409,'充电枪不属于所选充电桩')
        prior=session.execute(text('''SELECT c.asset_case_id,c.submitted_by,l.after_data FROM dbo.DeviceInspectionEvidence e
            JOIN dbo.DeviceAssetCase c ON c.asset_case_id=e.asset_case_id LEFT JOIN dbo.OperationLog l
            ON l.object_type='Inspection' AND l.object_id=CONVERT(varchar(30),c.asset_case_id) AND l.action_code='INSPECTION_SUBMIT'
            WHERE e.request_id=:request'''),{'request':str(body.request_id)}).mappings().one_or_none()
        if prior:
            if prior['submitted_by']!=account.account_id or not prior['after_data'] or json.loads(prior['after_data'])!=body.model_dump(mode='json'):
                raise HTTPException(409,'请求编号已用于其他提交')
            return {'asset_case_id':str(prior['asset_case_id']),'is_idempotent':True}
        now=session.execute(text('SELECT SYSDATETIME()')).scalar_one()
        try:validate_occurrence(body.inspected_at,now)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc
        key=session.execute(text('''INSERT dbo.DeviceAssetCase(pile_id,gun_id,case_type,submitted_by,submitted_at,details,status)
            OUTPUT inserted.asset_case_id VALUES(:pile,:gun,'INSPECTION',:actor,SYSDATETIME(),:details,:status)'''),
            {'pile':body.pile_id,'gun':body.gun_id,'actor':account.account_id,'details':body.evidence,
                'status':'SUBMITTED' if body.result=='INCOMPLETE' else 'COMPLETED'}).scalar_one()
        session.execute(text('''INSERT dbo.DeviceInspectionEvidence(asset_case_id,request_id,inspected_at,inspection_result,reason)
            VALUES(:key,:request,:at,:result,:reason)'''),{'key':key,'request':str(body.request_id),'at':body.inspected_at,'result':body.result,'reason':body.reason})
        log_operation(session,'C','Inspection',key,'INSPECTION_SUBMIT',actor_account_id=account.account_id,
            after_data=json.dumps(body.model_dump(mode='json'),ensure_ascii=False))
        session.commit()
        return {'asset_case_id':str(key),'is_idempotent':False}


def closure_record(session,key):
    event=session.execute(text("""SELECT TOP(1) actor_account_id,occurred_at,after_data FROM dbo.OperationLog WITH(HOLDLOCK)
        WHERE object_type='Inspection' AND object_id=:id AND action_code='INSPECTION_CLOSE' ORDER BY log_id"""),{'id':str(key)}).mappings().one_or_none()
    return dict(event) if event else None


def followup_context(session,key,account):
    row=own_case(session,key,account)
    links=session.execute(text('SELECT * FROM dbo.DeviceInspectionAlarm WITH(HOLDLOCK) WHERE asset_case_id=:id ORDER BY alarm_id'),{'id':key}).mappings().all()
    now=session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    issues=[] if links else ['尚未关联告警，请先核实对应故障']
    facts=[];items=[]
    for link in links:
        alarm=session.execute(text('''SELECT a.*,p.station_id FROM dbo.Alarm a WITH(HOLDLOCK)
            JOIN dbo.ChargingPile p ON p.pile_id=a.pile_id WHERE a.alarm_id=:id'''),{'id':link['alarm_id']}).mappings().one()
        if alarm['pile_id']!=row['pile_id'] or row['gun_id'] and alarm['gun_id']!=row['gun_id']:
            issues.append('关联告警设备与巡检不一致');continue
        issue,work,verification=alarm_recovery_evidence(session,alarm,now)
        active=session.execute(text("SELECT COUNT(*) FROM dbo.WorkOrder WITH(HOLDLOCK) WHERE alarm_id=:id AND status IN ('PENDING_ACCEPT','PENDING_ARRIVAL','PROCESSING','PENDING_REVIEW')"),{'id':alarm['alarm_id']}).scalar_one()
        if active:issue='关联告警仍有在办维修工单'
        if issue:issues.append('告警 #'+str(alarm['alarm_id'])+'：'+issue)
        items.append({'alarm_id':str(alarm['alarm_id']),'status':alarm['status'],'problem':issue})
        facts.append({'link':dict(link),'alarm':dict(alarm),'work':dict(work) if work else None,'verification':dict(verification) if verification else None})
    current_hash=digest({'inspection':dict(row),'evidence':facts})
    closed=closure_record(session,key)
    conclusion=None
    if closed:
        data=json.loads(closed['after_data'])
        conclusion={'closed_at':closed['occurred_at'],'evidence':data['evidence'],'source_changed':data['review_hash']!=current_hash}
    return {'inspection_id':str(key),'alarms':items,'issues':issues,'review_hash':current_hash,
        'closure':conclusion,'can_close':enabled(session) and not issues and closed is None}


@router.get('/engineer/inspections/{key}/followup')
def followup(key:int,account=Depends(ENGINEER),session=Depends(get_session)):
    return followup_context(session,key,account)


class ClosureRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    request_id:UUID
    review_hash:str=Field(pattern=r'^[a-f0-9]{64}$')
    evidence:str=Field(min_length=1,max_length=500)


@router.post('/engineer/inspections/{key}/close')
def close_followup(key:int,body:ClosureRequest,account=Depends(ENGINEER),session=Depends(get_session)):
    if not enabled(session):raise HTTPException(503,'巡检跟进尚未启用')
    with writing(session):
        lock(session,'inspection-request:'+str(body.request_id));lock(session,'inspection-case:'+str(key))
        own_case(session,key,account)
        old=closure_record(session,key)
        if old:
            if old['actor_account_id']==account.account_id and json.loads(old['after_data'])==body.model_dump(mode='json'):
                return {'asset_case_id':str(key),'is_idempotent':True}
            raise HTTPException(409,'已保存结案记录，不能覆盖')
        reused=session.execute(text("SELECT 1 FROM dbo.OperationLog WHERE action_code='INSPECTION_CLOSE' AND JSON_VALUE(after_data,'$.request_id')=:request"),{'request':str(body.request_id)}).first()
        if reused:raise HTTPException(409,'请求编号已用于其他结案')
        context=followup_context(session,key,account)
        if context['issues']:raise HTTPException(409,'；'.join(context['issues']))
        if context['review_hash']!=body.review_hash:raise HTTPException(409,'告警或核查依据已变化，请重新核对')
        log_operation(session,'C','Inspection',key,'INSPECTION_CLOSE',actor_account_id=account.account_id,after_data=json.dumps(body.model_dump(mode='json'),ensure_ascii=False))
        session.commit()
        return {'asset_case_id':str(key),'is_idempotent':False}


def own_case(session,key,account):
    if not storage(session):raise HTTPException(503,'巡检记录尚未安装')
    row=session.execute(text('''SELECT c.*,e.inspected_at,e.inspection_result FROM dbo.DeviceAssetCase c WITH(HOLDLOCK)
        JOIN dbo.DeviceInspectionEvidence e ON e.asset_case_id=c.asset_case_id
        JOIN dbo.ChargingPile p ON p.pile_id=c.pile_id WHERE c.asset_case_id=:id AND c.submitted_by=:actor
        AND c.case_type='INSPECTION' AND '''+SCOPE),{'id':key,'actor':account.account_id,'staff':account.staff_id}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'巡检不存在或不在本人当前范围')
    if row['inspection_result']!='ABNORMAL':raise HTTPException(409,'仅异常巡检可以关联告警')
    if account.scope_for('ALARM_VIEW')!='ASSIGNED':raise HTTPException(403,'缺少对应场站的告警查看权限')
    return row


@router.get('/engineer/inspections/{key}/alarms')
def alarm_options(key:int,account=Depends(ENGINEER),session=Depends(get_session)):
    row=own_case(session,key,account)
    candidates=session.execute(text('''SELECT a.alarm_id,a.gun_id,d.alarm_name,a.alarm_description,a.occurred_at
        FROM dbo.Alarm a JOIN dbo.AlarmCodeDict d ON d.alarm_code=a.alarm_code WHERE a.pile_id=:pile
        AND (:gun IS NULL OR a.gun_id=:gun) AND a.status NOT IN ('RECOVERED','CLOSED_UNCONFIRMED')
        AND a.occurred_at<=SYSDATETIME() AND NOT EXISTS(SELECT 1 FROM dbo.DeviceInspectionAlarm x
            WHERE x.asset_case_id=:id AND x.alarm_id=a.alarm_id) ORDER BY a.occurred_at DESC,a.alarm_id DESC'''),
        {'pile':row['pile_id'],'gun':row['gun_id'],'id':key}).mappings().all()
    return {'items':[values(r) for r in candidates],'write_enabled':enabled(session)}


class AlarmLink(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    request_id:UUID
    alarm_id:int=Field(gt=0,lt=2**63)
    evidence:str=Field(min_length=1,max_length=500)


@router.post('/engineer/inspections/{key}/alarms')
def link_alarm(key:int,body:AlarmLink,account=Depends(ENGINEER),session=Depends(get_session)):
    if not enabled(session):raise HTTPException(503,'巡检关联尚未启用')
    with writing(session):
        lock(session,'inspection-request:'+str(body.request_id));lock(session,'inspection-case:'+str(key))
        row=own_case(session,key,account)
        if closure_record(session,key):raise HTTPException(409,'已结案的巡检不能追加关联，请另行记录新的异常')
        prior=session.execute(text('''SELECT asset_case_id,alarm_id,linked_by,evidence FROM dbo.DeviceInspectionAlarm
            WHERE request_id=:request'''),{'request':str(body.request_id)}).mappings().one_or_none()
        if prior:
            if prior['asset_case_id']!=key or prior['alarm_id']!=body.alarm_id or prior['linked_by']!=account.account_id or prior['evidence']!=body.evidence:
                raise HTTPException(409,'请求编号已用于其他关联')
            return {'asset_case_id':str(key),'is_idempotent':True}
        alarm=session.execute(text('SELECT * FROM dbo.Alarm WITH(HOLDLOCK) WHERE alarm_id=:id'),{'id':body.alarm_id}).mappings().one_or_none()
        now=session.execute(text('SELECT SYSDATETIME()')).scalar_one()
        if alarm is None or alarm['pile_id']!=row['pile_id'] or row['gun_id'] and alarm['gun_id']!=row['gun_id']:
            raise HTTPException(404,'告警不属于本次巡检设备')
        if alarm['status'] in ('RECOVERED','CLOSED_UNCONFIRMED') or alarm['occurred_at']>now:raise HTTPException(409,'告警已结束或时间异常，请重新核对')
        if session.execute(text('SELECT 1 FROM dbo.DeviceInspectionAlarm WHERE asset_case_id=:id AND alarm_id=:alarm'),{'id':key,'alarm':body.alarm_id}).first():raise HTTPException(409,'该告警已经关联，无需重复提交')
        session.execute(text('''INSERT dbo.DeviceInspectionAlarm(asset_case_id,alarm_id,request_id,linked_by,evidence)
            VALUES(:id,:alarm,:request,:actor,:evidence)'''),{'id':key,'alarm':body.alarm_id,'request':str(body.request_id),'actor':account.account_id,'evidence':body.evidence})
        log_operation(session,'C','Inspection',key,'INSPECTION_LINK',actor_account_id=account.account_id,after_data=json.dumps(body.model_dump(mode='json'),ensure_ascii=False))
        session.commit()
        return {'asset_case_id':str(key),'is_idempotent':False}
