"""Tests for sauron_core. All network mocked."""
import pytest
import requests
import sauron_core as sc


class FakeResponse:
    def __init__(self, payload=None, status_code=200, json_error=False):
        self._payload = payload
        self.status_code = status_code
        self._json_error = json_error
    def json(self):
        if self._json_error:
            raise ValueError("bad json")
        return self._payload


def d1_payload(rows):
    return {"success": True, "errors": [], "result": [{"results": rows}]}

def ai_payload(text):
    return {"success": True, "errors": [], "result": {"response": text}}


@pytest.fixture(autouse=True)
def clean_config():
    sc.CONFIG.clear()
    yield
    sc.CONFIG.clear()


@pytest.fixture
def config():
    cfg = {"CF_ACCOUNT_ID": "a", "CF_DATABASE_ID": "b", "CF_TOKEN_D1": "c", "CF_TOKEN_AI": "d"}
    sc.CONFIG.update(cfg)
    return cfg


def patch_post(monkeypatch, response=None, side_effect=None):
    if side_effect:
        monkeypatch.setattr(sc.requests, "post", side_effect)
    else:
        monkeypatch.setattr(sc.requests, "post", lambda *a, **k: response)


def test_log(capsys):
    sc.log("INFO", "hi")
    assert "[INFO] hi" in capsys.readouterr().out

def test_load_config_missing(monkeypatch):
    for k in sc.REQUIRED_ENV:
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(SystemExit) as e:
        sc.load_config()
    assert e.value.code == 1

def test_load_config_ok(monkeypatch):
    monkeypatch.setenv("CF_ACCOUNT_ID", "a")
    monkeypatch.setenv("CF_DATABASE_ID", "b")
    monkeypatch.setenv("CF_TOKEN_D1", "c")
    monkeypatch.setenv("CF_TOKEN_AI", "d")
    cfg = sc.load_config()
    assert cfg["CF_ACCOUNT_ID"] == "a"

def test_post_json_bad_type(monkeypatch):
    patch_post(monkeypatch, FakeResponse([1, 2]))
    with pytest.raises(sc.CloudflareError):
        sc._post_json("http://x", {}, {})

def test_post_json_http_error(monkeypatch):
    patch_post(monkeypatch, FakeResponse({"success": True}, status_code=500))
    with pytest.raises(sc.CloudflareError):
        sc._post_json("http://x", {}, {})

def test_post_json_bad_json(monkeypatch):
    patch_post(monkeypatch, FakeResponse(json_error=True))
    with pytest.raises(sc.CloudflareError):
        sc._post_json("http://x", {}, {})

def test_post_json_network(monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("no")
    patch_post(monkeypatch, side_effect=boom)
    with pytest.raises(sc.CloudflareError):
        sc._post_json("http://x", {}, {})

def test_d1_ok(monkeypatch, config):
    patch_post(monkeypatch, FakeResponse(d1_payload([{"id": 1}])))
    assert sc.d1_query("SELECT 1") == [{"id": 1}]

def test_d1_error(monkeypatch, config):
    patch_post(monkeypatch, FakeResponse({"success": False, "errors": []}))
    with pytest.raises(sc.CloudflareError):
        sc.d1_query("SELECT 1")

def test_d1_no_result(monkeypatch, config):
    patch_post(monkeypatch, FakeResponse({"success": True, "result": "x"}))
    with pytest.raises(sc.CloudflareError):
        sc.d1_query("SELECT 1")

def test_d1_no_config():
    with pytest.raises(sc.ConfigError):
        sc.d1_query("SELECT 1")

def test_fetch_found(monkeypatch, config):
    monkeypatch.setattr(sc, "d1_query", lambda *a, **k: [{"id": 7, "mission_text": "x"}])
    assert sc.fetch_pending_mission()["id"] == 7

def test_fetch_empty(monkeypatch, config):
    monkeypatch.setattr(sc, "d1_query", lambda *a, **k: [])
    assert sc.fetch_pending_mission() is None

def test_ai_ok(monkeypatch, config):
    patch_post(monkeypatch, FakeResponse(ai_payload("hello")))
    assert sc.ask_ai("hi") == "hello"

def test_ai_429(monkeypatch, config):
    patch_post(monkeypatch, FakeResponse({"success": False, "errors": []}, status_code=429))
    with pytest.raises(sc.CloudflareError):
        sc.ask_ai("hi")

def test_ai_empty(monkeypatch, config):
    patch_post(monkeypatch, FakeResponse(ai_payload(" ")))
    with pytest.raises(sc.CloudflareError):
        sc.ask_ai("hi")

def test_ai_no_result(monkeypatch, config):
    patch_post(monkeypatch, FakeResponse({"success": True, "result": "x"}))
    with pytest.raises(sc.CloudflareError):
        sc.ask_ai("hi")

def test_mark_running(monkeypatch, config):
    calls = []
    monkeypatch.setattr(sc, "d1_query", lambda s, p=None: calls.append((s, p)) or [])
    sc.mark_running(5)
    assert "running" in calls[0][0]

def test_mark_done(monkeypatch, config):
    calls = []
    monkeypatch.setattr(sc, "d1_query", lambda s, p=None: calls.append((s, p)) or [])
    sc.mark_done(6, "ans", 100)
    assert "done" in calls[0][0]
    assert calls[0][1] == ["ans", 100, 6]

def test_mark_failed(monkeypatch, config):
    calls = []
    monkeypatch.setattr(sc, "d1_query", lambda s, p=None: calls.append((s, p)) or [])
    sc.mark_failed(7, "boom")
    assert "failed" in calls[0][0]

def test_main_ok(monkeypatch, config):
    rec = {}
    monkeypatch.setattr(sc, "load_config", lambda: config)
    monkeypatch.setattr(sc, "fetch_pending_mission", lambda: {"id": 1, "mission_text": "hi"})
    monkeypatch.setattr(sc, "mark_running", lambda m: None)
    monkeypatch.setattr(sc, "ask_ai", lambda p: "world")
    monkeypatch.setattr(sc, "mark_done", lambda m, r, t: rec.update(id=m, r=r))
    assert sc.main() == 0
    assert rec["r"] == "world"

def test_main_empty_queue(monkeypatch, config):
    monkeypatch.setattr(sc, "load_config", lambda: config)
    monkeypatch.setattr(sc, "fetch_pending_mission", lambda: None)
    assert sc.main() == 0

def test_main_ai_fail(monkeypatch, config):
    rec = {}
    monkeypatch.setattr(sc, "load_config", lambda: config)
    monkeypatch.setattr(sc, "fetch_pending_mission", lambda: {"id": 2, "mission_text": "hi"})
    monkeypatch.setattr(sc, "mark_running", lambda m: None)
    def boom(p):
        raise sc.CloudflareError("429")
    monkeypatch.setattr(sc, "ask_ai", boom)
    monkeypatch.setattr(sc, "mark_failed", lambda m, e: rec.update(id=m, e=e))
    assert sc.main() == 1
    assert "429" in rec["e"]

def test_main_empty_text(monkeypatch, config):
    rec = {}
    monkeypatch.setattr(sc, "load_config", lambda: config)
    monkeypatch.setattr(sc, "fetch_pending_mission", lambda: {"id": 3, "mission_text": "  "})
    monkeypatch.setattr(sc, "mark_running", lambda m: None)
    monkeypatch.setattr(sc, "mark_failed", lambda m, e: rec.update(e=e))
    assert sc.main() == 1
    assert rec["e"] == "Empty mission_text."
