"""Optional model gateway.

The system is fully deterministic when no provider is configured.  Providers
are adapters selected by environment variables; no key is ever hardcoded and
no provider is contacted unless explicitly configured.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from .config import Settings
from .errors import ConfigError, HttpError, ValidationError
from .httpclient import post_json
from .redaction import redact


class ModelGateway(ABC):
    name: str

    @abstractmethod
    def complete(self, prompt: str) -> str: ...


class CloudflareGateway(ModelGateway):
    name = "cloudflare"

    def __init__(self, account_id: str, token: str, model: str | None = None,
                 api_base: str = "https://api.cloudflare.com/client/v4",
                 timeout: float = 30.0, max_attempts: int = 3, session: Any = None):
        if not (account_id and token):
            raise ConfigError("Cloudflare gateway requires CF_ACCOUNT_ID and CF_TOKEN_AI")
        self._account_id = account_id
        self._token = token
        self._model = model or "@cf/meta/llama-3.1-8b-instruct"
        self._api_base = api_base.rstrip("/")
        self._timeout = timeout
        self._max_attempts = max_attempts
        self._session = session

    def complete(self, prompt: str) -> str:
        url = f"{self._api_base}/accounts/{self._account_id}/ai/run/{self._model}"
        data = post_json(
            url,
            {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
            {"messages": [
                {"role": "system", "content": "You are SAURON OMEGA. Answer concisely."},
                {"role": "user", "content": prompt},
            ]},
            timeout=self._timeout,
            max_attempts=self._max_attempts,
            session=self._session,
        )
        result = data.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("response"), str):
            raise HttpError("Cloudflare AI returned no text")
        text = result["response"].strip()
        if not text:
            raise HttpError("Cloudflare AI returned empty text")
        return text


class OpenAICompatibleGateway(ModelGateway):
    """Groq and any OpenAI-compatible chat completions endpoint."""

    def __init__(self, base_url: str, api_key: str, model: str, name: str,
                 timeout: float = 30.0, max_attempts: int = 3, session: Any = None):
        if not (base_url and api_key and model):
            raise ConfigError("OpenAI-compatible gateway requires base URL, key, and model")
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model
        self.name = name
        self._timeout = timeout
        self._max_attempts = max_attempts
        self._session = session

    def complete(self, prompt: str) -> str:
        data = post_json(
            f"{self._base_url}/chat/completions",
            {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"},
            {
                "model": self._model,
                "messages": [
                    {"role": "system", "content": "You are SAURON OMEGA. Answer concisely."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.2,
            },
            timeout=self._timeout,
            max_attempts=self._max_attempts,
            session=self._session,
        )
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise HttpError("Model response missing choices[0].message.content") from exc
        if not isinstance(text, str) or not text.strip():
            raise ValidationError("Model returned empty text")
        return text.strip()


def build_gateway(settings: Settings, *, session: Any = None) -> ModelGateway | None:
    provider = (settings.llm_provider or "none").lower()
    if provider == "none":
        return None
    if provider == "cloudflare":
        return CloudflareGateway(
            settings.cf_account_id or "",
            settings.cf_token_ai or "",
            model=settings.llm_model,
            api_base=settings.cf_api_base,
            timeout=settings.llm_timeout,
            max_attempts=settings.http_max_retries,
            session=session,
        )
    if provider == "groq":
        return OpenAICompatibleGateway(
            settings.llm_base_url or "https://api.groq.com/openai/v1",
            settings.llm_api_key or "",
            settings.llm_model or "llama-3.1-8b-instant",
            name="groq",
            timeout=settings.llm_timeout,
            max_attempts=settings.http_max_retries,
            session=session,
        )
    if provider == "openai_compatible":
        return OpenAICompatibleGateway(
            settings.llm_base_url or "",
            settings.llm_api_key or "",
            settings.llm_model or "",
            name="openai_compatible",
            timeout=settings.llm_timeout,
            max_attempts=settings.http_max_retries,
            session=session,
        )
    raise ConfigError(f"Unsupported model provider: {redact(provider)}")
