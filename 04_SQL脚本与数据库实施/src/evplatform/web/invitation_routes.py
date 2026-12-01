"""Enterprise invitation and personal consent; never replaces existing fleet membership."""
from typing import Literal
from uuid import UUID,uuid4
from fastapi import APIRouter,Depends,HTTPException,Query
from pydantic import BaseModel,Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from evplatform.web.dependencies import get_session,current_account,require_permission
from evplatform.web.enterprise_fleet_routes import enterprise_permission
from evplatform.web.service_access import values
from evplatform.services import log_operation
router=APIRouter()
MANAGE=enterprise_permission('DRIVER_MANAGE')
def personal(code):
 def authorize(account=Depends(require_permission(code,'SELF',roles=('R04',)))):
  if not account.user_id:raise HTTPException(403,'车主档案未激活')
  return account
 return authorize
VIEW=personal('FLEET_INVITATION_VIEW');RESPOND=personal('FLEET_INVITATION_RESPOND')
class Invite(BaseModel):
 request_id:UUID
 username:str=Field(min_length=1,max_length=50,pattern=r'^[A-Za-z0-9_-]+$')
class Response(BaseModel):
 decision:Literal['ACCEPTED','DECLINED']
def lock(session):
 code=session.execute(text("""DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource='A2:FleetInvitation',@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=10000; SELECT @r;""")).scalar_one()
 if code<0:raise HTTPException(409,'邀请正在处理，请稍后重试')
 return session.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
def audit(session,account,key,action):
 log_operation(session,'A2','FleetInvitation',key,action,actor_account_id=account.account_id);session.commit()
STATE="CASE WHEN i.status='PENDING' AND i.expires_at<=SYSDATETIME() THEN 'EXPIRED' ELSE i.status END"
@router.get('/enterprise/fleet-invitations')
def sent(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(MANAGE),session=Depends(get_session)):
 args={'e':account.enterprise_id,'offset':(page-1)*size,'size':size}
 total=session.execute(text('SELECT COUNT(*) FROM dbo.FleetInvitation WHERE enterprise_id=:e'),args).scalar_one()
 rows=session.execute(text(f'''SELECT i.invitation_id,a.username,i.created_at,i.expires_at,i.resolved_at,{STATE} status
 FROM dbo.FleetInvitation i JOIN dbo.UserProfile u ON u.user_id=i.invited_user_id JOIN dbo.SysAccount a ON a.account_id=u.account_id
 WHERE i.enterprise_id=:e ORDER BY i.invitation_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'''),args).mappings().all()
 return {'items':[values(r) for r in rows],'total':total,'page':page,'size':size}
@router.post('/enterprise/fleet-invitations')
def invite(body:Invite,account=Depends(MANAGE),session=Depends(get_session)):
 now=lock(session)
 if not session.execute(text("SELECT enterprise_id FROM dbo.EnterpriseProfile WHERE enterprise_id=:e AND status='ACTIVE'"),{'e':account.enterprise_id}).first():raise HTTPException(403,'企业档案未激活')
 target=session.execute(text("""SELECT u.user_id FROM dbo.UserProfile u WITH (UPDLOCK,HOLDLOCK) JOIN dbo.SysAccount a ON a.account_id=u.account_id AND a.status=1
 JOIN dbo.SysRole r ON r.role_id=a.role_id AND r.role_code='R04' AND r.status=1 WHERE a.username=:name AND u.status='ACTIVE'"""),{'name':body.username}).scalar_one_or_none()
 if target is None:raise HTTPException(409,'无法发送，请核对准确车主账号或已有邀请')
 args={'e':account.enterprise_id,'user':target,'request':str(body.request_id),'actor':account.account_id,'now':now}
 prior=session.execute(text('SELECT * FROM dbo.FleetInvitation WHERE request_id=:request'),args).mappings().one_or_none()
 if prior:
  if prior['enterprise_id']!=account.enterprise_id or prior['invited_user_id']!=target:raise HTTPException(409,'请求编号内容冲突')
  return {'invitation_id':str(prior['invitation_id']),'is_idempotent':True}
 session.execute(text("UPDATE dbo.FleetInvitation SET status='EXPIRED',resolved_at=:now WHERE enterprise_id=:e AND invited_user_id=:user AND status='PENDING' AND expires_at<=:now"),args)
 if session.execute(text("SELECT invitation_id FROM dbo.FleetInvitation WHERE enterprise_id=:e AND invited_user_id=:user AND status='PENDING'"),args).first():raise HTTPException(409,'已有未处理邀请，请等待司机回应或先撤销')
 key=session.execute(text('''INSERT dbo.FleetInvitation(request_id,enterprise_id,invited_user_id,invited_by_account_id,created_at,expires_at)
 OUTPUT inserted.invitation_id VALUES(:request,:e,:user,:actor,:now,DATEADD(day,7,:now))'''),args).scalar_one()
 audit(session,account,key,'FLEET_INVITE');return {'invitation_id':str(key),'is_idempotent':False}
