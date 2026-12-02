"""Approved inspection/parts input rules; persistence is wired separately."""
from datetime import datetime
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator


class InspectionSubmission(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    pile_id:str=Field(min_length=1,max_length=20)
    gun_id:str|None=Field(default=None,min_length=1,max_length=20)
    inspected_at:datetime
    result:Literal['NORMAL','ABNORMAL','INCOMPLETE']
    evidence:str=Field(min_length=1,max_length=500)
    reason:str=Field(default='',max_length=300)

    @model_validator(mode='after')
    def explained(self):
        if self.result in ('ABNORMAL','INCOMPLETE') and not self.reason:
            raise ValueError('发现异常或无法完成检查时必须填写原因')
        return self


class ReplacementItem(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    name:str=Field(min_length=1,max_length=80)
    specification:str=Field(min_length=1,max_length=120)
    quantity:int=Field(strict=True,gt=0,lt=2**31)
    reason:str=Field(min_length=1,max_length=300)
    replaced_at:datetime


def validate_occurrence(actual:datetime,server_now:datetime,arrival_at:datetime|None=None):
    """Use database time supplied by the caller, never the browser clock."""
    if actual.tzinfo!=server_now.tzinfo:
        raise ValueError('实际时间与服务器时间须采用相同时间口径')
    if actual>server_now:raise ValueError('实际发生时间不能晚于服务器当前时间')
    if arrival_at is not None and actual<arrival_at:raise ValueError('备件更换时间不能早于本次到场时间')
