"""Enterprise-owned fleet configuration; all mutations keep history and audit."""
import json
from datetime import date
from decimal import Decimal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from evplatform.enterprise import bind_card_vehicle, set_enterprise_quota, EnterpriseError
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session, require_permission
from evplatform.web.service_access import values

router=APIRouter()

def enterprise_permission(code):
    def authorized(account=Depends(require_permission(code,'ENTERPRISE',roles=('R05',)))):
        if not account.enterprise_id:raise HTTPException(403,'企业档案未激活')
        return account
    return authorized
MEMBERS=enterprise_permission('DRIVER_MANAGE')
BINDINGS=enterprise_permission('VEHICLE_BIND')
QUOTAS=enterprise_permission('QUOTA_MANAGE')

def begin_write(session,account):
    row=session.execute(text("SELECT enterprise_id FROM dbo.EnterpriseProfile WITH (UPDLOCK,HOLDLOCK) WHERE enterprise_id=:id AND status='ACTIVE'"),{'id':account.enterprise_id}).first()
    if row is None:raise HTTPException(403,'企业档案未激活')
    return session.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()

def receipt(session,account,action,body,target=None):
    prior=session.execute(text("""SELECT after_data FROM dbo.OperationLog
        WHERE module_code='A2' AND actor_account_id=:actor AND action_code=:action
        AND JSON_VALUE(CASE WHEN ISJSON(after_data)=1 THEN after_data ELSE N'{}' END,'$.request_id')=:request"""),
        {'actor':account.account_id,'action':action,'request':str(body.request_id)}).scalar_one_or_none()
    if prior:
        entry=json.loads(prior)
        if entry['facts']!=body.model_dump(mode='json') or (target is not None and entry['object_id']!=str(target)):raise HTTPException(409,'该请求编号已用于不同内容')
        return {**entry['result'],'is_idempotent':True}
    return None

def finish(session,account,action,kind,key,body,result):
    log_operation(session,'A2',kind,key,action,actor_account_id=account.account_id,
        after_data=json.dumps({'request_id':str(body.request_id),'object_id':str(key),'facts':body.model_dump(mode='json'),'result':result},ensure_ascii=False))
    session.commit()
    return {**result,'is_idempotent':False}

def own_member(session,key,account,lock=False):
    row=session.execute(text(f"SELECT * FROM dbo.FleetMember {'WITH (UPDLOCK,HOLDLOCK)' if lock else ''} WHERE fleet_member_id=:id AND enterprise_id=:enterprise"),{'id':key,'enterprise':account.enterprise_id}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'成员不存在或不属于当前企业')
    return row

def unfinished(session,where,args):
    return session.execute(text(f"""SELECT TOP(1) o.order_id FROM dbo.ChargingOrder o WITH (UPDLOCK,HOLDLOCK)
        JOIN dbo.EnterpriseCardBinding b ON b.binding_id=o.binding_id
        WHERE {where} AND (o.status NOT IN ('PAID','CANCELLED')
            OR EXISTS(SELECT 1 FROM dbo.OrderCommand c WHERE c.order_id=o.order_id AND c.status IN ('PENDING','SENT'))
            OR (o.device_released_at IS NULL AND EXISTS(SELECT 1 FROM dbo.OrderCommand c WHERE c.order_id=o.order_id AND c.command_type='START' AND c.status='CONFIRMED'))
            OR o.start_time>=:now OR o.end_time>:now)"""),args).first() is not None

@router.get('/enterprise/fleet-members')
def members(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(MEMBERS),session=Depends(get_session)):
    args={'enterprise':account.enterprise_id,'offset':(page-1)*size,'size':size}
    total=session.execute(text('SELECT COUNT(*) FROM dbo.FleetMember WHERE enterprise_id=:enterprise'),args).scalar_one()
    rows=session.execute(text("""SELECT f.fleet_member_id,f.member_no,COALESCE(u.real_name,N'未填写姓名') member_name,f.joined_at,f.left_at,
        CASE WHEN f.left_at IS NOT NULL AND f.left_at<=SYSDATETIME() THEN 'LEFT' WHEN f.joined_at>SYSDATETIME() THEN 'PLANNED' ELSE 'ACTIVE' END state,
        (SELECT COUNT(*) FROM dbo.EnterpriseCardBinding b JOIN dbo.EnterpriseCard c ON c.enterprise_card_id=b.enterprise_card_id JOIN dbo.Vehicle v ON v.vehicle_id=b.vehicle_id
         WHERE b.fleet_member_id=f.fleet_member_id AND c.enterprise_id=f.enterprise_id AND v.enterprise_id=f.enterprise_id
           AND (b.effective_end_at IS NULL OR b.effective_end_at>SYSDATETIME())) binding_count
        FROM dbo.FleetMember f JOIN dbo.UserProfile u ON u.user_id=f.user_id WHERE f.enterprise_id=:enterprise
        ORDER BY f.joined_at DESC,f.fleet_member_id OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY"""),args).mappings().all()
    return {'items':[values(r) for r in rows],'total':total,'page':page,'size':size}

