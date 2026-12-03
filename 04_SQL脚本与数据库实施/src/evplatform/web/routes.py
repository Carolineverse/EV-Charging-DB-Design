from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import text

from evplatform.auth import AccountLocked, InvalidCredentials, login as authenticate
from evplatform.enterprise import list_enterprise_orders_page
from evplatform.membership_queries import get_member_wallet, list_enterprise_bills_page
from evplatform.notifications import list_own_notifications_page
from evplatform.operations_queries import list_pending_alarms_page, list_settlement_ledger_page
from evplatform.order_queries import list_orders_page
from evplatform.stations import list_scoped_devices_page, list_scoped_stations_page
from evplatform.services import station_access_condition
from evplatform.web.access import AccountContext, load_account_context
from evplatform.web.catalog import build_navigation
from evplatform.web.dependencies import current_account, get_session, require_permission
from evplatform.web.schemas import LoginRequest, TokenResponse
from evplatform.dashboard import build_dashboard
from evplatform.charging import device_label, is_connected_gun, station_label


router = APIRouter()


@router.get("/dashboard")
def dashboard(account: AccountContext = Depends(current_account), session=Depends(get_session)) -> dict:
    return build_dashboard(session, account)


@router.get("/health")
def health() -> dict:
    return {"status": "ok"}


@router.post("/auth/login", response_model=TokenResponse)
def login(credentials: LoginRequest, request: Request, session=Depends(get_session)) -> TokenResponse:
    try:
        account_id = authenticate(session, credentials.username, credentials.password)
    except AccountLocked as exc:
        raise HTTPException(status_code=status.HTTP_423_LOCKED, detail="账号已锁定，请联系管理员") from exc
    except InvalidCredentials as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    if load_account_context(session, account_id) is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="账号不可用")
    token, expires_at = request.app.state.token_service.create(account_id)
    return TokenResponse(access_token=token, expires_at=expires_at)


@router.get("/auth/me")
def me(account: AccountContext = Depends(current_account)) -> dict:
    return {
        "account_id": account.account_id,
        "username": account.username,
        "role_id": account.role_id,
        "role_code": account.role_code,
        "role_name": account.role_name,
        "subject_type": account.subject_type,
        "portal": account.portal,
        "display_name": account.display_name,
        "staff_id": account.staff_id,
        "user_id": account.user_id,
        "enterprise_id": account.enterprise_id,
        "permissions": [
            {
                "permission_code": grant.permission_code,
                "permission_name": grant.permission_name,
                "module_code": grant.module_code,
                "action_code": grant.action_code,
                "data_scope": grant.data_scope,
            }
            for grant in account.permissions
        ],
    }


@router.get("/navigation")
def navigation(account: AccountContext = Depends(current_account)) -> dict:
    return {"groups": build_navigation(account)}


@router.get("/stations")
def stations(
    keyword: str | None = Query(default=None, max_length=100),
    station_status: Literal["OPERATING", "SUSPENDED", "CLOSED"] | None = None,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    account: AccountContext = Depends(require_permission("STATION_VIEW", "ALL", "PUBLIC")),
    session=Depends(get_session),
) -> dict:
    result = list_scoped_stations_page(
        session,
        account_id=account.account_id,
        keyword=keyword,
        status=station_status,
        page=page,
        size=size,
    )
    items = [{**row, "station_name": station_label(row["station_id"], row["station_name"])} for row in result.items]
    return {"items": items, "page": result.page, "size": result.size, "total": result.total}


@router.get("/stations/{station_id}")
def station_detail(
    station_id: str,
    account: AccountContext = Depends(require_permission("STATION_VIEW", "ALL", "PUBLIC")),
    session=Depends(get_session),
) -> dict:
    from evplatform.services import station_access_condition
    params = {"account_id": account.account_id, "permission_code": "STATION_VIEW", "id": station_id}
    station = session.execute(text(f"""
        SELECT s.station_id, s.station_name, s.address, s.business_hours, s.parking_fee_standard, s.status
        FROM dbo.ChargingStation s WHERE s.station_id=:id AND {station_access_condition()}
    """), params).mappings().one_or_none()
    if station is None:
        raise HTTPException(404, "场站不存在或暂不可见")
    guns = session.execute(text("""
        SELECT g.gun_id, g.pile_id, g.gun_type, g.max_output_power_kw,
               CASE WHEN EXISTS (SELECT 1 FROM dbo.DeviceAssetCase c
                 WHERE c.pile_id=p.pile_id AND (c.gun_id IS NULL OR c.gun_id=g.gun_id)
                   AND c.case_type='RETIRE' AND c.status='COMPLETED') THEN 'RETIRED' ELSE g.status END status
        FROM dbo.ChargingGun g JOIN dbo.ChargingPile p ON p.pile_id=g.pile_id
        WHERE p.station_id=:id ORDER BY g.pile_id,g.gun_id
    """), params).mappings().all()
    connected = session.execute(text("SELECT DB_NAME()")).scalar_one() == "EV_WEB_TEST"
    return {"station": {**dict(station), "station_name": station_label(station_id, station["station_name"])},
            "guns": [{**dict(g), "label": device_label(g["gun_id"]),
                      "remote_start_available": connected and g["status"] != "RETIRED" and is_connected_gun(g["gun_id"])} for g in guns]}


