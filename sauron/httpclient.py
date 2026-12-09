"""Bounded HTTP POST with retries and backoff.

The client never logs or embeds request headers in errors, so credentials can
not leak through exception messages.  Retries cover transient network errors,
HTTP 429, and 5xx responses.  ``Retry-After`` is honoured when present.
"""
from __future__ import annotations

import time
from email.utils import parsedate_to_datetime
from typing import Any, Callable

import requests

from .errors import HttpError
from .redaction import redact

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


def _retry_after_seconds(response: Any) -> float | None:
    headers = getattr(response, "headers", None) or {}
    try:
        raw = headers.get("Retry-After")
    except AttributeError:
        return None
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass
    try:
        when = parsedate_to_datetime(raw)
        return max(0.0, when.timestamp() - time.time())
    except (TypeError, ValueError, OverflowError):
        return None


def _backoff(attempt: int, base: float, cap: float) -> float:
    return min(cap, base * (2 ** max(0, attempt - 1)))


def post_json(
    url: str,
    headers: dict,
    payload: Any,
    *,
    timeout: float = 30.0,
    max_attempts: int = 3,
    session: Any = None,
    sleep: Callable[[float], None] = time.sleep,
    backoff_base: float = 0.5,
    backoff_cap: float = 8.0,
) -> dict:
    """POST JSON and return a parsed ``dict`` or raise :class:`HttpError`."""
    attempts = max(1, int(max_attempts))
    client = session or requests
    last_error: str = "unknown error"

    for attempt in range(1, attempts + 1):
        try:
            response = client.post(url, headers=headers, json=payload, timeout=timeout)
        except requests.RequestException as exc:
            last_error = f"network error: {exc.__class__.__name__}: {exc}"
            if attempt < attempts:
                sleep(_backoff(attempt, backoff_base, backoff_cap))
                continue
            raise HttpError(f"POST {redact(url)} failed: {redact(last_error)}") from exc

        status = getattr(response, "status_code", None)
        if status is not None and status in RETRYABLE_STATUS and attempt < attempts:
            delay = _retry_after_seconds(response)
            sleep(delay if delay is not None else _backoff(attempt, backoff_base, backoff_cap))
            continue

        try:
            data = response.json()
        except ValueError as exc:
            last_error = f"invalid JSON response (status={status})"
            if status is not None and status in RETRYABLE_STATUS and attempt < attempts:
                sleep(_backoff(attempt, backoff_base, backoff_cap))
                continue
            raise HttpError(f"POST {redact(url)} failed: {last_error}") from exc

        if not isinstance(data, dict):
            raise HttpError(
                f"POST {redact(url)} failed: unexpected response type {type(data).__name__}"
            )

        errors = data.get("errors")
        if (status is not None and status >= 400) or data.get("success") is False:
            last_error = f"API error status={status} errors={redact(str(errors))}"
            if status is not None and status in RETRYABLE_STATUS and attempt < attempts:
                sleep(_backoff(attempt, backoff_base, backoff_cap))
                continue
            raise HttpError(f"POST {redact(url)} failed: {last_error}")

        return data

    raise HttpError(f"POST {redact(url)} failed: {redact(last_error)}")
