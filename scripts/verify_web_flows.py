"""Exercise the approved EV_WEB_TEST database, rolling all test changes back."""
import secrets
import os

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from evplatform.auth import set_password
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app

engine = create_engine_from_env()
names = {
    "R01": "demo_admin_r01", "R02": "demo_engineer_r02", "R03": "demo_settlement_r03",
    "R04": "B_DEMO_USER01", "R05": "B_DEMO_ENT01",
}
with engine.connect() as connection:
    transaction = connection.begin()
    try:
        assert connection.execute(text("SELECT DB_NAME()")).scalar_one() == "EV_WEB_TEST"
        assert connection.execute(text("SELECT COUNT(*) FROM sys.tables")).scalar_one() == 66
        def factory():
            return Session(bind=connection, join_transaction_mode="create_savepoint")
        app = create_app(session_factory=factory, auth_secret=secrets.token_urlsafe(48))
        client = TestClient(app)
        password = secrets.token_urlsafe(24)
        with factory() as session:
            for name in names.values():
                account_id = session.execute(text("SELECT account_id FROM dbo.SysAccount WHERE username=:name"),
                                             {"name": name}).scalar_one()
                set_password(session, account_id, password)
            session.commit()
        headers = {}
        for role, name in names.items():
            login = client.post("/api/auth/login", json={"username": name, "password": password})
            assert login.status_code == 200, login.text
            headers[role] = {"Authorization": f"Bearer {login.json()['access_token']}"}
            dashboard = client.get("/api/dashboard", headers=headers[role])
            assert dashboard.status_code == 200, dashboard.text
            assert dashboard.json()["metrics"]
            print(role, "login and dashboard passed")

        for path in ("/api/devices", "/api/alarms", "/api/orders", "/api/settlements"):
            response = client.get(path, headers=headers["R03"])
            assert response.status_code == 200, response.text
        service_staff = connection.execute(text("""
            SELECT f.staff_id FROM dbo.StaffProfile f JOIN dbo.SysAccount a ON a.account_id=f.account_id
            WHERE a.username='demo_settlement_r03'
        """)).scalar_one()
        connection.execute(text("""
            INSERT dbo.StaffStationAssignment(staff_id,station_id,effective_from)
            SELECT :staff,station_id,DATEADD(day,-1,SYSDATETIME()) FROM dbo.ChargingStation s
            WHERE station_id='B_DEMO_ST01' AND NOT EXISTS (
                SELECT 1 FROM dbo.StaffStationAssignment x WHERE x.staff_id=:staff
                AND x.station_id=s.station_id AND x.effective_from<=SYSDATETIME()
                AND (x.effective_to IS NULL OR x.effective_to>SYSDATETIME()))
        """), {"staff": service_staff})
        response = client.get("/api/devices?size=100", headers=headers["R03"])
        expected_devices = connection.execute(text("""
            SELECT v.pile_id,v.gun_id FROM dbo.v_A1GunPileAvailability v WHERE EXISTS(
                SELECT 1 FROM dbo.StaffStationAssignment x WHERE x.staff_id=:staff
                AND x.station_id=v.station_id AND x.effective_from<=SYSDATETIME()
                AND (x.effective_to IS NULL OR x.effective_to>SYSDATETIME()))
        """), {"staff":service_staff}).all()
        assert {(r["pile_id"],r["gun_id"]) for r in response.json()["items"]} == set(expected_devices)
        assert client.get("/api/enterprise/cards", headers=headers["R04"]).status_code == 403
        assert client.get("/api/orders", headers=headers["R01"]).status_code == 403
        number = "WEB-" + secrets.token_hex(8)
        created = client.post("/api/enterprise/cards", headers=headers["R05"], json={"card_no": number})
        assert created.status_code == 201, created.text
        repeated = client.post("/api/enterprise/cards", headers=headers["R05"], json={"card_no": number})
        assert repeated.status_code == 409, repeated.text
        assert client.post("/api/enterprise/cards", headers=headers["R04"], json={"card_no": number}).status_code == 403
        print("Enterprise card creation, uniqueness and authorization passed")
        orders = client.get("/api/orders", headers=headers["R04"]).json()["items"]
        if orders:
            detail = client.get(f"/api/orders/{orders[0]['order_id']}", headers=headers["R04"])
            assert detail.status_code == 200, detail.text
            assert "segments" in detail.json()
            assert client.get(f"/api/orders/{orders[0]['order_id']}", headers=headers["R05"]).status_code == 403
        stations = client.get("/api/stations", headers=headers["R04"]).json()["items"]
        if stations:
            detail = client.get(f"/api/stations/{stations[0]['station_id']}", headers=headers["R04"])
            assert detail.status_code == 200, detail.text
            assert "guns" in detail.json()
        bills = client.get("/api/enterprise/monthly-bills", headers=headers["R05"]).json()["items"]
        if bills:
            bill = bills[0]["enterprise_settlement_id"]
            confirmed = client.post(f"/api/enterprise/monthly-bills/{bill}/confirm", headers=headers["R05"])
            assert confirmed.status_code == 200, confirmed.text
            assert client.post(f"/api/enterprise/monthly-bills/{bill}/confirm", headers=headers["R05"]).status_code == 200
            assert client.post(f"/api/enterprise/monthly-bills/{bill}/confirm", headers=headers["R04"]).status_code == 403
        print("Order billing details, station guns and bill confirmation passed")

        own = client.get("/api/workorders", headers=headers["R02"]).json()
        pending = [row for row in own["items"] if row["status"] == "PENDING_ACCEPT"]
        if not pending:
            # Use a single newly inserted work order inside the outer rollback transaction.
            row = connection.execute(text("""
                INSERT dbo.WorkOrder(alarm_id, engineer_staff_id, assigned_at, accept_deadline)
                OUTPUT inserted.work_order_id
                SELECT TOP(1) a.alarm_id, f.staff_id, SYSDATETIME(), DATEADD(hour,1,SYSDATETIME())
                FROM dbo.Alarm a CROSS JOIN dbo.StaffProfile f JOIN dbo.SysAccount s ON s.account_id=f.account_id
                WHERE s.username='demo_engineer_r02'
            """)).scalar_one()
        else:
            row = pending[0]["work_order_id"]
        accepted = client.post(f"/api/workorders/{row}/accept", headers=headers["R02"])
        assert accepted.status_code == 200, accepted.text
        assert client.post(f"/api/workorders/{row}/accept", headers=headers["R02"]).status_code == 200
        assert client.post(f"/api/workorders/{row}/accept", headers=headers["R03"]).status_code == 403
        print("Work order acceptance, retry and authorization passed")
    finally:
        transaction.rollback()
        print("All verification changes rolled back")
