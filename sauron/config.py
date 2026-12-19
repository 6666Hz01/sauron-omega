"""Environment-backed configuration.

Secrets are read from the environment only.  They are never written to disk,
logged, or embedded in exceptions.  ``Settings.redacted()`` is the only safe
way to render configuration for reports.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, fields
from urllib.parse import urlparse, urlunparse

from .errors import ConfigError
from .runtime_config import load_overrides

PROVIDERS = ("none", "cloudflare", "groq", "openai_compatible")


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value if value else default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name)
    if raw is None:
        return default
    return raw.lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer") from exc


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number") from exc


def _display_url(value: str | None) -> str | None:
    """Strip credentials and query strings from a configured base URL."""
    if not value:
        return value
    parsed = urlparse(value)
    if not parsed.scheme or not parsed.netloc:
        return value
    netloc = parsed.netloc.rsplit("@", 1)[-1]
    return urlunparse((parsed.scheme, netloc, parsed.path, "", "", ""))


SECRET_FIELDS = (
    "cf_token_d1", "cf_token_ai", "llm_api_key", "owner_token",
    "api_token", "session_secret",
)
URL_FIELDS = ("cf_api_base", "llm_base_url")


@dataclass(frozen=True)
class Settings:
    # Cloudflare D1
    cf_account_id: str | None = None
    cf_database_id: str | None = None
    cf_token_d1: str | None = None
    cf_token_ai: str | None = None
    cf_api_base: str = "https://api.cloudflare.com/client/v4"

    # Optional model gateway.  Absence is a valid, deterministic mode.
    llm_provider: str = "none"
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_base_url: str | None = None
    llm_timeout: float = 30.0

    # Execution / reliability
    http_timeout: float = 20.0
    http_max_retries: int = 3
    max_response_bytes: int = 262_144
    lease_seconds: int = 300
    max_cycles: int = 1
    retry_base_seconds: float = 5.0
    retry_max_seconds: float = 300.0

    # Local durable backend and bounded autonomy loop
    sqlite_path: str = "data/sauron.db"
    auto_cycle_seconds: float = 0.0
    auto_cycle_missions: int = 1

    # Safety
    allow_private_network: bool = False
    kill_switch: bool = False
    owner_token: str | None = None

    # Command application API
    api_token: str | None = None
    session_secret: str | None = None
    cookie_secure: bool = True
    session_ttl_seconds: int = 43_200
    sse_seconds: int = 55

    def d1_configured(self) -> bool:
        return all((self.cf_account_id, self.cf_database_id, self.cf_token_d1))

    def require_d1(self) -> None:
        missing = [
            name
            for name, value in (
                ("CF_ACCOUNT_ID", self.cf_account_id),
                ("CF_DATABASE_ID", self.cf_database_id),
                ("CF_TOKEN_D1", self.cf_token_d1),
            )
            if not value
        ]
        if missing:
            raise ConfigError("Missing D1 configuration: " + ", ".join(missing))

    def validate(self) -> None:
        if self.llm_provider not in PROVIDERS:
            raise ConfigError(
                f"SAURON_LLM_PROVIDER must be one of {', '.join(PROVIDERS)}"
            )
        if self.llm_provider == "cloudflare":
            missing = [
                n
                for n, v in (
                    ("CF_ACCOUNT_ID", self.cf_account_id),
                    ("CF_TOKEN_AI", self.cf_token_ai),
                )
                if not v
            ]
            if missing:
                raise ConfigError("Missing Cloudflare AI configuration: " + ", ".join(missing))
        if self.llm_provider in ("groq", "openai_compatible"):
            if not self.llm_api_key:
                raise ConfigError("SAURON_LLM_API_KEY is required for the selected provider")
            if self.llm_provider == "openai_compatible" and not self.llm_base_url:
                raise ConfigError("SAURON_LLM_BASE_URL is required for openai_compatible")
        if not 1 <= self.http_max_retries <= 10:
            raise ConfigError("SAURON_HTTP_MAX_RETRIES must be between 1 and 10")
        if not 0 < self.http_timeout <= 120:
            raise ConfigError("SAURON_HTTP_TIMEOUT must be between 1 and 120 seconds")
        if not 0 < self.llm_timeout <= 120:
            raise ConfigError("SAURON_LLM_TIMEOUT must be between 1 and 120 seconds")
        if not 30 <= self.lease_seconds <= 86_400:
            raise ConfigError("SAURON_LEASE_SECONDS must be between 30 and 86400")
        if not 0 <= self.max_cycles <= 100:
            raise ConfigError("SAURON_MAX_CYCLES must be between 0 and 100")
        if not 1 <= self.max_response_bytes <= 10_000_000:
            raise ConfigError("SAURON_MAX_RESPONSE_BYTES must be between 1 and 10000000")
        if self.retry_base_seconds <= 0 or self.retry_max_seconds < self.retry_base_seconds:
            raise ConfigError("retry backoff settings are invalid")
        if not self.sqlite_path.strip():
            raise ConfigError("SAURON_SQLITE_PATH must not be empty")
        if self.auto_cycle_seconds < 0 or self.auto_cycle_seconds > 3600:
            raise ConfigError("SAURON_AUTO_CYCLE_SECONDS must be between 0 and 3600")
        if self.auto_cycle_seconds and self.auto_cycle_seconds < 1:
            raise ConfigError("SAURON_AUTO_CYCLE_SECONDS must be 0 or at least 1")
        if not 1 <= self.auto_cycle_missions <= 5:
            raise ConfigError("SAURON_AUTO_CYCLE_MISSIONS must be between 1 and 5")
        if self.api_token and len(self.api_token) < 16:
            raise ConfigError("SAURON_API_TOKEN must be at least 16 characters")
        if self.session_secret and len(self.session_secret) < 32:
            raise ConfigError("SAURON_SESSION_SECRET must be at least 32 characters")
        if not 300 <= self.session_ttl_seconds <= 604_800:
            raise ConfigError("SAURON_SESSION_TTL_SECONDS must be between 300 and 604800")
        if not 5 <= self.sse_seconds <= 120:
            raise ConfigError("SAURON_SSE_SECONDS must be between 5 and 120")

    def redacted(self) -> dict:
        out = {}
        for f in fields(self):
            value = getattr(self, f.name)
            if f.name in SECRET_FIELDS and value:
                out[f.name] = "<redacted>"
            elif f.name in URL_FIELDS:
                out[f.name] = _display_url(value)
            else:
                out[f.name] = value
        return out

    def __repr__(self) -> str:  # pragma: no cover - defensive
        return f"Settings({self.redacted()})"

    @classmethod
    def from_env(cls) -> "Settings":
        values = dict(
            cf_account_id=_env("CF_ACCOUNT_ID"),
            cf_database_id=_env("CF_DATABASE_ID"),
            cf_token_d1=_env("CF_TOKEN_D1"),
            cf_token_ai=_env("CF_TOKEN_AI"),
            cf_api_base=_env("CF_API_BASE", "https://api.cloudflare.com/client/v4"),
            llm_provider=(_env("SAURON_LLM_PROVIDER", "none") or "none").lower(),
            llm_api_key=_env("SAURON_LLM_API_KEY"),
            llm_model=_env("SAURON_LLM_MODEL"),
            llm_base_url=_env("SAURON_LLM_BASE_URL"),
            llm_timeout=_env_float("SAURON_LLM_TIMEOUT", 30.0),
            http_timeout=_env_float("SAURON_HTTP_TIMEOUT", 20.0),
            http_max_retries=_env_int("SAURON_HTTP_MAX_RETRIES", 3),
            max_response_bytes=_env_int("SAURON_MAX_RESPONSE_BYTES", 262_144),
            lease_seconds=_env_int("SAURON_LEASE_SECONDS", 300),
            max_cycles=_env_int("SAURON_MAX_CYCLES", 1),
            retry_base_seconds=_env_float("SAURON_RETRY_BASE_SECONDS", 5.0),
            retry_max_seconds=_env_float("SAURON_RETRY_MAX_SECONDS", 300.0),
            sqlite_path=_env("SAURON_SQLITE_PATH", "data/sauron.db") or "data/sauron.db",
            auto_cycle_seconds=_env_float("SAURON_AUTO_CYCLE_SECONDS", 0.0),
            auto_cycle_missions=_env_int("SAURON_AUTO_CYCLE_MISSIONS", 1),
            allow_private_network=_env_bool("SAURON_ALLOW_PRIVATE_NETWORK", False),
            kill_switch=_env_bool("SAURON_KILL_SWITCH", False),
            owner_token=_env("SAURON_OWNER_TOKEN"),
            api_token=_env("SAURON_API_TOKEN"),
            session_secret=_env("SAURON_SESSION_SECRET"),
            cookie_secure=_env_bool("SAURON_COOKIE_SECURE", True),
            session_ttl_seconds=_env_int("SAURON_SESSION_TTL_SECONDS", 43_200),
            sse_seconds=_env_int("SAURON_SSE_SECONDS", 55),
        )
        values.update(load_overrides())
        settings = cls(**values)
        settings.validate()
        return settings
