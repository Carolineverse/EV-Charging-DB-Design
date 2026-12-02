"""New return endpoints must fail closed on the prior deployed schema."""
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from evplatform.web import settlement_supplement_routes as routes


@pytest.fixture(autouse=True)
def guard_test_db():
    # These endpoint checks use only a mock session and must never connect to SQL.
    pass


@pytest.mark.parametrize('action',('return','resubmit'))
def test_missing_revision_storage_cannot_start_a_write(monkeypatch,action):
    session=MagicMock()
    app=FastAPI();app.include_router(routes.router)
    app.dependency_overrides[routes.get_session]=lambda:session
    app.dependency_overrides[routes.REVIEW]=lambda:SimpleNamespace(account_id=1)
    app.dependency_overrides[routes.REGISTER]=lambda:SimpleNamespace(account_id=2)
    monkeypatch.setattr(routes,'enabled',lambda s:True)
    monkeypatch.setattr(routes,'revision_storage',lambda s:False)
    body={'context_hash':'a'*64,'request_id':str(uuid4())}
    if action=='return':body['reason']='补充到账依据'
    else:body.update(original_settlement_id=1,order_id=1,basis_hash='b'*64,evidence='已补充凭据')
    with TestClient(app) as client:
        response=client.post(f'/settlement-supplements/{uuid4()}/{action}',json=body)
    assert response.status_code==503
    assert response.json()['detail']=='退回补正尚未启用'
    session.execute.assert_not_called()
    session.commit.assert_not_called()
