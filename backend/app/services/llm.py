"""Multi-provider LLM client.

Two providers behind one interface (pattern lifted from MinusPod):

- ``openai-compatible``: POST ``{OPENAI_BASE_URL}/chat/completions``. Works
  against any service that exposes the OpenAI chat-completions wire format
  (Ollama, vLLM, LM Studio, OpenRouter, Groq, llama.cpp server, ...).
- ``anthropic``: POST ``https://api.anthropic.com/v1/messages`` with
  ``x-api-key`` + ``anthropic-version`` headers.

The cleanup pipeline wraps :func:`generate` with tenacity for retries on
:class:`LLMProviderError`; non-retryable :class:`LLMRequestError` propagates
straight through.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import Settings
from app.services import service_events

logger = logging.getLogger("app.services.llm")

ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"

# OpenRouter is openai-compatible at a fixed base URL; it asks integrators to
# send identifying headers (used for its rankings + abuse handling).
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_HTTP_REFERER = "https://github.com/ttlequals0/Audicle"
OPENROUTER_APP_TITLE = "Audicle"

# Providers that speak the OpenAI chat-completions + /models wire format and so
# share openai_compatible_connection(). Anthropic is the only one that doesn't.
_OPENAI_COMPATIBLE_PROVIDERS = frozenset({"openai-compatible", "openrouter", "ollama"})


def is_openai_compatible_provider(provider: str) -> bool:
    return provider in _OPENAI_COMPATIBLE_PROVIDERS


def is_configured(settings: Settings) -> bool:
    """True when a model is chosen and the provider has what it needs to be
    called: a key for Anthropic and OpenRouter, a base URL otherwise (a local
    server needs no key)."""

    if not settings.LLM_MODEL:
        return False
    if settings.LLM_PROVIDER == "anthropic":
        return bool(settings.ANTHROPIC_API_KEY)
    base_url, api_key, _ = openai_compatible_connection(settings)
    if settings.LLM_PROVIDER == "openrouter":
        return bool(api_key)
    return bool(base_url)


class LLMError(Exception):
    """Base class so callers can do a single except for any LLM failure."""


class LLMTimeoutError(LLMError):
    """Request exceeded ``LLM_TIMEOUT_SECONDS``."""


class LLMProviderError(LLMError):
    """5xx response from the provider. Retryable."""


class LLMRequestError(LLMError):
    """4xx response, malformed JSON, or any non-retryable failure."""


class LLMResponseContentError(LLMProviderError):
    """A successful provider response omitted text but may recover on retry."""


class LLMTruncatedResponseError(LLMRequestError):
    """The provider exhausted a completion without emitting response text."""


class LLMRateLimitError(LLMProviderError):
    """429 from the provider. Subclasses the retryable error on purpose: a rate
    limit is transient, so callers retry it instead of dropping the call.
    ``retry_after`` carries the provider's hint in seconds when it sends one."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


