"""Load the checked-in OpenAPI contract for API clients and Sider handoff."""
from __future__ import annotations

import json
from pathlib import Path

from .errors import UnavailableError

SPEC_PATH = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"


def load_spec() -> dict:
    try:
        data = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise UnavailableError("OpenAPI contract is not installed") from exc
    except (OSError, ValueError) as exc:
        raise UnavailableError("OpenAPI contract is unreadable") from exc
    if not isinstance(data, dict) or not data.get("openapi"):
        raise UnavailableError("OpenAPI contract is invalid")
    return data
