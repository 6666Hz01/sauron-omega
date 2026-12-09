"""Owner session authentication for the command application.

The browser never receives the API token.  It exchanges the token once for an
HttpOnly, SameSite=Strict signed cookie.  Session cookies are HMAC-SHA256
signed with ``SAURON_SESSION_SECRET`` or, when that is absent, a key derived
from ``SAURON_API_TOKEN``.  No secret is written to browser JavaScript.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
import time
from dataclasses import dataclass

from .errors import ConfigError, ValidationError

COOKIE_NAME = "sauron_session"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64url(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    try:
        return base64.urlsafe_b64decode(text + padding)
    except (ValueError, TypeError) as exc:
        raise ValidationError("invalid session encoding") from exc


@dataclass(frozen=True)
class Session:
    subject: str
    issued_at: int
    expires_at: int


class SessionManager:
    def __init__(
        self,
        api_token: str | None,
        session_secret: str | None = None,
        ttl_seconds: int = 43_200,
    ):
        if api_token and len(api_token) < 16:
            raise ConfigError("SAURON_API_TOKEN must be at least 16 characters")
        if session_secret and len(session_secret) < 32:
            raise ConfigError("SAURON_SESSION_SECRET must be at least 32 characters")
        if not 300 <= ttl_seconds <= 604_800:
            raise ConfigError("session TTL must be between 300 and 604800 seconds")
        self._api_token = api_token
        self.ttl_seconds = ttl_seconds
        self._derived_from_token = session_secret is None
        if session_secret:
            self._key = session_secret.encode("utf-8")
        elif api_token:
            self._key = hashlib.sha256(
                api_token.encode("utf-8") + b"|sauron-session-v1"
            ).digest()
        else:
            self._key = None

    @property
    def configured(self) -> bool:
        return self._api_token is not None

    @property
    def derives_key_from_token(self) -> bool:
        return self.configured and self._derived_from_token

    def check_token(self, supplied: str | None) -> bool:
        if not self._api_token or not supplied:
            return False
        return hmac.compare_digest(self._api_token, supplied)

    def issue(self, subject: str = "owner", now: int | None = None) -> tuple[str, Session]:
        if self._key is None:
            raise ConfigError("authentication is not configured")
        issued = int(time.time() if now is None else now)
        session = Session(subject=subject, issued_at=issued, expires_at=issued + self.ttl_seconds)
        payload = json.dumps(
            {"sub": session.subject, "iat": session.issued_at, "exp": session.expires_at},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        signature = hmac.new(self._key, payload, hashlib.sha256).digest()
        return f"{_b64url(payload)}.{_b64url(signature)}", session

    def verify(self, token: str | None, now: int | None = None) -> Session | None:
        if not token or self._key is None:
            return None
        try:
            payload_text, signature_text = token.split(".", 1)
            payload = _unb64url(payload_text)
            signature = _unb64url(signature_text)
        except (ValueError, ValidationError):
            return None
        expected = hmac.new(self._key, payload, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            return None
        try:
            data = json.loads(payload.decode("utf-8"))
            session = Session(
                subject=str(data["sub"]),
                issued_at=int(data["iat"]),
                expires_at=int(data["exp"]),
            )
        except (KeyError, TypeError, ValueError):
            return None
        current = int(time.time() if now is None else now)
        if session.subject != "owner" or session.expires_at <= current:
            return None
        return session


def session_cookie(value: str, *, max_age: int, secure: bool) -> str:
    parts = [
        f"{COOKIE_NAME}={value}",
        "Path=/",
        "HttpOnly",
        "SameSite=Strict",
        f"Max-Age={max_age}",
    ]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def clear_session_cookie(*, secure: bool) -> str:
    parts = [
        f"{COOKIE_NAME}=",
        "Path=/",
        "HttpOnly",
        "SameSite=Strict",
        "Max-Age=0",
    ]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


class LoginRateLimiter:
    """Small in-process brute-force guard for the login endpoint."""

    def __init__(self, limit: int = 5, window_seconds: int = 60):
        self._limit = limit
        self._window = window_seconds
        self._attempts: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        cutoff = current - self._window
        with self._lock:
            attempts = [t for t in self._attempts.get(key, []) if t > cutoff]
            if len(attempts) >= self._limit:
                self._attempts[key] = attempts
                return False
            attempts.append(current)
            self._attempts[key] = attempts
            return True

    def reset(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)