async def generate(
    system_prompt: str,
    user_message: str,
    settings: Settings,
    *,
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> str:
    """Send a prompt to the configured provider and return the response text.

    Per-call ``temperature`` and ``max_tokens`` override the config defaults
    when supplied. The outcome is recorded as the last LLM call; the Settings
    "Test provider" probe does not go through here, so it is never recorded.
    """

    try:
        text = await _generate(
            system_prompt, user_message, settings, temperature=temperature, max_tokens=max_tokens
        )
    except Exception as exc:
        service_events.record(
            settings.DATA_DIR,
            service_events.KIND_LLM,
            success=False,
            provider=settings.LLM_PROVIDER,
            model=settings.LLM_MODEL,
            error=exc,
        )
        raise
    service_events.record(
        settings.DATA_DIR,
        service_events.KIND_LLM,
        success=True,
        provider=settings.LLM_PROVIDER,
        model=settings.LLM_MODEL,
    )
    return text


async def _generate(
    system_prompt: str,
    user_message: str,
    settings: Settings,
    *,
    temperature: float | None,
    max_tokens: int | None,
) -> str:

    effective_temp = temperature if temperature is not None else settings.LLM_TEMPERATURE
    effective_max = max_tokens if max_tokens is not None else settings.LLM_MAX_TOKENS
    effective_reasoning = settings.LLM_REASONING_EFFORT
    timeout = httpx.Timeout(settings.LLM_TIMEOUT_SECONDS)

    async def _run(temp: float | None, reasoning: str | None) -> str:
        if settings.LLM_PROVIDER == "anthropic":
            return await _call_anthropic(
                system_prompt,
                user_message,
                settings,
                temperature=temp,
                max_tokens=effective_max,
                timeout=timeout,
            )
        if is_openai_compatible_provider(settings.LLM_PROVIDER):
            base, api_key, extra_headers = openai_compatible_connection(settings)
            return await _call_openai_compatible(
                system_prompt,
                user_message,
                base=base,
                api_key=api_key,
                model=settings.LLM_MODEL,
                extra_headers=extra_headers,
                provider=settings.LLM_PROVIDER,
                temperature=temp,
                max_tokens=effective_max,
                reasoning_effort=reasoning,
                timeout=timeout,
            )
        raise LLMRequestError(f"Unknown LLM_PROVIDER={settings.LLM_PROVIDER!r}")

    try:
        return await _run(effective_temp, effective_reasoning)
    except LLMRequestError as exc:
        message = str(exc).lower()
        if effective_reasoning is not None and _is_reasoning_rejection(message):
            logger.warning(
                "LLM rejected reasoning control; retrying with provider defaults",
                extra={"event": "llm_reasoning_dropped", "model": settings.LLM_MODEL},
            )
            return await _run(effective_temp, None)
        # Some models reject the temperature parameter outright (newer Anthropic
        # models return "temperature is deprecated for this model"). Drop it and
        # retry once so a job doesn't fail over an unsupported sampling knob.
        # Retry on any temperature-mentioning 400 EXCEPT a value-range complaint
        # ("temperature must be between 0 and 1") -- that means the operator's
        # configured value is bad and should surface, not be silently dropped.
        value_complaint = any(
            p in message
            for p in ("must be", "between", "greater than", "less than", "out of range")
        )
        if effective_temp is not None and "temperature" in message and not value_complaint:
            logger.warning(
                "LLM rejected temperature; retrying without it",
                extra={"event": "llm_temperature_dropped", "model": settings.LLM_MODEL},
            )
            return await _run(None, effective_reasoning)
        raise


def _is_reasoning_rejection(message: str) -> bool:
    return any(term in message for term in ("reasoning", "thinking", "reasoning_effort"))


def openai_compatible_connection(
    settings: Settings, provider: str | None = None
) -> tuple[str, str | None, dict[str, str]]:
    """Resolve (base_url, api_key, extra_headers) for the openai-compatible
    family of providers (openai-compatible, openrouter, ollama).

    Shared by ``generate`` and the model-listing endpoint so both hit the same
    endpoint with the same auth. ``provider`` overrides ``settings.LLM_PROVIDER``
    so the Settings UI can preview a provider before saving it.
    """

    provider = provider or settings.LLM_PROVIDER
    if provider == "openrouter":
        return (
            OPENROUTER_BASE_URL,
            settings.OPENROUTER_API_KEY,
            {"HTTP-Referer": OPENROUTER_HTTP_REFERER, "X-Title": OPENROUTER_APP_TITLE},
        )
    if provider == "ollama":
        return (settings.OLLAMA_BASE_URL, None, {})
    return (settings.OPENAI_BASE_URL or "", settings.OPENAI_API_KEY, {})


async def _call_openai_compatible(
    system_prompt: str,
    user_message: str,
    *,
    base: str,
    api_key: str | None,
    model: str,
    extra_headers: dict[str, str] | None = None,
    provider: str,
    temperature: float | None,
    max_tokens: int,
    reasoning_effort: str | None,
    timeout: httpx.Timeout,
) -> str:
    base = base.rstrip("/")
    if not base:
        # Unconfigured install: fail this stage with a clear message instead of
        # letting httpx raise UnsupportedProtocol on the relative URL.
        raise LLMRequestError("LLM base URL is not configured (set it in Settings)")
    endpoint = f"{base}/chat/completions"
    headers = {"Content-Type": "application/json", **(extra_headers or {})}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        "max_tokens": max_tokens,
    }
    if temperature is not None:
        payload["temperature"] = temperature
    if reasoning_effort is not None:
        if provider == "openrouter":
            payload["reasoning"] = {"effort": reasoning_effort}
        else:
            payload["reasoning_effort"] = reasoning_effort

    body = await _post(endpoint, headers, payload, timeout)
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise LLMRequestError(f"Unexpected openai-compatible response shape: {exc}") from exc
    # OpenAI-compatible providers may return content=null when the model emits
    # tool calls or fails to serialize a completion. Retry it as a provider
    # failure, but keep the diagnostic to response metadata only.
    if not isinstance(content, str):
        choice = body["choices"][0]
        message = choice.get("message") if isinstance(choice, dict) else None
        tool_calls = message.get("tool_calls") if isinstance(message, dict) else None
        finish_reason = choice.get("finish_reason") if isinstance(choice, dict) else None
        logger.warning(
            "OpenAI-compatible response omitted text content",
            extra={
                "event": "llm_non_text_content",
                "content_type": type(content).__name__,
                "finish_reason": finish_reason if isinstance(finish_reason, str) else None,
                "tool_calls_present": isinstance(tool_calls, list) and bool(tool_calls),
                "model": model,
            },
        )
        if finish_reason == "length" and not tool_calls:
            raise LLMTruncatedResponseError(
                "openai-compatible response exhausted its completion before emitting text"
            )
        raise LLMResponseContentError(
            "openai-compatible response contained non-string content "
            f"(type={type(content).__name__}, "
            f"finish_reason={finish_reason if isinstance(finish_reason, str) else None}, "
            f"tool_calls_present={isinstance(tool_calls, list) and bool(tool_calls)})"
        )
    return content


