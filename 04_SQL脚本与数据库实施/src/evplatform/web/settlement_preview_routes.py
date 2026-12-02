"""Assigned station/month generation preview. No settlement writes."""
from datetime import date,datetime
from decimal import Decimal
import hashlib
import os
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query
from sqlalchemy import text
from evplatform.web.dependencies import get_session
from evplatform.web.service_access import staff_permission,values

router=APIRouter()
ACCESS=staff_permission('SETTLEMENT_GENERATE','ASSIGNED','R03')
ASSIGNED="""a.case_type='SETTLEMENT_GENERATE' AND a.assigned_account_id=:actor
 AND a.effective_from<=:now AND (a.effective_to IS NULL OR a.effective_to>:now)"""
REASONS={
 'MISSING_END_TIME':'充电尚未结束','NOT_PRICED':'尚未完成核价',
 'ZERO_ENERGY_EVIDENCE_REQUIRED':'零电量订单需要核验证据','FEE_INPUT_MISMATCH':'计费依据不一致',
 'NOT_SETTLED':'订单尚未结清','PAYMENT_TOTAL_MISMATCH':'支付流水合计与订单不一致',
 'PAYMENT_INSUFFICIENT':'实付金额不足','REFUND_TOTAL_MISMATCH':'退款流水与订单不一致',
 'REFUND_PROCESSING':'存在处理中退款','PRE_SETTLE_REFUND':'存在成功退款，需要复核',
 'ENTERPRISE_RECEIPT_MISSING':'缺少企业收款依据','ENTERPRISE_RECEIPT_MISMATCH':'企业收款依据不一致',
 'ENTERPRISE_REFUND_CHECK_REQUIRED':'需要核验企业退款','INELIGIBLE':'当前不满足结算条件',
 'REVIEW_REQUIRED':'需要人工复核',
}

def generation_enabled(session):
    return os.getenv('EV_SETTLEMENT_GENERATION_ENABLED')=='1' and session.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'

def fingerprint(session,params,rates,assignment,existing):
    from evplatform.web.tariff_review_routes import encoded
    digest=hashlib.sha256(encoded({'rates':[dict(r) for r in rates],'assignment':assignment,
        'existing':dict(existing) if existing else None}).encode())
    # View hint propagates to source tables and holds evidence until this transaction ends.
    rows=session.execute(text('''SELECT v.*,CASE WHEN EXISTS(SELECT 1 FROM dbo.SettlementDetail d WITH(HOLDLOCK)
        WHERE d.order_id=v.order_id) THEN 1 ELSE 0 END already_included
        FROM dbo.v_OrderSettlementSource v WITH(HOLDLOCK)
        WHERE v.station_id=:station AND v.ended_at>=:start AND v.ended_at<:end ORDER BY v.order_id'''),params).mappings()
    for row in rows:
        value=dict(row);value.pop('eligibility_checked_at',None)
        digest.update(encoded(value).encode());digest.update(b'\n')
    return digest.hexdigest()


def month_bounds(month):
    try:
        if len(month)!=6 or not month.isascii() or not month.isdigit():raise ValueError()
        start=date(int(month[:4]),int(month[4:]),1)
        end=date(start.year+1,1,1) if start.month==12 else date(start.year,start.month+1,1)
        return start,end
    except ValueError:raise HTTPException(422,'请选择有效账期')


@router.get('/settlement-generation/options')
def options(account=Depends(ACCESS),session=Depends(get_session)):
    now=session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    rows=session.execute(text(f'''SELECT DISTINCT s.station_id,s.station_name,RIGHT(a.case_id,6) period_month
        FROM dbo.ServiceCaseAssignment a JOIN dbo.ChargingStation s
        ON a.case_id=s.station_id+'|'+RIGHT(a.case_id,6) WHERE {ASSIGNED}
        ORDER BY period_month DESC,s.station_id'''),{'actor':account.account_id,'now':now}).mappings().all()
    return {'items':[values(r) for r in rows],'server_time':now}


