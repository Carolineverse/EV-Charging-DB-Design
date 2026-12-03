from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text

from evplatform.billing import PricingError
from evplatform.charging import awaits_checkout, lock_order, require_local_device
from evplatform.device_service import DeviceDataError, preview_completed, price_completed
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session, require_permission

router = APIRouter()
OWNER = require_permission("PAYMENT_EXECUTE", "SELF", roles=("R04",))


class Checkout(BaseModel):
    coupon_id: str | None = Field(min_length=1, max_length=20)
    expected_payable: Decimal = Field(ge=0, max_digits=12, decimal_places=2)


COUPONS = """
    SELECT c.user_coupon_id, c.face_value, c.min_spend, p.promotion_name
    FROM dbo.UserCoupon c {lock} JOIN dbo.Promotion p ON p.promotion_id=c.promotion_id
    WHERE c.user_id=:user AND c.status='UNUSED'
      AND c.valid_start_at<=SYSDATETIME() AND c.valid_end_at>=SYSDATETIME()
      AND EXISTS (SELECT 1 FROM dbo.OperationLog l WHERE l.object_type='Promotion'
          AND l.object_id=c.promotion_id AND l.action_code='PROMOTION_ISSUE'
          AND JSON_VALUE(CASE WHEN ISJSON(l.after_data)=1 THEN l.after_data ELSE NULL END,
                         '$.result.user_coupon_id')=c.user_coupon_id)
      AND EXISTS (SELECT 1 FROM dbo.PromotionStation s
          WHERE s.promotion_id=c.promotion_id AND s.station_id=:station)
      AND (p.member_level_scope='ALL' OR EXISTS (
          SELECT 1 FROM dbo.PromotionMemberLevel r WHERE r.promotion_id=c.promotion_id
          AND r.member_level_id=COALESCE(
            (SELECT m.member_level_id FROM dbo.UserMemberLevel m WHERE m.user_id=c.user_id),
            CASE WHEN p.promotion_type='NEW_USER' THEN 'L01' END)))
      AND NOT EXISTS (SELECT 1 FROM dbo.CouponRedemption r WHERE r.user_coupon_id=c.user_coupon_id)
"""


def own_order(session, order_id, account):
    require_local_device(session)
    if not account.user_id or account.scope_for("ORDER_VIEW") != "SELF":
        raise HTTPException(403, "没有结算权限")
    order = lock_order(session, order_id, account.user_id)
    if not awaits_checkout(session, order_id):
        raise HTTPException(404, "该订单没有待确认的结算")
    if order["priced_at"] is None and (
        order["status"] != "PENDING_PAYMENT" or order["end_time"] is None or order["device_released_at"] is None
    ):
        raise HTTPException(409, "请等待设备确认充电结束")
    return order


def coupon_args(order):
    return {"user": order["user_id"], "station": order["opening_station_id"]}


def discount_for(coupon, price):
    if price.service < coupon["min_spend"]:
        return Decimal("0.00"), "本单服务费未达到用券门槛"
    discount = min(coupon["face_value"], price.service + price.minimum_adjustment)
    return discount, None if discount > 0 else "本单没有可抵扣费用，优惠券将保留"


@router.get("/orders/{order_id}/checkout")
def quote(order_id: int, account=Depends(OWNER), session=Depends(get_session)):
    order = own_order(session, order_id, account)
    if order["priced_at"] is not None:
        raise HTTPException(409, "订单已核价，请刷新账单")
    try:
        price = preview_completed(session, order)
    except DeviceDataError as exc:
        raise HTTPException(409, "计量或费率尚待核对") from exc
    coupons = []
    if account.scope_for("COUPON_VIEW_SELF") == "SELF":
        rows = session.execute(text(COUPONS.format(lock="") + " ORDER BY c.valid_end_at,c.user_coupon_id"), coupon_args(order)).mappings()
        for coupon in rows:
            discount, reason = discount_for(coupon, price)
            coupons.append({**dict(coupon), "discount": str(discount),
                            "payable": str(price.payable - discount), "reason": reason})
    return {"gross": str(price.payable), "electricity": str(price.electricity),
            "service": str(price.service), "minimum_adjustment": str(price.minimum_adjustment),
            "coupons": coupons}


@router.post("/orders/{order_id}/checkout")
def finalize(order_id: int, body: Checkout, account=Depends(OWNER), session=Depends(get_session)):
    order = own_order(session, order_id, account)
    if body.coupon_id and account.scope_for("COUPON_VIEW_SELF") != "SELF":
        raise HTTPException(403, "没有优惠券使用权限")
    if order["priced_at"] is not None:
        used = session.execute(text("SELECT user_coupon_id FROM dbo.CouponRedemption WHERE order_id=:id"),
                               {"id": order_id}).scalar_one_or_none()
        payable = order["gross_amount"] - order["discount_amount"]
        if used != body.coupon_id or payable != body.expected_payable:
            raise HTTPException(409, "订单已按其他方案核价，请刷新账单")
        return {"payable": str(payable)}

    def apply_coupon(price):
        discount = Decimal("0.00")
        if body.coupon_id is not None:
            coupon = session.execute(
                text(COUPONS.format(lock="WITH (UPDLOCK,HOLDLOCK)") + " AND c.user_coupon_id=:coupon"),
                {**coupon_args(order), "coupon": body.coupon_id},
            ).mappings().one_or_none()
            if coupon is None:
                raise HTTPException(409, "此券已失效、不适用或已使用，请刷新后重新选择")
            discount, reason = discount_for(coupon, price)
            if reason:
                raise HTTPException(409, reason + "。请选择其他优惠券或不使用优惠券")
        if price.payable - discount != body.expected_payable:
            raise HTTPException(409, "账单金额已变化，请刷新后重新核对")
        if body.coupon_id is not None:
            args = {"coupon": body.coupon_id, "id": order_id, "discount": discount}
            session.execute(text("UPDATE dbo.UserCoupon SET status='USED',updated_at=SYSDATETIME() WHERE user_coupon_id=:coupon"), args)
            session.execute(text("""
                INSERT dbo.CouponRedemption(user_coupon_id,order_id,redeemed_amount)
                VALUES (:coupon,:id,:discount)
            """), args)
            log_operation(session, "A2", "ChargingOrder", order_id, "COUPON_REDEEMED",
                          actor_account_id=account.account_id)
        return discount

    try:
        priced = price_completed(session, order_id, checkout=apply_coupon)
        if priced.payable_amount == 0:
            session.execute(text("""
                UPDATE dbo.ChargingOrder SET status='PAID',settled_at=SYSDATETIME(),updated_at=SYSDATETIME()
                WHERE order_id=:id
            """), {"id": order_id})
        session.commit()
    except (DeviceDataError, PricingError) as exc:
        session.rollback()
        raise HTTPException(409, "核价未完成，请刷新后重试") from exc
    return {"payable": str(priced.payable_amount)}
