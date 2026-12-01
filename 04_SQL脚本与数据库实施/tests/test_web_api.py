from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from evplatform.auth import InvalidCredentials
from evplatform.notifications import NotificationPage
from evplatform.stations import StationPage
from evplatform.web.access import AccountContext, PermissionGrant
from evplatform.web.app import create_app
from evplatform.web.dependencies import current_account, get_session


@pytest.fixture(autouse=True)
def guard_test_db():
    pass


class NullSession:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


def make_account(*codes: str, scope: str = "ALL") -> AccountContext:
    return AccountContext(
        account_id=7,
        username="demo",
        role_id=1,
        role_code="R01",
        role_name="平台运营管理员",
        subject_type="STAFF",
        display_name="演示管理员",
        staff_id="STF01",
        user_id=None,
        enterprise_id=None,
        permissions=tuple(PermissionGrant(code, code, "R", "VIEW", scope) for code in codes),
    )


def make_client(account: AccountContext | None = None):
    app = create_app(session_factory=NullSession, auth_secret="x" * 32)
    app.dependency_overrides[get_session] = lambda: iter((NullSession(),))
    if account is not None:
        app.dependency_overrides[current_account] = lambda: account
    return TestClient(app), app


def test_health_and_missing_authentication():
    client, _ = make_client()
    assert client.get("/api/health").json() == {"status": "ok"}
    response = client.get("/api/auth/me")
    assert response.status_code == 401


def test_login_returns_a_verifiable_token(monkeypatch):
    client, app = make_client()
    monkeypatch.setattr("evplatform.web.routes.authenticate", lambda session, username, password: 7)
    monkeypatch.setattr("evplatform.web.routes.load_account_context", lambda session, account_id: make_account("KPI_VIEW"))
    response = client.post("/api/auth/login", json={"username": "demo", "password": "secret"})
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert app.state.token_service.verify(body["access_token"]) == 7


def test_login_does_not_expose_credential_details(monkeypatch):
    client, _ = make_client()
    def reject(session, username, password):
        raise InvalidCredentials("invalid")
    monkeypatch.setattr("evplatform.web.routes.authenticate", reject)
    response = client.post("/api/auth/login", json={"username": "missing", "password": "bad"})
    assert response.status_code == 401
    assert response.json()["detail"] == "用户名或密码错误"


def test_me_and_navigation_use_the_current_account():
    client, _ = make_client(make_account("KPI_VIEW", "NOTIFICATION_VIEW"))
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["role_code"] == "R01"
    assert me.json()["permissions"][0]["permission_code"] == "KPI_VIEW"
    navigation = client.get("/api/navigation").json()["groups"]
    assert [item["label"] for group in navigation for item in group["items"]] == ["运营总览", "我的通知"]


def test_permission_denial_is_not_replaced_by_menu_hiding():
    client, _ = make_client(make_account("KPI_VIEW"))
    assert client.get("/api/stations").status_code == 403
    assert client.get("/api/notifications").status_code == 403


def test_station_page_delegates_account_and_filters(monkeypatch):
    client, _ = make_client(make_account("STATION_VIEW"))
    captured = {}
    def query(session, **kwargs):
        captured.update(kwargs)
        return StationPage(items=[{"station_id": "ST01", "station_name": "公园充电站"}], page=2, size=10, total=1)
    monkeypatch.setattr("evplatform.web.routes.list_scoped_stations_page", query)
    response = client.get("/api/stations?keyword=公园&station_status=OPERATING&page=2&size=10")
    assert response.status_code == 200
    assert response.json()["items"] == [{"station_id": "ST01", "station_name": "公园充电站"}]
    assert captured == {
        "account_id": 7,
        "keyword": "公园",
        "status": "OPERATING",
        "page": 2,
        "size": 10,
    }


def test_notification_page_is_always_derived_from_the_account(monkeypatch):
    client, _ = make_client(make_account("NOTIFICATION_VIEW", scope="SELF"))
    captured = {}
    def query(session, **kwargs):
        captured.update(kwargs)
        return NotificationPage(items=[], page=1, size=20, total=0)
    monkeypatch.setattr("evplatform.web.routes.list_own_notifications_page", query)
    response = client.get("/api/notifications?account_id=999")
    assert response.status_code == 200
    assert captured == {"account_id": 7, "page": 1, "size": 20}


@pytest.mark.parametrize("role,scope,expected", [
    ("R01", "ALL", 200), ("R02", "ASSIGNED", 200), ("R02", "ALL", 403),
    ("R03", "ASSIGNED", 200), ("R04", "PUBLIC", 403), ("R05", "PUBLIC", 403),
])
def test_device_api_only_exposes_verified_scopes(monkeypatch, role, scope, expected):
    client, _ = make_client(replace(make_account("DEVICE_VIEW", scope=scope), role_code=role))
    calls = []

    def query(session, **kwargs):
        calls.append(kwargs)
        return StationPage([], 1, 20, 0)

    monkeypatch.setattr("evplatform.web.routes.list_scoped_devices_page", query)
    assert client.get("/api/devices?account_id=999").status_code == expected
    assert calls == ([{"account_id": 7, "keyword": None, "page": 1, "size": 20}] if expected == 200 else [])


@pytest.mark.parametrize("route,permission,role,scope,profile,handler", [
    ("/api/wallet", "BALANCE_VIEW", "R04", "SELF", "user_id", "get_member_wallet"),
    ("/api/enterprise/fleet-orders", "FLEET_ORDER_VIEW", "R05", "ENTERPRISE", "enterprise_id", "list_enterprise_orders_page"),
    ("/api/enterprise/monthly-bills", "MONTHLY_BILL_VIEW", "R05", "ENTERPRISE", "enterprise_id", "list_enterprise_bills_page"),
])
def test_membership_reads_use_only_authenticated_profile(monkeypatch, route, permission, role, scope, profile, handler):
    account = replace(make_account(permission, scope=scope), role_code=role)
    seen = []

    def query(session, **kwargs):
        seen.append(kwargs[profile])
        return None if profile == "user_id" else StationPage([], 1, 20, 0)

    monkeypatch.setattr(f"evplatform.web.routes.{handler}", query)
    client, _ = make_client(account)
    assert client.get(f"{route}?{profile}=other").status_code == 403
    client, _ = make_client(replace(account, **{profile: "authenticated"}))
    assert client.get(f"{route}?{profile}=other").status_code == 200
    assert seen == ["authenticated"]
