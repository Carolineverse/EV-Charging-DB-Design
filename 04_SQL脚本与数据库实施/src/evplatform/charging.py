"""Charging application service. HTTP requests enqueue; device service acknowledges."""
import hashlib
import json
import os
from fastapi import HTTPException
from sqlalchemy import text

from evplatform.orders import GunOccupied, GunUnavailable, open_personal_order
from evplatform.services import log_operation
from evplatform.stations import update_device_status


def server_time(session):
    return session.execute(text("SELECT CAST(SYSDATETIME() AS datetime2(0))")).scalar_one()


def require_local_device(session):
    # No hardware adapter is configured yet. Never operate arbitrary demonstration assets.
    if os.getenv("EV_DEVICE_BACKEND") != "local" or session.execute(text("SELECT DB_NAME()")).scalar_one() != "EV_WEB_TEST":
        raise HTTPException(503, "设备服务尚未接入，请联系运营人员")


def is_connected_gun(gun_id):
    return os.getenv("EV_DEVICE_BACKEND") == "local" and gun_id in ("QH_SIM_GUN01", "QH_SIM_GUN02")


def awaits_checkout(session, order_id):
    return session.execute(text("""
        SELECT 1 FROM dbo.OperationLog WHERE object_type='ChargingOrder'
        AND object_id=:id AND action_code='CHECKOUT_REQUIRED'
    """), {"id": str(order_id)}).first() is not None


def device_label(gun_id):
    return {"QH_SIM_GUN01": "01号桩 · A枪", "QH_SIM_GUN02": "01号桩 · B枪"}.get(gun_id, gun_id)


def station_label(station_id, name):
    return "青禾充电体验站" if station_id == "QH_SIM_ST" else name


def lock_order(session, order_id, user_id=None):
    gun = session.execute(text("""
        SELECT gun_id FROM dbo.ChargingOrder WHERE order_id=:id AND order_type='PERSONAL'
          AND (:user IS NULL OR user_id=:user)
    """), {"id": order_id, "user": user_id}).scalar_one_or_none()
    if gun is None:
        raise HTTPException(404, "订单不存在或不属于当前车主")
    session.execute(text("SELECT gun_id FROM dbo.ChargingGun WITH (UPDLOCK,HOLDLOCK) WHERE gun_id=:gun"), {"gun": gun}).one()
    return session.execute(text("SELECT * FROM dbo.ChargingOrder WITH (UPDLOCK,HOLDLOCK) WHERE order_id=:id"), {"id": order_id}).mappings().one()


def active_version(session, gun_id, at):
    versions = session.execute(text("""
        SELECT v.* FROM dbo.BillingRuleVersion v JOIN dbo.ChargingPile p ON p.station_id=v.station_id
        JOIN dbo.ChargingGun g ON g.pile_id=p.pile_id WHERE g.gun_id=:gun
          AND v.enterprise_id IS NULL AND v.status='ACTIVE' AND v.effective_from<=:at
          AND (v.effective_to IS NULL OR v.effective_to>:at)
    """), {"gun": gun_id, "at": at}).mappings().all()
    if len(versions) != 1:
        raise HTTPException(409, "场站缺少唯一有效的个人计费版本")
    return versions[0]


def check_gun(session, gun_id):
    gun = session.execute(text("""
        SELECT g.status,p.status pile_status,s.status station_status FROM dbo.ChargingGun g WITH (UPDLOCK,HOLDLOCK)
        JOIN dbo.ChargingPile p ON p.pile_id=g.pile_id JOIN dbo.ChargingStation s ON s.station_id=p.station_id
        WHERE g.gun_id=:gun
    """), {"gun": gun_id}).mappings().one_or_none()
    if not gun or gun["status"] != "IDLE" or gun["pile_status"] not in ("IDLE", "OCCUPIED") or gun["station_status"] != "OPERATING":
        raise HTTPException(409, "充电枪当前不可用，请刷新设备状态")
    if session.execute(text("""
        SELECT TOP(1) a.alarm_id FROM dbo.Alarm a JOIN dbo.AlarmCodeDict d ON d.alarm_code=a.alarm_code
        JOIN dbo.ChargingGun g ON g.pile_id=a.pile_id WHERE g.gun_id=:gun AND (a.gun_id IS NULL OR a.gun_id=g.gun_id)
          AND d.blocks_new_order=1 AND a.status NOT IN ('RECOVERED','CLOSED_UNCONFIRMED')
    """), {"gun": gun_id}).first():
        raise HTTPException(409, "设备存在阻断充电的告警")


