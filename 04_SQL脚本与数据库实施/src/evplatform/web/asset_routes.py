import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text

from evplatform.services import log_operation, station_access_condition
from evplatform.web.dependencies import current_account, get_session, require_permission
from evplatform.web.settlement_generation_routes import lock

router = APIRouter()
APPLY = require_permission("DEVICE_CHANGE_APPLY", "ASSIGNED", roles=("R02",))
REVIEW = require_permission("DEVICE_CHANGE_REVIEW", "ALL", roles=("R01",))
ACCEPT = require_permission("DEVICE_ACCEPTANCE", "ASSIGNED", roles=("R02",))
TYPES = "('UPGRADE','MIGRATE','RETIRE')"
SCOPE = station_access_condition()


class Application(BaseModel):
    pile_id: str = Field(min_length=1, max_length=20)
    case_type: Literal["UPGRADE", "MIGRATE", "RETIRE"]
    details: str = Field(min_length=1, max_length=1000)
    target_station_id: str | None = Field(default=None, min_length=1, max_length=20)


class Result(BaseModel):
    outcome: Literal["PASS", "FAIL"]
    note: str = Field(min_length=1, max_length=450)


def args_for(account, code, **extra):
    if not account.staff_id:
        raise HTTPException(403, "仅在职人员可办理")
    return {"account_id": account.account_id, "permission_code": code, **extra}


@router.get("/asset-changes")
def listing(account=Depends(current_account), session=Depends(get_session)):
    if account.role_code == "R01":
        code, scope = "DEVICE_CHANGE_REVIEW", "ALL"
    elif account.role_code == "R02":
        code, scope = "DEVICE_CHANGE_APPLY", "ASSIGNED"
    else:
        raise HTTPException(403, "没有设备变更权限")
    if account.scope_for(code) != scope:
        raise HTTPException(403, "没有设备变更权限")
    args = args_for(account, code)
    source = "FROM dbo.ChargingPile p JOIN dbo.ChargingStation s ON s.station_id=p.station_id"
    piles = session.execute(text(f"""
        SELECT p.pile_id,s.station_name {source} WHERE {SCOPE} ORDER BY s.station_name,p.pile_id
    """), args).mappings().all() if account.role_code == "R02" else []
    cases = session.execute(text(f"""
        SELECT TOP(100) CONVERT(varchar(20),c.asset_case_id) id,p.pile_id,s.station_name,
            c.case_type,c.status,c.details,c.decision,
            JSON_VALUE(submission.after_data,'$.source') source_station_id,
            JSON_VALUE(submission.after_data,'$.target') target_station_id,
            JSON_VALUE(a.after_data,'$.outcome') acceptance_outcome,
            JSON_VALUE(a.after_data,'$.note') acceptance_note
        {source} JOIN dbo.DeviceAssetCase c ON c.pile_id=p.pile_id
        OUTER APPLY (SELECT TOP(1) l.after_data FROM dbo.OperationLog l
          WHERE l.object_type='DeviceAssetCase' AND l.object_id=CONVERT(varchar(50),c.asset_case_id)
            AND l.action_code='ASSET_CHANGE_SUBMIT' ORDER BY l.log_id DESC) submission
        OUTER APPLY (SELECT TOP(1) l.after_data FROM dbo.OperationLog l
          WHERE l.object_type='DeviceAssetCase' AND l.object_id=CONVERT(varchar(50),c.asset_case_id)
            AND l.action_code='ASSET_CHANGE_ACCEPTANCE' ORDER BY l.log_id DESC) a
        WHERE {SCOPE} AND c.case_type IN {TYPES}
          AND EXISTS (SELECT 1 FROM dbo.OperationLog l WHERE l.object_type='DeviceAssetCase'
              AND l.object_id=CONVERT(varchar(50),c.asset_case_id) AND l.action_code='ASSET_CHANGE_SUBMIT')
        ORDER BY CASE c.status WHEN 'SUBMITTED' THEN 0 WHEN 'APPROVED' THEN 1 ELSE 2 END,
                 c.asset_case_id DESC
    """), args).mappings().all()
    stations = session.execute(text("""
        SELECT station_id,station_name FROM dbo.ChargingStation WHERE status='OPERATING'
        ORDER BY station_name,station_id
    """)).mappings().all()
    return {"piles": [dict(p) for p in piles], "items": [dict(c) for c in cases],
            "stations": [dict(s) for s in stations],
            "can_accept": account.scope_for("DEVICE_ACCEPTANCE") == "ASSIGNED"}


