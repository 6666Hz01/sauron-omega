"""Append-only evidence ledger primitives.

Evidence entries form a per-mission hash chain.  Any mutation of a stored entry
breaks :func:`verify_chain`, which makes silent tampering detectable even if an
attacker has direct database access.  The database additionally enforces
append-only behaviour with triggers (see ``migrations/002_mission_engine.sql``).
"""
from __future__ import annotations

from typing import Any, Iterable

from .models import GENESIS_HASH, Evidence, EvidenceDraft, now_iso, sha256_hex
from .redaction import redact


def sanitize_meta(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {str(k): sanitize_meta(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_meta(v) for v in value]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return redact(str(value))


def build_evidence(
    mission_id: int,
    seq: int,
    prev_hash: str,
    draft: EvidenceDraft,
) -> Evidence:
    content = redact(draft.content or "")
    meta = sanitize_meta(draft.meta or {})
    entry = Evidence(
        id=None,
        mission_id=mission_id,
        seq=seq,
        kind=draft.kind,
        source_type=draft.source_type.value,
        source=redact(draft.source or ""),
        observed_at=draft.observed_at or now_iso(),
        content=content,
        content_hash=sha256_hex(content),
        prev_hash=prev_hash,
        entry_hash="",
        meta=meta if isinstance(meta, dict) else {},
    )
    entry.entry_hash = entry.compute_hash()
    return entry


def verify_chain(entries: Iterable[Evidence]) -> tuple[bool, str]:
    prev = GENESIS_HASH
    expected_seq = 1
    ordered = sorted(entries, key=lambda e: e.seq)
    for entry in ordered:
        if entry.seq != expected_seq:
            return False, f"sequence gap: expected {expected_seq}, found {entry.seq}"
        if entry.prev_hash != prev:
            return False, f"broken link at seq {entry.seq}"
        if entry.content_hash != sha256_hex(entry.content):
            return False, f"content hash mismatch at seq {entry.seq}"
        if entry.compute_hash() != entry.entry_hash:
            return False, f"entry hash mismatch at seq {entry.seq}"
        prev = entry.entry_hash
        expected_seq += 1
    return True, "ok"


def chain_head(entries: Iterable[Evidence]) -> str:
    ordered = sorted(entries, key=lambda e: e.seq)
    return ordered[-1].entry_hash if ordered else GENESIS_HASH
