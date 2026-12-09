"""Store reliability: idempotency, atomic claiming, leases, retries, evidence.

The in-memory store is a real thread-safe implementation; no mocks are used.
"""
import threading
from datetime import datetime, timedelta, timezone

import pytest

from sauron.errors import StoreError
from sauron.evidence import verify_chain
from sauron.models import EvidenceDraft, EvidenceSource, MissionState, sha256_hex
from sauron.redaction import contains_secret
from sauron.store import InMemoryStore


class FakeClock:
    def __init__(self):
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


def finalize_verified(store, mission_id, token, result="ok", external=False):
    store.mark_executed(mission_id, token, result, sha256_hex(result), 5)
    state = MissionState.VERIFIED
    return store.finalize(
        mission_id, token, state, result, sha256_hex(result), "verified"
    )


def test_submit_is_idempotent_on_dedupe_key():
    store = InMemoryStore()
    first, created1 = store.submit("do work", dedupe_key="k1")
    second, created2 = store.submit("do work again", dedupe_key="k1")
    assert first == second
    assert created1 is True
    assert created2 is False


def test_submit_rejects_empty_text():
    store = InMemoryStore()
    with pytest.raises(Exception):
        store.submit("   ")


def test_concurrent_duplicate_submissions_create_one_mission():
    store = InMemoryStore()
    results = []
    lock = threading.Lock()
    barrier = threading.Barrier(16)

    def submit():
        barrier.wait()
        result = store.submit("same work", dedupe_key="same-key")
        with lock:
            results.append(result)

    threads = [threading.Thread(target=submit) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    ids = {mission_id for mission_id, _ in results}
    assert len(ids) == 1
    assert sum(1 for _, created in results if created) == 1


def test_priority_ordering():
    store = InMemoryStore()
    low, _ = store.submit("low", priority=0)
    high, _ = store.submit("high", priority=10)
    claimed = store.claim_next("w", 60)
    assert claimed.id == high
    claimed2 = store.claim_next("w", 60)
    assert claimed2.id == low


def test_concurrent_workers_never_claim_the_same_mission():
    store = InMemoryStore()
    ids = {store.submit(f"mission-{i}")[0] for i in range(40)}
    claimed = []
    lock = threading.Lock()
    barrier = threading.Barrier(12)

    def worker(index):
        barrier.wait()
        while True:
            mission = store.claim_next(f"worker-{index}", 300)
            if mission is None:
                return
            with lock:
                claimed.append(mission.id)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(claimed) == sorted(ids)
    assert len(claimed) == len(set(claimed))
    for mission_id in ids:
        assert store.get(mission_id).attempts == 1


def test_lease_expiry_requeues_then_fails_when_attempts_exhausted():
    clock = FakeClock()
    store = InMemoryStore(clock=clock)
    mission_id, _ = store.submit("probe", max_attempts=2)
    first = store.claim_next("w1", 60)
    assert first.attempts == 1
    assert store.claim_next("w2", 60) is None

    clock.advance(61)
    assert store.recover_expired(60) == 1
    assert store.get(mission_id).status is MissionState.PENDING

    second = store.claim_next("w2", 60)
    assert second.id == mission_id
    assert second.attempts == 2

    clock.advance(61)
    store.recover_expired(60)
    mission = store.get(mission_id)
    assert mission.status is MissionState.FAILED
    assert "retries exhausted" in mission.error


def test_heartbeat_extends_lease():
    clock = FakeClock()
    store = InMemoryStore(clock=clock)
    store.submit("x")
    mission = store.claim_next("w", 60)
    clock.advance(50)
    assert store.heartbeat(mission.id, mission.claim_token, 60) is True
    clock.advance(20)  # original lease would be expired
    assert store.claim_next("other", 60) is None
    assert store.heartbeat(mission.id, "wrong-token", 60) is False


def test_backoff_blocks_immediate_retry():
    clock = FakeClock()
    store = InMemoryStore(clock=clock)
    mission_id, _ = store.submit("x", max_attempts=3)
    mission = store.claim_next("w", 60)
    state = store.fail_or_retry(mission.id, mission.claim_token, "boom", 100)
    assert state is MissionState.PENDING
    assert store.claim_next("w", 60) is None
    clock.advance(101)
    again = store.claim_next("w", 60)
    assert again.id == mission_id
    assert again.attempts == 2


def test_fail_or_retry_fails_after_max_attempts():
    clock = FakeClock()
    store = InMemoryStore(clock=clock)
    mission_id, _ = store.submit("x", max_attempts=1)
    mission = store.claim_next("w", 60)
    state = store.fail_or_retry(mission.id, mission.claim_token, "boom", 1)
    assert state is MissionState.FAILED
    assert store.get(mission_id).status is MissionState.FAILED


def test_claim_token_is_enforced():
    store = InMemoryStore()
    store.submit("x")
    mission = store.claim_next("w", 60)
    with pytest.raises(StoreError):
        store.mark_executed(mission.id, "not-the-token", "r", sha256_hex("r"), 1)
    with pytest.raises(StoreError):
        store.finalize(mission.id, "not-the-token", MissionState.VERIFIED, "r",
                       sha256_hex("r"), "verified")


def test_approval_gates_claim():
    store = InMemoryStore()
    mission_id, _ = store.submit("deploy", kind="deploy", requires_approval=True)
    assert store.claim_next("w", 60) is None
    store.approve(mission_id, "owner")
    claimed = store.claim_next("w", 60)
    assert claimed.id == mission_id


def test_evidence_chain_and_tamper_detection():
    store = InMemoryStore()
    mission_id, _ = store.submit("x")
    store.append_evidence(mission_id, EvidenceDraft(
        kind="http_probe", source_type=EvidenceSource.EXTERNAL,
        source="https://example.com", content="first",
    ))
    store.append_evidence(mission_id, EvidenceDraft(
        kind="http_probe", source_type=EvidenceSource.EXTERNAL,
        source="https://example.com", content="second",
    ))
    entries = store.list_evidence(mission_id)
    assert [e.seq for e in entries] == [1, 2]
    assert entries[0].prev_hash == "0" * 64
    assert entries[1].prev_hash == entries[0].entry_hash
    assert verify_chain(entries) == (True, "ok")

    tampered = store.list_evidence(mission_id)
    tampered[0].content = "changed"
    ok, reason = verify_chain(tampered)
    assert ok is False
    assert "mismatch" in reason

    # Recomputing the first entry's hashes still breaks the link to entry two.
    from sauron.models import sha256_hex

    tampered = store.list_evidence(mission_id)
    tampered[0].content = "changed"
    tampered[0].content_hash = sha256_hex("changed")
    tampered[0].entry_hash = tampered[0].compute_hash()
    ok, reason = verify_chain(tampered)
    assert ok is False
    assert "broken link" in reason


def test_evidence_redacts_secrets():
    store = InMemoryStore()
    mission_id, _ = store.submit("x")
    fake_credential = "Bearer " + ("x" * 24)
    store.append_evidence(mission_id, EvidenceDraft(
        kind="http_probe", source_type=EvidenceSource.EXTERNAL,
        source="https://example.com",
        content=f"Authorization: {fake_credential}",
        meta={"note": "api_key=supersecretvalue"},
    ))
    entry = store.list_evidence(mission_id)[0]
    assert fake_credential not in entry.content
    assert "supersecretvalue" not in str(entry.meta)
    assert not contains_secret(entry.content)


def test_has_prior_evidence_only_after_verified():
    store = InMemoryStore()
    first, _ = store.submit("one")
    mission = store.claim_next("w", 60)
    store.append_evidence(mission.id, EvidenceDraft(
        kind="http_probe", source_type=EvidenceSource.EXTERNAL,
        source="https://example.com", content="stable",
    ))
    entry = store.list_evidence(mission.id)[0]
    finalize_verified(store, mission.id, mission.claim_token, "ok", external=True)
    assert store.has_prior_evidence(
        entry.kind, entry.source, entry.content_hash, 999
    ) is True
    assert store.has_prior_evidence(
        entry.kind, entry.source, entry.content_hash, mission.id
    ) is False
    assert store.has_prior_evidence(
        entry.kind, "https://other.example", entry.content_hash, 999
    ) is False


def test_same_content_from_different_sources_is_distinct():
    store = InMemoryStore()
    for source in ("https://a.example", "https://b.example"):
        store.submit("probe")
        mission = store.claim_next("w", 60)
        store.append_evidence(mission.id, EvidenceDraft(
            kind="http_probe", source_type=EvidenceSource.EXTERNAL,
            source=source, content="identical body",
        ))
        finalize_verified(store, mission.id, mission.claim_token, "identical body")
    assert store.counts()["verified_distinct"] == 2


def test_counts_track_verified_distinct_only_for_external_evidence():
    store = InMemoryStore()

    external_id, _ = store.submit("external")
    m1 = store.claim_next("w", 60)
    store.append_evidence(m1.id, EvidenceDraft(
        kind="http_probe", source_type=EvidenceSource.EXTERNAL,
        source="https://example.com", content="real",
    ))
    finalize_verified(store, m1.id, m1.claim_token, "real")

    deterministic_id, _ = store.submit("deterministic")
    m2 = store.claim_next("w", 60)
    store.append_evidence(m2.id, EvidenceDraft(
        kind="echo", source_type=EvidenceSource.DETERMINISTIC,
        source="local", content="self-test",
    ))
    finalize_verified(store, m2.id, m2.claim_token, "self-test")

    counts = store.counts()
    assert counts["by_state"]["verified"] == 2
    assert counts["verified_distinct"] == 1
