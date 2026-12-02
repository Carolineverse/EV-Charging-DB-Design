"""User-approved station/month assignment and controlled settlement generation."""
import json
from datetime import datetime
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Query
from pydantic import BaseModel,Field,field_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session
from evplatform.web.service_access import staff_permission,values
from evplatform.web.settlement_preview_routes import ACCESS,month_bounds,preview,generation_enabled

router=APIRouter()
MANAGE=staff_permission('ASSIGNMENT_MANAGE','ALL','R01')
STAFF="""FROM dbo.SysAccount a JOIN dbo.SysRole r ON r.role_id=a.role_id
 JOIN dbo.StaffProfile f ON f.account_id=a.account_id JOIN dbo.RolePermission rp ON rp.role_id=r.role_id
 JOIN dbo.SysPermission p ON p.permission_id=rp.permission_id WHERE a.status=1 AND r.status=1
 AND r.role_code='R03' AND f.employment_status='ACTIVE' AND p.permission_code='SETTLEMENT_GENERATE'
 AND p.status=1 AND rp.status=1 AND rp.data_scope='ASSIGNED'"""

def ready(session):
    if not generation_enabled(session):raise HTTPException(503,'结算生成尚未启用')

def lock(session,resource):
    result=session.execute(text("""DECLARE @result int;
      EXEC @result=sys.sp_getapplock @Resource=:resource,@LockMode='Exclusive',
      @LockOwner='Transaction',@LockTimeout=0; SELECT @result;"""),{'resource':resource}).scalar_one()
    if result<0:raise HTTPException(409,'该事项正在办理，请稍后刷新重试')

