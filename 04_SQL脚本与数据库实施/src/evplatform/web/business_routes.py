import os

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from decimal import Decimal

from evplatform.enterprise import open_enterprise_card
from evplatform.charging import awaits_checkout
from evplatform.services import log_operation
from evplatform.web.access import AccountContext
from evplatform.web.dependencies import get_session, require_permission

router = APIRouter()


@router.get("/driver/vehicles")
def personal_vehicles(
    account=Depends(require_permission("VEHICLE_MANAGE_SELF", "SELF", roles=("R04",))),
    session=Depends(get_session),
):
    if not account.user_id:
        raise HTTPException(403, "车主档案未激活")
    rows = session.execute(text("""
        SELECT vehicle_id, vehicle_model, battery_capacity_kwh, max_charging_power_kw,
               supports_fast_charge, status
        FROM dbo.Vehicle WHERE user_id=:user AND enterprise_id IS NULL
        ORDER BY created_at DESC, vehicle_id
    """), {"user": account.user_id}).mappings()
    return {"items": [dict(row) for row in rows],
            "newcomer_enabled": os.getenv("EV_NEWCOMER_ENABLED") == "1"}

ENGINEER_WORKORDER_SCOPE = """
    w.engineer_staff_id=:staff AND EXISTS (
        SELECT 1 FROM dbo.Alarm a
        JOIN dbo.ChargingPile p ON p.pile_id=a.pile_id
        JOIN dbo.StaffStationAssignment g ON g.station_id=p.station_id
        JOIN dbo.StaffProfile f ON f.staff_id=g.staff_id AND f.employment_status='ACTIVE'
        WHERE a.alarm_id=w.alarm_id AND f.staff_id=:staff
          AND g.effective_from<=SYSDATETIME()
          AND (g.effective_to IS NULL OR g.effective_to>SYSDATETIME())
    )
"""


@router.get("/orders/{order_id}")
def order_detail(
    order_id: int,
    account: AccountContext = Depends(require_permission("ORDER_VIEW", "SELF", "ASSIGNED", roles=("R03", "R04"))),
    session=Depends(get_session),
):
    if account.role_code == "R04":
        if account.scope_for("ORDER_VIEW") != "SELF" or not account.user_id:
            raise HTTPException(403, "没有订单查看权限")
        condition = "o.user_id=:user AND o.order_type='PERSONAL'"
    else:
        if account.scope_for("ORDER_VIEW") != "ASSIGNED":
            raise HTTPException(403, "没有获派订单查看权限")
        condition = """EXISTS (
            SELECT 1 FROM dbo.ServiceCaseAssignment a
            WHERE a.case_type='ORDER_EXCEPTION' AND a.case_id=CONVERT(varchar(50),o.order_id)
              AND a.assigned_account_id=:account AND a.effective_from<=SYSDATETIME()
              AND (a.effective_to IS NULL OR a.effective_to>SYSDATETIME())
        )"""
    order = session.execute(text(f"""
        SELECT CONVERT(varchar(20),o.order_id) order_id, o.gun_id, o.status, o.start_time, o.end_time,
               o.energy_kwh, o.gross_amount, o.minimum_adjustment, o.discount_amount, o.paid_amount, o.priced_at
        FROM dbo.ChargingOrder o WHERE o.order_id=:id AND {condition}
    """), {"id": order_id, "user": account.user_id, "account": account.account_id}).mappings().one_or_none()
    if order is None:
        raise HTTPException(404, "订单不存在或不在当前查看范围")
    rows = session.execute(text("""
        SELECT period_type, segment_start, segment_end, segment_energy_kwh,
               electricity_price, service_price, electricity_amount, service_amount_after_free
        FROM dbo.v_BOrderFeeSegments WHERE order_id=:id ORDER BY segment_start
    """), {"id": order_id}).mappings().all()
    def values(row):
        return {key: str(value) if isinstance(value, Decimal) else value for key, value in row.items()}
    return {"order": values(order), "segments": [values(r) for r in rows],
            "checkout_required": account.role_code == "R04" and order["status"] == "PENDING_PAYMENT"
            and order["end_time"] is not None and order["priced_at"] is None and awaits_checkout(session, order_id)}


@router.post("/enterprise/monthly-bills/{bill_id}/confirm")
def confirm_bill(
    bill_id: str,
    account: AccountContext = Depends(require_permission("ENTERPRISE_BILL_CONFIRM", "ENTERPRISE", roles=("R05",))),
    session=Depends(get_session),
):
    if not account.enterprise_id:
        raise HTTPException(403, "企业档案未激活")
    row = session.execute(text("""
        SELECT * FROM dbo.EnterpriseSettlement WITH (UPDLOCK,HOLDLOCK)
        WHERE enterprise_settlement_id=:id AND enterprise_id=:enterprise
    """), {"id": bill_id, "enterprise": account.enterprise_id}).first()
    if row is None:
        raise HTTPException(404, "账单不存在或不属于当前企业")
    if row.confirmed_at is None:
        from evplatform.web.enterprise_monthly_generation_routes import provenance
        from evplatform.enterprise_receivables import validate_bill_sources, ReceivableConflict
        source = provenance(session, bill_id)
        if source:
            try:
                now = session.execute(text('SELECT SYSDATETIME()')).scalar_one()
                validate_bill_sources(session, dict(row._mapping), source, now)
            except ReceivableConflict as exc:
                raise HTTPException(409, str(exc)) from exc
        session.execute(text("""
            UPDATE dbo.EnterpriseSettlement SET confirmed_at=SYSDATETIME(),updated_at=SYSDATETIME()
            WHERE enterprise_settlement_id=:id AND enterprise_id=:enterprise AND confirmed_at IS NULL
        """), {"id": bill_id, "enterprise": account.enterprise_id})
        log_operation(session, "A2", "EnterpriseSettlement", bill_id, "CONFIRM", actor_account_id=account.account_id)
        session.commit()
    return {"enterprise_settlement_id": bill_id, "confirmed": True}


