"""Independent R01 application review; no tariff, credit or receipt side effects."""
import hashlib,json
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Query
from pydantic import BaseModel,Field,field_validator
from sqlalchemy import text
from evplatform.web.dependencies import get_session
from evplatform.web.service_access import staff_permission,values
from evplatform.web.enterprise_fleet_routes import receipt,finish
router=APIRouter()
REVIEW=staff_permission('ENTERPRISE_SERVICE_REVIEW','ALL','R01')
def fingerprint(row):
 keys=('application_id','enterprise_id','application_type','station_id','request_details','created_at')
 return hashlib.sha256(json.dumps({k:row[k] for k in keys},sort_keys=True,default=str,ensure_ascii=False).encode()).hexdigest()
@router.get('/admin/enterprise-service-applications')
def applications(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),status:Literal['PENDING','APPROVED','REJECTED']|None=None,account=Depends(REVIEW),session=Depends(get_session)):
 args={'status':status,'offset':(page-1)*size,'size':size}
 total=session.execute(text('SELECT COUNT(*) FROM dbo.EnterpriseServiceApplication WHERE (:status IS NULL OR status=:status)'),args).scalar_one()
 rows=session.execute(text('''SELECT a.*,e.enterprise_name,s.station_name,f.staff_name reviewer_name FROM dbo.EnterpriseServiceApplication a
 JOIN dbo.EnterpriseProfile e ON e.enterprise_id=a.enterprise_id LEFT JOIN dbo.ChargingStation s ON s.station_id=a.station_id
 LEFT JOIN dbo.StaffProfile f ON f.account_id=a.reviewed_by WHERE (:status IS NULL OR a.status=:status)
 ORDER BY a.created_at DESC,a.application_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'''),args).mappings().all()
 return {'items':[{**values(r),'fingerprint':fingerprint(r)} for r in rows],'total':total,'page':page,'size':size}
class Review(BaseModel):
 request_id:UUID
 decision:Literal['APPROVED','REJECTED']
 opinion:str=Field(min_length=1,max_length=500)
 expected_fingerprint:str=Field(pattern=r'^[0-9a-f]{64}$')
 @field_validator('opinion')
 @classmethod
 def trim(cls,v):
  if not v.strip():raise ValueError('请填写审核意见')
  return v.strip()
@router.post('/admin/enterprise-service-applications/{key}/review')
def review(key:int,body:Review,account=Depends(REVIEW),session=Depends(get_session)):
 row=session.execute(text('SELECT * FROM dbo.EnterpriseServiceApplication WITH (UPDLOCK,HOLDLOCK) WHERE application_id=:id'),{'id':key}).mappings().one_or_none()
 if row is None:raise HTTPException(404,'申请不存在')
 prior=receipt(session,account,'ENTERPRISE_SERVICE_REVIEW',body,key)
 if prior:return prior
 if fingerprint(row)!=body.expected_fingerprint:raise HTTPException(409,'申请内容已经变化，请刷新后重新核对')
 if row['status']!='PENDING':
  if row['status']==body.decision and row['decision']==body.opinion and row['reviewed_by']==account.account_id:return {'application_id':str(key),'status':row['status'],'is_idempotent':True}
  raise HTTPException(409,'申请已经处理，不能覆盖原审核结果')
 session.execute(text('UPDATE dbo.EnterpriseServiceApplication SET status=:status,reviewed_by=:actor,reviewed_at=SYSDATETIME(),decision=:opinion WHERE application_id=:id'),{'id':key,'status':body.decision,'actor':account.account_id,'opinion':body.opinion})
 return finish(session,account,'ENTERPRISE_SERVICE_REVIEW','EnterpriseServiceApplication',key,body,{'application_id':str(key),'status':body.decision})
