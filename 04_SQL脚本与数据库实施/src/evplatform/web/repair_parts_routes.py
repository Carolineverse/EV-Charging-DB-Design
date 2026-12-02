import json
from typing import Literal
from uuid import UUID,uuid4
from fastapi import APIRouter,Depends,HTTPException,Query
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
from evplatform.web.business_routes import ENGINEER_WORKORDER_SCOPE
from evplatform.web.service_access import staff_permission,values

router=APIRouter()


@router.get('/engineer/parts-replacements')
def listing(kind:Literal['STRUCTURED','LEGACY']='STRUCTURED',page:int=Query(1,ge=1,le=1000000),
            work_order_id:int|None=Query(None,gt=0,lt=2**63),
            account=Depends(staff_permission('PARTS_REPLACEMENT_RECORD','ASSIGNED','R02')),
            session=Depends(get_session)):
    if account.scope_for('WORKORDER_VIEW')!='ASSIGNED':raise HTTPException(403,'缺少本人工单查看权限')
    ready=materials.storage(session)
    args={'staff':account.staff_id,'actor':account.account_id,'order':work_order_id,'offset':(page-1)*20}
    base='''FROM dbo.WorkOrder w JOIN dbo.Alarm a ON a.alarm_id=w.alarm_id
        JOIN dbo.ChargingPile p ON p.pile_id=a.pile_id
        JOIN dbo.ChargingStation s ON s.station_id=p.station_id '''
    scope='('+ENGINEER_WORKORDER_SCOPE+') AND (:order IS NULL OR w.work_order_id=:order)'
    if kind=='STRUCTURED':
        if not ready:return {'items':[],'total':0,'page':page,'storage_ready':False,'kind':kind}
        source=base+''' JOIN dbo.WorkOrderRepairSubmission x ON x.work_order_id=w.work_order_id
            JOIN dbo.WorkOrderPartItem i ON i.submission_id=x.submission_id
            WHERE x.submitted_by=:actor AND NOT EXISTS(SELECT 1 FROM dbo.WorkOrderRepairSubmission y
                WHERE y.previous_submission_id=x.submission_id) AND '''+scope
        select='''SELECT w.work_order_id,w.status work_order_status,p.pile_id,a.gun_id,s.station_name,
            x.submission_id,x.submitted_at,i.line_number,i.part_name,i.specification,i.quantity,
            i.replacement_reason,i.replaced_at '''
        order=' ORDER BY x.submitted_at DESC,x.submission_id,i.line_number'
    else:
        source=base+''' WHERE NULLIF(LTRIM(RTRIM(w.parts_replaced)),N'') IS NOT NULL AND '''+scope
        if ready:source+=' AND NOT EXISTS(SELECT 1 FROM dbo.WorkOrderRepairSubmission x WHERE x.work_order_id=w.work_order_id)'
        select='''SELECT w.work_order_id,w.status work_order_status,p.pile_id,a.gun_id,s.station_name,
            w.repaired_at submitted_at,w.parts_replaced '''
        order=' ORDER BY w.work_order_id DESC'
    total=session.execute(text('SELECT COUNT(*) '+source),args).scalar_one()
    rows=session.execute(text(select+source+order+' OFFSET :offset ROWS FETCH NEXT 20 ROWS ONLY'),args).mappings().all()
    return {'items':[values(r) for r in rows],'total':total,'page':page,'storage_ready':ready,'kind':kind}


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