class Assignment(BaseModel):
    station_id:str=Field(min_length=1,max_length=20)
    period_month:str=Field(pattern=r'^[0-9]{6}$')
    account_id:int=Field(gt=0,lt=2**63)
    start:datetime
    end:datetime|None=None
    @field_validator('start','end')
    @classmethod
    def local(cls,v):
        if v is not None:
            if v.tzinfo is not None:raise ValueError('请使用服务器本地时间')
            return v.replace(microsecond=v.microsecond//1000*1000)
        return v

@router.get('/admin/settlement-assignments/options')
def options(account=Depends(MANAGE),session=Depends(get_session)):
    ready(session)
    return {'server_time':session.execute(text('SELECT SYSDATETIME()')).scalar_one(),
      'staff':[values(r) for r in session.execute(text('SELECT a.account_id,f.staff_name '+STAFF+' ORDER BY a.account_id')).mappings()],
      'stations':[dict(r) for r in session.execute(text('SELECT station_id,station_name FROM dbo.ChargingStation ORDER BY station_id')).mappings()]}

@router.get('/admin/settlement-assignments')
def listing(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(MANAGE),session=Depends(get_session)):
    ready(session)
    total=session.execute(text("SELECT COUNT(*) FROM dbo.ServiceCaseAssignment WHERE case_type='SETTLEMENT_GENERATE'")).scalar_one()
    rows=session.execute(text('''SELECT a.case_assignment_id,a.case_id,RIGHT(a.case_id,6) period_month,
      s.station_name,f.staff_name,a.effective_from start,a.effective_to [end]
      FROM dbo.ServiceCaseAssignment a LEFT JOIN dbo.ChargingStation s ON a.case_id=s.station_id+'|'+RIGHT(a.case_id,6)
      LEFT JOIN dbo.StaffProfile f ON f.account_id=a.assigned_account_id
      WHERE a.case_type='SETTLEMENT_GENERATE' ORDER BY a.case_assignment_id DESC
      OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'''),{'offset':(page-1)*size,'size':size}).mappings()
    return {'items':[values(r) for r in rows],'total':total,'page':page,'size':size}

@router.post('/admin/settlement-assignments')
def assign(body:Assignment,account=Depends(MANAGE),session=Depends(get_session)):
    ready(session)
    _,end=month_bounds(body.period_month)
    now=session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    if end>now.date():raise HTTPException(409,'只能分派已经结束的自然月')
    if body.end and (body.end<=body.start or body.end<=now):raise HTTPException(422,'结束时间须晚于生效时间及当前时间')
    case=body.station_id+'|'+body.period_month
    lock(session,'settlement-month:'+case)
    params={'case':case,'start':body.start,'end':body.end,'actor':body.account_id}
    if session.execute(text('SELECT station_id FROM dbo.ChargingStation WHERE station_id=:id'),{'id':body.station_id}).first() is None:raise HTTPException(404,'场站不存在')
    if session.execute(text('SELECT a.account_id '+STAFF+' AND a.account_id=:id'),{'id':body.account_id}).first() is None:raise HTTPException(409,'请选择在岗且具有结算生成权限的专员')
    prior=session.execute(text('''SELECT case_assignment_id FROM dbo.ServiceCaseAssignment WITH(UPDLOCK,HOLDLOCK)
       WHERE case_type='SETTLEMENT_GENERATE' AND case_id=:case AND assigned_account_id=:actor
       AND effective_from=:start AND (effective_to=:end OR (effective_to IS NULL AND :end IS NULL))'''),params).scalar_one_or_none()
    if prior is not None:return {'case_assignment_id':str(prior),'is_idempotent':True}
    if session.execute(text('SELECT settlement_id FROM dbo.SettlementStatement WHERE station_id=:station AND period_month=:month'),{'station':body.station_id,'month':body.period_month}).first():raise HTTPException(409,'该账期已有结算单，不可重新分派生成事项')
    if session.execute(text('''SELECT case_assignment_id FROM dbo.ServiceCaseAssignment WITH(UPDLOCK,HOLDLOCK)
       WHERE case_type='SETTLEMENT_GENERATE' AND case_id=:case AND (:end IS NULL OR effective_from<:end)
       AND (effective_to IS NULL OR effective_to>:start)'''),params).first():raise HTTPException(409,'已有时间重叠的结算生成分派')
    key=session.execute(text('''INSERT dbo.ServiceCaseAssignment(case_type,case_id,assigned_account_id,assigned_by,effective_from,effective_to)
       OUTPUT inserted.case_assignment_id VALUES('SETTLEMENT_GENERATE',:case,:actor,:admin,:start,:end)'''),{**params,'admin':account.account_id}).scalar_one()
    log_operation(session,'R','ServiceCaseAssignment',key,'SETTLEMENT_ASSIGN',actor_account_id=account.account_id)
    session.commit()
    return {'case_assignment_id':str(key),'is_idempotent':False}

class Generation(BaseModel):
    station_id:str=Field(min_length=1,max_length=20)
    period_month:str=Field(pattern=r'^[0-9]{6}$')
    preview_hash:str=Field(pattern=r'^[0-9a-f]{64}$')
    request_id:UUID

@router.post('/settlement-generation/generate')
def generate(body:Generation,account=Depends(ACCESS),session=Depends(get_session)):
    ready(session)
    month_bounds(body.period_month)
    lock(session,'settlement-request:'+str(body.request_id))
    # Same request UUID is serialized above: an uncommitted matching receipt cannot
    # be skipped. READPAST avoids waiting on unrelated in-flight audit inserts.
    prior=session.execute(text('''SELECT object_id,actor_account_id,after_data FROM dbo.OperationLog WITH(READPAST,ROWLOCK)
      WHERE action_code='WEB_SETTLEMENT_GENERATE' AND
      JSON_VALUE(CASE WHEN ISJSON(after_data)=1 THEN after_data ELSE N'{}' END,'$.request_id')=:request'''),{'request':str(body.request_id)}).mappings().one_or_none()
    if prior:
        payload=json.loads(prior['after_data'])
        if prior['actor_account_id']!=account.account_id or any(payload[k]!=getattr(body,k) for k in ('station_id','period_month','preview_hash')):
            raise HTTPException(409,'请求编号已用于其他内容，请刷新核对')
        owned=session.execute(text('SELECT settlement_id FROM dbo.SettlementStatement WHERE settlement_id=:id AND assigned_account_id=:actor'),{'id':prior['object_id'],'actor':account.account_id}).scalar_one_or_none()
        if owned is None:raise HTTPException(404,'结算单不在当前获派范围内')
        return {'settlement_id':str(owned),'is_idempotent':True}
    lock(session,'settlement-month:'+body.station_id+'|'+body.period_month)
    result=preview(station_id=body.station_id,period_month=body.period_month,category='ALL',page=1,size=1,account=account,session=session)
    if result['blockers']:raise HTTPException(409,'；'.join(result['blockers']))
    if result['preview_hash']!=body.preview_hash:raise HTTPException(409,'订单、费率或分派已变化，请重新查询预览后确认')
    try:
        key=session.execute(text('EXEC dbo.usp_GenerateSettlement :station,:month,:actor,:actor'),
          {'station':body.station_id,'month':body.period_month,'actor':account.account_id}).scalar_one()
        actual=session.execute(text('SELECT detail_count,gross_amount,platform_fee,payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':key}).mappings().one()
        from decimal import Decimal
        if actual['detail_count']!=result['counts']['ELIGIBLE'] or any(actual[k]!=Decimal(result[v]) for k,v in [('gross_amount','gross_amount'),('platform_fee','platform_fee'),('payable_amount','estimated_payable')]):
            session.rollback();raise HTTPException(409,'生成结果与预览不一致，本次已回滚，请重新核对')
        payload={**body.model_dump(mode='json')}
        log_operation(session,'D','SETTLEMENT',key,'WEB_SETTLEMENT_GENERATE',actor_account_id=account.account_id,after_data=json.dumps(payload))
        session.commit()
    except DBAPIError as exc:
        session.rollback();raise HTTPException(409,'生成未完成，请刷新核对分派、订单及费率后重试') from exc
    return {'settlement_id':str(key),'is_idempotent':False}
