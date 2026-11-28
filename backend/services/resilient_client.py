"""
Resilient Groq client: timeouts, bounded retries, model fallback, JSON repair.

Design goals
------------
* Never hang a request: every call carries an explicit timeout.
* Never retry deterministically-failing errors (auth, 404, bad JSON).
* Degrade to a cheaper model before failing the turn.
* Surface actionable errors (auth vs rate limit vs transient) to callers.
"""

import hashlib
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional

from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_random_exponential,
)

from core.cache import TTLCache
from core.config import settings

logger = logging.getLogger(__name__)

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


class RetryableLLMError(Exception):
    """Transient failure (rate limit, 5xx, timeout) - safe to retry."""


class NonRetryableLLMError(Exception):
    """Deterministic failure (auth, model not found, invalid payload)."""


_AUTH_MARKERS = ("authentication", "unauthorized", "401", "invalid api key", "permissiondenied")
_NOT_FOUND_MARKERS = ("404", "model_not_found", "does not exist", "not found")
_RATE_MARKERS = ("rate limit", "ratelimit", "429", "tokens per minute", "tpd", "rpm")
_TRANSIENT_MARKERS = ("timeout", "timed out", "connection", "502", "503", "504", "500", "overloaded", "unavailable")


def should_retry(exception: BaseException) -> bool:
    """Tenacity predicate: only retry errors that are plausibly transient."""
    if isinstance(exception, RetryableLLMError):
        return True
    if isinstance(exception, NonRetryableLLMError):
        return False

    err = str(exception).lower()
    if any(m in err for m in _AUTH_MARKERS + _NOT_FOUND_MARKERS):
        return False
    return any(m in err for m in _RATE_MARKERS + _TRANSIENT_MARKERS)


def _clean_json(raw: str) -> str:
    """Strip markdown fences and isolate the outermost JSON object."""
    cleaned = _FENCE_RE.sub("", raw.strip())
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    return cleaned.strip()


class ResilientLLMClient:
    """Thin, resilient wrapper around the Groq chat completions API."""

    def __init__(self, api_key: Optional[str] = None, enable_cache: bool = True):
        self.api_key = api_key or settings.GROQ_API_KEY or os.environ.get("GROQ_API_KEY")
        self.client = None
        self.timeout = settings.GROQ_TIMEOUT_SECONDS
        # Identical (prompt, model) pairs are common for question generation and
        # report synthesis retries; a short TTL cache avoids paying twice.
        self._cache: Optional[TTLCache[str, Dict[str, Any]]] = (
            TTLCache(max_size=512, default_ttl=600.0) if enable_cache else None
        )

        if self.api_key:
            try:
                from groq import Groq

                self.client = Groq(
                    api_key=self.api_key,
                    timeout=self.timeout,
                    max_retries=settings.GROQ_MAX_RETRIES,
                )
            except ImportError:  # pragma: no cover - dependency is required
                logger.warning("groq package is not installed; LLM calls will fail fast.")
            except Exception as exc:  # pragma: no cover
                logger.error("Failed to initialize Groq client: %s", exc)

    # ------------------------------------------------------------------
    # Internal execution
    # ------------------------------------------------------------------
    @retry(
        retry=retry_if_exception(should_retry),
        wait=wait_random_exponential(multiplier=0.8, max=12),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    def _execute_chat_completion(
        self,
        messages: List[Dict[str, str]],
        model: str,
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
    ) -> str:
        if not self.client:
            raise NonRetryableLLMError("Groq client not initialized (missing GROQ_API_KEY).")

        started = time.perf_counter()
        try:
            response = self.client.chat.completions.create(
                model=model,
                messages=messages,
                response_format={"type": "json_object"},
                temperature=temperature,
                **({"max_tokens": max_tokens} if max_tokens else {}),
            )
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.debug("LLM call model=%s ok in %.0f ms", model, elapsed_ms)
            return response.choices[0].message.content or "{}"
        except Exception as exc:
            err = str(exc).lower()
            if any(m in err for m in _AUTH_MARKERS):
                raise NonRetryableLLMError("Groq API authentication failed.") from exc
            if any(m in err for m in _NOT_FOUND_MARKERS):
                raise NonRetryableLLMError(f"Groq model {model} not found or inaccessible.") from exc
            if any(m in err for m in _RATE_MARKERS):
                raise RetryableLLMError(f"Groq rate limit hit for {model}.") from exc
            if should_retry(exc):
                raise RetryableLLMError(str(exc)) from exc
            raise NonRetryableLLMError(str(exc)) from exc

    def _cache_key(self, messages: List[Dict[str, str]], model: str, temperature: float) -> str:
        blob = json.dumps({"m": messages, "model": model, "t": temperature}, sort_keys=True)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def get_json_completion(
        self,
        messages: List[Dict[str, str]],
        primary_model: Optional[str] = None,
        fallback_model: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Execute a chat completion and return parsed JSON, with fallback."""
        p_model = primary_model or settings.GROQ_MODEL or os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
        f_model = fallback_model or settings.GROQ_FALLBACK_MODEL or os.environ.get(
            "GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b"
        )
        if p_model == f_model:
            f_model = "openai/gpt-oss-20b" if p_model != "openai/gpt-oss-20b" else "llama-3.3-70b-versatile"

        cache_key = self._cache_key(messages, p_model, temperature)
        if self._cache is not None:
            cached = self._cache.get(cache_key)
            if cached is not None:
                logger.debug("LLM cache hit (model=%s)", p_model)
                return cached

        last_error: Optional[BaseException] = None
        for model in (p_model, f_model):
            try:
                raw = self._execute_chat_completion(
                    messages=messages,
                    model=model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                parsed = json.loads(_clean_json(raw))
                if not isinstance(parsed, dict):
                    raise NonRetryableLLMError("LLM returned a non-object JSON payload.")
                if self._cache is not None:
                    self._cache.set(cache_key, parsed)
                return parsed
            except NonRetryableLLMError as exc:
                # Auth/model errors apply to every model; only a *model-specific*
                # 404 is worth trying on the fallback.
                last_error = exc
                if any(m in str(exc).lower() for m in _AUTH_MARKERS):
                    raise
                logger.warning("Model %s failed (%s); trying %s.", model, exc, f_model)
            except json.JSONDecodeError as exc:
                last_error = exc
                logger.warning("Model %s returned invalid JSON; trying fallback.", model)
            except Exception as exc:
                last_error = exc
                logger.warning("Model %s failed after retries (%s); trying fallback.", model, exc)

        raise NonRetryableLLMError(f"All LLM models failed. Last error: {last_error}")
