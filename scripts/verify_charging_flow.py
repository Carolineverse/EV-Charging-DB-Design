"""Async device/payment acceptance. Every scenario rolls back EV_WEB_TEST writes."""
import os
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from evplatform.billing import PricingError
from evplatform.db import create_engine_from_env
from evplatform.device_service import poll_once
from evplatform.web.app import create_app

os.environ["EV_DEVICE_BACKEND"] = "local"
engine = create_engine_from_env()
BASE = datetime(2026, 11, 30, 7, 58, 58)


@contextmanager
def scenario():
    with engine.connect() as connection:
        outer = connection.begin()
        try:
            assert connection.execute(text("SELECT DB_NAME()")).scalar_one() == "EV_WEB_TEST"
            def factory():
                return Session(bind=connection, join_transaction_mode="create_savepoint")
            app = create_app(session_factory=factory, auth_secret=secrets.token_urlsafe(48))
            client = TestClient(app)
            ids = dict(connection.execute(text("""
                SELECT username,account_id FROM dbo.SysAccount
                WHERE username IN ('B_DEMO_USER01','BLK_USER_01','demo_admin_r01')
            """)).all())
            def headers(name):
                token, _ = app.state.token_service.create(ids[name])
                return {"Authorization": f"Bearer {token}"}
            yield connection, factory, client, headers
        finally:
            outer.rollback()


def start(client, owner, gun="QH_SIM_GUN01"):
    quote = client.get("/api/v1/charging/available", headers=owner)
    assert quote.status_code == 200, quote.text
    offer = next(g for g in quote.json()["guns"] if g["gun_id"] == gun)
    payload = {"gun_id": gun, "request_id": str(uuid4()), "rule_version_id": offer["rule_version_id"]}
    with patch("evplatform.charging.server_time", return_value=BASE):
        response = client.post("/api/v1/charging", headers=owner, json=payload)
    assert response.status_code == 202, response.text
    return response.json()["order_id"], payload


with scenario() as (connection, factory, client, headers):
    owner, other, admin = headers("B_DEMO_USER01"), headers("BLK_USER_01"), headers("demo_admin_r01")
    assert client.get("/api/charging/available", headers=admin).status_code == 403
    order_id, payload = start(client, owner)
    def progress():
        response = client.get(f"/api/charging/{order_id}", headers=owner)
        assert response.status_code == 200, response.text
        return response.json()
    assert progress()["stage"] == "STARTING" and not progress()["samples"]
    assert client.post("/api/charging", headers=owner, json=payload).json()["order_id"] == order_id
    assert client.post("/api/charging", headers=owner, json={**payload,"gun_id":"QH_SIM_GUN02"}).status_code == 409
    assert client.post("/api/charging", headers=other, json={**payload,"request_id":str(uuid4())}).status_code == 409
    assert client.get(f"/api/charging/{order_id}", headers=other).status_code == 404
    assert client.post(f"/api/charging/{order_id}/stop", headers=other).status_code == 404
    assert client.post(f"/api/charging/{order_id}/advance", headers=owner,json={}).status_code == 404
    poll_once(factory, now=BASE+timedelta(seconds=1))
    assert progress()["commands"][0]["status"] == "SENT"
    poll_once(factory, now=BASE+timedelta(seconds=2))  # 07:59:00 ACK
    assert progress()["stage"] == "CHARGING"
    for seconds in (62, 122):
        poll_once(factory, now=BASE+timedelta(seconds=seconds))
        before = len(progress()["samples"])
        poll_once(factory, now=BASE+timedelta(seconds=seconds))
        assert len(progress()["samples"]) == before  # worker retries are idempotent
    with patch("evplatform.charging.server_time", return_value=BASE+timedelta(seconds=180)):
        for _ in range(2):
            response = client.post(f"/api/charging/{order_id}/stop", headers=owner)
            assert response.status_code == 202, response.text
    assert progress()["stage"] == "STOPPING"
    poll_once(factory, now=BASE+timedelta(seconds=181))
    with patch("evplatform.device_service.price_order", side_effect=PricingError("acceptance failure")):
        poll_once(factory, now=BASE+timedelta(seconds=182))  # 08:02:00
    assert progress()["stage"] == "PRICING"
    assert connection.execute(text("SELECT status FROM dbo.ChargingGun WHERE gun_id='QH_SIM_GUN01'")).scalar_one() == "IDLE"
    assert client.post(f"/api/orders/{order_id}/payments", headers=owner,json={"request_id":str(uuid4()),"amount":"1"}).status_code == 409
    poll_once(factory, now=BASE+timedelta(seconds=183))
    assert progress()["stage"] == "PAYABLE"
    detail = client.get(f"/api/orders/{order_id}", headers=owner).json()
    assert Decimal(detail["order"]["energy_kwh"]) == Decimal("1.500"), detail
    assert len(detail["segments"]) == 2 and Decimal(detail["order"]["gross_amount"]) == Decimal("1.58"), detail
    assert sum(s["sample_type"] == "END" for s in progress()["samples"]) == 1
    before = connection.execute(text("SELECT balance FROM dbo.UserWallet WHERE user_id='B_DEMO_USER01'")).scalar_one()
    payment = {"amount":"1.58","request_id":str(uuid4())}
    first = client.post(f"/api/orders/{order_id}/payments", headers=owner,json=payment)
    assert first.status_code == 200, first.text
    repeated = client.post(f"/api/orders/{order_id}/payments", headers=owner,json=payment)
    assert repeated.status_code == 200 and repeated.json()["is_idempotent"], repeated.text
    after = connection.execute(text("SELECT balance FROM dbo.UserWallet WHERE user_id='B_DEMO_USER01'")).scalar_one()
    assert before-after == Decimal("1.58") and progress()["stage"] == "PAID"
    assert client.post(f"/api/orders/{order_id}/payments",headers=other,json=payment).status_code == 404
    print("PASS async ACK, request/worker/stop/payment retries, ownership, price failure recovery, cross-tariff 1.500 kWh / 1.58 yuan")