@router.post("/asset-changes")
def submit(body: Application, account=Depends(APPLY), session=Depends(get_session)):
    args = args_for(account, "DEVICE_CHANGE_APPLY", pile=body.pile_id,
                    kind=body.case_type, details=body.details.strip())
    if not args["details"]:
        raise HTTPException(422, "请填写变更内容")
    lock(session, f"asset-change:{body.pile_id.casefold()}")
    pile = session.execute(text(f"""
        SELECT p.station_id FROM dbo.ChargingPile p JOIN dbo.ChargingStation s ON s.station_id=p.station_id
        WHERE p.pile_id=:pile AND {SCOPE}
    """), args).scalar_one_or_none()
    if pile is None:
        raise HTTPException(404, "设备不在获派场站")
    if session.execute(text("""
        SELECT 1 FROM dbo.DeviceAssetCase
        WHERE pile_id=:pile AND gun_id IS NULL AND case_type='RETIRE' AND status='COMPLETED'
    """), args).first():
        raise HTTPException(409, "该充电桩已退役")
    if (body.case_type == "MIGRATE") != bool(body.target_station_id):
        raise HTTPException(422, "迁移须选择目标场站")
    target = None
    if body.target_station_id:
        target = session.execute(text("""
            SELECT station_id FROM dbo.ChargingStation WHERE station_id=:target AND station_id<>:source
              AND status='OPERATING'
        """), {"target": body.target_station_id,"source": pile}).scalar_one_or_none()
        if not target:
            raise HTTPException(422, "请选择另一处运营中的场站")
    prior = session.execute(text(f"""
        SELECT TOP(1) asset_case_id,submitted_by,case_type,details FROM dbo.DeviceAssetCase
        WHERE pile_id=:pile AND case_type IN {TYPES} AND status IN ('SUBMITTED','APPROVED')
    """), args).mappings().one_or_none()
    if prior:
        prior_plan = migration_plan(session, prior["asset_case_id"])
        if (prior["submitted_by"], prior["case_type"], prior["details"], prior_plan.get("target")) == (
            account.account_id, body.case_type, args["details"], target
        ):
            return {"id": str(prior["asset_case_id"])}
        raise HTTPException(409, "此桩已有未办结的变更事项")
    key = session.execute(text("""
        INSERT dbo.DeviceAssetCase(pile_id,case_type,submitted_by,submitted_at,details,status)
        OUTPUT inserted.asset_case_id VALUES(:pile,:kind,:account_id,SYSDATETIME(),:details,'SUBMITTED')
    """), args).scalar_one()
    log_operation(session, "A1", "DeviceAssetCase", key, "ASSET_CHANGE_SUBMIT", actor_account_id=account.account_id,
                  after_data=json.dumps({"source":pile,"target":target}) if target else None)
    session.commit()
    return {"id": str(key)}


def migration_plan(session, key):
    raw = session.execute(text("""
        SELECT TOP(1) after_data FROM dbo.OperationLog WHERE object_type='DeviceAssetCase'
        AND object_id=:key AND action_code='ASSET_CHANGE_SUBMIT' ORDER BY log_id DESC
    """), {"key":str(key)}).scalar_one_or_none()
    return json.loads(raw) if raw else {}


def current(session, account, key, code):
    args = args_for(account, code, key=key)
    case = session.execute(text(f"""
        SELECT c.* FROM dbo.DeviceAssetCase c WITH (UPDLOCK,HOLDLOCK)
        JOIN dbo.ChargingPile p ON p.pile_id=c.pile_id JOIN dbo.ChargingStation s ON s.station_id=p.station_id
        WHERE c.asset_case_id=:key AND c.case_type IN {TYPES} AND {SCOPE}
          AND EXISTS (SELECT 1 FROM dbo.OperationLog l WHERE l.object_type='DeviceAssetCase'
              AND l.object_id=CONVERT(varchar(50),c.asset_case_id) AND l.action_code='ASSET_CHANGE_SUBMIT')
    """), args).mappings().one_or_none()
    if not case:
        raise HTTPException(404, "事项不存在或不在可办理范围")
    return case