@router.get("/notifications")
def notifications(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    account: AccountContext = Depends(require_permission("NOTIFICATION_VIEW", "SELF")),
    session=Depends(get_session),
) -> dict:
    result = list_own_notifications_page(session, account_id=account.account_id, page=page, size=size)
    return {"items": result.items, "page": result.page, "size": result.size, "total": result.total}


@router.get("/devices")
def devices(
    keyword: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    account: AccountContext = Depends(require_permission("DEVICE_VIEW", roles=("R01", "R02", "R03"))),
    session=Depends(get_session),
) -> dict:
    expected_scope = "ALL" if account.role_code == "R01" else "ASSIGNED"
    if account.scope_for("DEVICE_VIEW") != expected_scope:
        raise HTTPException(status_code=403, detail="没有查询设备的权限")
    result = list_scoped_devices_page(session, account_id=account.account_id, keyword=keyword, page=page, size=size)
    return {"items": result.items, "page": result.page, "size": result.size, "total": result.total}


@router.get("/devices/{pile_id}")
def device_detail(
    pile_id: str,
    page: int = Query(1, ge=1, le=100000),
    account: AccountContext = Depends(require_permission("DEVICE_VIEW", roles=("R01", "R02", "R03"))),
    session=Depends(get_session),
):
    if account.scope_for("DEVICE_VIEW") != ("ALL" if account.role_code == "R01" else "ASSIGNED"):
        raise HTTPException(403, "没有查询设备的权限")
    args = {"id": pile_id, "account_id": account.account_id, "permission_code": "DEVICE_VIEW", "offset": (page-1)*20}
    source = f"""FROM dbo.ChargingPile p JOIN dbo.ChargingStation s ON p.station_id=s.station_id
                 WHERE p.pile_id=:id AND {station_access_condition()}"""
    pile = session.execute(text(f"""
        SELECT p.pile_id,s.station_name,p.device_model,p.rated_power_kw,p.communication_protocol,
               p.commissioned_date,p.warranty_end_date,p.last_heartbeat_at,
               CASE WHEN EXISTS (SELECT 1 FROM dbo.DeviceAssetCase c WHERE c.pile_id=p.pile_id
                 AND c.gun_id IS NULL AND c.case_type='RETIRE' AND c.status='COMPLETED')
                 THEN 'RETIRED' ELSE p.status END status
        {source}
    """), args).mappings().one_or_none()
    if pile is None:
        raise HTTPException(404, "设备不存在或不在可查看范围")
    guns = session.execute(text(f"""
        SELECT g.gun_id,g.max_output_power_kw,
               CASE WHEN EXISTS (SELECT 1 FROM dbo.DeviceAssetCase c WHERE c.pile_id=g.pile_id
                 AND (c.gun_id IS NULL OR c.gun_id=g.gun_id) AND c.case_type='RETIRE'
                 AND c.status='COMPLETED') THEN 'RETIRED' ELSE g.status END status
        FROM dbo.ChargingGun g WHERE g.pile_id=:id AND EXISTS (SELECT 1 {source})
        ORDER BY g.gun_id
    """), args).mappings().all()
    history = f"""FROM dbo.DeviceStatusHistory h
        WHERE EXISTS (SELECT 1 {source}) AND (h.pile_id=:id OR EXISTS (
            SELECT 1 FROM dbo.ChargingGun g WHERE g.gun_id=h.gun_id AND g.pile_id=:id))"""
    total = session.execute(text(f"SELECT COUNT(*) {history}"), args).scalar_one()
    changes = session.execute(text(f"""
        SELECT CONVERT(varchar(20),h.history_id) history_id,h.gun_id,h.old_status,h.new_status,
               h.changed_at,h.change_reason
        {history} ORDER BY h.changed_at DESC,h.history_id DESC OFFSET :offset ROWS FETCH NEXT 20 ROWS ONLY
    """), args).mappings().all()
    asset_cases = session.execute(text(f"""
        SELECT TOP (20) CONVERT(varchar(20),c.asset_case_id) asset_case_id,c.case_type,
               c.gun_id,c.status,c.submitted_at,c.reviewed_at
        FROM dbo.DeviceAssetCase c WHERE c.pile_id=:id AND EXISTS (SELECT 1 {source})
          AND c.case_type IN ('ACCEPTANCE','UPGRADE','MIGRATE','RETIRE')
        ORDER BY c.submitted_at DESC,c.asset_case_id DESC
    """), args).mappings().all()
    return {"pile": dict(pile), "guns": [dict(row) for row in guns], "history": [dict(row) for row in changes],
            "asset_cases": [dict(row) for row in asset_cases],
            "total": total, "page": page}


