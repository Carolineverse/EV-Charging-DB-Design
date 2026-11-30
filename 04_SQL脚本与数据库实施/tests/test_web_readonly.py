import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from evplatform.web.app import create_app


ROLE_ACCOUNTS = {
    "R01": "demo_admin_r01",
    "R02": "demo_engineer_r02",
    "R03": "demo_settlement_r03",
    "R04": "B_DEMO_USER01",
    "R05": "B_DEMO_ENT01",
}
ROLE_PERMISSION_COUNTS = {"R01": 24, "R02": 12, "R03": 21, "R04": 15, "R05": 12}


@pytest.fixture
def readonly_client(session_factory):
    app = create_app(session_factory=session_factory, auth_secret="readonly-test-secret-32-bytes-long")
    return TestClient(app), app


def test_five_role_identity_and_navigation(readonly_client, session_factory):
    client, app = readonly_client
    with session_factory() as session:
        rows = session.execute(
            text("SELECT role_id, account_id, username FROM dbo.SysAccount")
        ).all()
    account_by_name = {username: account_id for role_id, account_id, username in rows}
    for role_code, username in ROLE_ACCOUNTS.items():
        token, _ = app.state.token_service.create(account_by_name[username])
        response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200
        assert response.json()["role_code"] == role_code
        assert len(response.json()["permissions"]) == ROLE_PERMISSION_COUNTS[role_code]
        navigation = client.get("/api/navigation", headers={"Authorization": f"Bearer {token}"})
        assert navigation.status_code == 200
        labels = [item["label"] for group in navigation.json()["groups"] for item in group["items"]]
        assert "我的通知" in labels
        notifications = client.get("/api/notifications", headers={"Authorization": f"Bearer {token}"})
        assert notifications.status_code == 200
        assert notifications.json()["total"] >= 0


