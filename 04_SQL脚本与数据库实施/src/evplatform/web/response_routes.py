from datetime import datetime
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends
from pydantic import BaseModel,Field,field_validator
from evplatform.workorder_response import urge
from evplatform.web.dependencies import get_session,require_permission
router=APIRouter()
class UrgeRequest(BaseModel):
    request_id:UUID
    phase:Literal['ACCEPT','ARRIVAL']
    engineer_staff_id:str=Field(min_length=1,max_length=20)
    assigned_at:datetime
    @field_validator('assigned_at')
    @classmethod
    def local_clock(cls,v):
        if v.tzinfo is not None:raise ValueError('请使用服务器本地时间')
        return v.replace(microsecond=v.microsecond//1000*1000)
@router.post('/workorders/{order_id}/urge')
def send_urge(order_id:int,body:UrgeRequest,account=Depends(require_permission('WORKORDER_URGE','ALL',roles=('R01',))),session=Depends(get_session)):
    result=urge(session,order_id,account,body)
    session.commit()
    return result
