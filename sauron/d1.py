"""Minimal, validated Cloudflare D1 HTTP client."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .config import Settings
from .errors import CloudflareError
from .httpclient import post_json


@dataclass
class D1Result:
    rows: list[dict] = field(default_factory=list)
    changes: int = 0
    last_row_id: int | None = None
    blocks: list[dict] = field(default_factory=list)


class D1Client:
    def __init__(
        self,
        account_id: str,
        database_id: str,
        token: str,
        *,
        api_base: str = "https://api.cloudflare.com/client/v4",
        timeout: float = 30.0,
        max_attempts: int = 3,
        session: Any = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not (account_id and database_id and token):
            raise CloudflareError("D1 client requires account id, database id, and token")
        self._account_id = account_id
        self._database_id = database_id
        self._token = token
        self._api_base = api_base.rstrip("/")
        self._timeout = timeout
        self._max_attempts = max_attempts
        self._session = session
        self._sleep = sleep

    def __repr__(self) -> str:  # never render the token
        return f"D1Client(account_id={self._account_id!r}, database_id={self._database_id!r})"

    @classmethod
    def from_settings(cls, settings: Settings, **kwargs) -> "D1Client":
        settings.require_d1()
        return cls(
            settings.cf_account_id or "",
            settings.cf_database_id or "",
            settings.cf_token_d1 or "",
            api_base=settings.cf_api_base,
            timeout=settings.http_timeout,
            max_attempts=settings.http_max_retries,
            **kwargs,
        )

    def _url(self) -> str:
        return (
            f"{self._api_base}/accounts/{self._account_id}"
            f"/d1/database/{self._database_id}/query"
        )

    def execute(self, sql: str, params: list | None = None) -> D1Result:
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }
        data = post_json(
            self._url(),
            headers,
            {"sql": sql, "params": params or []},
            timeout=self._timeout,
            max_attempts=self._max_attempts,
            session=self._session,
            sleep=self._sleep,
        )
        blocks = data.get("result")
        if not isinstance(blocks, list):
            raise CloudflareError("D1 response missing 'result' list")
        rows: list[dict] = []
        changes = 0
        last_row_id = None
        for block in blocks:
            if not isinstance(block, dict):
                raise CloudflareError("D1 response block is not an object")
            if block.get("success") is False:
                raise CloudflareError(f"D1 statement failed: {block.get('errors')}")
            block_rows = block.get("results") or []
            if not isinstance(block_rows, list):
                raise CloudflareError("D1 response 'results' is not a list")
            rows.extend(r for r in block_rows if isinstance(r, dict))
            meta = block.get("meta") or {}
            if isinstance(meta, dict):
                try:
                    changes += int(meta.get("changes") or 0)
                except (TypeError, ValueError):
                    pass
                if meta.get("last_row_id") is not None:
                    last_row_id = meta.get("last_row_id")
        return D1Result(rows=rows, changes=changes, last_row_id=last_row_id, blocks=blocks)

    def query(self, sql: str, params: list | None = None) -> list[dict]:
        return self.execute(sql, params).rows
