"""User-approved course simulator. Enabled only in EV_WEB_TEST."""
import hashlib
import json
import os
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import text

from evplatform.billing import price_order
from evplatform.orders import open_personal_order
from evplatform.services import log_operation
from evplatform.stations import update_device_status


def require_simulator(session):
    if os.getenv("EV_SIMULATOR_ENABLED") != "1" or session.execute(text("SELECT DB_NAME()")).scalar_one() != "EV_WEB_TEST":
        raise HTTPException(403, "课程设备模拟仅在已启用的独立测试库开放")


def simulator_time(session):
    return session.execute(text("SELECT DATEADD(day,-1,DATEADD(minute,DATEDIFF(minute,0,SYSDATETIME()),0))")).scalar_one()


def lock_own_order(session, order_id, user_id):
    gun = session.execute(text("""
        SELECT gun_id FROM dbo.ChargingOrder WHERE order_id=:id AND user_id=:user AND order_type='PERSONAL'
    """), {"id": order_id, "user": user_id}).scalar_one_or_none()
    if gun is None or not gun.startswith("QH_SIM_"):
        raise HTTPException(404, "模拟订单不存在或不属于当前车主")
    session.execute(text("SELECT gun_id FROM dbo.ChargingGun WITH (UPDLOCK,HOLDLOCK) WHERE gun_id=:gun"), {"gun": gun}).one()
    return session.execute(text("""
        SELECT * FROM dbo.ChargingOrder WITH (UPDLOCK,HOLDLOCK)
        WHERE order_id=:id AND user_id=:user AND order_type='PERSONAL'
    """), {"id":order_id,"user":user_id}).mappings().one()


def add_sample(session, order, collected, energy, sample_type):
    report_id = "SIM-" + uuid4().hex
    report_type = {"START":"CHARGING_START", "END":"CHARGING_END", "PERIODIC":"MINUTE_MONITOR"}[sample_type]
    session.execute(text("""
        INSERT dbo.DeviceReport(report_id,pile_id,generated_at,received_at,payload_hash,processing_status,processed_at,report_type)
        SELECT :report,pile_id,:time,:time,:hash,'PROCESSED',:time,:type FROM dbo.ChargingGun WHERE gun_id=:gun
    """), {"report":report_id,"time":collected,"hash":hashlib.sha256(f"{energy}:{collected}".encode()).hexdigest(),"type":report_type,"gun":order["gun_id"]})
    session.execute(text("""
        INSERT dbo.ChargingMeterSample(order_id,device_session_no,report_id,collected_at,cumulative_kwh,sample_type,validation_status)
        VALUES(:id,:session,:report,:time,:energy,:type,'VALID')
    """), {"id":order["order_id"],"session":f"SIM-{order['order_id']}","report":report_id,"time":collected,"energy":energy,"type":sample_type})
    return report_id


def command(session, order_id, kind, at, report, event):
    snapshot=json.dumps({"mode":"COURSE_SIMULATOR","report_id":report,"device_session_no":f"SIM-{order_id}"},sort_keys=True)
    session.execute(text("""
        INSERT dbo.OrderCommand(order_id,command_type,status,created_at,deadline_at,last_attempt_at,confirmed_at,
            processed_event_id,result_hash,result_snapshot)
        VALUES(:id,:kind,'CONFIRMED',:time,DATEADD(minute,5,:time),:time,:time,:event,:hash,:snapshot)
    """), {"id":order_id,"kind":kind,"time":at,"event":event,"hash":hashlib.sha256(snapshot.encode()).hexdigest(),"snapshot":snapshot})


