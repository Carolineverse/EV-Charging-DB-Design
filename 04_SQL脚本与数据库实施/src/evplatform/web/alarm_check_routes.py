"""Station-scoped verification queue. Read access never implies closure authority."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from evplatform.web.dependencies import get_session
from evplatform.web.service_access import staff_permission, values
from evplatform.web.feedback_routes import digest
from evplatform.web.feedback_routes import Wire, Submission, writing, receipt
from evplatform.services import log_operation
from pydantic import Field, field_validator
from datetime import datetime
from typing import Literal
import json
import os

router = APIRouter()
ENGINEER = staff_permission('ALARM_HANDLE', 'ASSIGNED', 'R02')
REVIEWER = staff_permission('ALARM_VERIFICATION_REVIEW', 'ALL', 'R01')
SCOPE = '''EXISTS(SELECT 1 FROM dbo.StaffStationAssignment g WHERE g.staff_id=:staff
    AND g.station_id=p.station_id AND g.effective_from<=SYSDATETIME()
    AND (g.effective_to IS NULL OR g.effective_to>SYSDATETIME()))'''
SOURCE = '''FROM dbo.Alarm a JOIN dbo.ChargingPile p ON p.pile_id=a.pile_id
    JOIN dbo.ChargingStation s ON s.station_id=p.station_id
    JOIN dbo.AlarmCodeDict d ON d.alarm_code=a.alarm_code'''


def storage_ready(session):
    return bool(session.execute(text("SELECT CASE WHEN OBJECT_ID('dbo.AlarmVerification','U') IS NOT NULL AND OBJECT_ID('dbo.AlarmVerificationReview','U') IS NOT NULL THEN 1 ELSE 0 END")).scalar_one())


def writes_enabled(session):
    return storage_ready(session) and os.getenv('EV_ALARM_CHECKS_ENABLED') == '1'


@router.get('/engineer/alarm-checks')
def listing(page: int = Query(1, ge=1, le=1000000), account=Depends(ENGINEER), session=Depends(get_session)):
    args = {'staff': account.staff_id, 'offset': (page-1)*20}
    where = " WHERE a.status='PENDING_VERIFY' AND " + SCOPE
    total = session.execute(text('SELECT COUNT(*) ' + SOURCE + where), args).scalar_one()
    rows = session.execute(text('''SELECT a.alarm_id,a.pile_id,a.gun_id,a.alarm_description,a.occurred_at,
        a.status,s.station_name,d.alarm_name,d.blocks_new_order,
        CASE WHEN EXISTS(SELECT 1 FROM dbo.WorkOrder w WHERE w.alarm_id=a.alarm_id
            AND w.status IN ('PENDING_ACCEPT','PENDING_ARRIVAL','PROCESSING','PENDING_REVIEW')) THEN 1 ELSE 0 END active_workorder ''' +
        SOURCE + where + ' ORDER BY a.occurred_at,a.alarm_id OFFSET :offset ROWS FETCH NEXT 20 ROWS ONLY'), args).mappings().all()
    return {'items': [values(r) for r in rows], 'page': page, 'total': total, 'storage_ready': storage_ready(session), 'write_enabled': writes_enabled(session)}


@router.get('/engineer/alarm-checks/{key}')
def detail(key: int, account=Depends(ENGINEER), session=Depends(get_session)):
    row = session.execute(text('''SELECT a.*,p.station_id,s.station_name,d.alarm_name,d.blocks_new_order,
        d.recovery_rule_description,d.normal_observation_count ''' + SOURCE + ' WHERE a.alarm_id=:id AND ' + SCOPE),
        {'id': key, 'staff': account.staff_id}).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, '告警不存在或不在本人负责场站')
    # Work-order assignments remain separate: do not expose another engineer's work-order details.
    own_work = session.execute(text('''SELECT w.work_order_id,w.status FROM dbo.WorkOrder w
        WHERE w.alarm_id=:id AND w.engineer_staff_id=:staff ORDER BY w.work_order_id DESC'''),
        {'id': key, 'staff': account.staff_id}).mappings().all()
    active = session.execute(text("SELECT COUNT(*) FROM dbo.WorkOrder WHERE alarm_id=:id AND status IN ('PENDING_ACCEPT','PENDING_ARRIVAL','PROCESSING','PENDING_REVIEW')"), {'id': key}).scalar_one()
    checks = inspections(session, key) if storage_ready(session) else []
    pending = bool(checks and checks[0]['conclusion']=='NO_FAULT' and checks[0]['decision'] is None)
    now = session.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
    return {'alarm': values(row), 'alarm_hash': digest(dict(row)), 'own_workorders': [values(r) for r in own_work],
        'active_workorder': bool(active), 'storage_ready': storage_ready(session), 'write_enabled': writes_enabled(session),
        'can_submit': row['status']=='PENDING_VERIFY' and not active and not pending and writes_enabled(session),
        'checks': [values(r) for r in checks], 'server_time': now}


def inspections(session, alarm_id):
    return session.execute(text('''SELECT v.*,r.decision,r.review_opinion,r.reviewed_at,r.closure_confirmed_at
        FROM dbo.AlarmVerification v LEFT JOIN dbo.AlarmVerificationReview r ON r.verification_id=v.verification_id
        WHERE v.alarm_id=:id ORDER BY v.verification_id DESC'''), {'id': alarm_id}).mappings().all()


def locked_alarm(session, key, account):
    row = session.execute(text('SELECT a.*,p.station_id,s.station_name,d.alarm_name,d.blocks_new_order,d.recovery_rule_description,d.normal_observation_count '+
        SOURCE+' WHERE a.alarm_id=:id AND '+('1=1' if account.role_code=='R01' else SCOPE)), {'id':key,'staff':account.staff_id}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'告警不存在或不在当前办理范围')
    session.execute(text('SELECT gun_id FROM dbo.ChargingGun WITH(UPDLOCK,HOLDLOCK) WHERE pile_id=:pile ORDER BY gun_id'),{'pile':row['pile_id']}).all()
    session.execute(text('SELECT pile_id FROM dbo.ChargingPile WITH(UPDLOCK,HOLDLOCK) WHERE pile_id=:pile'),{'pile':row['pile_id']}).one()
    session.execute(text('SELECT alarm_id FROM dbo.Alarm WITH(UPDLOCK,HOLDLOCK) WHERE alarm_id=:id'),{'id':key}).one()
    fresh=session.execute(text('SELECT a.*,p.station_id,s.station_name,d.alarm_name,d.blocks_new_order,d.recovery_rule_description,d.normal_observation_count '+SOURCE+
        ' WHERE a.alarm_id=:id AND '+('1=1' if account.role_code=='R01' else SCOPE)),{'id':key,'staff':account.staff_id}).mappings().one_or_none()
    if fresh is None:raise HTTPException(404,'场站办理范围已变化')
    return dict(fresh)


class Inspection(Wire):
    alarm_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    checked_at: datetime
    conclusion: Literal['CONFIRMED_FAULT','NO_FAULT','INSUFFICIENT']
    inspection_evidence: str = Field(min_length=1,max_length=1000)
    function_test_evidence: str = Field(default='',max_length=1000)
    _trim=field_validator('inspection_evidence')(Submission.nonempty.__func__)

    @field_validator('checked_at')
    @classmethod
    def local(cls,v):
        if v.tzinfo is not None:raise ValueError('请使用服务器本地时间')
        return v.replace(microsecond=v.microsecond//1000*1000)


class Review(Wire):
    review_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    decision: Literal['APPROVED','RETURNED']
    review_opinion: str = Field(min_length=1,max_length=1000)
    _trim=field_validator('review_opinion')(Submission.nonempty.__func__)


def complete(session,account,action,body,key,result):
    log_operation(session,'C','Alarm',result['alarm_id'],action,actor_account_id=account.account_id,after_data=json.dumps({
        'request_id':str(body.request_id),'target':str(key),'facts_hash':digest(body.model_dump(mode='json')),'result':result},ensure_ascii=False))
    session.commit()
    return {**result,'is_idempotent':False}


def no_active_work(session,key):
    if session.execute(text("SELECT 1 FROM dbo.WorkOrder WITH(UPDLOCK,HOLDLOCK) WHERE alarm_id=:id AND status IN ('PENDING_ACCEPT','PENDING_ARRIVAL','PROCESSING','PENDING_REVIEW')"),{'id':key}).first():
        raise HTTPException(409,'已有在办维修工单，请通过原工单处理')


@router.post('/engineer/alarm-checks/{key}')
def submit_check(key:int,body:Inspection,account=Depends(ENGINEER),session=Depends(get_session)):
    with writing(session):
        if not writes_enabled(session):raise HTTPException(503,'核查记录提交尚未启用')
        prior=receipt(session,account,'WEB_ALARM_CHECK_SUBMIT',body,key)
        row=locked_alarm(session,key,account)
        if prior:return prior
        if row['status']!='PENDING_VERIFY' or row['recovered_at'] is not None or digest(row)!=body.alarm_hash:
            raise HTTPException(409,'告警状态或核查依据已变化，请刷新')
        no_active_work(session,key)
        checks=inspections(session,key)
        if checks and checks[0]['conclusion']=='NO_FAULT' and checks[0]['decision'] is None:
            raise HTTPException(409,'已有待复核核查记录，请等待管理员处理')
        now=session.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
        if not row['occurred_at']<=body.checked_at<=now:raise HTTPException(422,'检查时间须在告警登记后且不晚于当前时间')
        if body.conclusion=='NO_FAULT' and not body.function_test_evidence.strip():raise HTTPException(422,'未发现故障须填写功能测试依据')
        verification=session.execute(text('''INSERT dbo.AlarmVerification(alarm_id,checker_staff_id,checker_account_id,checked_at,
            conclusion,inspection_evidence,function_test_evidence,alarm_snapshot_hash,request_id)
            OUTPUT inserted.verification_id VALUES(:alarm,:staff,:actor,:checked,:conclusion,:evidence,:test,:hash,:request)'''),
            {'alarm':key,'staff':account.staff_id,'actor':account.account_id,'checked':body.checked_at,'conclusion':body.conclusion,
             'evidence':body.inspection_evidence,'test':body.function_test_evidence.strip() or None,'hash':body.alarm_hash,'request':str(body.request_id)}).scalar_one()
        if body.conclusion=='CONFIRMED_FAULT':
            session.execute(text("UPDATE dbo.Alarm SET status='PENDING',updated_at=SYSDATETIME() WHERE alarm_id=:id"),{'id':key})
        return complete(session,account,'WEB_ALARM_CHECK_SUBMIT',body,key,{'alarm_id':str(key),'verification_id':str(verification),'conclusion':body.conclusion})


@router.get('/admin/alarm-checks')
def review_queue(page:int=Query(1,ge=1,le=1000000),account=Depends(REVIEWER),session=Depends(get_session)):
    if not storage_ready(session):raise HTTPException(503,'核查记录结构尚未启用')
    source='''FROM dbo.AlarmVerification v JOIN dbo.Alarm a ON a.alarm_id=v.alarm_id JOIN dbo.ChargingPile p ON p.pile_id=a.pile_id
        JOIN dbo.ChargingStation s ON s.station_id=p.station_id WHERE v.conclusion='NO_FAULT'
        AND NOT EXISTS(SELECT 1 FROM dbo.AlarmVerificationReview r WHERE r.verification_id=v.verification_id)
        AND NOT EXISTS(SELECT 1 FROM dbo.AlarmVerification newer WHERE newer.alarm_id=v.alarm_id AND newer.verification_id>v.verification_id)'''
    total=session.execute(text('SELECT COUNT(*) '+source)).scalar_one()
    items=session.execute(text('SELECT v.verification_id,v.alarm_id,v.checked_at,v.conclusion,s.station_name,a.pile_id,a.gun_id '+source+
        ' ORDER BY v.verification_id OFFSET :offset ROWS FETCH NEXT 20 ROWS ONLY'),{'offset':(page-1)*20}).mappings().all()
    return {'items':[values(r) for r in items],'total':total,'page':page}


def review_detail(session,key,account):
    row=session.execute(text('SELECT * FROM dbo.AlarmVerification WHERE verification_id=:id'),{'id':key}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'核查记录不存在')
    alarm=locked_alarm(session,row['alarm_id'],account)
    checks=inspections(session,row['alarm_id'])
    can=bool(checks and checks[0]['verification_id']==key and checks[0]['decision'] is None and row['conclusion']=='NO_FAULT'
        and row['checker_account_id']!=account.account_id and alarm['status']=='PENDING_VERIFY' and digest(alarm)==row['alarm_snapshot_hash'])
    return dict(row),alarm,checks,can


@router.get('/admin/alarm-checks/{key}')
def get_review(key:int,account=Depends(REVIEWER),session=Depends(get_session)):
    if not storage_ready(session):raise HTTPException(503,'核查记录结构尚未启用')
    row,alarm,checks,can=review_detail(session,key,account)
    return {'verification':values(row),'alarm':values(alarm),'review_hash':digest({'verification':row,'alarm':alarm,'checks':[dict(r) for r in checks]}),
        'can_review':can and writes_enabled(session),'checks':[values(r) for r in checks]}


@router.post('/admin/alarm-checks/{key}')
def review_check(key:int,body:Review,account=Depends(REVIEWER),session=Depends(get_session)):
    with writing(session):
        if not writes_enabled(session):raise HTTPException(503,'核查复核尚未启用')
        prior=receipt(session,account,'WEB_ALARM_CHECK_REVIEW',body,key)
        row,alarm,checks,can=review_detail(session,key,account)
        if prior:return prior
        if not can or digest({'verification':row,'alarm':alarm,'checks':[dict(r) for r in checks]})!=body.review_hash:
            raise HTTPException(409,'不能复核本人记录、旧版本或已变化的告警，请刷新')
        no_active_work(session,row['alarm_id'])
        now=session.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
        if not alarm['occurred_at']<=row['checked_at']<=row['created_at']<=now:raise HTTPException(409,'核查时间依据需要核实')
        session.execute(text('''INSERT dbo.AlarmVerificationReview(verification_id,reviewer_account_id,decision,review_opinion,reviewed_at,closure_confirmed_at,request_id)
            VALUES(:id,:actor,:decision,:opinion,:now,:closed,:request)'''),{'id':key,'actor':account.account_id,'decision':body.decision,
            'opinion':body.review_opinion,'now':now,'closed':now if body.decision=='APPROVED' else None,'request':str(body.request_id)})
        if body.decision=='APPROVED':
            session.execute(text("UPDATE dbo.Alarm SET status='CLOSED_UNCONFIRMED',updated_at=:now WHERE alarm_id=:id"),{'id':row['alarm_id'],'now':now})
        closed_alarm=session.execute(text('SELECT a.*,p.station_id FROM dbo.Alarm a JOIN dbo.ChargingPile p ON p.pile_id=a.pile_id WHERE a.alarm_id=:id'),{'id':row['alarm_id']}).mappings().one()
        definition=session.execute(text('SELECT * FROM dbo.AlarmCodeDict WITH(HOLDLOCK) WHERE alarm_code=:code'),{'code':alarm['alarm_code']}).mappings().one()
        return complete(session,account,'WEB_ALARM_CHECK_REVIEW',body,key,{'alarm_id':str(row['alarm_id']),'verification_id':str(key),'decision':body.decision,
            'closed_alarm_hash':digest(dict(closed_alarm)), 'definition_hash':digest(dict(definition))})