class RequestKey(BaseModel):
    request_id:UUID

class MemberEdit(RequestKey):
    member_no:str=Field(max_length=30,pattern=r'^[A-Za-z0-9_-]*$')
    expected_member_no:str|None=Field(default=None,max_length=30)

@router.post('/enterprise/fleet-members/{key}/profile')
def edit_member(key:str,body:MemberEdit,account=Depends(MEMBERS),session=Depends(get_session)):
    begin_write(session,account)
    member=own_member(session,key,account,True)
    prior=receipt(session,account,'FLEET_EDIT',body,key)
    if prior:return prior
    if member['left_at'] is not None:raise HTTPException(409,'已退队或已登记退队时间的成员不可修改')
    if member['member_no']!=body.expected_member_no:raise HTTPException(409,'成员资料已变化，请刷新后重试')
    session.execute(text('UPDATE dbo.FleetMember SET member_no=:no,updated_at=SYSDATETIME() WHERE fleet_member_id=:id'),{'id':key,'no':body.member_no or None})
    return finish(session,account,'FLEET_EDIT','FleetMember',key,body,{'fleet_member_id':key})

@router.post('/enterprise/fleet-members/{key}/leave')
def leave_member(key:str,body:RequestKey,account=Depends(MEMBERS),session=Depends(get_session)):
    now=begin_write(session,account);member=own_member(session,key,account,True)
    prior=receipt(session,account,'FLEET_LEAVE',body,key)
    if prior:return prior
    if member['left_at'] is not None:raise HTTPException(409,'成员已有退队记录，请刷新核对')
    if member['joined_at']>=now:raise HTTPException(409,'成员加入时间尚未生效，暂不支持退队')
    args={'member':key,'now':now}
    if unfinished(session,'b.fleet_member_id=:member',args):raise HTTPException(409,'成员仍有未完成订单，请先处理订单')
    if session.execute(text('SELECT TOP(1) binding_id FROM dbo.EnterpriseCardBinding WITH (UPDLOCK,HOLDLOCK) WHERE fleet_member_id=:member AND (effective_end_at IS NULL OR effective_end_at>:now)'),args).first():
        raise HTTPException(409,'成员仍有有效或未来绑定，请先解绑')
    session.execute(text('UPDATE dbo.FleetMember SET left_at=:now,updated_at=:now WHERE fleet_member_id=:id'),{'id':key,'now':now})
    return finish(session,account,'FLEET_LEAVE','FleetMember',key,body,{'fleet_member_id':key,'left_at':now.isoformat()})

@router.get('/enterprise/vehicle-bindings/options')
def binding_options(account=Depends(BINDINGS),session=Depends(get_session)):
    args={'enterprise':account.enterprise_id}
    cards=session.execute(text("SELECT enterprise_card_id,CONCAT('****',RIGHT(card_no,4)) card_no FROM dbo.EnterpriseCard WHERE enterprise_id=:enterprise AND status='ACTIVE' ORDER BY enterprise_card_id"),args).mappings().all()
    vehicles=session.execute(text("SELECT vehicle_id,vehicle_model FROM dbo.Vehicle WHERE enterprise_id=:enterprise AND user_id IS NULL AND status='ACTIVE' ORDER BY vehicle_id"),args).mappings().all()
    members=session.execute(text("""SELECT f.fleet_member_id,f.member_no,COALESCE(u.real_name,N'未填写姓名') member_name
        FROM dbo.FleetMember f JOIN dbo.UserProfile u ON u.user_id=f.user_id AND u.status='ACTIVE'
        WHERE f.enterprise_id=:enterprise AND f.joined_at<=SYSDATETIME() AND f.left_at IS NULL ORDER BY f.fleet_member_id"""),args).mappings().all()
    return {'cards':[values(r) for r in cards],'vehicles':[values(r) for r in vehicles],'members':[values(r) for r in members]}