async def _call_anthropic(
    system_prompt: str,
    user_message: str,
    settings: Settings,
    *,
    temperature: float | None,
    max_tokens: int,
    timeout: httpx.Timeout,
) -> str:
    if not settings.ANTHROPIC_API_KEY:
        raise LLMRequestError("ANTHROPIC_API_KEY is not configured")
    headers = {
        "Content-Type": "application/json",
        "x-api-key": settings.ANTHROPIC_API_KEY,
        "anthropic-version": ANTHROPIC_VERSION,
    }
    payload: dict[str, Any] = {
        "model": settings.LLM_MODEL,
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_message}],
        "max_tokens": max_tokens,
    }
    # Omit temperature when unset -- newer models reject the parameter entirely.
    if temperature is not None:
        payload["temperature"] = temperature

    body = await _post(ANTHROPIC_API_URL, headers, payload, timeout)
    try:
        blocks = body["content"]
    except (KeyError, TypeError, AttributeError) as exc:
        raise LLMRequestError(f"Unexpected anthropic response shape: {exc}") from exc
    if not isinstance(blocks, list):
        raise LLMRequestError(f"Anthropic returned non-list content (type={type(blocks).__name__})")
    # Search for the first text block. Anthropic mixes thinking / tool_use /
    # citation blocks in with the response when those features are enabled,
    # so the first block isn't guaranteed to be the text we want. If multiple
    # text blocks exist, concatenate them per Anthropic's documented usage.
    texts: list[str] = []
    for block in blocks:
        if isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str):
                texts.append(text)
    if not texts:
        raise LLMRequestError(
            f"Anthropic response contained no text blocks: {[type(b).__name__ for b in blocks]}"
        )
    return "".join(texts)


def _retry_after_seconds(response: httpx.Response) -> float | None:
    """The provider's wait hint: the ``Retry-After`` header, else a
    ``retry_after`` field in the JSON body. None when it sends neither."""

    header = response.headers.get("Retry-After")
    if header:
        try:
            return float(header)
        except ValueError:
            pass  # HTTP-date form; fall through to the body hint
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    scopes = [body]
    if isinstance(body.get("error"), dict):
        scopes.append(body["error"])
    for scope in scopes:
        value = scope.get("retry_after")
        if isinstance(value, int | float) and not isinstance(value, bool):
            return float(value)
    return None


async def _post(
    endpoint: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: httpx.Timeout,
) -> dict[str, Any]:
    """Send the POST and map response statuses to typed exceptions.

    Returns the decoded JSON body on success; raises on every error path.
    """

    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            response = await client.post(endpoint, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError(f"LLM call timed out: {exc}") from exc
        except (httpx.NetworkError, httpx.RemoteProtocolError) as exc:
            raise LLMProviderError(f"LLM unreachable: {exc}") from exc

    if response.is_server_error:
        raise LLMProviderError(f"LLM returned {response.status_code}: {response.text[:200]}")
    if response.status_code == 429:
        raise LLMRateLimitError(
            f"LLM rate limited the request: {response.text[:200]}",
            _retry_after_seconds(response),
        )
    if response.is_client_error:
        raise LLMRequestError(
            f"LLM rejected request ({response.status_code}): {response.text[:200]}"
        )

    try:
        body = response.json()
    except ValueError as exc:
        raise LLMRequestError(f"LLM returned non-JSON body: {exc}") from exc
    if not isinstance(body, dict):
        raise LLMRequestError(f"LLM returned non-object JSON: {type(body).__name__}")
    return body