def start(session, account, gun_id, request_id):
    require_simulator(session)
    if not account.user_id or not gun_id.startswith("QH_SIM_"):
        raise HTTPException(403,"请选择课程模拟场站中的充电枪")
    gun = session.execute(text("""
        SELECT g.status, p.status pile_status, s.status station_status FROM dbo.ChargingGun g WITH (UPDLOCK,HOLDLOCK)
        JOIN dbo.ChargingPile p ON p.pile_id=g.pile_id JOIN dbo.ChargingStation s ON s.station_id=p.station_id
        WHERE g.gun_id=:gun
    """),{"gun":gun_id}).mappings().one_or_none()
    event="SIM-START-"+str(request_id)
    prior=session.execute(text("""
        SELECT o.order_id,o.gun_id,o.user_id FROM dbo.OrderCommand c WITH (UPDLOCK,HOLDLOCK)
        JOIN dbo.ChargingOrder o ON o.order_id=c.order_id WHERE c.processed_event_id=:event
    """),{"event":event}).mappings().one_or_none()
    if prior:
        if prior["user_id"]!=account.user_id or prior["gun_id"]!=gun_id:
            raise HTTPException(409,"启动请求编号已被使用")
        return str(prior["order_id"])
    if not gun or gun["status"]!="IDLE" or gun["pile_status"] not in ("IDLE","OCCUPIED") or gun["station_status"]!="OPERATING":
        raise HTTPException(409,"充电枪当前不可用，请刷新设备状态")
    blocking=session.execute(text("""
        SELECT TOP(1) a.alarm_id FROM dbo.Alarm a JOIN dbo.AlarmCodeDict d ON d.alarm_code=a.alarm_code
        JOIN dbo.ChargingGun g ON g.pile_id=a.pile_id WHERE g.gun_id=:gun AND (a.gun_id IS NULL OR a.gun_id=g.gun_id)
          AND d.blocks_new_order=1 AND a.status NOT IN ('RECOVERED','CLOSED_UNCONFIRMED')
    """),{"gun":gun_id}).first()
    if blocking:
        raise HTTPException(409,"设备存在阻断充电的告警")
    now=simulator_time(session)
    last_end=session.execute(text("SELECT MAX(end_time) FROM dbo.ChargingOrder WHERE gun_id=:gun"),{"gun":gun_id}).scalar_one()
    if last_end and last_end>=now:
        now=last_end+timedelta(minutes=1)
    version=session.execute(text("""
        SELECT v.rule_version_id FROM dbo.BillingRuleVersion v
        JOIN dbo.ChargingPile p ON p.station_id=v.station_id JOIN dbo.ChargingGun g ON g.pile_id=p.pile_id
        WHERE g.gun_id=:gun AND v.enterprise_id IS NULL AND v.status='ACTIVE'
          AND v.effective_from<=:at AND (v.effective_to IS NULL OR v.effective_to>:at)
    """),{"gun":gun_id,"at":now}).scalars().all()
    if len(version)!=1:
        raise HTTPException(409,"场站缺少唯一有效的个人计费版本")
    order_id=open_personal_order(session,user_id=account.user_id,gun_id=gun_id)
    session.execute(text("""
        UPDATE dbo.ChargingOrder SET status='CHARGING',start_time=:now,startup_rule_version_id=:version
        WHERE order_id=:id
    """),{"id":order_id,"now":now,"version":version[0]})
    report=add_sample(session,{"order_id":order_id,"gun_id":gun_id},now,Decimal(0),"START")
    command(session,order_id,"START",now,report,event)
    update_device_status(session,gun_id=gun_id,new_status="OCCUPIED",change_source="CHARGING_ORDER",change_reason="课程模拟设备确认启动",changed_at=now)
    pile_id=session.execute(text("SELECT pile_id FROM dbo.ChargingGun WHERE gun_id=:gun"),{"gun":gun_id}).scalar_one()
    update_device_status(session,pile_id=pile_id,new_status="OCCUPIED",change_source="CHARGING_ORDER",change_reason="课程模拟枪位开始占用",changed_at=now)
    log_operation(session,"B","ChargingOrder",order_id,"SIM_START",actor_account_id=account.account_id)
    return str(order_id)