@router.get('/enterprise/vehicle-bindings')
def bindings(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(BINDINGS),session=Depends(get_session)):
    args={'enterprise':account.enterprise_id,'offset':(page-1)*size,'size':size}
    own='c.enterprise_id=:enterprise AND v.enterprise_id=:enterprise AND f.enterprise_id=:enterprise'
    source='dbo.EnterpriseCardBinding b JOIN dbo.EnterpriseCard c ON c.enterprise_card_id=b.enterprise_card_id JOIN dbo.Vehicle v ON v.vehicle_id=b.vehicle_id JOIN dbo.FleetMember f ON f.fleet_member_id=b.fleet_member_id'
    total=session.execute(text(f'SELECT COUNT(*) FROM {source} WHERE {own}'),args).scalar_one()
    rows=session.execute(text(f"""SELECT b.binding_id,b.enterprise_card_id,CONCAT('****',RIGHT(c.card_no,4)) card_no,b.vehicle_id,v.vehicle_model,b.fleet_member_id,f.member_no,
        COALESCE(u.real_name,N'未填写姓名') member_name,b.effective_start_at,b.effective_end_at,
        CASE WHEN b.effective_end_at<=SYSDATETIME() THEN 'ENDED' WHEN b.effective_start_at>SYSDATETIME() THEN 'PLANNED' ELSE 'ACTIVE' END state
        FROM {source} JOIN dbo.UserProfile u ON u.user_id=f.user_id WHERE {own}
        ORDER BY b.binding_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY"""),args).mappings().all()
    return {'items':[values(r) for r in rows],'total':total,'page':page,'size':size}

class BindingRequest(RequestKey):
    enterprise_card_id:str=Field(min_length=1,max_length=20)
    vehicle_id:str=Field(min_length=1,max_length=20)
    fleet_member_id:str=Field(min_length=1,max_length=20)

@router.post('/enterprise/vehicle-bindings')
def create_binding(body:BindingRequest,account=Depends(BINDINGS),session=Depends(get_session)):
    now=begin_write(session,account)
    prior=receipt(session,account,'VEHICLE_BIND',body)
    if prior:return prior
    card=session.execute(text("SELECT status FROM dbo.EnterpriseCard WITH (UPDLOCK,HOLDLOCK) WHERE enterprise_card_id=:id AND enterprise_id=:enterprise"),{'id':body.enterprise_card_id,'enterprise':account.enterprise_id}).scalar_one_or_none()
    vehicle=session.execute(text("SELECT status FROM dbo.Vehicle WITH (UPDLOCK,HOLDLOCK) WHERE vehicle_id=:id AND enterprise_id=:enterprise AND user_id IS NULL"),{'id':body.vehicle_id,'enterprise':account.enterprise_id}).scalar_one_or_none()
    member=own_member(session,body.fleet_member_id,account,True)
    if card is None or vehicle is None:raise HTTPException(404,'卡片或车辆不存在或不属于当前企业')
    active_user=session.execute(text("SELECT user_id FROM dbo.UserProfile WHERE user_id=:id AND status='ACTIVE'"),{'id':member['user_id']}).first()
    if card!='ACTIVE' or vehicle!='ACTIVE' or not active_user or member['joined_at']>now or member['left_at'] is not None:
        raise HTTPException(409,'卡片、车辆和成员必须均有效且成员未登记退队')
    args={'card':body.enterprise_card_id,'vehicle':body.vehicle_id,'now':now}
    if session.execute(text("""SELECT TOP(1) binding_id FROM dbo.EnterpriseCardBinding WITH (UPDLOCK,HOLDLOCK)
        WHERE (enterprise_card_id=:card OR vehicle_id=:vehicle) AND (effective_end_at IS NULL OR effective_end_at>:now)"""),args).first():
        raise HTTPException(409,'卡片或车辆已有有效或未来绑定，请先核对并解绑')
    try:
        key=bind_card_vehicle(session,enterprise_card_id=body.enterprise_card_id,vehicle_id=body.vehicle_id,fleet_member_id=body.fleet_member_id,effective_start_at=now)
        return finish(session,account,'VEHICLE_BIND','EnterpriseCardBinding',key,body,{'binding_id':str(key)})
    except (EnterpriseError,IntegrityError) as exc:
        session.rollback();raise HTTPException(409,'绑定未保存，卡片、车辆或成员状态已变化，请刷新') from exc

