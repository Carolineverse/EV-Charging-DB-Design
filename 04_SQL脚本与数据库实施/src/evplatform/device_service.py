"""Independent local device adapter. No HTTP request fabricates a device ACK.

This adapter is restricted to two enrolled fixtures in EV_WEB_TEST. Real hardware
requires a protocol adapter with authenticated, deduplicated device events.
"""
import hashlib
import logging
import time
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

from sqlalchemy import text

from evplatform.billing import PricingError, price_order
from evplatform.charging import finish_command, lock_order, require_local_device, server_time, set_occupancy
from evplatform.db import SessionLocal
from evplatform.pricing_v4_preview import Rate, Version, SegmentError, preview
from evplatform.services import log_operation

logger = logging.getLogger(__name__)
LOCAL_GUNS = "('QH_SIM_GUN01','QH_SIM_GUN02')"


class DeviceDataError(ValueError):
    pass


def rules_for(session, order):
    return session.execute(text("SELECT * FROM dbo.BillingRule WHERE rule_version_id=:version"),
                           {"version": order["startup_rule_version_id"]}).mappings().all()


def interval_rule(rules, begin, end):
    matches = []
    for rule in rules:
        for day in (begin.date() - timedelta(days=1), begin.date()):
            left = datetime.combine(day, rule["period_start_time"])
            right = datetime.combine(day, rule["period_end_time"])
            if right <= left:
                right += timedelta(days=1)
            if left <= begin < end <= right:
                matches.append(rule)
    if len(matches) != 1:
        raise DeviceDataError("计量时段缺少唯一费率，请核对冻结的计费版本")
    return matches[0]


def sample_points(rules, begin, end):
    """Include tariff boundaries so no estimated cross-tariff allocation is needed."""
    points = {end}
    day = begin.date()
    while day <= end.date():
        for rule in rules:
            for clock in (rule["period_start_time"], rule["period_end_time"]):
                boundary = datetime.combine(day, clock)
                if begin < boundary < end:
                    points.add(boundary)
        day += timedelta(days=1)
    return sorted(points)


def add_sample(session, order, at, energy, kind):
    report = "LOCAL-" + uuid4().hex
    report_type = {"START": "CHARGING_START", "PERIODIC": "MINUTE_MONITOR", "END": "CHARGING_END"}[kind]
    digest = hashlib.sha256(f"{order['order_id']}:{at}:{energy}:{kind}".encode()).hexdigest()
    session.execute(text("""
        INSERT dbo.DeviceReport(report_id,pile_id,generated_at,received_at,payload_hash,processing_status,processed_at,report_type)
        SELECT :report,pile_id,:at,SYSDATETIME(),:hash,'PROCESSED',SYSDATETIME(),:type
        FROM dbo.ChargingGun WHERE gun_id=:gun
    """), {"report": report, "at": at, "hash": digest, "type": report_type, "gun": order["gun_id"]})
    session.execute(text("""
        INSERT dbo.ChargingMeterSample(order_id,device_session_no,report_id,collected_at,cumulative_kwh,sample_type,validation_status)
        VALUES(:id,:device,:report,:at,:energy,:kind,'VALID')
    """), {"id": order["order_id"], "device": f"LOCAL-{order['order_id']}", "report": report, "at": at, "energy": energy, "kind": kind})
    return report


