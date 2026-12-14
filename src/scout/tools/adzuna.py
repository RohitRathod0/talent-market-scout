"""Adzuna job-search client and the ``search_jobs`` LangChain tool.

Only the ``/search`` endpoint is used, for raw postings. Every statistic is computed in our own code.
``what_exclude`` is never sent: Adzuna matches it against the whole posting text, which silently drops
relevant postings that merely mention a word. Exclusions are applied to titles in our title prefilter.
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from langchain_core.tools import tool
from tenacity import RetryCallState, Retrying, retry_if_exception_type, stop_after_attempt

from scout import config
from scout.schemas import Posting

log = logging.getLogger(__name__)


class AdzunaError(Exception):
    """A non-retryable or exhausted Adzuna failure."""


class AdzunaAuthError(AdzunaError):
    """Missing or rejected Adzuna credentials (401/403)."""

    FIX = (
        "Adzuna rejected the credentials. Set ADZUNA_APP_ID and ADZUNA_APP_KEY in .env "
        "(free keys at https://developer.adzuna.com/)."
    )


class _Retryable(Exception):
    def __init__(self, msg: str, retry_after: float | None = None):
        super().__init__(msg)
        self.retry_after = retry_after


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _to_float(v: Any) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _to_dt(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


def clean_url(url: str) -> str:
    """Drop utm_* tracking parameters. Adzuna sets utm_source to our app_id, which must not be published."""
    if not url:
        return ""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.lower().startswith("utm_")]
    return urlunsplit(parts._replace(query=urlencode(query)))


def normalise(result: dict, query_title: str = "") -> Posting:
    """Map one Adzuna ``results[]`` item to a ``Posting``."""
    predicted = str(result.get("salary_is_predicted", "0")).strip().lower() in ("1", "true")
    return Posting(
        id=str(result.get("id", "")),
        title=(result.get("title") or "").strip(),
        company=((result.get("company") or {}).get("display_name") or None),
        location=((result.get("location") or {}).get("display_name") or None),
        created=_to_dt(result.get("created")),
        description=(result.get("description") or "").strip(),
        url=clean_url(result.get("redirect_url") or ""),
        salary_min=_to_float(result.get("salary_min")),
        salary_max=_to_float(result.get("salary_max")),
        salary_is_predicted=predicted,
        contract_time=result.get("contract_time"),
        contract_type=result.get("contract_type"),
        category=((result.get("category") or {}).get("label") or None),
        query_title=query_title,
    )


class _Throttle:
    """Process-wide request spacing: one lock and one last-request time shared by every client and thread."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.last_request_time = 0.0
        self.releases: deque[float] = deque(maxlen=100)  # recent release times, for logging and tests

    def wait(self, min_interval: float, sleep: Callable[[float], None]) -> None:
        # The lock is held while sleeping, so parallel callers queue up and leave min_interval apart.
        # perf_counter, not monotonic: on Windows monotonic ticks every 15.6 ms and under-waits.
        with self.lock:
            delay = min_interval - (time.perf_counter() - self.last_request_time)
            while delay > 0:  # sleep() may wake a little early; top up until the interval has passed
                sleep(delay)
                delay = min_interval - (time.perf_counter() - self.last_request_time)
            self.last_request_time = time.perf_counter()
            self.releases.append(self.last_request_time)


THROTTLE = _Throttle()


