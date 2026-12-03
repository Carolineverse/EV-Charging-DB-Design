from dataclasses import asdict
from decimal import Decimal
from uuid import UUID
import os

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text

from evplatform import charging
from evplatform.payments import PaymentError, record_payment
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session, require_permission

router=APIRouter()


class StartRequest(BaseModel):
    gun_id: str = Field(min_length=1,max_length=20)
    request_id: UUID
    rule_version_id: str = Field(pattern=r"^\d+$",max_length=19)
    coupon_checkout: bool = False


class PaymentRequest(BaseModel):
    request_id: UUID
    amount: Decimal = Field(gt=0,max_digits=12,decimal_places=2)


@router.get("/charging/available")
def available(account=Depends(require_permission("CHARGING_START","SELF",roles=("R04",))),session=Depends(get_session)):
    charging.require_local_device(session)
    rows=session.execute(text("""
        SELECT g.gun_id,g.status,g.max_output_power_kw,s.station_name,p.station_id,CONVERT(varchar(20),v.rule_version_id) rule_version_id,
               v.minimum_amount,v.free_minutes FROM dbo.ChargingGun g JOIN dbo.ChargingPile p ON p.pile_id=g.pile_id
        JOIN dbo.ChargingStation s ON s.station_id=p.station_id JOIN dbo.BillingRuleVersion v ON v.station_id=s.station_id
        WHERE g.gun_id LIKE 'QH_SIM[_]%' AND v.enterprise_id IS NULL AND v.status='ACTIVE'
          AND v.effective_from<=SYSDATETIME() AND (v.effective_to IS NULL OR v.effective_to>SYSDATETIME())
        ORDER BY g.gun_id
    """)).mappings().all()
    guns=[]
    for row in rows:
        tariffs=session.execute(text("""
            SELECT period_type,period_start_time,period_end_time,electricity_price,service_price
            FROM dbo.BillingRule WHERE rule_version_id=:version ORDER BY period_start_time
        """), {"version":row["rule_version_id"]}).mappings().all()
        guns.append({**dict(row),"label":charging.device_label(row["gun_id"]),
                     "station_name":charging.station_label(row["station_id"],row["station_name"]),
                     "tariffs":[dict(r) for r in tariffs]})
    return {"guns":guns,"coupon_checkout_enabled":os.getenv('EV_COUPON_CHECKOUT_ENABLED')=='1' and account.scope_for('COUPON_VIEW_SELF')=='SELF'}


@router.post("/charging",status_code=202)
def start(body:StartRequest,account=Depends(require_permission("CHARGING_START","SELF",roles=("R04",))),session=Depends(get_session)):
    order_id=charging.request_start(session,account,body.gun_id,body.request_id,body.rule_version_id,body.coupon_checkout)
    session.commit()
    return {"order_id":order_id,"accepted":True}


@router.get("/charging")
def recent(account=Depends(require_permission("CHARGING_PROGRESS_VIEW","SELF",roles=("R04",))),session=Depends(get_session)):
    rows=session.execute(text("""
        SELECT TOP(20) CONVERT(varchar(20),order_id) order_id,gun_id,status,start_time,energy_kwh
        FROM dbo.ChargingOrder WHERE user_id=:user AND order_type='PERSONAL' AND gun_id LIKE 'QH_SIM[_]%'
        ORDER BY order_id DESC
    """),{"user":account.user_id}).mappings().all()
    return {"items":[dict(r) for r in rows]}


@router.get("/charging/{order_id}")
def progress(order_id:int,account=Depends(require_permission("CHARGING_PROGRESS_VIEW","SELF",roles=("R04",))),session=Depends(get_session)):
    order=session.execute(text("""
        SELECT CONVERT(varchar(20),order_id) order_id,gun_id,status,start_time,end_time,energy_kwh,
               gross_amount,discount_amount,gross_amount-discount_amount payable_amount,paid_amount,priced_at,device_released_at FROM dbo.ChargingOrder
        WHERE order_id=:id AND user_id=:user AND order_type='PERSONAL' AND gun_id LIKE 'QH_SIM[_]%'
    """),{"id":order_id,"user":account.user_id}).mappings().one_or_none()
    if order is None: raise HTTPException(404,"订单不存在或不属于当前车主")
    rows=session.execute(text("""
        SELECT CONVERT(varchar(20),sample_id) sample_id,collected_at,cumulative_kwh,sample_type
        FROM dbo.ChargingMeterSample WHERE order_id=:id AND validation_status='VALID' ORDER BY collected_at,sample_id
    """),{"id":order_id}).mappings().all()
    commands=session.execute(text("""
        SELECT command_type,status,created_at,deadline_at,last_attempt_at,confirmed_at,last_error
        FROM dbo.OrderCommand WHERE order_id=:id ORDER BY command_id
    """),{"id":order_id}).mappings().all()
    from evplatform.device_service import awaits_coupon_checkout
    return {"coupon_checkout":awaits_coupon_checkout(session,order_id),"order":{**{k:str(v) if isinstance(v,Decimal) else v for k,v in order.items()},"gun_label":charging.device_label(order["gun_id"])},
            "samples":[{k:str(v) if isinstance(v,Decimal) else v for k,v in r.items()} for r in rows],
            "commands":[dict(c) for c in commands],"stage":charging.progress_stage(order,commands),
            "server_time":charging.server_time(session)}


@router.post("/charging/{order_id}/stop",status_code=202)
def stop(order_id:int,account=Depends(require_permission("CHARGING_STOP","SELF",roles=("R04",))),session=Depends(get_session)):
    charging.request_stop(session,account,order_id)
    session.commit()
    return {"order_id":str(order_id),"accepted":True}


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
