"""State machine and model validation.  No network, no mocks of core logic."""
import pytest

from sauron.errors import InvalidTransition
from sauron.models import (
    Mission,
    MissionState,
    assert_transition,
    allowed_transition,
    canonical_json,
    sha256_hex,
)


def test_happy_path_transitions():
    assert allowed_transition(MissionState.PENDING, MissionState.RUNNING)
    assert allowed_transition(MissionState.RUNNING, MissionState.EXECUTED)
    assert allowed_transition(MissionState.EXECUTED, MissionState.VERIFIED)
    assert allowed_transition(MissionState.EXECUTED, MissionState.NO_CHANGE)
    assert allowed_transition(MissionState.EXECUTED, MissionState.REJECTED)
    assert allowed_transition(MissionState.RUNNING, MissionState.PENDING)
    assert allowed_transition(MissionState.BLOCKED, MissionState.PENDING)


def test_illegal_transitions_raise():
    with pytest.raises(InvalidTransition):
        assert_transition(MissionState.VERIFIED, MissionState.RUNNING)
    with pytest.raises(InvalidTransition):
        assert_transition(MissionState.PENDING, MissionState.VERIFIED)
    with pytest.raises(InvalidTransition):
        assert_transition(MissionState.FAILED, MissionState.VERIFIED)


def test_terminal_states_have_no_outgoing_transitions():
    for state in (MissionState.VERIFIED, MissionState.NO_CHANGE, MissionState.REJECTED,
                  MissionState.FAILED, MissionState.CANCELLED):
        for target in MissionState:
            assert not allowed_transition(state, target)


def test_from_row_legacy_done_maps_to_verified():
    mission = Mission.from_row({"id": 1, "mission_text": "x", "status": "done"})
    assert mission.status is MissionState.VERIFIED


def test_from_row_parses_payload_and_flags():
    mission = Mission.from_row(
        {
            "id": 2,
            "mission_text": "x",
            "status": "pending",
            "payload": '{"url": "https://example.com"}',
            "requires_approval": 1,
            "attempts": "2",
        }
    )
    assert mission.payload == {"url": "https://example.com"}
    assert mission.requires_approval is True
    assert mission.attempts == 2


def test_from_row_bad_payload_is_empty():
    mission = Mission.from_row({"id": 3, "mission_text": "x", "payload": "not-json"})
    assert mission.payload == {}


def test_canonical_json_and_hash_are_stable():
    a = canonical_json({"b": 1, "a": [2, 3]})
    b = canonical_json({"a": [2, 3], "b": 1})
    assert a == b
    assert sha256_hex("x") == sha256_hex(b"x")
