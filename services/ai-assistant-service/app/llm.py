"""Azure OpenAI wrapper (chat + embeddings) implementing G5 (04 section 7) and token logging (section 3).

The AzureOpenAI client is created lazily, so the service starts (and /health works) with placeholder
credentials. Tests inject a fake raw client via `set_llm(LLM(client=fake))`.
"""
from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import openai

from app.config import settings
from app.core import ApiError, correlation_id_var, log_error, log_info, log_warn

_RETRY_STATUS = {500, 502, 503, 504}
_REASONING_DEPLOYMENT_RE = re.compile(r"(?:^|[-_/])(?:gpt-?[56]|o[134](?:$|[-_.]))", re.I)
_AZURE_SUFFIX_RE = re.compile(r"/openai(?:/v\d+)?/?$", re.I)


def normalize_azure_endpoint(endpoint: str) -> str:
    """Strip any pasted `/openai` or `/openai/v1` suffix so AzureOpenAI builds valid deployment URLs."""
    return _AZURE_SUFFIX_RE.sub("", (endpoint or "").strip()).rstrip("/")


def is_reasoning_deployment(deployment: str) -> bool:
    """True for GPT-5/6 (e.g. gpt-6-luna) and o-series reasoning deployments."""
    return bool(_REASONING_DEPLOYMENT_RE.search(deployment or ""))


class LLMError(ApiError):
    """Exhausted retries / non-retryable Azure error -> 502 with an LLM_* code."""

    def __init__(self, code: str, message: str = "The AI model service is unavailable"):
        super().__init__(502, code, message)


class ContentFiltered(Exception):
    def __init__(self, usage: dict[str, int] | None = None):
        super().__init__("content_filter")
        self.usage = usage or zero_usage()


def zero_usage() -> dict[str, int]:
    return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


@dataclass
class ChatResult:
    content: str | None
    finish_reason: str | None
    usage: dict[str, int]
    tool_calls: list[dict[str, str]] = field(default_factory=list)   # [{"id","name","arguments"}]


def _retry_code(exc: Exception) -> str | None:
    if isinstance(exc, openai.RateLimitError):
        return "LLM_RATE_LIMITED"
    if isinstance(exc, openai.APITimeoutError):
        return "LLM_TIMEOUT"
    if isinstance(exc, openai.APIConnectionError):
        return "LLM_UNAVAILABLE"
    if isinstance(exc, openai.APIStatusError) and exc.status_code in _RETRY_STATUS:
        return "LLM_UNAVAILABLE"
    return None


def _retry_after(exc: Exception) -> float | None:
    resp = getattr(exc, "response", None)
    try:
        value = resp.headers.get("retry-after") if resp is not None else None
        return min(float(value), 30.0) if value is not None else None
    except (TypeError, ValueError):
        return None


def _is_content_filter(exc: openai.BadRequestError) -> bool:
    return exc.code == "content_filter"


def _bad_request_text(exc: openai.BadRequestError) -> str:
    parts = [str(getattr(exc, "message", "") or ""), str(exc)]
    body = getattr(exc, "body", None)
    if body is not None:
        parts.append(json.dumps(body, default=str) if isinstance(body, (dict, list)) else str(body))
    return " ".join(parts).lower()


def _filter_categories(result: Any) -> list[str]:
    """Category names only (e.g. hate, violence), never text."""
    if not isinstance(result, dict):
        return []
    return [k for k, v in result.items() if isinstance(v, dict) and v.get("filtered")]


