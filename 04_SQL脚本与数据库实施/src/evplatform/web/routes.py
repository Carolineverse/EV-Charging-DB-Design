from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from evplatform.auth import AccountLocked, InvalidCredentials, login as authenticate
from evplatform.enterprise import list_enterprise_orders_page
from evplatform.membership_queries import get_member_wallet, list_enterprise_bills_page
from evplatform.notifications import list_own_notifications_page
from evplatform.operations_queries import list_pending_alarms_page, list_settlement_ledger_page
from evplatform.order_queries import list_orders_page
from evplatform.stations import list_scoped_devices_page, list_scoped_stations_page
from evplatform.web.access import AccountContext, load_account_context
from evplatform.web.catalog import build_navigation
from evplatform.web.dependencies import current_account, get_session, require_permission
from evplatform.web.schemas import LoginRequest, TokenResponse


router = APIRouter(prefix="/api")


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
    return {"items": result.items, "page": result.page, "size": result.size, "total": result.total}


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
    account: AccountContext = Depends(require_permission("DEVICE_VIEW", roles=("R01", "R02"))),
    session=Depends(get_session),
) -> dict:
    expected_scope = "ALL" if account.role_code == "R01" else "ASSIGNED"
    if account.scope_for("DEVICE_VIEW") != expected_scope:
        raise HTTPException(status_code=403, detail="没有查询设备的权限")
    result = list_scoped_devices_page(session, account_id=account.account_id, keyword=keyword, page=page, size=size)
    return {"items": result.items, "page": result.page, "size": result.size, "total": result.total}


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
    account: AccountContext = Depends(require_permission("ORDER_VIEW", "SELF", roles=("R04",))),
    session=Depends(get_session),
) -> dict:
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
    account: AccountContext = Depends(require_permission("ALARM_VIEW", roles=("R01", "R02"))),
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
    account: AccountContext = Depends(require_permission("SETTLEMENT_VIEW", "ALL", roles=("R01",))),
    session=Depends(get_session),
) -> dict:
    return list_settlement_ledger_page(session, page=page, size=size)
