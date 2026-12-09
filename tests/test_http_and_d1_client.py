"""HTTP retry/backoff and D1 client parsing.

Network is fully mocked here; these tests assert client behaviour, not real
external connectivity.
"""
import pytest
import requests

from sauron.d1 import D1Client, D1Result
from sauron.errors import HttpError
from sauron.httpclient import post_json


class FakeResponse:
    def __init__(self, payload=None, status_code=200, json_error=False, headers=None):
        self._payload = payload
        self.status_code = status_code
        self._json_error = json_error
        self.headers = headers or {}

    def json(self):
        if self._json_error:
            raise ValueError("bad json")
        return self._payload


class FakeSession:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def post(self, *args, **kwargs):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_retries_503_then_succeeds():
    sleeps = []
    session = FakeSession([FakeResponse({"success": True}, 503), FakeResponse({"ok": 1})])
    data = post_json("http://x", {}, {}, session=session, sleep=sleeps.append)
    assert data == {"ok": 1}
    assert session.calls == 2
    assert len(sleeps) == 1


def test_retries_network_error_then_succeeds():
    sleeps = []
    session = FakeSession([requests.ConnectionError("down"), FakeResponse({"ok": 1})])
    data = post_json("http://x", {}, {}, session=session, sleep=sleeps.append)
    assert data == {"ok": 1}
    assert session.calls == 2


def test_honours_retry_after_header():
    sleeps = []
    session = FakeSession([
        FakeResponse({"success": False}, 429, headers={"Retry-After": "7"}),
        FakeResponse({"ok": 1}),
    ])
    post_json("http://x", {}, {}, session=session, sleep=sleeps.append)
    assert sleeps == [7.0]


def test_non_retryable_error_raises_once():
    session = FakeSession([FakeResponse({"success": False, "errors": ["bad"]}, 400)])
    with pytest.raises(HttpError):
        post_json("http://x", {}, {}, session=session, sleep=lambda _: None)
    assert session.calls == 1


def test_invalid_json_raises():
    session = FakeSession([FakeResponse(json_error=True)])
    with pytest.raises(HttpError):
        post_json("http://x", {}, {}, session=session, sleep=lambda _: None)


def test_error_does_not_include_authorization_header():
    secret = "sk-live-SECRETSECRETSECRET123"
    session = FakeSession([FakeResponse({"success": False}, 400)])
    with pytest.raises(HttpError) as exc:
        post_json("http://x", {"Authorization": f"Bearer {secret}"}, {}, session=session,
                  sleep=lambda _: None)
    assert secret not in str(exc.value)


def test_d1_client_parses_rows_changes_and_last_id():
    payload = {
        "success": True,
        "result": [
            {
                "results": [{"id": 5}],
                "success": True,
                "meta": {"changes": 1, "last_row_id": 5},
            }
        ],
    }
    client = D1Client("acct", "db", "token", session=FakeSession([FakeResponse(payload)]))
    result = client.execute("SELECT 1")
    assert isinstance(result, D1Result)
    assert result.rows == [{"id": 5}]
    assert result.changes == 1
    assert result.last_row_id == 5


def test_d1_client_rejects_missing_result_list():
    client = D1Client("acct", "db", "token",
                      session=FakeSession([FakeResponse({"success": True})]))
    with pytest.raises(Exception):
        client.execute("SELECT 1")


def test_d1_client_never_renders_token():
    client = D1Client("acct", "db", "super-secret-token")
    assert "super-secret-token" not in repr(client)
