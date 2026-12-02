import json
from uuid import UUID,uuid4
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import text
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session,require_permission
from evplatform.web.inspection_contracts import ReplacementItem,validate_occurrence
from evplatform.web.maintenance_routes import lock_assigned,apply_repair,RepairRequest
from evplatform.web.settlement_generation_routes import lock
from evplatform.web.settlement_supplement_routes import writing
from evplatform.web.feedback_routes import digest
from evplatform.web import repair_materials as materials

router=APIRouter()


class Submission(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    request_id:UUID
    result:str=Field(min_length=1,max_length=1000)
    parts:list[ReplacementItem]=Field(default_factory=list,max_length=50)


@router.post('/workorders/{key}/repair-materials')
def submit(key:int,body:Submission,account=Depends(require_permission('WORKORDER_UPDATE','ASSIGNED',roles=('R02',))),session=Depends(get_session)):
    if not materials.enabled(session):raise HTTPException(503,'结构化维修提交尚未启用')
    with writing(session):
        lock(session,'repair-request:'+str(body.request_id))
        row=lock_assigned(session,account,key,alarm_first=True)
        if body.parts and account.scope_for('PARTS_REPLACEMENT_RECORD')!='ASSIGNED':raise HTTPException(403,'缺少备件更换记录权限')
        parts=[p.model_dump() for p in body.parts]
        for part in parts:
            part['replaced_at']=part['replaced_at'].replace(microsecond=part['replaced_at'].microsecond//1000*1000)
        prior=session.execute(text('SELECT * FROM dbo.WorkOrderRepairSubmission WHERE request_id=:id'),{'id':str(body.request_id)}).mappings().one_or_none()
        if prior:
            actual=digest(materials.payload(key,account.account_id,prior['previous_submission_id'],prior['arrival_at_snapshot'],body.result,parts))
            if prior['work_order_id']!=key or prior['submitted_by']!=account.account_id or actual!=prior['payload_hash']:raise HTTPException(409,'请求编号已用于其他维修材料')
            return {'work_order_id':str(key),'submission_id':str(prior['submission_id']),'is_idempotent':True}
        if row['status']!='PROCESSING' or row['arrival_at'] is None or row['repaired_at'] is not None:raise HTTPException(409,'仅已到场的在修工单可以提交')
        now=session.execute(text('SELECT SYSDATETIME()')).scalar_one()
        for part in parts:
            try:validate_occurrence(part['replaced_at'],now,row['arrival_at'])
            except ValueError as exc:raise HTTPException(422,str(exc)) from exc
        old=materials.current(session,key);previous=old['submission_id'] if old else None
        hashed=digest(materials.payload(key,account.account_id,previous,row['arrival_at'],body.result,parts))
        summary='；'.join(p['name']+'（'+p['specification']+'）×'+str(p['quantity']) for p in parts)
        if len(summary)>300:summary='共'+str(len(parts))+'项备件，详见本次提交明细'
        sid=str(uuid4())
        session.execute(text('''INSERT dbo.WorkOrderRepairSubmission(submission_id,request_id,work_order_id,submitted_by,
            previous_submission_id,arrival_at_snapshot,result_snapshot,parts_summary_snapshot,payload_hash)
            VALUES(:sid,:request,:order,:actor,:previous,:arrival,:result,:summary,:hash)'''),
            {'sid':sid,'request':str(body.request_id),'order':key,'actor':account.account_id,'previous':str(previous) if previous else None,
                'arrival':row['arrival_at'],'result':body.result,'summary':summary,'hash':hashed})
        for number,part in enumerate(parts,1):
            session.execute(text('''INSERT dbo.WorkOrderPartItem(submission_id,line_number,part_name,specification,quantity,replacement_reason,replaced_at)
                VALUES(:sid,:line,:name,:specification,:quantity,:reason,:replaced_at)'''),dict(part,sid=sid,line=number))
        log_operation(session,'C','WorkOrder',key,'PARTS_SUBMIT',actor_account_id=account.account_id,
            after_data=json.dumps({'submission_id':sid,'request_id':str(body.request_id),'payload_hash':hashed},ensure_ascii=False))
        apply_repair(key,RepairRequest(result=body.result,parts_replaced=summary),account,session)
        return {'work_order_id':str(key),'submission_id':sid,'is_idempotent':False}