@router.get("/wallet")
def wallet(
    account: AccountContext = Depends(require_permission("BALANCE_VIEW", "SELF", roles=("R04",))),
    session=Depends(get_session),
) -> dict:
    if account.user_id is None:
        raise HTTPException(status_code=403, detail="当前账号没有有效的车主档案")
    return {"wallet": get_member_wallet(session, user_id=account.user_id)}


@router.get("/enterprise/fleet-orders")
def fleet_orders(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    account: AccountContext = Depends(require_permission("FLEET_ORDER_VIEW", "ENTERPRISE", roles=("R05",))),
    session=Depends(get_session),
) -> dict:
    if account.enterprise_id is None:
        raise HTTPException(status_code=403, detail="当前账号没有有效的企业档案")
    result = list_enterprise_orders_page(session, enterprise_id=account.enterprise_id, page=page, size=size)
    items = [{**row, "order_id": str(row["order_id"])} for row in result.items]
    return {"items": items, "page": result.page, "size": result.size, "total": result.total}


@router.get("/enterprise/monthly-bills")
def monthly_bills(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    account: AccountContext = Depends(require_permission("MONTHLY_BILL_VIEW", "ENTERPRISE", roles=("R05",))),
    session=Depends(get_session),
) -> dict:
    if account.enterprise_id is None:
        raise HTTPException(status_code=403, detail="当前账号没有有效的企业档案")
    result = list_enterprise_bills_page(session, enterprise_id=account.enterprise_id, page=page, size=size)
    return {"items": result.items, "page": result.page, "size": result.size, "total": result.total}


@router.get("/orders")
def orders(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    account: AccountContext = Depends(require_permission("ORDER_VIEW", "SELF", "ASSIGNED", roles=("R03", "R04"))),
    session=Depends(get_session),
) -> dict:
    if account.role_code == "R03":
        from evplatform.dashboard import assigned_orders
        return assigned_orders(session, account, page=page, size=size)
    if account.user_id is None:
        raise HTTPException(status_code=403, detail="当前账号没有有效的车主档案")
    result = list_orders_page(session, user_id=account.user_id, personal_only=True, page=page, page_size=size)
    items = [{
        "order_id": str(order.order_id), "gun_id": order.gun_id,
        "status": order.status, "created_at": order.created_at,
    } for order in result.items]
    return {"items": items, "page": result.page, "size": result.page_size, "total": result.total}


@router.get("/alarms")
def alarms(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    account: AccountContext = Depends(require_permission("ALARM_VIEW", roles=("R01", "R02", "R03"))),
    session=Depends(get_session),
) -> dict:
    expected_scope = "ALL" if account.role_code == "R01" else "ASSIGNED"
    if account.scope_for("ALARM_VIEW") != expected_scope:
        raise HTTPException(status_code=403, detail="没有查询告警的权限")
    return list_pending_alarms_page(session, account_id=account.account_id, page=page, size=size)


@router.get("/settlements")
def settlements(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    account: AccountContext = Depends(require_permission("SETTLEMENT_VIEW", "ALL", "ASSIGNED", roles=("R01", "R03"))),
    session=Depends(get_session),
) -> dict:
    expected_scope = "ALL" if account.role_code == "R01" else "ASSIGNED"
    if account.scope_for("SETTLEMENT_VIEW") != expected_scope:
        raise HTTPException(403, "结算数据范围与当前角色不匹配")
    return list_settlement_ledger_page(session, page=page, size=size, account_id=account.account_id if account.role_code == "R03" else None)
