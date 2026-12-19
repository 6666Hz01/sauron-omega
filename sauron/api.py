"""HTTP API and static PWA host for SAURON OMEGA.

Security model:

* The owner API token is exchanged for an HttpOnly, SameSite=Strict signed
  cookie.  Browser JavaScript never sees the token.
* Mutating requests also require ``X-Sauron-Request: 1`` (CSRF defence).
* No CORS headers are emitted; the PWA is same-origin.
* Provider, D1 and owner secrets are never serialized into responses.
"""
from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import re
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .auth import (
    COOKIE_NAME,
    LoginRateLimiter,
    SessionManager,
    clear_session_cookie,
    session_cookie,
)
from .errors import (
    CloudflareError,
    ConfigError,
    ConflictError,
    GovernanceError,
    HttpError,
    NotFoundError,
    SauronError,
    UnavailableError,
    ValidationError,
)
from .redaction import redact
from .service import SauronService

LOGGER = logging.getLogger("sauron.api")

CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "manifest-src 'self'; "
    "worker-src 'self'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "object-src 'none'"
)
MAX_BODY_BYTES = 65_536
MISSION_PATH = re.compile(r"^/api/missions/(\d+)$")
MISSION_APPROVE_PATH = re.compile(r"^/api/missions/(\d+)/approve$")
MISSION_CANCEL_PATH = re.compile(r"^/api/missions/(\d+)/cancel$")
EVIDENCE_PATH = re.compile(r"^/api/evidence/(\d+)$")
PLAN_PATH = "/api/plans"


class SauronHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address,
        handler_class,
        *,
        service: SauronService,
        settings,
        web_root: Path,
    ):
        super().__init__(server_address, handler_class)
        self.service = service
        self.settings = settings
        self.web_root = web_root
        self.sessions = SessionManager(
            settings.api_token,
            settings.session_secret,
            settings.session_ttl_seconds,
        )
        self.login_limiter = LoginRateLimiter()


class SauronRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Sauron/1.5"
    sys_version = ""

    @property
    def service(self) -> SauronService:
        return self.server.service

    @property
    def settings(self):
        return self.server.settings

    @property
    def sessions(self) -> SessionManager:
        return self.server.sessions

    def log_message(self, fmt, *args):  # noqa: A003 - stdlib signature
        message = redact(fmt % args)
        message = re.sub(r"\?[^ \"']*", "?<redacted>", message)
        LOGGER.info("%s %s", self.address_string(), message)

    def send_error(self, code, message=None, explain=None):  # noqa: A003
        try:
            super().send_error(code, message, explain)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    # -- response helpers ---------------------------------------------------
    def _security_headers(self, *, api: bool) -> dict[str, str]:
        headers = {
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
            "Permissions-Policy": "geolocation=(), camera=(), microphone=()",
        }
        if api:
            headers["Content-Security-Policy"] = "default-src 'none'"
            headers["Cache-Control"] = "no-store"
        else:
            headers["Content-Security-Policy"] = CSP
        return headers

    def _send_json(self, status: int, payload: dict, headers: dict | None = None) -> None:
        body = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for key, value in self._security_headers(api=True).items():
            self.send_header(key, value)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_error_json(
        self, status: int, code: str, message: str, headers: dict | None = None
    ) -> None:
        self._send_json(
            status,
            {"error": {"code": code, "message": redact(message)}},
            headers=headers,
        )

    def _load_body(self) -> bytes:
        """Read the request body once so early rejections cannot corrupt keep-alive."""
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError as exc:
            self.close_connection = True
            raise ValidationError("invalid Content-Length") from exc
        if length <= 0:
            return b""
        if length > MAX_BODY_BYTES:
            self.close_connection = True
            raise ValidationError("request body is too large")
        return self.rfile.read(length)

    def _read_json(self) -> dict:
        raw = getattr(self, "_body", b"")
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValidationError("request body must be valid JSON") from exc
        if not isinstance(data, dict):
            raise ValidationError("request body must be a JSON object")
        return data

    def _query(self) -> dict[str, list[str]]:
        return parse_qs(urlparse(self.path).query, keep_blank_values=True)

    def _query_one(self, name: str, default: str | None = None) -> str | None:
        values = self._query().get(name)
        return values[0] if values else default

    def _bounded_int(self, name: str, default: int, minimum: int, maximum: int) -> int:
        raw = self._query_one(name, str(default)) or str(default)
        try:
            value = int(raw)
        except ValueError as exc:
            raise ValidationError(f"{name} must be an integer") from exc
        if not minimum <= value <= maximum:
            raise ValidationError(
                f"{name} must be between {minimum} and {maximum}"
            )
        return value

    # -- auth ---------------------------------------------------------------
    def _session(self):
        if not self.sessions.configured:
            return None
        auth = self.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
            if self.sessions.check_token(token):
                return self.sessions.issue()[1]
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie") or "")
        except Exception:  # noqa: BLE001 - malformed cookie must not crash
            return None
        morsel = cookie.get(COOKIE_NAME)
        if morsel is None:
            return None
        return self.sessions.verify(morsel.value)

    def _require_auth(self):
        if not self.sessions.configured:
            self._send_error_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "auth_not_configured",
                "Set SAURON_API_TOKEN and restart the server before using the API.",
            )
            return None
        session = self._session()
        if session is None:
            self._send_error_json(
                HTTPStatus.UNAUTHORIZED,
                "unauthorized",
                "Owner session required.",
                headers={"WWW-Authenticate": "Cookie"},
            )
            return None
        return session

    def _require_csrf(self) -> bool:
        if (self.headers.get("X-Sauron-Request") or "").strip() != "1":
            self._send_error_json(
                HTTPStatus.FORBIDDEN,
                "csrf_refused",
                "Missing X-Sauron-Request header.",
            )
            return False
        return True

    def _client_ip(self) -> str:
        return self.client_address[0] if self.client_address else "unknown"

    # -- error handling -----------------------------------------------------
    def _handle_exception(self, exc: Exception) -> None:
        if isinstance(exc, ValidationError):
            self._send_error_json(HTTPStatus.BAD_REQUEST, "invalid_request", str(exc))
        elif isinstance(exc, NotFoundError):
            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", str(exc))
        elif isinstance(exc, ConflictError):
            self._send_error_json(HTTPStatus.CONFLICT, "conflict", str(exc))
        elif isinstance(exc, GovernanceError):
            self._send_error_json(HTTPStatus.FORBIDDEN, "governance_refused", str(exc))
        elif isinstance(exc, UnavailableError):
            self._send_error_json(HTTPStatus.SERVICE_UNAVAILABLE, "unavailable", str(exc))
        elif isinstance(exc, (HttpError, CloudflareError)):
            self._send_error_json(HTTPStatus.BAD_GATEWAY, "upstream_error", str(exc))
        elif isinstance(exc, ConfigError):
            self._send_error_json(HTTPStatus.SERVICE_UNAVAILABLE, "config_error", str(exc))
        elif isinstance(exc, SauronError):
            self._send_error_json(HTTPStatus.BAD_REQUEST, "sauron_error", str(exc))
        else:
            LOGGER.exception("unhandled API error: %s", redact(str(exc)))
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "internal_error",
                "Internal server error. Check server logs.",
            )

    # -- HTTP methods -------------------------------------------------------
    def do_OPTIONS(self):  # noqa: N802 - stdlib signature
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Allow", "GET, HEAD, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        for key, value in self._security_headers(api=True).items():
            self.send_header(key, value)
        self.end_headers()

    def do_HEAD(self):  # noqa: N802 - stdlib signature
        self._route("HEAD")

    def do_GET(self):  # noqa: N802 - stdlib signature
        self._route("GET")

    def do_POST(self):  # noqa: N802 - stdlib signature
        self._route("POST")

    def _route(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if method == "POST":
                self._body = self._load_body()
            if path.startswith("/api/"):
                self._route_api(method, path)
            elif method in ("GET", "HEAD"):
                self._serve_static(path)
            else:
                self._send_error_json(HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed",
                                      "Method not allowed.")
        except Exception as exc:  # noqa: BLE001 - API boundary
            self._handle_exception(exc)

    def _route_api(self, method: str, path: str) -> None:
        if method == "GET" and path == "/api/health":
            self._send_json(HTTPStatus.OK, self.service.health())
            return
        if method == "GET" and path in ("/api/openapi.json", "/openapi.json"):
            self._send_json(HTTPStatus.OK, self.service.openapi())
            return
        if method == "GET" and path == "/api/auth/session":
            session = self._session()
            self._send_json(
                HTTPStatus.OK,
                {
                    "authenticated": session is not None,
                    "configured": self.sessions.configured,
                    "role": "owner" if session else None,
                },
            )
            return
        if method == "POST" and path == "/api/auth/login":
            self._login()
            return
        if method == "POST" and path == "/api/auth/logout":
            self._send_json(
                HTTPStatus.OK,
                {"authenticated": False},
                headers={
                    "Set-Cookie": clear_session_cookie(secure=self.settings.cookie_secure)
                },
            )
            return

        session = self._require_auth()
        if session is None:
            return
        if method == "POST" and path == PLAN_PATH:
            if not self._require_csrf():
                return
            self._send_json(HTTPStatus.CREATED, self.service.compose_plan(self._read_json()))
            return

        if method == "GET" and path == "/api/system":
            self._send_json(HTTPStatus.OK, self.service.system())
        elif method == "GET" and path == "/api/missions":
            limit_int = self._bounded_int("limit", 50, 1, 200)
            self._send_json(
                HTTPStatus.OK,
                self.service.missions(
                    limit=limit_int,
                    status=self._query_one("status") or None,
                    kind=self._query_one("kind") or None,
                ),
            )
        elif method == "POST" and path == "/api/missions":
            if not self._require_csrf():
                return
            result = self.service.submit(self._read_json())
            status = HTTPStatus.CREATED if result["created"] else HTTPStatus.OK
            self._send_json(status, result)
        elif method == "POST" and path == "/api/engine/run":
            if not self._require_csrf():
                return
            body = self._read_json()
            result = self.service.run_engine(
                worker_id=str(body.get("worker_id") or "command-app"),
                cycles=body.get("cycles", 3),
            )
            self._send_json(HTTPStatus.OK, result)
        elif method == "GET" and path == "/api/agents":
            self._send_json(HTTPStatus.OK, self.service.agents())
        elif method == "GET" and path == "/api/alerts":
            self._send_json(HTTPStatus.OK, self.service.alerts())
        elif method == "GET" and path == "/api/governance":
            self._send_json(HTTPStatus.OK, self.service.governance())
        elif method == "GET" and path == "/api/knowledge":
            self._send_json(
                HTTPStatus.OK,
                self.service.knowledge(q=self._query_one("q"), limit=50),
            )
        elif method == "GET" and path == "/api/research":
            self._send_json(HTTPStatus.OK, self.service.research())
        elif method == "GET" and path == "/api/councils":
            self._send_json(HTTPStatus.OK, self.service.councils())
        elif method == "POST" and path == "/api/councils":
            if not self._require_csrf():
                return
            body = self._read_json()
            result = self.service.councils_submit(str(body.get("objective") or ""))
            status = HTTPStatus.CREATED if result["created"] else HTTPStatus.OK
            self._send_json(status, result)
        elif method == "GET" and path == "/api/chat/status":
            available = self.service.gateway is not None
            self._send_json(
                HTTPStatus.OK,
                {
                    "available": available,
                    "provider": self.service.gateway.name if available else None,
                    "reason": None if available else "No model provider is configured.",
                },
            )
        elif method == "POST" and path == "/api/chat":
            if not self._require_csrf():
                return
            body = self._read_json()
            self._send_json(HTTPStatus.OK, self.service.chat(str(body.get("message") or "")))
        elif method == "POST" and path == "/api/jarvis":
            if not self._require_csrf():
                return
            body = self._read_json()
            self._send_json(HTTPStatus.OK, self.service.jarvis(str(body.get("message") or "")))
        elif method == "GET" and path == "/api/development":
            self._send_json(HTTPStatus.OK, self.service.development())
        elif method == "GET" and path == "/api/evolution":
            self._send_json(HTTPStatus.OK, self.service.evolution())
        elif method == "GET" and path == "/api/capabilities":
            self._send_json(HTTPStatus.OK, self.service.capabilities())
        elif method == "GET" and path == "/api/settings":
            self._send_json(HTTPStatus.OK, self.service.settings_catalog())
        elif method == "POST" and path == "/api/settings":
            if not self._require_csrf():
                return
            body = self._read_json()
            values = body.get("values") if isinstance(body, dict) else None
            self._send_json(HTTPStatus.OK, self.service.save_settings(values))
        elif method == "GET" and path == "/api/config":
            self._send_json(HTTPStatus.OK, self.service.safe_config())
        elif method == "GET" and path == "/api/events":
            limit_int = self._bounded_int("limit", 30, 1, 200)
            self._send_json(
                HTTPStatus.OK,
                {"events": self.service.store.list_events(limit=limit_int)},
            )
        elif method == "GET" and path == "/api/events/stream":
            self._stream()
        else:
            match = MISSION_PATH.match(path)
            if match and method == "GET":
                self._send_json(
                    HTTPStatus.OK, self.service.mission_detail(int(match.group(1)))
                )
                return
            match = MISSION_APPROVE_PATH.match(path)
            if match and method == "POST":
                if not self._require_csrf():
                    return
                self._send_json(
                    HTTPStatus.OK, self.service.approve(int(match.group(1)))
                )
                return
            match = MISSION_CANCEL_PATH.match(path)
            if match and method == "POST":
                if not self._require_csrf():
                    return
                body = self._read_json()
                reason = str(body.get("reason") or "cancelled by owner").strip()
                if len(reason) > 500:
                    raise ValidationError("cancel reason must be at most 500 characters")
                self._send_json(
                    HTTPStatus.OK,
                    self.service.cancel(int(match.group(1)), reason=reason),
                )
                return
            match = EVIDENCE_PATH.match(path)
            if match and method == "GET":
                detail = self.service.mission_detail(int(match.group(1)))
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "mission_id": detail["mission"]["id"],
                        "chain_ok": detail["chain_ok"],
                        "chain_reason": detail["chain_reason"],
                        "evidence": detail["evidence"],
                    },
                )
                return
            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Unknown endpoint.")

    def _login(self) -> None:
        if not self.sessions.configured:
            self._send_error_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "auth_not_configured",
                "Set SAURON_API_TOKEN and restart the server before logging in.",
            )
            return
        if not self._require_csrf():
            return
        if not self.server.login_limiter.allow(self._client_ip()):
            self._send_error_json(
                HTTPStatus.TOO_MANY_REQUESTS,
                "rate_limited",
                "Too many login attempts. Try again later.",
            )
            return
        body = self._read_json()
        token = str(body.get("token") or "")
        if len(token) > 512 or not self.sessions.check_token(token):
            self._send_error_json(
                HTTPStatus.UNAUTHORIZED, "invalid_credentials", "Invalid owner token."
            )
            return
        self.server.login_limiter.reset(self._client_ip())
        value, session = self.sessions.issue()
        max_age = max(1, session.expires_at - int(time.time()))
        self._send_json(
            HTTPStatus.OK,
            {
                "authenticated": True,
                "role": "owner",
                "expires_at": session.expires_at,
            },
            headers={
                "Set-Cookie": session_cookie(
                    value, max_age=max_age, secure=self.settings.cookie_secure
                )
            },
        )

    def _stream(self) -> None:
        self.close_connection = True
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        for key, value in self._security_headers(api=True).items():
            self.send_header(key, value)
        self.end_headers()
        deadline = time.monotonic() + self.settings.sse_seconds
        last_digest = None
        try:
            self.wfile.write(b"retry: 3000\n\n")
            self.wfile.flush()
            while time.monotonic() < deadline:
                snapshot = self.service.stream_snapshot()
                encoded = json.dumps(snapshot, sort_keys=True, ensure_ascii=False)
                digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
                if digest != last_digest:
                    self.wfile.write(
                        b"event: snapshot\n"
                        + b"data: "
                        + encoded.encode("utf-8")
                        + b"\n\n"
                    )
                    self.wfile.flush()
                    last_digest = digest
                else:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                time.sleep(3)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return

    def _serve_static(self, path: str) -> None:
        if path in ("", "/"):
            relative = "index.html"
        else:
            relative = path.lstrip("/")
        if (
            not relative
            or relative.startswith(".")
            or ".." in Path(relative).parts
            or "\\" in relative
            or "\x00" in relative
        ):
            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Not found.")
            return
        root = self.server.web_root.resolve()
        target = (root / relative).resolve()
        if target != root and root not in target.parents:
            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Not found.")
            return
        if not target.is_file():
            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Not found.")
            return
        data = target.read_bytes()
        content_type, _ = mimetypes.guess_type(str(target))
        if content_type is None:
            content_type = "application/octet-stream"
        if content_type.startswith("text/") or content_type in (
            "application/javascript", "application/manifest+json"
        ):
            content_type += "; charset=utf-8"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        for key, value in self._security_headers(api=False).items():
            self.send_header(key, value)
        if relative == "sw.js":
            self.send_header("Service-Worker-Allowed", "/")
            self.send_header("Cache-Control", "no-cache")
        elif relative in ("index.html", "manifest.webmanifest"):
            self.send_header("Cache-Control", "no-cache")
        else:
            self.send_header("Cache-Control", "public, max-age=300")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)


def build_server(
    service: SauronService,
    settings,
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    web_root: Path | None = None,
) -> SauronHTTPServer:
    root = web_root or (Path(__file__).resolve().parents[1] / "web")
    return SauronHTTPServer(
        (host, port),
        SauronRequestHandler,
        service=service,
        settings=settings,
        web_root=root,
    )


def serve(
    service: SauronService,
    settings,
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    web_root: Path | None = None,
) -> None:
    server = build_server(service, settings, host=host, port=port, web_root=web_root)
    LOGGER.info(
        "SAURON command app listening on http://%s:%s (auth_configured=%s backend=%s)",
        host,
        port,
        bool(settings.api_token),
        service.backend_label,
    )
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