@router.get('/settlement-generation/preview')
def preview(station_id:str=Query(min_length=1,max_length=20),period_month:str=Query(min_length=6,max_length=6),
            category:Literal['ALL','ELIGIBLE','INCLUDED','EXCLUDED']='ALL',page:int=Query(1,ge=1),
            size:int=Query(20,ge=1,le=100),account=Depends(ACCESS),session=Depends(get_session)):
    start,end=month_bounds(period_month)
    now=session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    params={'actor':account.account_id,'now':now,'station':station_id,'month':period_month,'start':start,'end':end}
    allowed=session.execute(text(f'''SELECT TOP(1) a.case_assignment_id,a.effective_from,a.effective_to
        FROM dbo.ServiceCaseAssignment a WITH(HOLDLOCK)
        WHERE {ASSIGNED} AND a.case_id=:station+'|'+:month ORDER BY a.case_assignment_id'''),params).mappings().first()
    if allowed is None:raise HTTPException(404,'该场站账期未分派给你，或分派已失效')
    station=session.execute(text('SELECT station_name,operator_id FROM dbo.ChargingStation WHERE station_id=:station'),params).mappings().one_or_none()
    if station is None:raise HTTPException(404,'场站不存在')
    existing=session.execute(text('SELECT settlement_id,assigned_account_id FROM dbo.SettlementStatement WHERE station_id=:station AND period_month=:month'),params).mappings().one_or_none()
    rates=session.execute(text('''SELECT rate_id,station_id,operator_id,platform_rate FROM dbo.OperatorSettlementRate
       WHERE status='ACTIVE' AND effective_from<=:start AND (effective_to IS NULL OR effective_to>:start)
       AND (station_id=:station OR (station_id IS NULL AND operator_id=:operator)) ORDER BY rate_id'''),{**params,'operator':station['operator_id']}).mappings().all()
    local=[r for r in rates if r['station_id']==station_id]
    default=[r for r in rates if r['station_id'] is None]
    blockers=[]
    rate=None
    if len(local)>1 or len(default)>1:blockers.append('结算费率有效区间重叠，请核实配置')
    elif not local and not default:blockers.append('账期月初未配置有效结算费率')
    else:rate=(local or default)[0]['platform_rate']
    if existing:blockers.append('该场站账期已生成结算单，不可重复生成')
    if end>now.date():blockers.append('账期尚未结束，当前仅供核对')
    # Same eligibility, ending-month and not-already-included conditions as usp_GenerateSettlement.
    cte='''WITH classified AS (SELECT v.order_id,v.energy_kwh,v.electricity_base,v.service_base,
      v.minimum_adjustment,v.ended_at,v.settled_at,
      CASE WHEN EXISTS(SELECT 1 FROM dbo.SettlementDetail d WHERE d.order_id=v.order_id) THEN 'INCLUDED'
           WHEN v.is_settleable=1 AND v.settled_at<=:now THEN 'ELIGIBLE' ELSE 'EXCLUDED' END category,
      CASE WHEN EXISTS(SELECT 1 FROM dbo.SettlementDetail d WHERE d.order_id=v.order_id) THEN N'已纳入结算'
           WHEN v.is_settleable=1 AND v.settled_at<=:now THEN N'符合当前纳入条件'
           ELSE COALESCE(v.unsettleable_reason,N'尚未结清或结清时间晚于当前时间') END reason
      FROM dbo.v_OrderSettlementSource v WHERE v.station_id=:station AND v.ended_at>=:start AND v.ended_at<:end)
    '''
    counts=session.execute(text(cte+'''SELECT category,COUNT(*) count,
       SUM(electricity_base+service_base+minimum_adjustment) gross,
       SUM(CAST(ROUND((service_base+minimum_adjustment)*:rate,2) AS decimal(19,2))) platform_fee
       FROM classified GROUP BY category'''),{**params,'rate':rate}).mappings().all()
    count_map={r['category']:r for r in counts}
    eligible=count_map.get('ELIGIBLE')
    if eligible is None:blockers.append('当前没有符合条件且未入单的订单')
    condition='' if category=='ALL' else 'WHERE category=:category'
    total=sum(r['count'] for r in counts) if category=='ALL' else count_map.get(category,{}).get('count',0)
    rows=session.execute(text(cte+f'''SELECT * FROM classified {condition} ORDER BY ended_at,order_id
        OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'''),{**params,'category':category,'offset':(page-1)*size,'size':size}).mappings().all()
    gross=eligible['gross'] if eligible else Decimal('0.00')
    fee=(eligible['platform_fee'] if eligible else Decimal('0.00')) if rate is not None else None
    items=[]
    for row in rows:
        item=values(row)
        if item['reason'] in REASONS:item['reason']=REASONS[item['reason']]
        elif item['reason'] and item['reason'].isascii():item['reason']='当前结算来源需要人工核实'
        items.append(item)
    return {'station_name':station['station_name'],'period_month':period_month,'checked_at':now,
      'counts':{k:count_map.get(k,{}).get('count',0) for k in ('ELIGIBLE','INCLUDED','EXCLUDED')},
      'platform_rate':str(rate) if rate is not None else None,'gross_amount':str(gross) if gross is not None else None,
      'platform_fee':str(fee) if fee is not None else None,
      'estimated_payable':str(gross-fee) if gross is not None and fee is not None else None,
      'blockers':blockers,'generation_enabled':generation_enabled(session),
      'preview_hash':fingerprint(session,params,rates,dict(allowed),existing),
      'existing_settlement_id':str(existing['settlement_id']) if existing and existing['assigned_account_id']==account.account_id else None,
      'items':items,'total':total,'page':page,'size':size}