class CardRequest(BaseModel):
    card_no: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")


@router.get("/enterprise/cards")
def cards(
    page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
    account: AccountContext = Depends(require_permission("ENTERPRISE_CARD_MANAGE", "ENTERPRISE", roles=("R05",))),
    session=Depends(get_session),
):
    if not account.enterprise_id:
        raise HTTPException(403, "企业档案未激活")
    params = {"id": account.enterprise_id, "offset": (page - 1) * size, "size": size}
    total = session.execute(text("SELECT COUNT(*) FROM dbo.EnterpriseCard WHERE enterprise_id=:id"), params).scalar_one()
    rows = session.execute(text("""
        SELECT enterprise_card_id, CONCAT('****', RIGHT(card_no,4)) AS card_no, status, issued_at FROM dbo.EnterpriseCard
        WHERE enterprise_id=:id ORDER BY issued_at DESC, enterprise_card_id
        OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY
    """), params).mappings().all()
    return {"items": [dict(r) for r in rows], "total": total, "page": page, "size": size}


@router.post("/enterprise/cards", status_code=201)
def create_card(
    body: CardRequest,
    account: AccountContext = Depends(require_permission("ENTERPRISE_CARD_MANAGE", "ENTERPRISE", roles=("R05",))),
    session=Depends(get_session),
):
    if not account.enterprise_id:
        raise HTTPException(403, "企业档案未激活")
    try:
        card_id = open_enterprise_card(session, enterprise_id=account.enterprise_id, card_no=body.card_no)
        log_operation(session, "A2", "EnterpriseCard", card_id, "CREATE", actor_account_id=account.account_id)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, "卡号已被使用，请核对后重试") from exc
    return {"enterprise_card_id": card_id}


@router.get("/workorders")
def workorders(
    page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
    account: AccountContext = Depends(require_permission("WORKORDER_VIEW", "ALL", "ASSIGNED", roles=("R01", "R02"))),
    session=Depends(get_session),
):
    expected_scope = "ALL" if account.role_code == "R01" else "ASSIGNED"
    if account.scope_for("WORKORDER_VIEW") != expected_scope:
        raise HTTPException(403, "工单数据范围与当前角色不匹配")
    if account.role_code == "R02" and not account.staff_id:
        raise HTTPException(403, "员工档案未激活")
    condition = "1=1" if account.role_code == "R01" else ENGINEER_WORKORDER_SCOPE
    params = {"staff": account.staff_id, "offset": (page - 1) * size, "size": size}
    total = session.execute(text(f"SELECT COUNT(*) FROM dbo.WorkOrder w WHERE {condition}"), params).scalar_one()
    rows = session.execute(text(f"""
        SELECT CONVERT(varchar(20), w.work_order_id) work_order_id, w.status, w.assigned_at,
               w.accept_deadline, w.accepted_at, a.alarm_name, p.pile_id
        FROM dbo.WorkOrder w
        JOIN dbo.Alarm p ON p.alarm_id=w.alarm_id
        JOIN dbo.AlarmCodeDict a ON a.alarm_code=p.alarm_code
        WHERE {condition} ORDER BY w.assigned_at DESC, w.work_order_id DESC
        OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY
    """), params).mappings().all()
    return {"items": [dict(r) for r in rows], "total": total, "page": page, "size": size}


@router.post("/workorders/{work_order_id}/accept")
def accept_workorder(
    work_order_id: int,
    account: AccountContext = Depends(require_permission("WORKORDER_ACCEPT", "ASSIGNED", roles=("R02",))),
    session=Depends(get_session),
):
    if not account.staff_id:
        raise HTTPException(403, "员工档案未激活")
    row = session.execute(text(f"""
        SELECT w.status,w.accepted_at FROM dbo.WorkOrder w WITH (UPDLOCK, HOLDLOCK)
        WHERE w.work_order_id=:id AND {ENGINEER_WORKORDER_SCOPE}
    """), {"id": work_order_id, "staff": account.staff_id}).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "工单不存在或不属于当前工程师")
    if row['status'] == "PENDING_ACCEPT":
        if row['accepted_at'] is not None:
            raise HTTPException(409,"工单已有接单记录但状态不一致，请先核对")
        minutes=session.execute(text("SELECT p.arrival_timeout_minutes FROM dbo.WorkOrder w JOIN dbo.Alarm a ON a.alarm_id=w.alarm_id JOIN dbo.AlarmLevelPolicy p ON p.alarm_level=a.alarm_level WHERE w.work_order_id=:id"),{"id":work_order_id}).scalar_one()
        accepted=session.execute(text("SELECT CAST(SYSDATETIME() AS datetime2(3))")).scalar_one()
        session.execute(text("""
            UPDATE dbo.WorkOrder SET status='PENDING_ARRIVAL', accepted_at=:now, arrival_deadline=COALESCE(arrival_deadline,DATEADD(minute,:minutes,:now)), updated_at=:now
            WHERE work_order_id=:id AND engineer_staff_id=:staff AND status='PENDING_ACCEPT'
        """), {"id": work_order_id, "staff": account.staff_id,"minutes":minutes,"now":accepted})
        log_operation(session, "C", "WorkOrder", work_order_id, "ACCEPT", actor_account_id=account.account_id)
        session.commit()
    elif row['status'] != "PENDING_ARRIVAL":
        raise HTTPException(409, "当前工单状态无法接单")
    return {"work_order_id": str(work_order_id), "status": "PENDING_ARRIVAL"}