def test_station_api_enforces_permission_and_public_scope(readonly_client, session_factory):
    client, app = readonly_client
    with session_factory() as session:
        account_ids = {
            row.role_code: row.account_id
            for row in session.execute(text("""
                SELECT r.role_code, a.account_id, a.username
                FROM dbo.SysAccount a JOIN dbo.SysRole r ON r.role_id = a.role_id
            """))
            if row.username in ROLE_ACCOUNTS.values()
        }
        expected = {
            "R01": session.execute(text("SELECT COUNT(*) FROM dbo.ChargingStation")).scalar_one(),
            "PUBLIC": session.execute(text("SELECT COUNT(*) FROM dbo.ChargingStation WHERE status = 'OPERATING'")).scalar_one(),
        }
    for role_code in ("R02", "R03"):
        token, _ = app.state.token_service.create(account_ids[role_code])
        assert client.get("/api/stations", headers={"Authorization": f"Bearer {token}"}).status_code == 403
    for role_code in ("R01", "R04", "R05"):
        token, _ = app.state.token_service.create(account_ids[role_code])
        response = client.get("/api/stations?size=100", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200
        assert response.json()["total"] == expected["R01" if role_code == "R01" else "PUBLIC"]


def test_live_grants_and_a1_a2_reads(readonly_client, session_factory):
    client, app = readonly_client
    seed = (Path(__file__).parents[1] / "sql" / "seed" / "r_base.sql").read_text(encoding="utf-8")
    section = seed.split("INSERT INTO @GrantSeed", 1)[1].split("UPDATE dbo.SysPermission", 1)[0]
    grants = re.findall(r"\('(R0[1-5])', '([A-Z_]+)', '([A-Z]+)'\)", section)

    def fetch(role, path):
        token, _ = app.state.token_service.create(account_ids[role])
        return client.get(path, headers={"Authorization": f"Bearer {token}"})

    with session_factory() as session:
        account_ids = {
            role: session.execute(text("SELECT account_id FROM dbo.SysAccount WHERE username = :name"),
                                  {"name": name}).scalar_one()
            for role, name in ROLE_ACCOUNTS.items()
        }
        device_total = session.execute(text("SELECT COUNT(*) FROM dbo.v_A1GunPileAvailability")).scalar_one()
        assigned_devices = session.execute(text("""
            SELECT COUNT(*) FROM dbo.v_A1GunPileAvailability AS v
            WHERE EXISTS (
                SELECT 1 FROM dbo.StaffStationAssignment AS a
                JOIN dbo.StaffProfile AS s ON s.staff_id = a.staff_id
                WHERE s.account_id = :id AND s.employment_status = 'ACTIVE' AND a.station_id = v.station_id
                  AND a.effective_from <= SYSDATETIME()
                  AND (a.effective_to IS NULL OR a.effective_to > SYSDATETIME())
            )
        """), {"id": account_ids["R02"]}).scalar_one()
        bill_total = session.execute(text("""
            SELECT COUNT(*) FROM dbo.EnterpriseSettlement AS s
            JOIN dbo.EnterpriseProfile AS e ON e.enterprise_id = s.enterprise_id
            WHERE e.account_id = :id
        """), {"id": account_ids["R05"]}).scalar_one()
        fleet_total = session.execute(text("""
            SELECT COUNT(*) FROM dbo.ChargingOrder AS o
            JOIN dbo.EnterpriseCardBinding AS b ON b.binding_id = o.binding_id
            JOIN dbo.EnterpriseCard AS c ON c.enterprise_card_id = b.enterprise_card_id
            JOIN dbo.EnterpriseProfile AS e ON e.enterprise_id = c.enterprise_id
            WHERE e.account_id = :id AND o.order_type = 'ENTERPRISE'
        """), {"id": account_ids["R05"]}).scalar_one()

    for role in ROLE_ACCOUNTS:
        response = fetch(role, "/api/auth/me")
        assert response.status_code == 200
        actual = {(p["permission_code"], p["data_scope"]) for p in response.json()["permissions"]}
        assert actual == {(p, scope) for r, p, scope in grants if r == role}

    for role, expected in (("R01", device_total), ("R02", assigned_devices)):
        response = fetch(role, "/api/devices")
        assert response.status_code == 200
        assert response.json()["total"] == expected
    for role in ("R03", "R04", "R05"):
        assert fetch(role, "/api/devices").status_code == 403

    assert fetch("R04", "/api/wallet?user_id=foreign").status_code == 200
    assert fetch("R05", "/api/wallet").status_code == 403
    for path, expected in (("fleet-orders", fleet_total), ("monthly-bills", bill_total)):
        response = fetch("R05", f"/api/enterprise/{path}?enterprise_id=foreign")
        assert response.status_code == 200
        assert response.json()["total"] == expected
        assert fetch("R04", f"/api/enterprise/{path}").status_code == 403


def test_b_c_d_readonly_pages_respect_original_scopes(readonly_client, session_factory):
    client, app = readonly_client
    with session_factory() as session:
        ids = {
            role: session.execute(text("SELECT account_id FROM dbo.SysAccount WHERE username = :name"),
                                  {"name": name}).scalar_one()
            for role, name in ROLE_ACCOUNTS.items()
        }
        order_ids = session.execute(text("""
            SELECT TOP (20) CONVERT(varchar(20), o.order_id)
            FROM dbo.ChargingOrder AS o
            JOIN dbo.UserProfile AS u ON u.user_id = o.user_id
            WHERE u.account_id = :id AND o.order_type = 'PERSONAL'
            ORDER BY o.created_at DESC, o.order_id DESC
        """), {"id": ids["R04"]}).scalars().all()
        assigned_alarms = session.execute(text("""
            SELECT TOP (20) CONVERT(varchar(20), v.alarm_id)
            FROM dbo.v_PendingAlarm AS v
            JOIN dbo.ChargingPile AS p ON p.pile_id = v.pile_id
            WHERE EXISTS (
                SELECT 1 FROM dbo.StaffStationAssignment AS a
                JOIN dbo.StaffProfile AS f ON f.staff_id = a.staff_id
                WHERE f.account_id = :id AND f.employment_status = 'ACTIVE' AND a.station_id = p.station_id
                  AND a.effective_from <= SYSDATETIME()
                  AND (a.effective_to IS NULL OR a.effective_to > SYSDATETIME())
            )
            ORDER BY v.occurred_at DESC, v.alarm_id DESC
        """), {"id": ids["R02"]}).scalars().all()
        ledger_total = session.execute(text("SELECT COUNT(*) FROM dbo.v_SettlementLedger")).scalar_one()

    def get(role, path):
        token, _ = app.state.token_service.create(ids[role])
        return client.get(path, headers={"Authorization": f"Bearer {token}"})

    response = get("R04", "/api/orders?user_id=foreign")
    assert response.status_code == 200
    assert [row["order_id"] for row in response.json()["items"]] == order_ids
    response = get("R02", "/api/alarms?account_id=999")
    assert response.status_code == 200
    assert [row["alarm_id"] for row in response.json()["items"]] == assigned_alarms
    response = get("R01", "/api/settlements")
    assert response.status_code == 200
    assert response.json()["total"] == ledger_total

    for role, path in (
        ("R01", "/api/orders"), ("R03", "/api/orders"), ("R05", "/api/orders"),
        ("R03", "/api/alarms"), ("R04", "/api/alarms"),
        ("R03", "/api/settlements"), ("R05", "/api/settlements"),
    ):
        assert get(role, path).status_code == 403
