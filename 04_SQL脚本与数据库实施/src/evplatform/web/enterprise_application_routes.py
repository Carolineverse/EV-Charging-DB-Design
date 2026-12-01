"""Enterprise service requests: each application type has its own permission."""
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Query
from pydantic import BaseModel,Field,field_validator
from sqlalchemy import text
from evplatform.enterprise import submit_service_application
from evplatform.web.dependencies import get_session,current_account
from evplatform.web.enterprise_fleet_routes import begin_write,receipt,finish
from evplatform.web.service_access import values
router=APIRouter()
PERMISSIONS={'CORPORATE':'CORPORATE_SETTLEMENT_APPLY','ENTERPRISE_PRICE':'ENTERPRISE_PRICE_APPLY'}
def allowed(account=Depends(current_account)):
 if account.role_code!='R05' or not account.enterprise_id:raise HTTPException(403,'仅有效企业账号可办理')
 types=[t for t,p in PERMISSIONS.items() if account.scope_for(p)=='ENTERPRISE']
 if not types:raise HTTPException(403,'没有企业服务申请权限')
 return account
class Application(BaseModel):
 request_id:UUID
 application_type:Literal['CORPORATE','ENTERPRISE_PRICE']
 station_id:str|None=Field(default=None,min_length=1,max_length=20)
 request_details:str=Field(min_length=1,max_length=1000)
 @field_validator('request_details')
 @classmethod
 def trim(cls,v):
  if not v.strip():raise ValueError('请填写申请说明')
  return v.strip()
def types_for(account):return [t for t,p in PERMISSIONS.items() if account.scope_for(p)=='ENTERPRISE']
def scope(account):
 types=types_for(account)
 return "a.enterprise_id=:enterprise AND a.application_type IN ("+','.join("'"+t+"'" for t in types)+")"
@router.get('/enterprise/service-applications/options')
def options(account=Depends(allowed),session=Depends(get_session)):
 rows=[]
 if 'ENTERPRISE_PRICE' in types_for(account) and account.scope_for('STATION_VIEW')=='PUBLIC':
  rows=session.execute(text("SELECT station_id,station_name,address FROM dbo.ChargingStation WHERE status='OPERATING' ORDER BY station_name,station_id")).mappings().all()
 return {'application_types':types_for(account),'stations':[values(r) for r in rows]}
@router.get('/enterprise/service-applications')
def applications(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(allowed),session=Depends(get_session)):
 args={'enterprise':account.enterprise_id,'offset':(page-1)*size,'size':size}
 total=session.execute(text('SELECT COUNT(*) FROM dbo.EnterpriseServiceApplication a WHERE '+scope(account)),args).scalar_one()
 rows=session.execute(text('''SELECT a.application_id,a.application_type,a.station_id,s.station_name,a.request_details,a.status,a.created_at,a.reviewed_at,a.decision
 FROM dbo.EnterpriseServiceApplication a LEFT JOIN dbo.ChargingStation s ON s.station_id=a.station_id
 WHERE '''+scope(account)+''' ORDER BY a.created_at DESC,a.application_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'''),args).mappings().all()
 return {'items':[values(r) for r in rows],'total':total,'page':page,'size':size}
@router.post('/enterprise/service-applications')
def create(body:Application,account=Depends(allowed),session=Depends(get_session)):
 if account.scope_for(PERMISSIONS[body.application_type])!='ENTERPRISE':raise HTTPException(403,'没有该类申请权限')
 begin_write(session,account)
 prior=receipt(session,account,'ENTERPRISE_SERVICE_APPLY',body)
 if prior:return prior
 if body.application_type=='CORPORATE' and body.station_id is not None:raise HTTPException(422,'对公月结申请不指定场站')
 if body.application_type=='ENTERPRISE_PRICE':
  if account.scope_for('STATION_VIEW')!='PUBLIC':raise HTTPException(403,'没有公共场站选择权限')
  if not body.station_id:raise HTTPException(422,'专属价格申请必须选择场站')
  if not session.execute(text("SELECT station_id FROM dbo.ChargingStation WITH (HOLDLOCK) WHERE station_id=:id AND status='OPERATING'"),{'id':body.station_id}).first():raise HTTPException(409,'场站不存在或当前不可申请，请刷新')
 key=submit_service_application(session,enterprise_id=account.enterprise_id,application_type=body.application_type,station_id=body.station_id,request_details=body.request_details)
 return finish(session,account,'ENTERPRISE_SERVICE_APPLY','EnterpriseServiceApplication',key,body,{'application_id':str(key),'status':'PENDING'})
