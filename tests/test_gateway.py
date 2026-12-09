"""Model gateway configuration and adapters.  HTTP is mocked; no paid calls."""
import pytest

from sauron.config import Settings
from sauron.errors import ConfigError, HttpError
from sauron.gateway import CloudflareGateway, OpenAICompatibleGateway, build_gateway


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.headers = {}

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return self.response


def test_no_provider_is_a_valid_deterministic_mode():
    assert build_gateway(Settings()) is None


def test_groq_requires_a_key():
    with pytest.raises(ConfigError):
        Settings(llm_provider="groq").validate()


def test_openai_compatible_requires_base_url():
    with pytest.raises(ConfigError):
        Settings(llm_provider="openai_compatible", llm_api_key="k").validate()


def test_groq_gateway_parses_chat_completion():
    session = FakeSession(FakeResponse({
        "choices": [{"message": {"content": "  answer  "}}],
    }))
    gateway = OpenAICompatibleGateway(
        "https://api.groq.com/openai/v1", "secret-key", "llama-3.1-8b-instant",
        name="groq", session=session,
    )
    assert gateway.complete("question") == "answer"
    call = session.calls[0]
    assert call["url"].endswith("/chat/completions")
    assert call["json"]["model"] == "llama-3.1-8b-instant"


def test_groq_error_does_not_leak_key():
    key = "sk-live-VERYSECRETVALUE12345"
    session = FakeSession(FakeResponse({"success": False, "errors": ["unauthorized"]}, 401))
    gateway = OpenAICompatibleGateway(
        "https://api.groq.com/openai/v1", key, "m", name="groq", session=session,
    )
    with pytest.raises(HttpError) as exc:
        gateway.complete("question")
    assert key not in str(exc.value)


def test_cloudflare_gateway_parses_response():
    session = FakeSession(FakeResponse({"success": True, "result": {"response": "hi"}}))
    gateway = CloudflareGateway("acct", "token", session=session)
    assert gateway.complete("q") == "hi"


def test_settings_redact_secrets():
    settings = Settings(
        cf_token_d1="d1secret", cf_token_ai="aisecret",
        llm_api_key="llmsecret", owner_token="ownersecret",
        llm_base_url="https://user:pass@example.com/v1?token=hidden",
    )
    rendered = repr(settings)
    for secret in ("d1secret", "aisecret", "llmsecret", "ownersecret",
                   "pass", "hidden"):
        assert secret not in rendered
    redacted = settings.redacted()
    assert redacted["cf_token_d1"] == "<redacted>"
    assert redacted["llm_api_key"] == "<redacted>"
    assert redacted["llm_base_url"] == "https://example.com/v1"


def test_from_env_reads_and_validates(monkeypatch):
    monkeypatch.setenv("SAURON_LLM_PROVIDER", "none")
    monkeypatch.setenv("CF_ACCOUNT_ID", "a")
    monkeypatch.setenv("CF_DATABASE_ID", "b")
    monkeypatch.setenv("CF_TOKEN_D1", "c")
    settings = Settings.from_env()
    assert settings.d1_configured() is True


def test_from_env_rejects_bad_provider(monkeypatch):
    monkeypatch.setenv("SAURON_LLM_PROVIDER", "paid-magic")
    with pytest.raises(ConfigError):
        Settings.from_env()
