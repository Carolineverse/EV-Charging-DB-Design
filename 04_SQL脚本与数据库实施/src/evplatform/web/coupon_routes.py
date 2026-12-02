"""Personal coupon wallet. Reading never claims, redeems or restores a coupon."""
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Path,Query
from sqlalchemy import text
from evplatform.web.dependencies import get_session,require_permission
from evplatform.web.service_access import values

router=APIRouter()
OWNER=require_permission('COUPON_VIEW_SELF','SELF',roles=('R04',))
STATE='''CASE WHEN v.coupon_redemption_state_matches=0 OR v.redemption_user_matches_coupon=0 THEN 'NEEDS_REVIEW'
    WHEN v.redeemed_amount>v.face_value THEN 'NEEDS_REVIEW'
    WHEN v.coupon_status='USED' AND NOT EXISTS(SELECT 1 FROM dbo.ChargingOrder o WHERE o.order_id=v.order_id
        AND o.user_id=:user AND o.order_type='PERSONAL') THEN 'NEEDS_REVIEW'
    WHEN v.coupon_status='USED' THEN 'USED' WHEN v.coupon_status='REVOKED' THEN 'REVOKED'
    WHEN v.coupon_status<>'UNUSED' THEN 'NEEDS_REVIEW'
    WHEN v.valid_end_at<:now THEN 'EXPIRED' WHEN v.valid_start_at>:now THEN 'NOT_STARTED' ELSE 'UNUSED' END'''
SOURCE='''FROM dbo.v_A2CouponRedemptionTrace v WHERE v.user_id=:user'''
FIELDS='''v.user_coupon_id,v.promotion_id,v.promotion_name,v.promotion_status,v.face_value,v.min_spend,
    v.issued_at,v.valid_start_at,v.valid_end_at,v.coupon_status'''
CATEGORIES={'UNUSED':"('UNUSED','NOT_STARTED')",'USED':"('USED')",'UNAVAILABLE':"('EXPIRED','REVOKED','NEEDS_REVIEW')"}


def owner(account):
    if not account.user_id:raise HTTPException(403,'个人用户档案未激活')
    return account.user_id


@router.get('/driver/coupons')
def listing(section:Literal['UNUSED','USED','UNAVAILABLE']='UNUSED',page:int=Query(1,ge=1,le=1000000),
            account=Depends(OWNER),session=Depends(get_session)):
    now=session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    args={'user':owner(account),'now':now,'offset':(page-1)*12}
    counts={'UNUSED':0,'USED':0,'UNAVAILABLE':0}
    states=session.execute(text('SELECT display_state,COUNT(*) total FROM (SELECT '+STATE+' display_state '+SOURCE+') q GROUP BY display_state'),args).mappings().all()
    for row in states:
        category='USED' if row['display_state']=='USED' else 'UNUSED' if row['display_state'] in ('UNUSED','NOT_STARTED') else 'UNAVAILABLE'
        counts[category]+=row['total']
    rows=session.execute(text('SELECT '+FIELDS+','+STATE+' display_state '+SOURCE+' AND '+STATE+' IN '+CATEGORIES[section]+
        ' ORDER BY v.valid_end_at,v.user_coupon_id OFFSET :offset ROWS FETCH NEXT 12 ROWS ONLY'),args).mappings().all()
    return {'items':[values(row) for row in rows],'counts':counts,'total':counts[section],'page':page,'server_time':now}


@router.get('/driver/coupons/{key}')
def detail(key:str=Path(min_length=1,max_length=20),account=Depends(OWNER),session=Depends(get_session)):
    now=session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    row=session.execute(text('SELECT '+FIELDS+','+STATE+''' display_state,
        CASE WHEN ('''+STATE+''')='USED' THEN v.order_id END order_id,
        CASE WHEN ('''+STATE+''')='USED' THEN v.redeemed_amount END redeemed_amount,
        CASE WHEN ('''+STATE+''')='USED' THEN v.redeemed_at END redeemed_at '''+
        SOURCE+' AND v.user_coupon_id=:key'),{'user':owner(account),'now':now,'key':key}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'优惠券不存在或不属于本人')
    promo=session.execute(text('SELECT member_level_scope,redemption_rule FROM dbo.Promotion WHERE promotion_id=:id'),{'id':row['promotion_id']}).mappings().one()
    stations=session.execute(text('''SELECT s.station_id,s.station_name,s.status FROM dbo.PromotionStation ps
        JOIN dbo.ChargingStation s ON s.station_id=ps.station_id WHERE ps.promotion_id=:id ORDER BY s.station_name,s.station_id'''),{'id':row['promotion_id']}).mappings().all()
    levels=session.execute(text('''SELECT m.member_level_id,m.level_name FROM dbo.PromotionMemberLevel pm
        JOIN dbo.MemberLevel m ON m.member_level_id=pm.member_level_id WHERE pm.promotion_id=:id ORDER BY m.member_level_id'''),{'id':row['promotion_id']}).mappings().all()
    return {'coupon':values(row),'conditions':dict(promo),'stations':[dict(s) for s in stations],
        'member_levels':[dict(level) for level in levels],'server_time':now}