@router.post('/enterprise/vehicle-bindings/{key}/end')
def end_binding(key:int,body:RequestKey,account=Depends(BINDINGS),session=Depends(get_session)):
    now=begin_write(session,account)
    row=session.execute(text("""SELECT b.* FROM dbo.EnterpriseCardBinding b WITH (UPDLOCK,HOLDLOCK)
        JOIN dbo.EnterpriseCard c ON c.enterprise_card_id=b.enterprise_card_id AND c.enterprise_id=:enterprise
        JOIN dbo.Vehicle v ON v.vehicle_id=b.vehicle_id AND v.enterprise_id=:enterprise
        JOIN dbo.FleetMember f ON f.fleet_member_id=b.fleet_member_id AND f.enterprise_id=:enterprise WHERE b.binding_id=:id"""),{'enterprise':account.enterprise_id,'id':key}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'绑定不存在或不属于当前企业')
    prior=receipt(session,account,'VEHICLE_UNBIND',body,key)
    if prior:return prior
    if row['effective_start_at']>=now or (row['effective_end_at'] is not None and row['effective_end_at']<=now):raise HTTPException(409,'仅当前有效绑定可以解绑')
    if unfinished(session,'b.binding_id=:id',{'id':key,'now':now}):raise HTTPException(409,'该绑定仍有未完成订单，请先处理订单')
    session.execute(text('UPDATE dbo.EnterpriseCardBinding SET effective_end_at=:now,updated_at=:now WHERE binding_id=:id'),{'id':key,'now':now})
    return finish(session,account,'VEHICLE_UNBIND','EnterpriseCardBinding',key,body,{'binding_id':str(key),'effective_end_at':now.isoformat()})

# This is a settled order total, not live charging consumption or a credit balance.
USED="""COALESCE((SELECT SUM(o.gross_amount-o.discount_amount) FROM dbo.ChargingOrder o
    JOIN dbo.EnterpriseCardBinding b ON b.binding_id=o.binding_id
    JOIN dbo.EnterpriseCard c ON c.enterprise_card_id=b.enterprise_card_id
    WHERE o.enterprise_quota_id=q.enterprise_quota_id AND o.order_type='ENTERPRISE' AND o.status='PAID'
      AND b.fleet_member_id=q.fleet_member_id AND c.enterprise_id=f.enterprise_id),0)"""

@router.get('/enterprise/quotas/options')
def quota_options(account=Depends(QUOTAS),session=Depends(get_session)):
    rows=session.execute(text("""SELECT f.fleet_member_id,f.member_no,COALESCE(u.real_name,N'未填写姓名') member_name
        FROM dbo.FleetMember f JOIN dbo.UserProfile u ON u.user_id=f.user_id AND u.status='ACTIVE'
        WHERE f.enterprise_id=:id AND f.joined_at<=SYSDATETIME() AND f.left_at IS NULL ORDER BY f.fleet_member_id"""),{'id':account.enterprise_id}).mappings().all()
    minimum=session.execute(text('SELECT DATEFROMPARTS(YEAR(SYSDATETIME()),MONTH(SYSDATETIME()),1)')).scalar_one()
    return {'members':[values(r) for r in rows],'minimum_month':minimum.strftime('%Y-%m')}

@router.get('/enterprise/quotas')
def quotas(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(QUOTAS),session=Depends(get_session)):
    args={'enterprise':account.enterprise_id,'offset':(page-1)*size,'size':size}
    total=session.execute(text('SELECT COUNT(*) FROM dbo.EnterpriseQuota q JOIN dbo.FleetMember f ON f.fleet_member_id=q.fleet_member_id WHERE f.enterprise_id=:enterprise'),args).scalar_one()
    rows=session.execute(text(f"""SELECT q.enterprise_quota_id,q.fleet_member_id,f.member_no,COALESCE(u.real_name,N'未填写姓名') member_name,
        q.quota_month,q.quota_amount,q.reserved_amount,q.status,q.updated_at,{USED} settled_amount,
        CASE WHEN q.quota_month>=DATEFROMPARTS(YEAR(SYSDATETIME()),MONTH(SYSDATETIME()),1) AND f.left_at IS NULL AND q.status='ACTIVE' THEN 1 ELSE 0 END editable
        FROM dbo.EnterpriseQuota q JOIN dbo.FleetMember f ON f.fleet_member_id=q.fleet_member_id
        JOIN dbo.UserProfile u ON u.user_id=f.user_id WHERE f.enterprise_id=:enterprise
        ORDER BY q.quota_month DESC,q.enterprise_quota_id OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY"""),args).mappings().all()
    return {'items':[values(r) for r in rows],'total':total,'page':page,'size':size}

