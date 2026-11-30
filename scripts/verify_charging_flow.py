"""Exercise the charging/payment loop in one rolled-back EV_WEB_TEST transaction."""
import os
import secrets
from datetime import datetime
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app

os.environ["EV_SIMULATOR_ENABLED"]="1"
with create_engine_from_env().connect() as connection:
    outer=connection.begin()
    try:
        assert connection.execute(text("SELECT DB_NAME()")).scalar_one()=="EV_WEB_TEST"
        def factory():
            return Session(bind=connection,join_transaction_mode="create_savepoint")
        app=create_app(session_factory=factory,auth_secret=secrets.token_urlsafe(48))
        client=TestClient(app)
        ids={r[0]:r[1] for r in connection.execute(text("""
            SELECT username,account_id FROM dbo.SysAccount WHERE username IN
            ('B_DEMO_USER01','BLK_USER_01','demo_admin_r01','B_DEMO_ENT01')
        """))}
        def headers(name):
            token,_=app.state.token_service.create(ids[name])
            return {"Authorization":f"Bearer {token}"}
        owner=headers("B_DEMO_USER01")
        other=headers("BLK_USER_01")
        admin=headers("demo_admin_r01")
        available=client.get("/api/v1/charging/available",headers=owner)
        assert available.status_code==200,available.text
        assert client.get("/api/v1/charging/available",headers=admin).status_code==403
        request={"gun_id":"QH_SIM_GUN01","request_id":str(uuid4())}
        with patch("evplatform.charging_simulator.simulator_time",return_value=datetime(2026,11,30,7,59)):
            response=client.post("/api/v1/charging",headers=owner,json=request)
        assert response.status_code==201,response.text
        order_id=response.json()["order_id"]
        assert client.post("/api/v1/charging",headers=owner,json=request).json()["order_id"]==order_id
        duplicate=client.post("/api/v1/charging",headers=other,json={**request,"request_id":str(uuid4())})
        assert duplicate.status_code==409,duplicate.text
        assert client.get(f"/api/v1/charging/{order_id}",headers=other).status_code==404
        for _ in range(3):
            progress=client.get(f"/api/v1/charging/{order_id}",headers=owner).json()
            payload={"last_sample_id":progress["samples"][-1]["sample_id"]}
            for retry in range(2):
                response=client.post(f"/api/v1/charging/{order_id}/advance",headers=owner,json=payload)
                assert response.status_code==200,response.text
        progress=client.get(f"/api/v1/charging/{order_id}",headers=owner).json()
        assert Decimal(progress["order"]["energy_kwh"])==Decimal("1.500")
        for _ in range(2):
            response=client.post(f"/api/v1/charging/{order_id}/stop",headers=owner)
            assert response.status_code==200,response.text
        detail=client.get(f"/api/v1/orders/{order_id}",headers=owner).json()
        assert len(detail["segments"])==2,detail
        assert Decimal(detail["order"]["gross_amount"])==Decimal("1.58"),detail
        assert connection.execute(text("SELECT status FROM dbo.ChargingGun WHERE gun_id='QH_SIM_GUN01'")).scalar_one()=="IDLE"
        before=connection.execute(text("SELECT balance FROM dbo.UserWallet WHERE user_id='B_DEMO_USER01'")).scalar_one()
        payment={"amount":"1.58","request_id":str(uuid4())}
        first=client.post(f"/api/v1/orders/{order_id}/payments",headers=owner,json=payment)
        assert first.status_code==200,first.text
        repeated=client.post(f"/api/v1/orders/{order_id}/payments",headers=owner,json=payment)
        assert repeated.status_code==200 and repeated.json()["is_idempotent"],repeated.text
        after=connection.execute(text("SELECT balance FROM dbo.UserWallet WHERE user_id='B_DEMO_USER01'")).scalar_one()
        assert before-after==Decimal("1.58")
        assert client.post(f"/api/v1/orders/{order_id}/payments",headers=other,json=payment).status_code==404
        assert client.get("/api/v1/wallet/transactions",headers=owner).status_code==200
        print("PASS start retry, same-gun conflict, ownership, minute retry, cross-tariff pricing, stop retry, release, wallet payment and payment retry")
    finally:
        outer.rollback()
        print("Verification writes rolled back")
