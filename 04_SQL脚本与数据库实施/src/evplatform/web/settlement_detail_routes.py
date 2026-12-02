"""Read-only settlement evidence. Never repairs snapshots or adjusts amounts."""
from decimal import Decimal
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy import text
from evplatform.web.dependencies import get_session, require_permission
from evplatform.web.settlement_income import detail_source

router=APIRouter()
ACCESS=require_permission('SETTLEMENT_VIEW','ALL','ASSIGNED',roles=('R01','R03'))


def present(row):
    return {k:str(v) if v is not None and (isinstance(v,Decimal) or k.endswith('_id')) else v for k,v in dict(row).items()}


@router.get('/settlements/{settlement_id}')
def detail(settlement_id:int=Path(ge=1,le=9223372036854775807),
           section:Literal['orders','differences','carryovers']='orders',
           page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),
           account=Depends(ACCESS),session=Depends(get_session)):
    expected='ALL' if account.role_code=='R01' else 'ASSIGNED'
    if account.scope_for('SETTLEMENT_VIEW')!=expected:raise HTTPException(403,'结算数据范围与当前角色不匹配')
    params={'id':settlement_id,'actor':account.account_id,'all':int(expected=='ALL')}
    # Keep the authorized assignment stable until the request transaction ends.
    header=session.execute(text('''SELECT v.*,s.assigned_account_id,s.created_at
        FROM dbo.SettlementStatement s WITH(HOLDLOCK)
        JOIN dbo.v_SettlementLedger v ON v.settlement_id=s.settlement_id
        WHERE s.settlement_id=:id AND (:all=1 OR s.assigned_account_id=:actor)'''),params).mappings().one_or_none()
    if header is None:raise HTTPException(404,'结算单不存在或不在获派范围内')
    if section=='orders':
        order_source=detail_source(session)
        supplement_columns='d.supplement_id,d.source_period_month,' if order_source=='dbo.v_SettlementOrderIncome' else 'NULL supplement_id,NULL source_period_month,'
        source='dbo.SettlementDetail d'
        predicate='d.settlement_id=:id'
        query=f'''SELECT {supplement_columns}d.detail_id,d.order_id,d.ended_at_snapshot,d.settled_at_snapshot,d.energy_snapshot,
          d.electricity_base,d.service_base,d.minimum_adjustment,d.settlement_source,d.refund_state_snapshot,
          v.order_id current_source_order_id,v.station_id current_station_id,v.energy_kwh current_energy,
          v.electricity_base current_electricity,v.service_base current_service,
          v.minimum_adjustment current_minimum,v.is_settleable,v.unsettleable_reason,
          v.successful_refund_amount,v.processing_refund_amount,v.refund_state_snapshot current_refund_state,
          v.ended_at current_ended_at,v.settled_at current_settled_at,v.settlement_source current_source,
          d.eligibility_checked_at
          FROM {order_source} d LEFT JOIN dbo.v_OrderSettlementSource v ON v.order_id=d.order_id
          WHERE d.settlement_id=:id ORDER BY d.detail_id'''
    elif section=='differences':
        source='dbo.ReconciliationDifference d';predicate='d.settlement_id=:id'
        query='''SELECT d.difference_id,d.order_id,d.difference_type,d.difference_amount,d.status,
          d.resolution,d.created_at,d.reviewed_at,d.refund_id FROM dbo.ReconciliationDifference d
          WHERE d.settlement_id=:id ORDER BY d.difference_id'''
    else:
        source='dbo.SettlementCarryoverAdjustment d';predicate='(d.original_settlement_id=:id OR d.target_settlement_id=:id)'
        # Do not disclose the other settlement's contents or assignee.
        query='''SELECT d.carryover_adjustment_id,d.refund_id,d.target_period_month,d.adjustment_amount,
          d.status,d.created_at,d.approved_at,
          CASE WHEN d.original_settlement_id=:id THEN 'OUTGOING' ELSE 'INCOMING' END direction
          FROM dbo.SettlementCarryoverAdjustment d
          WHERE (d.original_settlement_id=:id OR d.target_settlement_id=:id) ORDER BY d.carryover_adjustment_id'''
    total=session.execute(text(f'SELECT COUNT(*) FROM {source} WHERE {predicate}'),params).scalar_one()
    rows=session.execute(text(query+' OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'),
                         {**params,'offset':(page-1)*size,'size':size}).mappings().all()
    items=[]
    for row in rows:
        value=present(row)
        if section=='orders':
            issues=[]
            if row['current_source_order_id'] is None:issues.append('当前结算来源缺失')
            else:
                if not row['is_settleable']:issues.append(row['unsettleable_reason'] or '当前来源不满足纳入条件')
                pairs=(('energy_snapshot','current_energy'),('electricity_base','current_electricity'),
                       ('service_base','current_service'),('minimum_adjustment','current_minimum'),
                       ('ended_at_snapshot','current_ended_at'),('settled_at_snapshot','current_settled_at'),
                       ('settlement_source','current_source'),('refund_state_snapshot','current_refund_state'))
                if any(row[a]!=row[b] for a,b in pairs):issues.append('当前来源与生成时快照存在变化')
                if row['current_station_id']!=header['station_id']:issues.append('当前来源场站与结算场站不一致')
            value['checks']=issues
        items.append(value)
    return {'summary':present(header),'section':section,'items':items,'total':total,'page':page,'size':size,
            'notice':'当前来源仅供核对；退款或后续处理可能造成变化，不自动改写历史结算。'}
