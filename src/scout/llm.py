"""Model factory and reliable structured calls: retry on the primary, then fall back to a second model."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from functools import lru_cache
from typing import Any, TypeVar

from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel

from scout.config import get_settings

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

RETRY_ATTEMPTS = 3
# Exponential backoff between retries (rate limits). Tests turn it off to run instantly.
RETRY_WAIT = True


class LLMConfigError(RuntimeError):
    """No model configured."""


class LLMStructuredOutputError(RuntimeError):
    """Primary (with retries) and fallback both failed to return valid structured output."""


def _default_factory(spec: str) -> Any:
    from langchain.chat_models import init_chat_model

    return init_chat_model(spec, temperature=0)


_factory: Callable[[str], Any] = _default_factory


def set_model_factory(factory: Callable[[str], Any] | None) -> None:
    """Swap how chat models are created (tests inject fakes). ``None`` restores the default."""
    global _factory
    _factory = factory or _default_factory
    get_model.cache_clear()


@lru_cache(maxsize=8)
def get_model(spec: str) -> Any:
    return _factory(spec)


def model_specs() -> tuple[str, str]:
    s = get_settings()
    if not s.primary_model:
        raise LLMConfigError("PRIMARY_MODEL is not set. Put e.g. PRIMARY_MODEL=anthropic:<model> in .env")
    return s.primary_model, s.fallback_model


def model_label() -> str:
    try:
        primary, fallback = model_specs()
    except LLMConfigError:
        return "unconfigured"
    return f"{primary} (fallback: {fallback})" if fallback else primary


def _tag(name: str) -> Runnable:
    return RunnableLambda(lambda out: (name, out))


def structured_call(schema: type[T], messages: Sequence[Any], *, purpose: str) -> T:
    """Return a validated ``schema`` instance from the primary model, retrying, then the fallback.

    Raises ``LLMStructuredOutputError`` if every attempt fails, so callers can degrade gracefully.
    """
    start = time.perf_counter()
    try:
        primary_spec, fallback_spec = model_specs()
        primary = (
            get_model(primary_spec).with_structured_output(schema) | _tag(primary_spec)
        ).with_retry(stop_after_attempt=RETRY_ATTEMPTS, wait_exponential_jitter=RETRY_WAIT)
        chain = primary
        if fallback_spec:
            fallback = get_model(fallback_spec).with_structured_output(schema) | _tag(fallback_spec)
            chain = primary.with_fallbacks([fallback])
        who, result = chain.invoke(list(messages))
        if isinstance(result, dict):
            result = schema.model_validate(result)
        if not isinstance(result, schema):
            raise TypeError(f"expected {schema.__name__}, got {type(result).__name__}")
    except Exception as e:  # noqa: BLE001 - one error type for callers to degrade on
        log.warning("structured_call %s failed after %.1fs: %r", purpose, time.perf_counter() - start, e)
        raise LLMStructuredOutputError(f"{purpose}: {type(e).__name__}: {e}") from e
    log.info("structured_call %s answered by %s in %.1fs", purpose, who, time.perf_counter() - start)
    return result


def tool_model(tools: Sequence[Any]) -> Runnable:
    """Primary model with tools bound (and retries), falling back to the fallback model with the same tools."""
    primary_spec, fallback_spec = model_specs()
    primary = get_model(primary_spec).bind_tools(list(tools)).with_retry(
        stop_after_attempt=RETRY_ATTEMPTS, wait_exponential_jitter=RETRY_WAIT
    )
    if fallback_spec:
        return primary.with_fallbacks([get_model(fallback_spec).bind_tools(list(tools))])
    return primary
