"""Owner-editable, non-secret runtime overrides.

Only bounded operational knobs are accepted.  Provider keys, owner tokens,
session secrets, D1 credentials, filesystem paths and network-security toggles
remain environment-only and cannot be changed through the API.  Overrides are
written atomically and are applied on the next process start.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .errors import ConfigError

DEFAULT_PATH = "data/runtime_settings.json"

# name -> (coercer, minimum, maximum)
MUTABLE_FIELDS: dict[str, tuple[type, float, float]] = {
    "http_timeout": (float, 1, 120),
    "max_response_bytes": (int, 1, 10_000_000),
    "lease_seconds": (int, 30, 86_400),
    "max_cycles": (int, 0, 100),
    "retry_base_seconds": (float, 0.1, 3600),
    "retry_max_seconds": (float, 0.1, 86_400),
    "auto_cycle_seconds": (float, 0, 3600),
    "auto_cycle_missions": (int, 1, 5),
}


def runtime_settings_path() -> Path:
    return Path(os.environ.get("SAURON_RUNTIME_SETTINGS", DEFAULT_PATH)).expanduser()


def _coerce(name: str, value: Any) -> Any:
    kind, minimum, maximum = MUTABLE_FIELDS[name]
    if isinstance(value, bool):
        raise ConfigError(f"runtime setting '{name}' must be numeric")
    try:
        converted = kind(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"runtime setting '{name}' must be numeric") from exc
    if converted < minimum or converted > maximum:
        raise ConfigError(
            f"runtime setting '{name}' must be between {minimum:g} and {maximum:g}"
        )
    return converted


def normalize_overrides(values: Any) -> dict:
    if not isinstance(values, dict):
        raise ConfigError("settings values must be a JSON object")
    unknown = sorted(set(values) - set(MUTABLE_FIELDS))
    if unknown:
        raise ConfigError("unknown or non-mutable settings: " + ", ".join(unknown))
    normalized = {name: _coerce(name, value) for name, value in values.items()}
    if "retry_max_seconds" in normalized and "retry_base_seconds" in normalized:
        if normalized["retry_max_seconds"] < normalized["retry_base_seconds"]:
            raise ConfigError("retry_max_seconds must be >= retry_base_seconds")
    if normalized.get("auto_cycle_seconds", 1) != 0 and normalized.get(
        "auto_cycle_seconds", 1
    ) < 1:
        raise ConfigError("auto_cycle_seconds must be 0 or at least 1")
    return normalized


def load_overrides(path: Path | None = None) -> dict:
    target = path or runtime_settings_path()
    if not target.is_file():
        return {}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot read runtime settings: {target}") from exc
    return normalize_overrides(raw)


def save_overrides(values: Any, path: Path | None = None) -> dict:
    normalized = normalize_overrides(values)
    target = path or runtime_settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    payload = json.dumps(normalized, indent=2, sort_keys=True) + "\n"
    try:
        temporary.write_text(payload, encoding="utf-8")
        os.chmod(temporary, 0o600)
        os.replace(temporary, target)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise ConfigError(f"cannot save runtime settings: {target}") from exc
    return normalized


def catalog(current: dict, overrides: dict | None = None) -> dict:
    overrides = overrides or {}
    fields = []
    for name, (kind, minimum, maximum) in MUTABLE_FIELDS.items():
        fields.append(
            {
                "name": name,
                "type": kind.__name__,
                "minimum": minimum,
                "maximum": maximum,
                "current": current.get(name),
                "override": overrides.get(name),
            }
        )
    return {
        "storage": str(runtime_settings_path()),
        "restart_required_after_save": True,
        "fields": fields,
    }
