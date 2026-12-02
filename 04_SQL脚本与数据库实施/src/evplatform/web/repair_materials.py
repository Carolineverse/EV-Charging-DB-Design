"""Immutable repair packets and per-submission parts, without stock accounting."""
import json
import os
from uuid import UUID
from fastapi import HTTPException
from sqlalchemy import text
from evplatform.web.feedback_routes import digest


def storage(s):
    return s.execute(text("SELECT CASE WHEN OBJECT_ID('dbo.WorkOrderRepairSubmission','U') IS NOT NULL AND OBJECT_ID('dbo.WorkOrderPartItem','U') IS NOT NULL THEN 1 ELSE 0 END")).scalar_one()==1


def enabled(s):
    return os.getenv('EV_STRUCTURED_PARTS_ENABLED')=='1' and storage(s) and s.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'


def items(s,key):
    rows=s.execute(text('''SELECT part_name name,specification,quantity,replacement_reason reason,replaced_at
        FROM dbo.WorkOrderPartItem WITH(HOLDLOCK) WHERE submission_id=:id ORDER BY line_number'''),{'id':str(key)}).mappings().all()
    return [dict(row) for row in rows]


def payload(order,actor,previous,arrival,result,parts):
    return {'work_order_id':int(order),'submitted_by':int(actor),'previous_submission_id':str(UUID(str(previous))) if previous else None,
        'arrival_at':arrival.isoformat(timespec='milliseconds'),'result':result,
        'parts':[dict(p, replaced_at=p['replaced_at'].isoformat(timespec='milliseconds')) for p in parts]}


def current(s,order):
    if not storage(s):return None
    rows=s.execute(text('''SELECT x.* FROM dbo.WorkOrderRepairSubmission x WITH(HOLDLOCK)
        WHERE x.work_order_id=:id AND NOT EXISTS(SELECT 1 FROM dbo.WorkOrderRepairSubmission y WITH(HOLDLOCK)
            WHERE y.previous_submission_id=x.submission_id)'''),{'id':order}).mappings().all()
    if len(rows)>1:raise HTTPException(409,'维修提交历史存在分叉，请先核实')
    if not rows:return None
    row=dict(rows[0]);row['parts']=items(s,row['submission_id'])
    actual=digest(payload(row['work_order_id'],row['submitted_by'],row['previous_submission_id'],row['arrival_at_snapshot'],row['result_snapshot'],row['parts']))
    if actual!=row['payload_hash']:raise HTTPException(409,'维修材料与提交快照不一致，请先核实')
    proof=s.execute(text("""SELECT after_data FROM dbo.OperationLog WITH(HOLDLOCK) WHERE object_type='WorkOrder'
        AND object_id=:order AND action_code='PARTS_SUBMIT' AND actor_account_id=:actor
        AND JSON_VALUE(after_data,'$.submission_id')=:id"""),{'order':str(order),'actor':row['submitted_by'],'id':str(UUID(str(row['submission_id'])))}).scalar_one_or_none()
    if not proof or json.loads(proof).get('payload_hash')!=actual:raise HTTPException(409,'缺少可追溯的维修材料提交依据')
    return row


def detail(s,order):
    if not storage(s):return {'enabled':False,'current':None,'history':[]}
    latest=current(s,order)
    rows=s.execute(text('''SELECT submission_id,previous_submission_id,submitted_at,result_snapshot,payload_hash FROM dbo.WorkOrderRepairSubmission
        WHERE work_order_id=:id ORDER BY submitted_at,submission_id'''),{'id':order}).mappings().all()
    nodes={str(UUID(str(r['submission_id']))):r for r in rows}
    def depth(row):
        seen=set();number=0
        while row['previous_submission_id']:
            key=str(UUID(str(row['previous_submission_id'])))
            if key in seen or key not in nodes:raise HTTPException(409,'维修提交关联异常，请核实历史')
            seen.add(key);number+=1;row=nodes[key]
        return number
    rows=sorted(rows,key=depth)
    return {'enabled':enabled(s),'current':latest,'history':[dict(r,parts=items(s,r['submission_id'])) for r in rows]}


def verify_review(s,order,expected):
    row=current(s,order['work_order_id'])
    if row:
        if expected!=row['payload_hash']:raise HTTPException(409,'维修材料已变化或未核对，请刷新后重新复核')
        if order['result']!=row['result_snapshot'] or (order['parts_replaced'] or '')!=row['parts_summary_snapshot']:
            raise HTTPException(409,'工单摘要与本次维修提交不一致')
    elif expected:raise HTTPException(409,'该工单没有对应的结构化提交')
    return row