class QuotaRequest(RequestKey):
    fleet_member_id:str=Field(min_length=1,max_length=20)
    quota_month:date
    quota_amount:Decimal=Field(ge=0,max_digits=12,decimal_places=2)
    @field_validator('quota_month')
    @classmethod
    def first_day(cls,v):
        if v.day!=1:raise ValueError('额度月份必须是当月首日')
        return v

@router.post('/enterprise/quotas')
def create_quota(body:QuotaRequest,account=Depends(QUOTAS),session=Depends(get_session)):
    now=begin_write(session,account)
    prior=receipt(session,account,'QUOTA_CREATE',body)
    if prior:return prior
    member=own_member(session,body.fleet_member_id,account,True)
    if member['left_at'] is not None or member['joined_at']>now:raise HTTPException(409,'仅当前有效成员可新建额度')
    if body.quota_month<now.date().replace(day=1):raise HTTPException(409,'历史月份额度不可新增或调整')
    try:
        key=set_enterprise_quota(session,fleet_member_id=body.fleet_member_id,quota_month=body.quota_month,quota_amount=body.quota_amount)
        return finish(session,account,'QUOTA_CREATE','EnterpriseQuota',key,body,{'enterprise_quota_id':key})
    except (EnterpriseError,IntegrityError) as exc:
        session.rollback();raise HTTPException(409,'该成员月份已有额度，请刷新后使用调整操作') from exc

class QuotaEdit(RequestKey):
    quota_amount:Decimal=Field(ge=0,max_digits=12,decimal_places=2)
    expected_amount:Decimal=Field(ge=0,max_digits=12,decimal_places=2)
    expected_updated_at:str=Field(min_length=1,max_length=40)

@router.post('/enterprise/quotas/{key}/adjust')
def adjust_quota(key:str,body:QuotaEdit,account=Depends(QUOTAS),session=Depends(get_session)):
    now=begin_write(session,account)
    row=session.execute(text(f"""SELECT q.*,f.left_at FROM dbo.EnterpriseQuota q WITH (UPDLOCK,HOLDLOCK)
        JOIN dbo.FleetMember f ON f.fleet_member_id=q.fleet_member_id WHERE q.enterprise_quota_id=:id AND f.enterprise_id=:enterprise"""),{'id':key,'enterprise':account.enterprise_id}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'额度不存在或不属于当前企业')
    prior=receipt(session,account,'QUOTA_ADJUST',body,key)
    if prior:return prior
    if row['quota_month']<now.date().replace(day=1):raise HTTPException(409,'历史月份额度只允许查询')
    if row['status']!='ACTIVE' or row['left_at'] is not None:raise HTTPException(409,'仅有效成员的有效额度可以调整')
    if row['quota_amount']!=body.expected_amount or row['updated_at'].isoformat()!=body.expected_updated_at:raise HTTPException(409,'额度已被修改，请刷新后重试')
    # Lock linked orders while checking the floor; the parent quota remains locked through commit.
    session.execute(text('SELECT order_id FROM dbo.ChargingOrder WITH (UPDLOCK,HOLDLOCK) WHERE enterprise_quota_id=:id'),{'id':key}).all()
    used=session.execute(text(f'SELECT {USED} FROM dbo.EnterpriseQuota q JOIN dbo.FleetMember f ON f.fleet_member_id=q.fleet_member_id WHERE q.enterprise_quota_id=:id'),{'id':key}).scalar_one()
    if body.quota_amount<used+row['reserved_amount']:raise HTTPException(409,'额度不能低于已结清金额与已有预占金额之和')
    session.execute(text('UPDATE dbo.EnterpriseQuota SET quota_amount=:amount,updated_at=:now WHERE enterprise_quota_id=:id'),{'id':key,'amount':body.quota_amount,'now':now})
    return finish(session,account,'QUOTA_ADJUST','EnterpriseQuota',key,body,{'enterprise_quota_id':key,'quota_amount':str(body.quota_amount)})