@router.post("/asset-changes/{key}/review")
def review(key: int, body: Result, account=Depends(REVIEW), session=Depends(get_session)):
    case = current(session, account, key, "DEVICE_CHANGE_REVIEW")
    note = body.note.strip()
    if not note:
        raise HTTPException(422, "请填写审批意见")
    if case["status"] != "SUBMITTED" or case["submitted_by"] == account.account_id:
        raise HTTPException(409, "当前事项不能审批")
    status = "APPROVED" if body.outcome == "PASS" else "REJECTED"
    session.execute(text("""
        UPDATE dbo.DeviceAssetCase SET status=:status,reviewed_by=:actor,reviewed_at=SYSDATETIME(),
               decision=:note WHERE asset_case_id=:key
    """), {"status": status, "actor": account.account_id, "note": note, "key": key})
    log_operation(session, "A1", "DeviceAssetCase", key, "ASSET_CHANGE_REVIEW", actor_account_id=account.account_id)
    session.commit()
    return {"status": status}


@router.post("/asset-changes/{key}/acceptance")
def acceptance(key: int, body: Result, account=Depends(ACCEPT), session=Depends(get_session)):
    case = current(session, account, key, "DEVICE_ACCEPTANCE")
    note = body.note.strip()
    if not note:
        raise HTTPException(422, "请填写现场验收结果")
    if case["status"] != "APPROVED":
        raise HTTPException(409, "仅已批准的事项可以登记现场验收")
    previous = session.execute(text("""
        SELECT TOP(1) JSON_VALUE(after_data,'$.outcome') outcome,JSON_VALUE(after_data,'$.note') note
        FROM dbo.OperationLog WHERE object_type='DeviceAssetCase'
        AND object_id=:key AND action_code='ASSET_CHANGE_ACCEPTANCE' ORDER BY log_id DESC
    """), {"key": str(key)}).mappings().one_or_none()
    if previous and dict(previous) == {"outcome": body.outcome, "note": note}:
        return {"outcome": body.outcome}
    if previous and previous["outcome"] == "PASS":
        raise HTTPException(409, "现场验收已通过")
    if body.outcome == "PASS" and case["case_type"] in ("MIGRATE", "RETIRE"):
        outstanding = session.execute(text("""
            SELECT 1 WHERE EXISTS (
                SELECT 1 FROM dbo.ChargingOrder o WITH (HOLDLOCK)
                JOIN dbo.ChargingGun g ON g.gun_id=o.gun_id
                WHERE g.pile_id=:pile AND (o.status IN ('CREATED','CHARGING')
                   OR (o.status='ABNORMAL' AND o.device_released_at IS NULL)))
            OR EXISTS (
                SELECT 1 FROM dbo.WorkOrder w WITH (HOLDLOCK) JOIN dbo.Alarm a ON a.alarm_id=w.alarm_id
                WHERE a.pile_id=:pile AND w.status NOT IN ('COMPLETED','TERMINATED'))
        """), {"pile": case["pile_id"]}).first()
        if outstanding:
            raise HTTPException(409, "设备仍有未结束充电或维修，暂不能通过验收")
    log_operation(session, "A1", "DeviceAssetCase", key, "ASSET_CHANGE_ACCEPTANCE",
                  actor_account_id=account.account_id,
                  after_data=json.dumps({"outcome": body.outcome, "note": note}, ensure_ascii=False))
    session.commit()
    return {"outcome": body.outcome}


@router.post("/asset-changes/{key}/apply-migration")
def apply_migration(key: int, account=Depends(REVIEW), session=Depends(get_session)):
    return apply_change(key, "MIGRATE", account, session)


