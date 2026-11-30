import base64
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone


class TokenError(ValueError):
    pass


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _decode(value: str) -> bytes:
    try:
        return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    except (ValueError, UnicodeEncodeError) as exc:
        raise TokenError("Invalid token encoding") from exc


class TokenService:
    def __init__(self, secret: str | bytes, *, lifetime_minutes: int = 30):
        secret_bytes = secret.encode("utf-8") if isinstance(secret, str) else secret
        if len(secret_bytes) < 32:
            raise ValueError("EV_AUTH_SECRET must contain at least 32 bytes")
        if lifetime_minutes <= 0:
            raise ValueError("lifetime_minutes must be positive")
        self._secret = secret_bytes
        self._lifetime = timedelta(minutes=lifetime_minutes)

    def create(self, account_id: int, *, now: datetime | None = None) -> tuple[str, datetime]:
        if account_id <= 0:
            raise ValueError("account_id must be positive")
        issued_at = now or datetime.now(timezone.utc)
        if issued_at.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        expires_at = issued_at + self._lifetime
        payload = {
            "v": 1,
            "sub": str(account_id),
            "iat": int(issued_at.timestamp()),
            "exp": int(expires_at.timestamp()),
            "jti": secrets.token_urlsafe(16),
        }
        body = _encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
        signature = hmac.new(self._secret, body.encode("ascii"), hashlib.sha256).digest()
        return f"{body}.{_encode(signature)}", expires_at

    def verify(self, token: str, *, now: datetime | None = None) -> int:
        if not token or len(token) > 4096 or token.count(".") != 1:
            raise TokenError("Malformed token")
        body, supplied_signature = token.split(".", 1)
        try:
            signing_input = body.encode("ascii")
        except UnicodeEncodeError as exc:
            raise TokenError("Invalid token encoding") from exc
        expected = hmac.new(self._secret, signing_input, hashlib.sha256).digest()
        if not hmac.compare_digest(_decode(supplied_signature), expected):
            raise TokenError("Invalid token signature")
        try:
            payload = json.loads(_decode(body).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TokenError("Invalid token payload") from exc
        if not isinstance(payload, dict) or payload.get("v") != 1:
            raise TokenError("Unsupported token")
        try:
            account_id = int(payload["sub"])
            issued_at = int(payload["iat"])
            expires_at = int(payload["exp"])
        except (KeyError, TypeError, ValueError) as exc:
            raise TokenError("Invalid token claims") from exc
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        timestamp = int(current.timestamp())
        if account_id <= 0 or expires_at <= issued_at or expires_at - issued_at > int(self._lifetime.total_seconds()):
            raise TokenError("Invalid token lifetime")
        if issued_at > timestamp + 60 or timestamp >= expires_at:
            raise TokenError("Token is not active")
        return account_id