@router.post('/enterprise/fleet-invitations/{key}/cancel')
def cancel(key:int,account=Depends(MANAGE),session=Depends(get_session)):
 now=lock(session)
 row=session.execute(text('SELECT * FROM dbo.FleetInvitation WITH (UPDLOCK,HOLDLOCK) WHERE invitation_id=:id AND enterprise_id=:e'),{'id':key,'e':account.enterprise_id}).mappings().one_or_none()
 if row is None:raise HTTPException(404,'邀请不存在或不属于当前企业')
 if row['status']=='CANCELLED':return {'is_idempotent':True}
 if row['status']!='PENDING' or row['expires_at']<=now:raise HTTPException(409,'邀请已处理或已过期，不能撤销')
 session.execute(text("UPDATE dbo.FleetInvitation SET status='CANCELLED',resolved_at=:now,resolved_by_account_id=:actor WHERE invitation_id=:id"),{'id':key,'now':now,'actor':account.account_id})
 audit(session,account,key,'INVITATION_CANCEL');return {'is_idempotent':False}
@router.get('/me/fleet-invitations')
def received(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(VIEW),session=Depends(get_session)):
 args={'user':account.user_id,'offset':(page-1)*size,'size':size}
 total=session.execute(text('SELECT COUNT(*) FROM dbo.FleetInvitation WHERE invited_user_id=:user'),args).scalar_one()
 rows=session.execute(text(f'''SELECT i.invitation_id,e.enterprise_name,i.created_at,i.expires_at,i.resolved_at,{STATE} status
 FROM dbo.FleetInvitation i JOIN dbo.EnterpriseProfile e ON e.enterprise_id=i.enterprise_id
 WHERE i.invited_user_id=:user ORDER BY i.invitation_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'''),args).mappings().all()
 return {'items':[values(r) for r in rows],'total':total,'page':page,'size':size}
@router.post('/me/fleet-invitations/{key}/respond')
def respond(key:int,body:Response,account=Depends(RESPOND),session=Depends(get_session)):
 now=lock(session)
 session.execute(text('SELECT user_id FROM dbo.UserProfile WITH (UPDLOCK,HOLDLOCK) WHERE user_id=:user'),{'user':account.user_id}).all()
 row=session.execute(text('SELECT * FROM dbo.FleetInvitation WITH (UPDLOCK,HOLDLOCK) WHERE invitation_id=:id AND invited_user_id=:user'),{'id':key,'user':account.user_id}).mappings().one_or_none()
 if row is None:raise HTTPException(404,'邀请不存在或不属于本人')
 if row['status']==body.decision:return {'fleet_member_id':row['fleet_member_id'],'is_idempotent':True}
 if row['status']!='PENDING' or row['expires_at']<=now:raise HTTPException(409,'邀请已处理、已撤销或已过期')
 member=None
 if body.decision=='ACCEPTED':
  if not session.execute(text("SELECT enterprise_id FROM dbo.EnterpriseProfile WHERE enterprise_id=:id AND status='ACTIVE'"),{'id':row['enterprise_id']}).first():raise HTTPException(409,'邀请企业当前不可加入')
  if session.execute(text('SELECT fleet_member_id FROM dbo.FleetMember WITH (UPDLOCK,HOLDLOCK) WHERE user_id=:user AND (left_at IS NULL OR left_at>:now)'),{'user':account.user_id,'now':now}).first():raise HTTPException(409,'你已有有效车队关系，请先完成原车队退队')
  member='FM'+uuid4().hex[:18].upper()
  try:session.execute(text('INSERT dbo.FleetMember(fleet_member_id,enterprise_id,user_id,joined_at) VALUES(:id,:e,:user,:now)'),{'id':member,'e':row['enterprise_id'],'user':account.user_id,'now':now})
  except IntegrityError as exc:session.rollback();raise HTTPException(409,'车队关系发生变化，请刷新核对') from exc
 session.execute(text('UPDATE dbo.FleetInvitation SET status=:status,resolved_at=:now,resolved_by_account_id=:actor,fleet_member_id=:member WHERE invitation_id=:id'),{'status':body.decision,'now':now,'actor':account.account_id,'member':member,'id':key})
 audit(session,account,key,'INVITATION_RESPOND');return {'fleet_member_id':member,'is_idempotent':False}