for sent in (False, True):
    with scenario() as (connection, factory, client, headers):
        owner = headers("B_DEMO_USER01")
        order_id, _ = start(client, owner)
        if sent:
            poll_once(factory, now=BASE+timedelta(seconds=1))
        poll_once(factory, now=BASE+timedelta(seconds=61))
        order = connection.execute(text("SELECT status,device_released_at FROM dbo.ChargingOrder WHERE order_id=:id"), {"id":order_id}).one()
        gun = connection.execute(text("SELECT status FROM dbo.ChargingGun WHERE gun_id='QH_SIM_GUN01'")).scalar_one()
        assert order.status == ("ABNORMAL" if sent else "CANCELLED")
        assert gun == ("OCCUPIED" if sent else "IDLE")
        assert (order.device_released_at is None) == sent
        print("PASS", "sent START timeout retains occupancy" if sent else "unsent START timeout cancels and releases")

with scenario() as (connection, factory, client, headers):
    owner = headers("B_DEMO_USER01")
    order_id, _ = start(client, owner)
    poll_once(factory, now=BASE+timedelta(seconds=1))
    poll_once(factory, now=BASE+timedelta(seconds=2))
    with patch("evplatform.charging.server_time", return_value=BASE+timedelta(seconds=3)):
        assert client.post(f"/api/charging/{order_id}/stop",headers=owner).status_code == 202
    poll_once(factory, now=BASE+timedelta(seconds=64))
    assert connection.execute(text("SELECT status FROM dbo.ChargingOrder WHERE order_id=:id"), {"id":order_id}).scalar_one() == "ABNORMAL"
    assert connection.execute(text("SELECT status FROM dbo.ChargingGun WHERE gun_id='QH_SIM_GUN01'")).scalar_one() == "OCCUPIED"
    with patch("evplatform.charging.server_time", return_value=BASE+timedelta(seconds=65)):
        assert client.post(f"/api/charging/{order_id}/stop",headers=owner).status_code == 202
    poll_once(factory, now=BASE+timedelta(seconds=66))
    poll_once(factory, now=BASE+timedelta(seconds=67))
    assert client.get(f"/api/charging/{order_id}",headers=owner).json()["stage"] == "PAYABLE"
    print("PASS STOP timeout keeps gun reserved; retry confirms ending reading and pricing")

with scenario() as (connection, factory, client, headers):
    owner = headers("B_DEMO_USER01")
    order_id, _ = start(client, owner)
    poll_once(factory, now=BASE+timedelta(seconds=1))
    poll_once(factory, now=BASE+timedelta(seconds=2))
    connection.execute(text("""
        UPDATE dbo.ChargingMeterSample SET validation_status='INVALID',invalid_reason=N'验收缺测'
        WHERE order_id=:id
    """), {"id": order_id})
    with patch("evplatform.charging.server_time", return_value=BASE+timedelta(seconds=3)):
        assert client.post(f"/api/charging/{order_id}/stop",headers=owner).status_code == 202
    poll_once(factory, now=BASE+timedelta(seconds=4))
    poll_once(factory, now=BASE+timedelta(seconds=5))
    assert client.get(f"/api/charging/{order_id}",headers=owner).json()["stage"] == "ATTENTION"
    assert connection.execute(text("SELECT priced_at FROM dbo.ChargingOrder WHERE order_id=:id"),{"id":order_id}).scalar_one() is None
    print("PASS missing meter reading blocks pricing and retains abnormal order")

with scenario() as (connection, factory, client, headers):
    owner = headers("B_DEMO_USER01")
    order_id, _ = start(client, owner)
    connection.execute(text("UPDATE dbo.ChargingGun SET status='OFFLINE' WHERE gun_id='QH_SIM_GUN01'"))
    poll_once(factory, now=BASE+timedelta(seconds=1))
    assert client.get(f"/api/charging/{order_id}",headers=owner).json()["commands"][0]["status"] == "PENDING"
    poll_once(factory, now=BASE+timedelta(seconds=61))
    assert connection.execute(text("SELECT status FROM dbo.ChargingGun WHERE gun_id='QH_SIM_GUN01'")).scalar_one() == "OFFLINE"
    print("PASS offline device never ACKs; safe cancellation preserves OFFLINE state")

engine.dispose()
print("All acceptance writes rolled back")