def set_occupancy(session, gun_id, occupied, at):
    current = session.execute(text("SELECT status FROM dbo.ChargingGun WHERE gun_id=:gun"), {"gun": gun_id}).scalar_one()
    # Releasing an order must not clear a hardware fault/offline state.
    if occupied or current in ("IDLE", "OCCUPIED"):
        update_device_status(session, gun_id=gun_id, new_status="OCCUPIED" if occupied else "IDLE",
                             change_source="CHARGING_ORDER", change_reason="充电指令占用枪位" if occupied else "设备确认释放枪位", changed_at=at)
    pile = session.execute(text("""
        SELECT p.pile_id,p.status FROM dbo.ChargingPile p JOIN dbo.ChargingGun g ON g.pile_id=p.pile_id WHERE g.gun_id=:gun
    """), {"gun": gun_id}).mappings().one()
    if pile["status"] in ("IDLE", "OCCUPIED"):
        count = session.execute(text("SELECT COUNT(*) FROM dbo.ChargingGun WHERE pile_id=:pile AND status='OCCUPIED'"), {"pile": pile["pile_id"]}).scalar_one()
        update_device_status(session, pile_id=pile["pile_id"], new_status="OCCUPIED" if count else "IDLE",
                             change_source="CHARGING_ORDER", change_reason="汇总充电枪占用状态", changed_at=at)


def enqueue(session, order_id, kind, at):
    session.execute(text("""
        INSERT dbo.OrderCommand(order_id,command_type,status,created_at,deadline_at)
        VALUES(:id,:kind,'PENDING',:at,DATEADD(second,60,:at))
    """), {"id": order_id, "kind": kind, "at": at})


def request_start(session, account, gun_id, request_id, rule_version_id):
    require_local_device(session)
    if not account.user_id or not is_connected_gun(gun_id):
        raise HTTPException(409, "该充电枪尚未接入远程充电服务")
    # Reuse the existing audit JSON for request receipts. A transaction application lock
    # serializes the same account/request even if it is retried against a different gun.
    result = session.execute(text("""
        DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=:key,@LockMode='Exclusive',
          @LockOwner='Transaction',@LockTimeout=5000; SELECT @r;
    """), {"key": f"charge-start:{account.account_id}:{request_id}"}).scalar_one()
    if result < 0:
        raise HTTPException(409, "相同请求正在处理，请稍后刷新")
    prior = session.execute(text("""
        SELECT object_id,after_data FROM dbo.OperationLog WHERE actor_account_id=:actor
          AND action_code='CHARGING_START_REQUEST' AND JSON_VALUE(after_data,'$.request_id')=:key
    """), {"actor": account.account_id, "key": str(request_id)}).mappings().first()
    if prior:
        receipt = json.loads(prior["after_data"])
        if receipt["gun_id"] != gun_id or receipt["rule_version_id"] != str(rule_version_id):
            raise HTTPException(409, "请求编号已用于不同的充电参数")
        return prior["object_id"]
    check_gun(session, gun_id)
    at = server_time(session)
    version = active_version(session, gun_id, at)
    if str(version["rule_version_id"]) != str(rule_version_id):
        raise HTTPException(409, "价格已更新，请刷新并重新确认")
    try:
        order_id = open_personal_order(session, user_id=account.user_id, gun_id=gun_id)
    except (GunOccupied, GunUnavailable) as exc:
        raise HTTPException(409, "充电枪已被占用，请刷新后重选") from exc
    session.execute(text("UPDATE dbo.ChargingOrder SET startup_rule_version_id=:version WHERE order_id=:id"), {"id": order_id, "version": rule_version_id})
    enqueue(session, order_id, "START", at)
    set_occupancy(session, gun_id, True, at)
    log_operation(session, "B", "ChargingOrder", order_id, "CHARGING_START_REQUEST", actor_account_id=account.account_id,
                  after_data=json.dumps({"request_id": str(request_id), "gun_id": gun_id, "rule_version_id": str(rule_version_id)}))
    if os.getenv("EV_COUPON_CHECKOUT_ENABLED") == "1" and all(
        account.scope_for(code) == "SELF" for code in ("ORDER_VIEW", "PAYMENT_EXECUTE", "COUPON_VIEW_SELF")
    ):
        log_operation(session, "B", "ChargingOrder", order_id, "CHECKOUT_REQUIRED", actor_account_id=account.account_id)
    session.flush()
    return str(order_id)