class AdzunaClient:
    """Thin client for ``GET /jobs/{country}/search/{page}`` with retries, throttle and disk cache."""

    def __init__(
        self,
        app_id: str,
        app_key: str,
        *,
        cache_enabled: bool = False,
        cache_dir: str | Path = ".cache/adzuna",
        timeout: float = config.HTTP_TIMEOUT_S,
        max_retries: int = config.HTTP_MAX_RETRIES,
        min_interval: float | None = None,
        sleep: Callable[[float], None] = time.sleep,
        transport: httpx.BaseTransport | None = None,
    ):
        self.app_id = app_id
        self.app_key = app_key
        self.cache_enabled = cache_enabled
        self.cache_dir = Path(cache_dir)
        self.max_retries = max_retries
        self.min_interval = config.MIN_REQUEST_INTERVAL_S if min_interval is None else min_interval
        self.sleep = sleep
        self._http = httpx.Client(timeout=timeout, transport=transport)
        self.calls_made = 0  # real HTTP calls (cache misses), for logging and tests

    # -------------------------------------------------------------- cache
    def _cache_path(self, url: str, params: dict) -> Path:
        public = {k: v for k, v in params.items() if k not in ("app_id", "app_key")}
        digest = hashlib.sha256(json.dumps([url, public], sort_keys=True).encode()).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def _cache_get(self, path: Path) -> dict | None:
        if not self.cache_enabled or not path.exists():
            return None
        if time.time() - path.stat().st_mtime > config.CACHE_TTL_S:
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _cache_put(self, path: Path, data: dict) -> None:
        """Write a response to the disk cache. On a read-only filesystem (e.g. some hosted deployments)
        caching is switched off for this client instead of failing the search."""
        if not self.cache_enabled:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data), encoding="utf-8")
        except OSError as e:
            log.warning("Adzuna disk cache disabled: cannot write %s (%s)", path.parent, e.__class__.__name__)
            self.cache_enabled = False

    # -------------------------------------------------------------- http
    def _throttle(self) -> None:
        THROTTLE.wait(self.min_interval, self.sleep)

    def _wait(self, rs: RetryCallState) -> float:
        exc = rs.outcome.exception() if rs.outcome else None
        if isinstance(exc, _Retryable) and exc.retry_after is not None:
            return min(exc.retry_after, 30.0)
        base = 2 ** (rs.attempt_number - 1)  # 1, 2, 4, 8 s
        return base + random.uniform(0, 0.5 * base)

    def _get_once(self, url: str, params: dict) -> dict:
        self._throttle()
        self.calls_made += 1
        try:
            resp = self._http.get(url, params=params)
        except httpx.TimeoutException as e:
            raise _Retryable(f"timeout: {e}") from e
        except httpx.TransportError as e:
            raise _Retryable(f"network error: {e}") from e
        if resp.status_code in (401, 403):
            raise AdzunaAuthError(f"HTTP {resp.status_code}. {AdzunaAuthError.FIX}")
        if resp.status_code == 429 or resp.status_code >= 500:
            raise _Retryable(f"HTTP {resp.status_code}", _parse_retry_after(resp.headers.get("Retry-After")))
        if resp.status_code >= 400:
            raise AdzunaError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        try:
            return resp.json()
        except ValueError as e:
            raise _Retryable("invalid JSON in response") from e

    def search(
        self,
        *,
        country: str,
        what: str,
        where: str = "",
        max_days_old: int = config.DEFAULT_MAX_DAYS_OLD,
        page: int = 1,
        results_per_page: int = config.ADZUNA_PAGE_SIZE,
    ) -> dict:
        """Return the raw JSON of one search page. Raises AdzunaAuthError / AdzunaError."""
        if not (self.app_id and self.app_key):
            raise AdzunaAuthError(f"Missing keys. {AdzunaAuthError.FIX}")
        url = f"{config.ADZUNA_BASE_URL}/{country.lower()}/search/{int(page)}"
        params: dict[str, Any] = {
            "app_id": self.app_id,
            "app_key": self.app_key,
            "what": what,
            "max_days_old": int(max_days_old),
            "results_per_page": int(results_per_page),
            "sort_by": "date",
            "content-type": "application/json",
        }
        if where:
            params["where"] = where

        cache_path = self._cache_path(url, params)
        cached = self._cache_get(cache_path)
        if cached is not None:
            log.debug("adzuna cache hit %s", cache_path.name)
            return cached

        retrying = Retrying(
            stop=stop_after_attempt(self.max_retries + 1),
            wait=self._wait,
            retry=retry_if_exception_type(_Retryable),
            sleep=self.sleep,
            reraise=True,
        )
        try:
            data = retrying(self._get_once, url, params)
        except _Retryable as e:
            raise AdzunaError(f"{e} after {self.max_retries} retries") from e
        self._cache_put(cache_path, data)
        return data


# ------------------------------------------------------------------ module-level client for the tool
_client: AdzunaClient | None = None
_client_lock = threading.Lock()


def get_client() -> AdzunaClient:
    """The one client per process. ToolNode runs parallel tool calls in threads, so creation is locked
    (double-checked) to stop two threads each building their own client."""
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                s = config.get_settings()
                _client = AdzunaClient(s.adzuna_app_id, s.adzuna_app_key, cache_enabled=s.adzuna_cache)
    return _client


def set_client(client: AdzunaClient | None) -> None:
    """Swap the client the tool uses (tests, Streamlit secrets)."""
    global _client
    with _client_lock:
        _client = client


def run_search(
    title: str, where: str, country_code: str, max_days_old: int = 30, page: int = 1
) -> tuple[str, list[dict]]:
    """Call Adzuna and return (compact summary, normalised posting dicts).

    Non-auth failures are returned as an ``ERROR: ...`` summary with an empty artifact, so the
    agent can try another variant. Auth errors raise: no retry or variant can fix them.
    """
    try:
        data = get_client().search(
            country=country_code,
            what=title,
            where=where,
            max_days_old=max_days_old,
            page=page,
        )
    except AdzunaAuthError:
        raise
    except AdzunaError as e:
        log.warning("adzuna search failed: %s", e)
        return f"ERROR: {e}", []
    except Exception as e:  # noqa: BLE001 - the agent must never crash on a tool error
        log.warning("adzuna search failed unexpectedly: %r", e)
        return f"ERROR: {type(e).__name__} after retries", []

    postings = [normalise(r, query_title=title).model_dump(mode="json") for r in data.get("results", [])]
    samples = "; ".join(p["title"] for p in postings[:5]) or "none"
    content = (
        f"title={title!r} where={where!r} page={page}: {data.get('count', 0)} total available, "
        f"{len(postings)} returned. Sample titles: {samples}"
    )
    return content, postings


@tool(response_format="content_and_artifact")
def search_jobs(
    title: str, where: str, country_code: str, max_days_old: int = 30, page: int = 1
) -> tuple[str, list[dict]]:
    """Search live job postings on Adzuna. Returns a short summary; full postings are attached as artifact.

    Args:
        title: Job title to search for, e.g. "data analyst".
        where: City or region, e.g. "Bangalore". Empty string searches the whole country.
        country_code: Two-letter lowercase Adzuna country code, e.g. "in", "us", "gb".
        max_days_old: Only postings created within this many days.
        page: Result page, starting at 1. Each page holds up to 50 postings.
    """
    return run_search(title, where, country_code, max_days_old, page)
