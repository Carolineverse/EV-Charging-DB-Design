from dataclasses import asdict
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text

from evplatform import charging_simulator as simulator
from evplatform.billing import PricingError
from evplatform.payments import PaymentError, record_payment
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session, require_permission

router=APIRouter()


class StartRequest(BaseModel):
    gun_id: str = Field(min_length=1,max_length=20)
    request_id: UUID


class AdvanceRequest(BaseModel):
    last_sample_id: str = Field(pattern=r"^\d+$",max_length=20)


class PaymentRequest(BaseModel):
    request_id: UUID
    amount: Decimal = Field(gt=0,max_digits=12,decimal_places=2)


@router.get("/charging/available")
def available(account=Depends(require_permission("CHARGING_START","SELF",roles=("R04",))),session=Depends(get_session)):
    simulator.require_simulator(session)
    rows=session.execute(text("""
        SELECT g.gun_id,g.status,g.max_output_power_kw,s.station_name,p.station_id,v.rule_version_id,
               v.minimum_amount,v.free_minutes FROM dbo.ChargingGun g JOIN dbo.ChargingPile p ON p.pile_id=g.pile_id
        JOIN dbo.ChargingStation s ON s.station_id=p.station_id JOIN dbo.BillingRuleVersion v ON v.station_id=s.station_id
        WHERE g.gun_id LIKE 'QH_SIM[_]%' AND v.enterprise_id IS NULL AND v.status='ACTIVE'
          AND v.effective_from<=SYSDATETIME() AND (v.effective_to IS NULL OR v.effective_to>SYSDATETIME())
        ORDER BY g.gun_id
    """)).mappings().all()
    tariffs=session.execute(text("""
        SELECT r.period_type,r.period_start_time,r.period_end_time,r.electricity_price,r.service_price
        FROM dbo.BillingRule r WHERE rule_version_id=9261201001 ORDER BY period_start_time
    """)).mappings().all()
    return {"mode":"COURSE_SIMULATOR","guns":[dict(r) for r in rows],"tariffs":[dict(r) for r in tariffs]}


@router.post("/charging",status_code=201)
def start(body:StartRequest,account=Depends(require_permission("CHARGING_START","SELF",roles=("R04",))),session=Depends(get_session)):
    order_id=simulator.start(session,account,body.gun_id,body.request_id)
    session.commit()
    return {"order_id":order_id,"mode":"COURSE_SIMULATOR"}


@router.get("/charging")
def recent(account=Depends(require_permission("CHARGING_PROGRESS_VIEW","SELF",roles=("R04",))),session=Depends(get_session)):
    simulator.require_simulator(session)
    rows=session.execute(text("""
        SELECT TOP(20) CONVERT(varchar(20),order_id) order_id,gun_id,status,start_time,energy_kwh
        FROM dbo.ChargingOrder WHERE user_id=:user AND order_type='PERSONAL' AND gun_id LIKE 'QH_SIM[_]%'
        ORDER BY order_id DESC
    """),{"user":account.user_id}).mappings().all()
    return {"items":[dict(r) for r in rows]}


@router.get("/charging/{order_id}")
def progress(order_id:int,account=Depends(require_permission("CHARGING_PROGRESS_VIEW","SELF",roles=("R04",))),session=Depends(get_session)):
    simulator.require_simulator(session)
    order=session.execute(text("""
        SELECT CONVERT(varchar(20),order_id) order_id,gun_id,status,start_time,end_time,energy_kwh,
               gross_amount,discount_amount,paid_amount,priced_at FROM dbo.ChargingOrder
        WHERE order_id=:id AND user_id=:user AND order_type='PERSONAL' AND gun_id LIKE 'QH_SIM[_]%'
    """),{"id":order_id,"user":account.user_id}).mappings().one_or_none()
    if order is None: raise HTTPException(404,"模拟订单不存在或不属于当前车主")
    rows=session.execute(text("""
        SELECT CONVERT(varchar(20),sample_id) sample_id,collected_at,cumulative_kwh,sample_type
        FROM dbo.ChargingMeterSample WHERE order_id=:id ORDER BY collected_at,sample_id
    """),{"id":order_id}).mappings().all()
    return {"order":{k:str(v) if isinstance(v,Decimal) else v for k,v in order.items()},
            "samples":[{k:str(v) if isinstance(v,Decimal) else v for k,v in r.items()} for r in rows],"mode":"COURSE_SIMULATOR"}


@router.post("/charging/{order_id}/advance")
def advance(order_id:int,body:AdvanceRequest,account=Depends(require_permission("CHARGING_START","SELF",roles=("R04",))),session=Depends(get_session)):
    simulator.require_simulator(session)
    order=simulator.lock_own_order(session,order_id,account.user_id)
    simulator.advance(session,order,body.last_sample_id)
    session.commit()
    return {"updated":True}


@router.post("/charging/{order_id}/stop")
def stop(order_id:int,account=Depends(require_permission("CHARGING_STOP","SELF",roles=("R04",))),session=Depends(get_session)):
    simulator.require_simulator(session)
    order=simulator.lock_own_order(session,order_id,account.user_id)
    try:
        simulator.stop(session,account,order)
    except PricingError as exc:
        session.rollback()
        raise HTTPException(409,"核价暂未完成，请核对计量采样与计费规则后重试") from exc
    session.commit()
    return {"order_id":str(order_id),"stopped":True}


@router.post("/orders/{order_id}/payments")
def pay(order_id:int,body:PaymentRequest,account=Depends(require_permission("PAYMENT_EXECUTE","SELF",roles=("R04",))),session=Depends(get_session)):
    owner=session.execute(text("""
        SELECT order_id FROM dbo.ChargingOrder WHERE order_id=:id AND user_id=:user AND order_type='PERSONAL'
    """),{"id":order_id,"user":account.user_id}).scalar_one_or_none()
    if owner is None: raise HTTPException(404,"订单不存在或不属于当前车主")
    try:
        result=record_payment(session,order_id=order_id,pay_channel="BALANCE",transaction_no="WEB-"+str(body.request_id),pay_amount=body.amount)
        if not result.is_idempotent:
            log_operation(session,"B","PaymentRecord",result.payment_id,"BALANCE_PAYMENT",actor_account_id=account.account_id)
        session.commit()
    except PaymentError as exc:
        session.rollback()
        raise HTTPException(409,"支付未完成，请检查订单应付金额及钱包可用余额") from exc
    return {**{k:str(v) if isinstance(v,Decimal) else v for k,v in asdict(result).items()},"payment_id":str(result.payment_id)}


@router.get("/wallet/transactions")
def wallet_transactions(page:int=Query(1,ge=1),size:int=Query(20,ge=1,le=100),
                        account=Depends(require_permission("BALANCE_VIEW","SELF",roles=("R04",))),session=Depends(get_session)):
    if not account.user_id: raise HTTPException(403,"车主档案未激活")
    params={"user":account.user_id,"offset":(page-1)*size,"size":size}
    total=session.execute(text("SELECT COUNT(*) FROM dbo.WalletTransaction WHERE user_id=:user"),params).scalar_one()
    rows=session.execute(text("""
        SELECT CONVERT(varchar(20),wallet_transaction_id) transaction_id,transaction_type,amount,balance_before,
               CONVERT(varchar(20),order_id) order_id,remark,transaction_at
        FROM dbo.WalletTransaction WHERE user_id=:user ORDER BY transaction_at DESC,wallet_transaction_id DESC
        OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY
    """),params).mappings().all()
    return {"items":[dict(r) for r in rows],"total":total,"page":page,"size":size}