def advance(session, order, expected_sample_id):
    if order["status"]!="CHARGING":
        raise HTTPException(409,"当前订单已经停止")
    latest=session.execute(text("""
        SELECT TOP(1) sample_id,collected_at,cumulative_kwh FROM dbo.ChargingMeterSample
        WHERE order_id=:id AND validation_status='VALID' ORDER BY collected_at DESC,sample_id DESC
    """),{"id":order["order_id"]}).mappings().one()
    # The client's last sample is an optimistic concurrency token.
    if str(latest["sample_id"])!=str(expected_sample_id):
        return
    begin=latest["collected_at"]
    end=begin+timedelta(minutes=1)
    if end-order["start_time"]>timedelta(hours=12):
        raise HTTPException(409,"单次课程模拟最多推进12小时，请停止并核价")
    rules=session.execute(text("""
        SELECT billing_rule_id,period_start_time,period_end_time FROM dbo.BillingRule
        WHERE rule_version_id=:version
    """),{"version":order["startup_rule_version_id"]}).mappings().all()
    matching=[r for r in rules if (
        r["period_start_time"]<r["period_end_time"] and begin.date()==end.date() and
        begin.time()>=r["period_start_time"] and end.time()<=r["period_end_time"]
    ) or (
        r["period_start_time"]>r["period_end_time"] and begin.time()>=r["period_start_time"] and
        (end.date()==begin.date() or end.time()<=r["period_end_time"])
    )]
    if len(matching)!=1:
        raise HTTPException(409,"当前模拟分钟缺少唯一分时费率，无法继续采样")
    rule=matching[0]["billing_rule_id"]
    energy=Decimal("0.500")
    previous=session.execute(text("""
        SELECT order_fee_detail_id FROM dbo.OrderFeeDetail WHERE order_id=:id AND billing_rule_id=:rule AND segment_end=:begin
    """),{"id":order["order_id"],"rule":rule,"begin":begin}).scalar_one_or_none()
    if previous is None:
        session.execute(text("""
            INSERT dbo.OrderFeeDetail(order_id,billing_rule_id,segment_start,segment_end,segment_energy_kwh,free_service_fee)
            VALUES(:id,:rule,:begin,:end,:energy,0)
        """),{"id":order["order_id"],"rule":rule,"begin":begin,"end":end,"energy":energy})
    else:
        session.execute(text("""
            UPDATE dbo.OrderFeeDetail SET segment_end=:end,segment_energy_kwh=segment_energy_kwh+:energy WHERE order_fee_detail_id=:id
        """),{"id":previous,"end":end,"energy":energy})
    add_sample(session,order,end,latest["cumulative_kwh"]+energy,"PERIODIC")
    session.execute(text("UPDATE dbo.ChargingOrder SET energy_kwh=energy_kwh+:energy WHERE order_id=:id"),
                    {"id":order["order_id"],"energy":energy})


def stop(session, account, order):
    if order["status"] in ("PENDING_PAYMENT","PAID") and order["priced_at"] is not None:
        return
    if order["status"]!="CHARGING":
        raise HTTPException(409,"当前订单状态无法停止")
    samples=session.execute(text("""
        SELECT TOP(1) sample_id,collected_at,cumulative_kwh FROM dbo.ChargingMeterSample
        WHERE order_id=:id AND validation_status='VALID' ORDER BY collected_at DESC,sample_id DESC
    """),{"id":order["order_id"]}).mappings().one()
    if samples["collected_at"]==order["start_time"]:
        advance(session,order,samples["sample_id"])
        samples=session.execute(text("""
            SELECT TOP(1) collected_at,cumulative_kwh FROM dbo.ChargingMeterSample
            WHERE order_id=:id ORDER BY collected_at DESC,sample_id DESC
        """),{"id":order["order_id"]}).mappings().one()
    end=samples["collected_at"]
    report=add_sample(session,order,end,samples["cumulative_kwh"],"END")
    command(session,order["order_id"],"STOP",end,report,"SIM-STOP-"+str(order["order_id"]))
    session.execute(text("""
        UPDATE dbo.ChargingOrder SET end_time=:end,device_released_at=:end,status='PENDING_PAYMENT'
        WHERE order_id=:id
    """),{"id":order["order_id"],"end":end})
    price_order(session,order_id=order["order_id"])
    update_device_status(session,gun_id=order["gun_id"],new_status="IDLE",change_source="CHARGING_ORDER",
                         change_reason="课程模拟设备确认停止并释放",changed_at=end)
    pile=session.execute(text("""
        SELECT p.pile_id,p.status FROM dbo.ChargingPile p JOIN dbo.ChargingGun g ON g.pile_id=p.pile_id WHERE g.gun_id=:gun
    """),{"gun":order["gun_id"]}).mappings().one()
    if pile["status"] in ("IDLE","OCCUPIED"):
        occupied=session.execute(text("SELECT COUNT(*) FROM dbo.ChargingGun WHERE pile_id=:pile AND status='OCCUPIED'"),
                                 {"pile":pile["pile_id"]}).scalar_one()
        update_device_status(session,pile_id=pile["pile_id"],new_status="OCCUPIED" if occupied else "IDLE",
                             change_source="CHARGING_ORDER",change_reason="课程模拟释放后汇总枪位状态",changed_at=end)
    log_operation(session,"B","ChargingOrder",order["order_id"],"SIM_STOP",actor_account_id=account.account_id)