@router.post("/asset-changes/{key}/apply-retirement")
def apply_retirement(key: int, account=Depends(REVIEW), session=Depends(get_session)):
    return apply_change(key, "RETIRE", account, session)


def apply_change(key, kind, account, session):
    if session.execute(text("SELECT DB_NAME()")).scalar_one() != "EV_WEB_TEST":
        raise HTTPException(503, "设备档案更新仅在验收库开放")
    case = current(session, account, key, "DEVICE_CHANGE_REVIEW")
    if case["case_type"] != kind:
        raise HTTPException(409, "事项类型与操作不匹配")
    if case["status"] == "COMPLETED":
        return {"status": "COMPLETED"}
    if case["status"] != "APPROVED":
        raise HTTPException(409, "变更尚未批准")
    plan = migration_plan(session, key)
    if kind == "MIGRATE" and (not plan.get("source") or not plan.get("target")):
        raise HTTPException(409, "申请缺少原场站或目标场站")
    params = {"key": str(key), "pile": case["pile_id"], **plan}
    outcome = session.execute(text("""
        SELECT TOP(1) JSON_VALUE(after_data,'$.outcome') FROM dbo.OperationLog
        WHERE object_type='DeviceAssetCase' AND object_id=:key
          AND action_code='ASSET_CHANGE_ACCEPTANCE' ORDER BY log_id DESC
    """), params).scalar_one_or_none()
    if outcome != "PASS":
        raise HTTPException(409, "请先完成现场验收")
    session.execute(text("""
        SELECT gun_id FROM dbo.ChargingGun WITH (UPDLOCK,HOLDLOCK) WHERE pile_id=:pile
    """), params).all()
    source = session.execute(text("""
        SELECT station_id FROM dbo.ChargingPile WITH (UPDLOCK,HOLDLOCK) WHERE pile_id=:pile
    """), params).scalar_one()
    retired = session.execute(text("""
        SELECT 1 FROM dbo.DeviceAssetCase WITH (HOLDLOCK)
        WHERE pile_id=:pile AND gun_id IS NULL AND case_type='RETIRE' AND status='COMPLETED'
    """), params).first()
    if retired:
        raise HTTPException(409, "该充电桩已退役")
    if kind == "MIGRATE":
        target = session.execute(text("""
            SELECT station_id FROM dbo.ChargingStation WITH (HOLDLOCK)
            WHERE station_id=:target AND status='OPERATING'
        """), params).scalar_one_or_none()
        if source != plan["source"] or not target or source == target:
            raise HTTPException(409, "原场站或目标场站已变化，请重新核对")
    blocked = session.execute(text("""
        SELECT 1 WHERE EXISTS (
            SELECT 1 FROM dbo.ChargingOrder o WITH (HOLDLOCK) JOIN dbo.ChargingGun g ON g.gun_id=o.gun_id
            WHERE g.pile_id=:pile AND (o.status IN ('CREATED','CHARGING')
                OR (o.status='ABNORMAL' AND o.device_released_at IS NULL)))
        OR EXISTS (
            SELECT 1 FROM dbo.Alarm a WITH (HOLDLOCK) JOIN dbo.WorkOrder w WITH (HOLDLOCK) ON w.alarm_id=a.alarm_id
            WHERE a.pile_id=:pile AND w.status NOT IN ('COMPLETED','TERMINATED'))
        OR EXISTS (
            SELECT 1 FROM dbo.ChargingGun WHERE pile_id=:pile AND status='OCCUPIED')
    """), params).first()
    if blocked:
        raise HTTPException(409, "设备仍在使用或有未办结维修")
    if kind == "MIGRATE":
        session.execute(text("""
            UPDATE dbo.ChargingPile SET station_id=:target,updated_at=SYSDATETIME() WHERE pile_id=:pile
        """), params)
    session.execute(text("UPDATE dbo.DeviceAssetCase SET status='COMPLETED' WHERE asset_case_id=:key"), params)
    log_operation(session, "A1", "DeviceAssetCase", key, "ASSET_CHANGE_APPLIED",
                  actor_account_id=account.account_id, after_data=json.dumps({"kind": kind, "source": source, **plan}))
    session.commit()
    return {"status": "COMPLETED"}
