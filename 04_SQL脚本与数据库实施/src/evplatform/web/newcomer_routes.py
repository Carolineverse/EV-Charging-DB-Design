"""Test-environment newcomer qualification and one coupon per approved activity."""
import json
import os
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text

from evplatform.services import log_operation
from evplatform.web import marketing_routes as marketing
from evplatform.web.dependencies import get_session, require_permission

router = APIRouter()
OWNER = require_permission("VEHICLE_MANAGE_SELF", "SELF", roles=("R04",))
CLAIM = require_permission("COUPON_VIEW_SELF", "SELF", roles=("R04",))
REVIEW = require_permission("NEWCOMER_VERIFY", "ALL", roles=("R01",))


class Materials(BaseModel):
    vehicle_id: str = Field(min_length=1, max_length=20)
    identity_ref: str = Field(pattern=r"^TEST-[A-Za-z0-9_-]{1,50}$")
    vehicle_ref: str = Field(pattern=r"^TEST-[A-Za-z0-9_-]{1,50}$")


class Decision(BaseModel):
    submission_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    identity: Literal["APPROVED", "REJECTED"]
    vehicle: Literal["APPROVED", "REJECTED"]
    note: str = Field(min_length=1, max_length=300)


def ready(session):
    if os.getenv("EV_NEWCOMER_ENABLED") != "1":
        raise HTTPException(503, "新人券资格办理尚未开放")
    marketing.ready(session)


def user_key(account):
    if not account.user_id:
        raise HTTPException(403, "车主档案未激活")
    return account.user_id


def latest_submission(session, user):
    return session.execute(text("""
        SELECT TOP(1) object_id, after_data FROM dbo.OperationLog
        WHERE object_type='NewcomerQualification' AND action_code='NEWCOMER_SUBMIT'
          AND JSON_VALUE(after_data,'$.user_id')=:user ORDER BY log_id DESC
    """), {"user": user}).mappings().one_or_none()


def decision_for(session, key):
    data = session.execute(text("""
        SELECT after_data FROM dbo.OperationLog WHERE object_type='NewcomerQualification'
        AND action_code='NEWCOMER_DECISION' AND object_id=:key
    """), {"key": key}).scalar_one_or_none()
    return json.loads(data) if data else None


def owns_vehicle(session, user, vehicle):
    return session.execute(text("""
        SELECT 1 FROM dbo.Vehicle WITH (HOLDLOCK) WHERE vehicle_id=:vehicle
          AND user_id=:user AND enterprise_id IS NULL AND status='ACTIVE'
    """), {"vehicle": vehicle, "user": user}).first() is not None


def record(session, account, key, action, data):
    log_operation(session, "A2", "NewcomerQualification", key, action,
                  actor_account_id=account.account_id, after_data=json.dumps(data, ensure_ascii=False))


@router.get("/driver/newcomer")
def status(account=Depends(OWNER), session=Depends(get_session)):
    ready(session)
    row = latest_submission(session, user_key(account))
    if not row:
        return {"submission": None, "decision": None, "eligible": False}
    material = json.loads(row["after_data"])
    decision = decision_for(session, row["object_id"])
    eligible = bool(decision and decision["identity"] == decision["vehicle"] == "APPROVED"
                    and owns_vehicle(session, user_key(account), material["vehicle_id"]))
    return {"submission": material, "decision": decision, "eligible": eligible}


@router.post("/driver/newcomer")
def submit(body: Materials, account=Depends(OWNER), session=Depends(get_session)):
    ready(session)
    marketing.lock(session)
    user = user_key(account)
    if not owns_vehicle(session, user, body.vehicle_id):
        raise HTTPException(404, "请选择本人已启用的车辆")
    existing = latest_submission(session, user)
    material = {"user_id": user, **body.model_dump()}
    if existing:
        decision = decision_for(session, existing["object_id"])
        if json.loads(existing["after_data"]) == material and not decision:
            return {"submission_id": existing["object_id"]}
        if not decision:
            raise HTTPException(409, "已有材料待审核")
        if decision["identity"] == decision["vehicle"] == "APPROVED" and owns_vehicle(
            session, user, json.loads(existing["after_data"])["vehicle_id"]
        ):
            raise HTTPException(409, "资格已通过核验")
    key = uuid4().hex
    record(session, account, key, "NEWCOMER_SUBMIT", material)
    session.commit()
    return {"submission_id": key}


