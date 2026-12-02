"""Enterprise monthly bill snapshots, constrained to the logged-in enterprise."""
from fastapi import APIRouter,Depends,HTTPException,Query
from sqlalchemy import text
from evplatform.web.dependencies import get_session
from evplatform.web.enterprise_fleet_routes import enterprise_permission
from evplatform.web.service_access import values
router=APIRouter()
VIEW=enterprise_permission('MONTHLY_BILL_VIEW')
@router.get('/enterprise/monthly-bills/{key}')
def detail(key:str,page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),account=Depends(VIEW),session=Depends(get_session)):
    args={'id':key,'enterprise':account.enterprise_id,'offset':(page-1)*size,'size':size}
    bill=session.execute(text('SELECT * FROM dbo.EnterpriseSettlement WHERE enterprise_settlement_id=:id AND enterprise_id=:enterprise'),args).mappings().one_or_none()
    if bill is None:raise HTTPException(404,'账单不存在或不属于当前企业')
    totals=session.execute(text('''SELECT COUNT(*) detail_count,COALESCE(SUM(payable_amount),0) detail_amount,COALESCE(SUM(energy_kwh),0) detail_energy
        FROM dbo.EnterpriseSettlementDetail WHERE enterprise_settlement_id=:id'''),args).mappings().one()
    source='''FROM dbo.v_A2EnterpriseMonthlyDetail d
        JOIN dbo.ChargingOrder o ON o.order_id=d.order_id AND o.order_type='ENTERPRISE'
        JOIN dbo.EnterpriseCardBinding b ON b.binding_id=o.binding_id AND b.fleet_member_id=d.fleet_member_id AND b.vehicle_id=d.vehicle_id
        JOIN dbo.EnterpriseCard c ON c.enterprise_card_id=b.enterprise_card_id AND c.enterprise_id=:enterprise
        JOIN dbo.FleetMember f ON f.fleet_member_id=d.fleet_member_id AND f.enterprise_id=:enterprise AND f.user_id=o.user_id
        JOIN dbo.Vehicle v ON v.vehicle_id=d.vehicle_id AND v.enterprise_id=:enterprise
        JOIN dbo.UserProfile u ON u.user_id=f.user_id
        WHERE d.enterprise_settlement_id=:id AND d.enterprise_id=:enterprise'''
    visible=session.execute(text('SELECT COUNT(*) '+source),args).scalar_one()
    rows=session.execute(text('''SELECT d.order_id,d.fleet_member_id,d.vehicle_id,COALESCE(u.real_name,N'未填写姓名') member_name,v.vehicle_model,
        d.detail_payable_amount,d.detail_energy_kwh,d.order_end_time,d.order_status,d.period_matches_order_end_month,
        d.detail_energy_matches_order,d.detail_amount_matches_order '''+source+'''
        ORDER BY d.order_end_time,d.order_id OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'''),args).mappings().all()
    flags=session.execute(text('''SELECT COUNT(*) FROM dbo.v_A2EnterpriseMonthlyDetail WHERE enterprise_settlement_id=:id AND enterprise_id=:enterprise
        AND (period_matches_order_end_month=0 OR detail_energy_matches_order=0 OR detail_amount_matches_order IS NULL OR detail_amount_matches_order=0)'''),args).scalar_one()
    consistent=(visible==totals['detail_count']==bill['total_order_count'] and totals['detail_amount']==bill['total_amount'] and totals['detail_energy']==bill['total_energy_kwh'] and flags==0)
    from evplatform.web.enterprise_monthly_generation_routes import provenance
    return {'bill':values(bill),'settlement_flow':'RECEIVABLE' if provenance(session,key) else 'LEGACY',
            'totals':values(totals),'consistent':consistent,'items':[values(r) for r in rows],'total':visible,'page':page,'size':size}
