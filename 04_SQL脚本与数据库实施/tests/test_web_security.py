from datetime import datetime, timedelta, timezone

import pytest

from evplatform.web.security import TokenError, TokenService


@pytest.fixture(autouse=True)
def guard_test_db():
    pass


NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


def test_token_round_trip():
    service = TokenService("x" * 32)
    token, expires_at = service.create(42, now=NOW)
    assert service.verify(token, now=NOW + timedelta(minutes=29)) == 42
    assert expires_at == NOW + timedelta(minutes=30)


def test_token_rejects_tampering_and_expiration():
    service = TokenService("x" * 32)
    token, _ = service.create(42, now=NOW)
    with pytest.raises(TokenError):
        service.verify(token + "x", now=NOW)
    with pytest.raises(TokenError):
        service.verify("é.é", now=NOW)
    with pytest.raises(TokenError):
        service.verify(token, now=NOW + timedelta(minutes=30))
    with pytest.raises(TokenError):
        TokenService("y" * 32).verify(token, now=NOW)


def test_token_rejects_excessive_lifetime():
    service = TokenService("x" * 32)
    token, _ = service.create(42, now=NOW)
    body, signature = token.split(".")
    import base64
    import json
    payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    payload["exp"] = int((NOW + timedelta(hours=2)).timestamp())
    forged_body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    with pytest.raises(TokenError):
        service.verify(f"{forged_body}.{signature}", now=NOW)


def test_short_secrets_are_rejected():
    with pytest.raises(ValueError):
        TokenService("short")