@router.get("/admin/newcomer")
def queue(account=Depends(REVIEW), session=Depends(get_session)):
    if not account.staff_id:
        raise HTTPException(403, "仅在职管理员可核验")
    ready(session)
    rows = session.execute(text("""
        SELECT TOP(100) l.object_id, l.after_data, l.occurred_at
        FROM dbo.OperationLog l WHERE l.object_type='NewcomerQualification'
        AND l.action_code='NEWCOMER_SUBMIT' AND NOT EXISTS (
            SELECT 1 FROM dbo.OperationLog d WHERE d.object_type=l.object_type
            AND d.object_id=l.object_id AND d.action_code='NEWCOMER_DECISION')
        ORDER BY l.log_id
    """)).mappings()
    return {"items": [{"submission_id": row["object_id"], "at": row["occurred_at"],
                        **json.loads(row["after_data"])} for row in rows]}


@router.post("/admin/newcomer")
def review(body: Decision, account=Depends(REVIEW), session=Depends(get_session)):
    if not account.staff_id:
        raise HTTPException(403, "仅在职管理员可核验")
    ready(session)
    marketing.lock(session)
    raw = session.execute(text("""
        SELECT after_data FROM dbo.OperationLog WHERE object_type='NewcomerQualification'
        AND action_code='NEWCOMER_SUBMIT' AND object_id=:key
    """), {"key": body.submission_id}).scalar_one_or_none()
    if not raw:
        raise HTTPException(404, "找不到待核验材料")
    material = json.loads(raw)
    note = body.note.strip()
    if not note:
        raise HTTPException(422, "请填写核验依据")
    result = {"identity": body.identity, "vehicle": body.vehicle, "note": note}
    prior = decision_for(session, body.submission_id)
    if prior == result:
        return prior
    if prior:
        raise HTTPException(409, "该材料已有核验结论")
    if body.vehicle == "APPROVED" and not owns_vehicle(session, material["user_id"], material["vehicle_id"]):
        raise HTTPException(409, "该车辆当前不属于申请人或已停用")
    record(session, account, body.submission_id, "NEWCOMER_DECISION", result)
    session.commit()
    return result


@router.post("/driver/newcomer/claim")
def claim(account=Depends(CLAIM), session=Depends(get_session)):
    ready(session)
    now = marketing.lock(session)
    user = user_key(account)
    if account.scope_for("VEHICLE_MANAGE_SELF") != "SELF" or not status(account, session)["eligible"]:
        raise HTTPException(409, "请先完成身份及车辆核验")
    activities = session.execute(text("""
        SELECT p.promotion_id FROM dbo.Promotion p WHERE p.promotion_type='NEW_USER'
        AND p.status='ACTIVE' AND p.review_result='APPROVED'
        AND p.issue_start_at<=:now AND p.issue_end_at>=:now AND p.valid_end_at>=:now
        AND (p.member_level_scope='ALL' OR EXISTS (
          SELECT 1 FROM dbo.PromotionMemberLevel m WHERE m.promotion_id=p.promotion_id
          AND m.member_level_id=COALESCE((SELECT u.member_level_id FROM dbo.UserMemberLevel u WHERE u.user_id=:user),'L01')))
        ORDER BY p.promotion_id
    """), {"now": now, "user": user}).scalars().all()
    received = []
    for key in activities:
        snap = marketing.snapshot(session, key)
        if not marketing.approved_content(session, key, snap) or marketing.scope_errors(session, marketing.as_draft(snap["draft"]), now):
            continue
        counts = session.execute(text("""
            SELECT COUNT(*),COUNT(CASE WHEN user_id=:user THEN 1 END)
            FROM dbo.UserCoupon WITH (UPDLOCK,HOLDLOCK) WHERE promotion_id=:key
        """), {"key": key, "user": user}).one()
        row = snap["row"]
        if counts[1] or counts[0] >= row["issue_quantity"]:
            continue
        coupon = "UC" + uuid4().hex[:18]
        session.execute(text("""
            INSERT dbo.UserCoupon(user_coupon_id,promotion_id,user_id,coupon_code,face_value,min_spend,
                issued_at,valid_start_at,valid_end_at)
            VALUES(:coupon,:key,:user,:code,:face,:minimum,:now,:start,:end)
        """), {"coupon": coupon, "key": key, "user": user, "code": uuid4().hex, "face": row["face_value"],
                "minimum": row["min_spend"], "now": now, "start": row["valid_start_at"], "end": row["valid_end_at"]})
        marketing.audit(session, account, key, "PROMOTION_ISSUE", {"result": {"user_coupon_id": coupon}})
        received.append(coupon)
    session.commit()
    return {"received": received}