def capture(session, order, at, ending=False):
    latest = session.execute(text("""
        SELECT TOP(1) * FROM dbo.ChargingMeterSample WHERE order_id=:id AND validation_status='VALID'
        ORDER BY collected_at DESC,sample_id DESC
    """), {"id": order["order_id"]}).mappings().one_or_none()
    if latest is None or order["start_time"] is None:
        raise DeviceDataError("缺少启动计量读数，请联系运营人员核对设备")
    if at < latest["collected_at"]:
        raise DeviceDataError("设备时间倒退，已暂停处理")
    report = None
    if at > latest["collected_at"]:
        # A tariff boundary is a billing fact, not an additional meter report.
        for point in (at,):
            # Local adapter has a known constant 30 kW output; derive the cumulative
            # register from the original start, avoiding per-tick rounding drift.
            seconds = Decimal(str((point - order["start_time"]).total_seconds()))
            energy = (seconds * Decimal(30) / Decimal(3600)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            kind = "END" if ending and point == at else "PERIODIC"
            report = add_sample(session, order, point, energy, kind)
        session.execute(text("UPDATE dbo.ChargingOrder SET energy_kwh=:energy WHERE order_id=:id"), {"id": order["order_id"], "energy": energy})
    elif ending:
        report = add_sample(session, order, at, latest["cumulative_kwh"], "END")
    return report


def process_order(session, order_id, at):
    order = lock_order(session, order_id)
    commands = session.execute(text("SELECT * FROM dbo.OrderCommand WITH (UPDLOCK,HOLDLOCK) WHERE order_id=:id"), {"id": order_id}).mappings().all()
    online = session.execute(text("""
        SELECT COUNT(*) FROM dbo.ChargingPile p JOIN dbo.ChargingGun g ON g.pile_id=p.pile_id WHERE g.gun_id=:gun
          AND p.status IN ('IDLE','OCCUPIED') AND g.status IN ('IDLE','OCCUPIED')
    """), {"gun": order["gun_id"]}).scalar_one() == 1
    for command in commands:
        if command["status"] not in ("PENDING", "SENT"):
            continue
        if at >= command["deadline_at"]:
            error = "设备应答超时，请联系运营人员；未确认停止前请勿拔枪"
            finish_command(session, command["command_id"], at, error=error)
            # Only a START never sent to the device is safe to cancel and release.
            safe_cancel = command["command_type"] == "START" and command["status"] == "PENDING"
            session.execute(text("UPDATE dbo.ChargingOrder SET status=:status,device_released_at=:released WHERE order_id=:id"),
                            {"status": "CANCELLED" if safe_cancel else "ABNORMAL", "released": at if safe_cancel else None, "id": order_id})
            if safe_cancel:
                set_occupancy(session, order["gun_id"], False, at)
            log_operation(session, "B", "ChargingOrder", order_id, "DEVICE_COMMAND_TIMEOUT", actor_type="SYSTEM")
            return
        if not online:
            continue
        if command["status"] == "PENDING":
            session.execute(text("UPDATE dbo.OrderCommand SET status='SENT',last_attempt_at=:at WHERE command_id=:id"),
                            {"id": command["command_id"], "at": at})
            continue  # ACK occurs in a subsequent transaction / poll.
        if at <= command["last_attempt_at"]:
            continue
        if command["command_type"] == "START":
            session.execute(text("UPDATE dbo.ChargingOrder SET status='CHARGING',start_time=:at WHERE order_id=:id"), {"id": order_id, "at": at})
            report = add_sample(session, order, at, Decimal(0), "START")
        else:
            report = capture(session, order, at, ending=True)
            session.execute(text("""
                UPDATE dbo.ChargingOrder SET status='PENDING_PAYMENT',end_time=:at,device_released_at=:at WHERE order_id=:id
            """), {"id": order_id, "at": at})
            set_occupancy(session, order["gun_id"], False, at)
        finish_command(session, command["command_id"], at, report=report)
        log_operation(session, "B", "ChargingOrder", order_id, "DEVICE_" + command["command_type"] + "_ACK", actor_type="SYSTEM")
        return
    if online and order["status"] == "CHARGING":
        latest = session.execute(text("SELECT MAX(collected_at) FROM dbo.ChargingMeterSample WHERE order_id=:id AND validation_status='VALID'"), {"id": order_id}).scalar_one()
        if latest is None:
            raise DeviceDataError("缺少有效计量读数")
        if at - latest >= timedelta(seconds=60):
            capture(session, order, at)


def confirmed_meter_energy(order, samples):
    """Validate the complete session before allocating its confirmed total energy."""
    if (not samples or samples[0]["sample_type"] != "START"
            or samples[-1]["sample_type"] != "END"):
        raise DeviceDataError("缺少完整的启动或结束读数，核价已暂停")
    if (samples[0]["collected_at"] != order["start_time"]
            or samples[-1]["collected_at"] != order["end_time"]):
        raise DeviceDataError("起止读数与订单确认时间不一致")
    device_session = samples[0]["device_session_no"]
    for index, sample in enumerate(samples):
        if (not device_session or sample["device_session_no"] != device_session
                or sample["order_id"] != order["order_id"]
                or sample["validation_status"] != "VALID"):
            raise DeviceDataError("计量读数不属于同一有效充电会话")
        expected_kind = "START" if index == 0 else "END" if index == len(samples)-1 else "PERIODIC"
        if sample["sample_type"] != expected_kind:
            raise DeviceDataError("启动、周期或结束读数顺序异常")
        value = sample["cumulative_kwh"]
        if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
            raise DeviceDataError("累计电表读数非法")
        if index:
            previous = samples[index-1]
            if (sample["collected_at"] < previous["collected_at"]
                    or value < previous["cumulative_kwh"]):
                raise DeviceDataError("设备时间或累计电表读数倒退")
            if sample["collected_at"] == previous["collected_at"] and value != previous["cumulative_kwh"]:
                raise DeviceDataError("同一时间存在不一致的计量读数")
    energy = samples[-1]["cumulative_kwh"] - samples[0]["cumulative_kwh"]
    if energy != order["energy_kwh"]:
        raise DeviceDataError("起止电表差值与订单核定电量不一致")
    return energy


def pricing_versions(session, order):
    versions = session.execute(text("""
        SELECT * FROM dbo.BillingRuleVersion WITH (HOLDLOCK)
        WHERE station_id=:station AND enterprise_id IS NULL AND status='ACTIVE'
          AND effective_from<=:end AND (effective_to IS NULL OR effective_to>:start)
    """), {"station": order["opening_station_id"], "start": order["start_time"], "end": order["end_time"]}).mappings().all()
    result = []
    for version in versions:
        rules = session.execute(text("SELECT * FROM dbo.BillingRule WITH (HOLDLOCK) WHERE rule_version_id=:id"),
                                {"id": version["rule_version_id"]}).mappings().all()
        rates = tuple(Rate(r["billing_rule_id"], r["period_start_time"], r["period_end_time"],
                           r["electricity_price"], r["service_price"]) for r in rules)
        result.append(Version(version["rule_version_id"], version["station_id"], version["enterprise_id"],
                              version["effective_from"], version["effective_to"], rates,
                              version["free_minutes"], version["minimum_amount"], version["status"]))
    return tuple(result)


def completed_preview(session, order):
    samples = session.execute(text("""
        SELECT * FROM dbo.ChargingMeterSample WITH (HOLDLOCK)
        WHERE order_id=:id AND validation_status='VALID' ORDER BY collected_at,sample_id
    """), {"id": order['order_id']}).mappings().all()
    energy = confirmed_meter_energy(order, samples)
    try:
        calculated = preview(start=order["start_time"], end=order["end_time"], energy=energy,
                             station_id=order["opening_station_id"], versions=pricing_versions(session, order),
                             startup_version_id=order["startup_rule_version_id"])
    except SegmentError as exc:
        raise DeviceDataError(str(exc)) from exc
    return calculated


def awaits_coupon_checkout(session, order_id):
    return session.execute(text("""SELECT 1 FROM dbo.OperationLog WHERE object_type='ChargingOrder' AND object_id=:id
        AND action_code='CHARGING_START_REQUEST' AND JSON_VALUE(after_data,'$.coupon_checkout')='true'"""), {'id': str(order_id)}).first() is not None


def price_completed(session, order_id, *, checkout=False, discount_amount=Decimal('0.00')):
    order = lock_order(session, order_id)
    if order['status'] != 'PENDING_PAYMENT' or order['priced_at'] is not None:
        return
    if awaits_coupon_checkout(session, order_id) and not checkout:
        return
    calculated = completed_preview(session, order)
    expected = [(s.rule_id, s.start, s.end, s.energy, s.free_service) for s in calculated.segments]
    existing = session.execute(text("""
        SELECT billing_rule_id,segment_start,segment_end,segment_energy_kwh,free_service_fee
        FROM dbo.OrderFeeDetail WITH (UPDLOCK,HOLDLOCK) WHERE order_id=:id
        ORDER BY segment_start,order_fee_detail_id
    """), {"id": order_id}).all()
    if existing and [tuple(row) for row in existing] != expected:
        raise DeviceDataError("已有费用明细与确认计量不一致，请人工核对；未覆盖原记录")
    if not existing:
        for rule, begin, end, allocated, free in expected:
            session.execute(text("""
                INSERT dbo.OrderFeeDetail(order_id,billing_rule_id,segment_start,segment_end,segment_energy_kwh,free_service_fee)
                VALUES(:id,:rule,:begin,:end,:energy,:free)
            """), {"id": order_id, "rule": rule, "begin": begin, "end": end, "energy": allocated, "free": free})
    priced = price_order(session, order_id=order_id, discount_amount=discount_amount)
    if (priced.electricity_base, priced.service_base, priced.free_service_fee, priced.minimum_adjustment, priced.payable_amount) != (
            calculated.electricity, calculated.service, calculated.free_service, calculated.minimum_adjustment, calculated.payable-discount_amount):
        raise DeviceDataError("数据库核价与分段计算结果不一致，本次核价须回滚")
    log_operation(session, "B", "ChargingOrder", order_id, "CHARGING_PRICED", actor_type="SYSTEM")
    return priced


def poll_once(factory=SessionLocal, *, now=None):
    """Recover pending work on every poll; each order and pricing use separate commits."""
    with factory() as session:
        require_local_device(session)
        ids = session.execute(text(f"""
            SELECT order_id FROM dbo.ChargingOrder o WHERE gun_id IN {LOCAL_GUNS}
              AND (status='CHARGING' OR EXISTS(SELECT 1 FROM dbo.OrderCommand c WHERE c.order_id=o.order_id AND c.status IN ('PENDING','SENT')))
        """)).scalars().all()
    for order_id in ids:
        try:
            with factory() as session:
                process_order(session, order_id, now or server_time(session))
                session.commit()
        except DeviceDataError as exc:
            with factory() as session:
                lock_order(session, order_id)
                session.execute(text("UPDATE dbo.ChargingOrder SET status='ABNORMAL' WHERE order_id=:id"), {"id": order_id})
                pending = session.execute(text("SELECT command_id FROM dbo.OrderCommand WHERE order_id=:id AND status IN ('PENDING','SENT')"), {"id": order_id}).scalars().all()
                for command_id in pending:
                    finish_command(session, command_id, now or server_time(session), error=str(exc))
                log_operation(session, "B", "ChargingOrder", order_id, "DEVICE_DATA_ERROR", actor_type="SYSTEM")
                session.commit()
            logger.warning("Order %s device data: %s", order_id, exc)
    with factory() as session:
        pending_prices = session.execute(text(f"""
            SELECT order_id FROM dbo.ChargingOrder WHERE gun_id IN {LOCAL_GUNS} AND status='PENDING_PAYMENT' AND priced_at IS NULL
        """)).scalars().all()
    for order_id in pending_prices:
        try:
            with factory() as session:
                price_completed(session, order_id)
                session.commit()
        except (PricingError, DeviceDataError) as exc:
            # Device STOP has already committed. Leave payment blocked, retry next poll.
            logger.warning("Order %s pricing pending: %s", order_id, exc)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with SessionLocal() as lease:
        require_local_device(lease)
        acquired = lease.execute(text("""
            DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource='EV:local-device-service',
              @LockMode='Exclusive',@LockOwner='Session',@LockTimeout=0; SELECT @r;
        """)).scalar_one()
        if acquired < 0:
            raise RuntimeError("Another local device service already holds the adapter lease")
        logger.info("Local device adapter started; EV_WEB_TEST, two enrolled connectors, real clock, 30 kW")
        try:
            while True:
                try:
                    poll_once()
                except Exception:
                    logger.exception("Device poll failed; uncommitted work rolled back")
                time.sleep(2)
        finally:
            lease.execute(text("EXEC sys.sp_releaseapplock @Resource='EV:local-device-service',@LockOwner='Session'"))


if __name__ == "__main__":
    main()