def request_stop(session, account, order_id):
    require_local_device(session)
    order = lock_order(session, order_id, account.user_id)
    if not is_connected_gun(order["gun_id"]):
        raise HTTPException(409, "该充电枪尚未接入远程充电服务")
    previous = session.execute(text("SELECT * FROM dbo.OrderCommand WHERE order_id=:id AND command_type='STOP'"), {"id": order_id}).mappings().one_or_none()
    if previous and previous["status"] in ("PENDING", "SENT", "CONFIRMED"):
        return
    if order["end_time"] is not None or order["start_time"] is None or order["status"] not in ("CHARGING", "ABNORMAL"):
        raise HTTPException(409, "当前订单无法发送停止指令")
    at = server_time(session)
    if previous:
        session.execute(text("""
            UPDATE dbo.OrderCommand SET status='PENDING',created_at=:at,deadline_at=DATEADD(second,60,:at),
              last_attempt_at=NULL,confirmed_at=NULL,last_error=NULL,processed_event_id=NULL,result_hash=NULL,result_snapshot=NULL
            WHERE command_id=:id
        """), {"at": at, "id": previous["command_id"]})
    else:
        enqueue(session, order_id, "STOP", at)
    log_operation(session, "B", "ChargingOrder", order_id, "CHARGING_STOP_REQUEST", actor_account_id=account.account_id)


def finish_command(session, command_id, at, *, error=None, report=None):
    snapshot = json.dumps({"error": error, "report_id": report}, sort_keys=True)
    session.execute(text("""
        UPDATE dbo.OrderCommand SET status=:status,confirmed_at=:confirmed,last_error=:error,
          processed_event_id=:event,result_hash=:hash,result_snapshot=:snapshot WHERE command_id=:id
    """), {"id": command_id, "status": "FAILED" if error else "CONFIRMED", "confirmed": None if error else at,
           "error": error, "event": "DEV-" + str(command_id), "hash": hashlib.sha256(snapshot.encode()).hexdigest(), "snapshot": snapshot})


def progress_stage(order, commands):
    by_type = {c["command_type"]: c for c in commands}
    stop = by_type.get("STOP")
    start = by_type.get("START")
    if order["status"] == "PAID":
        return "PAID"
    if order["end_time"] is not None and order["device_released_at"] is not None:
        return "PAYABLE" if order["priced_at"] else "PRICING"
    if stop and stop["status"] in ("PENDING", "SENT"):
        return "STOPPING"
    if order["status"] in ("ABNORMAL", "CANCELLED") or (start and start["status"] == "FAILED"):
        return "ATTENTION"
    if order["status"] == "CHARGING":
        return "CHARGING"
    return "STARTING"
