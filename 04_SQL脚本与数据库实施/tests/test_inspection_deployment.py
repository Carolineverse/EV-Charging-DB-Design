from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from evplatform.web import inspection_routes as routes


@pytest.fixture(autouse=True)
def guard_test_db():pass  # Isolated endpoint test, not a SQL test.


@pytest.mark.parametrize('operation',['submit','link'])
def test_inspection_writes_fail_closed_before_enablement(monkeypatch,operation):
    app=FastAPI();app.include_router(routes.router);session=MagicMock()
    app.dependency_overrides[routes.ENGINEER]=lambda:SimpleNamespace(account_id=1,staff_id='S1')
    app.dependency_overrides[routes.get_session]=lambda:session
    monkeypatch.setattr(routes,'enabled',lambda s:False)
    body={'request_id':str(uuid4())}
    if operation=='submit':
        body.update(pile_id='P1',inspected_at='2026-12-03T10:00:00',result='NORMAL',evidence='现场检查正常')
        path='/engineer/inspections'
    else:body.update(alarm_id=1,evidence='核对同一设备及故障现象');path='/engineer/inspections/1/alarms'
    with TestClient(app) as client:response=client.post(path,json=body)
    assert response.status_code==503
    session.execute.assert_not_called();session.commit.assert_not_called()
