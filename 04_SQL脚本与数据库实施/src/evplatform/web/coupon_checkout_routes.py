"""Explicit personal coupon checkout: quote, price and redeem in one transaction."""
import os
import json
from decimal import Decimal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from evplatform.billing import PricingError
from evplatform.charging import lock_order
from evplatform.device_service import awaits_coupon_checkout, completed_preview, price_completed, DeviceDataError
from evplatform.services import log_operation
from evplatform.web.dependencies import get_session, require_permission
from evplatform.web.marketing_routes import snapshot, approved_content, digest, encoded

router = APIRouter()
OWNER = require_permission('PAYMENT_EXECUTE', 'SELF', roles=('R04',))


class Checkout(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    basis_hash: str = Field(pattern='^[0-9a-f]{64}$')
    coupon_id: str | None = Field(default=None, min_length=1, max_length=20)
    confirm_zero: bool = False


def discount_for(service, minimum_adjustment, face_value, min_spend):
    if any(not isinstance(value, Decimal) or not value.is_finite() or value < 0 for value in (service,minimum_adjustment,face_value,min_spend)):
        raise ValueError('优惠费用来源不正确，请核实')
    if service < min_spend: raise ValueError('服务费未达到使用门槛')
    amount=min(face_value,service+minimum_adjustment)
    if amount <= 0: raise ValueError('本单无可抵扣费用，优惠券予以保留')
    return amount


def ready(session, account):
    if not account.user_id: raise HTTPException(403, '车主档案未激活')
    if os.getenv('EV_COUPON_CHECKOUT_ENABLED') != '1' or session.execute(text('SELECT DB_NAME()')).scalar_one() != 'EV_WEB_TEST':
        raise HTTPException(503, '优惠结算尚未开放')


def pending(session, order_id, account, *, locking=False):
    order = lock_order(session, order_id, account.user_id) if locking else session.execute(text("SELECT * FROM dbo.ChargingOrder WHERE order_id=:id AND user_id=:user AND order_type='PERSONAL'"), {'id': order_id, 'user': account.user_id}).mappings().one_or_none()
    if not order or not awaits_coupon_checkout(session, order_id): raise HTTPException(404, '订单不存在或不在本人优惠结算范围')
    if order['priced_at'] is not None or order['status'] != 'PENDING_PAYMENT' or not order['device_released_at']:
        raise HTTPException(409, '请等待设备确认结束；已核价订单不能重新用券')
    if session.execute(text('SELECT 1 FROM dbo.CouponRedemption WHERE order_id=:id'), {'id': order_id}).first():
        raise HTTPException(409, '未核价订单已有核销记录，请联系客服核实')
    return order


def quote(session, order, account):
    try: calculated = completed_preview(session, order)
    except (PricingError, DeviceDataError) as exc: raise HTTPException(409, str(exc)) from exc
    now = session.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
    level = session.execute(text('SELECT member_level_id FROM dbo.UserMemberLevel WHERE user_id=:user'), {'user': account.user_id}).scalar_one_or_none()
    rows = session.execute(text("SELECT * FROM dbo.UserCoupon WHERE user_id=:user AND status='UNUSED' ORDER BY valid_end_at,user_coupon_id"), {'user': account.user_id}).mappings().all() if account.scope_for('COUPON_VIEW_SELF') == 'SELF' else []
    coupons = []
    for row in rows:
        reason = ''
        source = session.execute(text("""SELECT 1 FROM dbo.OperationLog WHERE object_type='Promotion' AND object_id=:promo AND action_code='PROMOTION_ISSUE'
            AND JSON_VALUE(after_data,'$.result.user_coupon_id')=:coupon"""), {'promo': row['promotion_id'], 'coupon': row['user_coupon_id']}).first()
        snap = snapshot(session, row['promotion_id'])
        promo = snap.get('row')
        if not source or not promo or not approved_content(session, row['promotion_id'], snap): reason = '发放依据或适用条件待核实'
        elif promo['status'] not in ('ACTIVE', 'PAUSED', 'ENDED'): reason = '活动条件待核实'
        elif not row['valid_start_at'] <= now <= row['valid_end_at']: reason = '未到使用时间或已过期'
        elif (row['face_value'],row['min_spend'],row['valid_start_at'],row['valid_end_at']) != (promo['face_value'],promo['min_spend'],promo['valid_start_at'],promo['valid_end_at']): reason = '已发券条件发生变化，请核实'
        elif order['opening_station_id'] not in snap['draft']['station_ids']: reason = '不适用于本场站'
        elif promo['member_level_scope'] == 'SPECIFIED' and level not in snap['draft']['member_level_ids']: reason = '不符合会员等级范围'
        elif session.execute(text('SELECT 1 FROM dbo.CouponRedemption WHERE user_coupon_id=:id'), {'id': row['user_coupon_id']}).first(): reason = '已有核销记录，请核实'
        discount = Decimal('0.00')
        if not reason:
            try: discount=discount_for(calculated.service,calculated.minimum_adjustment,row['face_value'],row['min_spend'])
            except ValueError as exc: reason=str(exc)
        coupons.append({'coupon_id': row['user_coupon_id'], 'name': promo['promotion_name'] if promo else '优惠券', 'face_value': str(row['face_value']), 'min_spend': str(row['min_spend']), 'valid_end_at': row['valid_end_at'], 'discount': str(discount), 'reason': reason})
    amounts = {key: str(getattr(calculated, key)) for key in ('electricity','service','minimum_adjustment','payable')}
    basis = digest({'order': dict(order), 'calculated': calculated, 'coupons': coupons, 'level': level})
    return {'order_id': str(order['order_id']), 'amounts': amounts, 'coupons': coupons, 'basis_hash': basis, 'server_time': now}


@router.get('/charging/{order_id}/checkout')
def preview_checkout(order_id: int, account=Depends(OWNER), session=Depends(get_session)):
    ready(session, account)
    return quote(session, pending(session, order_id, account), account)


@router.post('/charging/{order_id}/checkout')
def confirm_checkout(order_id: int, body: Checkout, account=Depends(OWNER), session=Depends(get_session)):
    ready(session, account)
    result = session.execute(text("""DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=:key,@LockMode='Exclusive',
        @LockOwner='Transaction',@LockTimeout=10000; SELECT @r;"""), {'key': 'coupon-checkout:'+account.user_id}).scalar_one()
    if result < 0: raise HTTPException(409, '优惠结算正在处理，请稍后重试')
    # Ownership is checked before returning any retry receipt.
    order = lock_order(session, order_id, account.user_id)
    prior = session.execute(text("""SELECT after_data FROM dbo.OperationLog WHERE object_type='ChargingOrder' AND object_id=:id
        AND action_code='COUPON_CHECKOUT' AND JSON_VALUE(after_data,'$.request_id')=:request"""), {'id': str(order_id), 'request': str(body.request_id)}).scalar_one_or_none()
    if prior:
        data = json.loads(prior)
        if data['request_hash'] != digest(body.model_dump(mode='json')): raise HTTPException(409, '请求编号对应的结算内容不同')
        return {**data['result'], 'is_idempotent': True}
    pending(session, order_id, account)
    if body.coupon_id:
        if account.scope_for('COUPON_VIEW_SELF') != 'SELF': raise HTTPException(403, '没有本人券包权限')
        held = session.execute(text("SELECT user_coupon_id FROM dbo.UserCoupon WITH(UPDLOCK,HOLDLOCK) WHERE user_coupon_id=:id AND user_id=:user AND status='UNUSED'"), {'id': body.coupon_id, 'user': account.user_id}).first()
        if not held: raise HTTPException(409, '优惠券不存在、已使用或不属于本人，请重新选择')
    current = quote(session, order, account)
    if current['basis_hash'] != body.basis_hash: raise HTTPException(409, '费用或优惠券条件已变化，请刷新后重新核对')
    selected = next((row for row in current['coupons'] if row['coupon_id'] == body.coupon_id), None)
    if body.coupon_id and (not selected or selected['reason']): raise HTTPException(409, selected['reason'] if selected else '优惠券不可用，请重新选择')
    discount = Decimal(selected['discount']) if selected else Decimal('0.00')
    zero_due = Decimal(current['amounts']['payable'])-discount == 0
    if zero_due != body.confirm_zero:
        raise HTTPException(409, '本单应付为0元，请明确确认0元结清' if zero_due else '本单仍需付款，请重新核对')
    try:
        priced = price_completed(session, order_id, checkout=True, discount_amount=discount)
        if priced is None: raise HTTPException(409, '订单状态已变化，请刷新')
        if body.coupon_id:
            session.execute(text('INSERT dbo.CouponRedemption(user_coupon_id,order_id,redeemed_amount) VALUES(:coupon,:order,:amount)'), {'coupon': body.coupon_id, 'order': order_id, 'amount': discount})
            session.execute(text("UPDATE dbo.UserCoupon SET status='USED',updated_at=SYSDATETIME() WHERE user_coupon_id=:id"), {'id': body.coupon_id})
        if zero_due:
            session.execute(text("""UPDATE dbo.ChargingOrder SET status='PAID',settled_at=SYSDATETIME(),updated_at=SYSDATETIME()
                WHERE order_id=:id AND status='PENDING_PAYMENT' AND paid_amount=0 AND gross_amount-discount_amount=0"""), {'id': order_id})
        result = {'order_id': str(order_id), 'discount': str(discount), 'payable': str(priced.payable_amount), 'zero_confirmed': zero_due}
        log_operation(session, 'A2', 'ChargingOrder', order_id, 'COUPON_CHECKOUT', actor_account_id=account.account_id,
                      after_data=encoded({'request_id': str(body.request_id), 'request_hash': digest(body.model_dump(mode='json')), 'coupon_id': body.coupon_id, 'result': result}))
        session.commit()
    except (PricingError, DeviceDataError) as exc:
        session.rollback(); raise HTTPException(409, str(exc)) from exc
    return {**result, 'is_idempotent': False}