class LLM:
    def __init__(self, client: Any = None):
        self._client = client
        self._caps: dict[str, dict[str, bool]] = {}

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = openai.AzureOpenAI(
                azure_endpoint=normalize_azure_endpoint(settings.azure_endpoint), api_key=settings.azure_api_key,
                api_version=settings.azure_api_version, timeout=settings.azure_timeout, max_retries=0)
        return self._client

    # ------------------------------------------------------------------ retry loop (G5)
    def _retrying(self, fn: Callable[[], Any], operation: str) -> Any:
        attempt = 0
        while True:
            try:
                return fn()
            except openai.OpenAIError as exc:
                code = _retry_code(exc)
                if code is None:
                    raise
                attempt += 1
                if attempt > settings.azure_max_retries:
                    log_error("llm_retries_exhausted", operation=operation, error_code=code, attempts=attempt)
                    raise LLMError(code) from exc
                delay = _retry_after(exc)
                if delay is None:
                    delay = settings.azure_retry_base * 2 ** (attempt - 1)
                    delay += random.uniform(0, 0.25 * delay)
                log_warn("llm_retry", operation=operation, attempt=attempt, delay_s=round(delay, 3),
                         reason=type(exc).__name__)
                time.sleep(delay)

    def _fatal(self, exc: Exception, operation: str) -> LLMError:
        log_error("llm_error", operation=operation, status=getattr(exc, "status_code", None),
                  error_code=getattr(exc, "code", None) or type(exc).__name__)
        return LLMError("LLM_UNAVAILABLE")

    def _headers(self) -> dict[str, str]:
        return {"x-ms-client-request-id": correlation_id_var.get()}

    def _chat_kwargs(self, deployment: str, messages: list[dict[str, Any]], *,
                     temperature: float, top_p: float, max_tokens: int,
                     json_mode: bool, tools: list | None, tool_choice: Any) -> tuple[dict[str, Any], dict[str, bool]]:
        reasoning = is_reasoning_deployment(deployment)
        caps = self._caps.setdefault(deployment, {
            "max_completion_tokens": reasoning,
            "reasoning_effort_none": reasoning,
            "reasoning_tried": reasoning,
            "drop_sampling": False,
            "drop_response_format": False,
        })
        kwargs: dict[str, Any] = {"model": deployment, "messages": messages}
        if not caps["drop_sampling"]:
            kwargs["temperature"] = temperature
            kwargs["top_p"] = top_p
        if caps["reasoning_effort_none"]:
            kwargs["reasoning_effort"] = "none"
        kwargs["max_completion_tokens" if caps["max_completion_tokens"] else "max_tokens"] = max_tokens
        if json_mode and not caps["drop_response_format"]:
            kwargs["response_format"] = {"type": "json_object"}
        if tools:
            kwargs["tools"] = tools
            if tool_choice is not None:
                kwargs["tool_choice"] = tool_choice
        return kwargs, caps

    # ------------------------------------------------------------------ chat
    def chat(self, messages: list[dict[str, Any]], *, temperature: float, top_p: float, max_tokens: int,
             json_mode: bool = False, tools: list | None = None, tool_choice: Any = None) -> ChatResult:
        kwargs, caps = self._chat_kwargs(
            settings.chat_deployment, messages, temperature=temperature, top_p=top_p,
            max_tokens=max_tokens, json_mode=json_mode, tools=tools, tool_choice=tool_choice)
        start = time.perf_counter()
        for _ in range(5):   # parameter fallbacks (max_tokens, reasoning_effort, sampling, response_format)
            try:
                resp = self._retrying(
                    lambda: self.client.chat.completions.create(**kwargs, extra_headers=self._headers()), "chat")
                break
            except openai.BadRequestError as exc:
                if _is_content_filter(exc):
                    inner = exc.body.get("innererror", {}) if isinstance(exc.body, dict) else {}
                    log_warn("content_filter", stage="prompt",
                             categories=_filter_categories(inner.get("content_filter_result")))
                    raise ContentFiltered() from exc
                msg = _bad_request_text(exc)
                if "max_tokens" in kwargs and "max_tokens" in msg:
                    kwargs["max_completion_tokens"] = kwargs.pop("max_tokens")
                    caps["max_completion_tokens"] = True
                    continue
                if "reasoning_effort" in kwargs and "reasoning_effort" in msg:
                    kwargs.pop("reasoning_effort")
                    caps["reasoning_effort_none"] = False
                    continue
                if "reasoning_effort" not in kwargs and not caps["reasoning_tried"] and (
                        "temperature" in msg or "top_p" in msg or "reasoning_effort" in msg):
                    caps["reasoning_tried"] = True
                    caps["reasoning_effort_none"] = True
                    kwargs["reasoning_effort"] = "none"
                    if "max_tokens" in kwargs:
                        kwargs["max_completion_tokens"] = kwargs.pop("max_tokens")
                        caps["max_completion_tokens"] = True
                    continue
                if ("temperature" in msg or "top_p" in msg) and ("temperature" in kwargs or "top_p" in kwargs):
                    kwargs.pop("temperature", None)
                    kwargs.pop("top_p", None)
                    caps["drop_sampling"] = True
                    continue
                if "response_format" in kwargs and ("response_format" in msg or ("json" in msg and "tools" in msg)):
                    kwargs.pop("response_format")
                    caps["drop_response_format"] = True
                    continue
                raise self._fatal(exc, "chat") from exc
            except openai.OpenAIError as exc:
                raise self._fatal(exc, "chat") from exc
        else:
            raise LLMError("LLM_UNAVAILABLE")
        u = resp.usage
        usage = {"prompt_tokens": int(getattr(u, "prompt_tokens", 0) or 0),
                 "completion_tokens": int(getattr(u, "completion_tokens", 0) or 0)}
        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
        log_info("llm_usage", operation="chat", deployment=settings.chat_deployment, **usage,
                 latency_ms=round((time.perf_counter() - start) * 1000))
        choice = resp.choices[0]
        if choice.finish_reason == "content_filter":
            extra = getattr(choice, "model_extra", None) or {}
            log_warn("content_filter", stage="completion",
                     categories=_filter_categories(extra.get("content_filter_results")))
            raise ContentFiltered(usage)
        msg = choice.message
        calls = [{"id": tc.id, "name": tc.function.name, "arguments": tc.function.arguments or ""}
                 for tc in (getattr(msg, "tool_calls", None) or [])]
        return ChatResult(content=msg.content, finish_reason=choice.finish_reason, usage=usage, tool_calls=calls)

    # ------------------------------------------------------------------ embeddings
    def embed(self, texts: list[str]) -> tuple[list[list[float]], int]:
        start = time.perf_counter()
        try:
            resp = self._retrying(lambda: self.client.embeddings.create(
                input=texts, model=settings.embedding_deployment, extra_headers=self._headers()), "embedding")
        except openai.BadRequestError as exc:
            if _is_content_filter(exc):
                log_warn("content_filter", stage="embedding", categories=[])
                raise ContentFiltered() from exc
            raise self._fatal(exc, "embedding") from exc
        except openai.OpenAIError as exc:
            raise self._fatal(exc, "embedding") from exc
        tokens = int(getattr(resp.usage, "prompt_tokens", 0) or 0)
        log_info("llm_usage", operation="embedding", deployment=settings.embedding_deployment,
                 prompt_tokens=tokens, completion_tokens=0, total_tokens=tokens,
                 latency_ms=round((time.perf_counter() - start) * 1000))
        return [list(d.embedding) for d in resp.data], tokens


_llm: LLM | None = None


def get_llm() -> LLM:
    global _llm
    if _llm is None:
        _llm = LLM()
    return _llm


def set_llm(llm: LLM | None) -> None:
    global _llm
    _llm = llm
