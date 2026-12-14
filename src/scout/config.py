"""Settings (read from .env) and every threshold the agent uses.

Each constant carries the reason for its value. The confidence thresholds (R18) live in
``scout.analysis.confidence`` next to the code that applies them, and are re-exported here.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings. Values come from the environment or a local ``.env`` file."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    adzuna_app_id: str = ""
    adzuna_app_key: str = ""
    primary_model: str = ""
    fallback_model: str = ""
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    google_api_key: str = ""
    groq_api_key: str = ""
    adzuna_cache: bool = True
    store_path: str = ".cache/store.sqlite"
    log_level: str = "INFO"
    # Optional: if set, the web UI asks for it before running (protects free-tier quotas on a public link).
    app_passcode: str = ""
    # Web UI: new runs allowed per browser session (each run spends model and Adzuna quota). 0 = no limit.
    app_max_runs: int = 3


PROVIDER_KEY_ENV = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY")


def export_provider_keys(settings: Settings) -> None:
    """Provider SDKs read their keys from the environment, not from Settings; export any found in .env."""
    for name in PROVIDER_KEY_ENV:
        value = getattr(settings, name.lower())
        if value and not os.environ.get(name):
            os.environ[name] = value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    s = Settings()
    export_provider_keys(s)
    return s


# ---------------------------------------------------------------- search & retry loop
# 30 postings is roughly where a median and a top-skills ranking stop jumping around between runs.
MIN_POSTINGS = 30
# The assessment caps broaden-and-retry at 2.
MAX_BROADEN_RETRIES = 2
# Two rounds of questions is enough to resolve real ambiguity; more would loop on vague answers.
MAX_CLARIFY_ROUNDS = 2
# The assessment asks for 1-3 clarifying questions.
MAX_QUESTIONS = 3
# 150 postings = 3 pages per title variant on Adzuna's free tier: enough signal, fast enough for a live demo.
DEFAULT_TARGET_POSTINGS = 150
# Hard cap so a single run stays inside free-tier rate limits.
MAX_TARGET_POSTINGS = 500
# 30 days reflects the current market; broaden widens to 60 then 90.
DEFAULT_MAX_DAYS_OLD = 30
BROADEN_MAX_DAYS_OLD = (60, 90)
# Adzuna's maximum results_per_page.
ADZUNA_PAGE_SIZE = 50
# Guard on the fetch agent loop so a confused model cannot burn the API quota.
MAX_TOOL_CALLS_PER_ATTEMPT = 12

# ---------------------------------------------------------------- analysis
# The spec requires batching above 200 postings. We batch smaller (40) so per-posting
# extraction output stays reliable; this is a superset of the spec.
ANALYSIS_BATCH_SIZE = 40
# Adzuna descriptions are snippets; 700 chars keeps the prompt small without losing skills.
DESC_CHAR_LIMIT = 700
# Below 5 pay samples a median/IQR is meaningless; we report "insufficient pay data".
MIN_SALARY_SAMPLES = 5
# Re-ask a batch once if the model covered fewer than 90% of its posting ids.
BATCH_COVERAGE_MIN = 0.9

# ---------------------------------------------------------------- HTTP
# Adzuna usually answers in < 2 s; 15 s tolerates slow pages without hanging the demo.
HTTP_TIMEOUT_S = 15
# Exponential backoff with jitter: about 1, 2, 4, 8 s.
HTTP_MAX_RETRIES = 4
# Client-side throttle that keeps us inside the free tier's rate limit.
MIN_REQUEST_INTERVAL_S = 1.0
# Disk cache lifetime for Adzuna responses.
CACHE_TTL_S = 24 * 3600
ADZUNA_BASE_URL = "https://api.adzuna.com/v1/api/jobs"

# ---------------------------------------------------------------- countries & currency
# Countries Adzuna's job search API covers, and the currency its postings use.
COUNTRY_CURRENCY: dict[str, str] = {
    "in": "INR",
    "us": "USD",
    "gb": "GBP",
    "ca": "CAD",
    "au": "AUD",
    "de": "EUR",
    "fr": "EUR",
    "es": "EUR",
    "it": "EUR",
    "nl": "EUR",
    "at": "EUR",
    "be": "EUR",
    "sg": "SGD",
    "nz": "NZD",
    "za": "ZAR",
    "br": "BRL",
    "mx": "MXN",
    "pl": "PLN",
    "ch": "CHF",
}
SUPPORTED_COUNTRIES = frozenset(COUNTRY_CURRENCY)

# Static FX rates: units of USD per 1 unit of currency. Rates as of 2026-12-01 (approximate).
# Used only when the user's preferred currency differs from the market currency;
# every conversion is recorded as an assumption in the brief.
FX_TO_USD: dict[str, float] = {
    "USD": 1.0,
    "INR": 0.0118,
    "GBP": 1.27,
    "EUR": 1.08,
    "CAD": 0.72,
    "AUD": 0.66,
    "SGD": 0.75,
    "NZD": 0.60,
    "ZAR": 0.055,
    "BRL": 0.18,
    "MXN": 0.055,
    "PLN": 0.25,
    "CHF": 1.13,
}

# Annualisation factors (40 h x 52 weeks; 5 days x 52 weeks).
HOURS_PER_YEAR = 2080
MONTHS_PER_YEAR = 12
DAYS_PER_YEAR = 260


def currency_for(country_code: str | None) -> str | None:
    return COUNTRY_CURRENCY.get((country_code or "").lower())


def convert_currency(amount: float, from_ccy: str, to_ccy: str) -> float:
    """Convert via the static USD table. Raises KeyError for an unknown currency."""
    if from_ccy == to_ccy:
        return amount
    return amount * FX_TO_USD[from_ccy] / FX_TO_USD[to_ccy]


# Names and common codes a model or user may give instead of Adzuna's two-letter code.
COUNTRY_ALIASES: dict[str, str] = {
    "usa": "us", "us": "us", "u s": "us", "u s a": "us", "united states": "us",
    "united states of america": "us", "america": "us",
    "uk": "gb", "gb": "gb", "gbr": "gb", "u k": "gb", "united kingdom": "gb", "great britain": "gb",
    "britain": "gb", "england": "gb", "scotland": "gb", "wales": "gb", "northern ireland": "gb",
    "in": "in", "ind": "in", "india": "in", "bharat": "in",
    "ca": "ca", "can": "ca", "canada": "ca",
    "au": "au", "aus": "au", "australia": "au",
    "de": "de", "deu": "de", "germany": "de", "deutschland": "de",
    "fr": "fr", "fra": "fr", "france": "fr",
    "es": "es", "esp": "es", "spain": "es", "espana": "es",
    "it": "it", "ita": "it", "italy": "it", "italia": "it",
    "nl": "nl", "nld": "nl", "netherlands": "nl", "the netherlands": "nl", "holland": "nl",
    "at": "at", "aut": "at", "austria": "at",
    "be": "be", "bel": "be", "belgium": "be",
    "sg": "sg", "sgp": "sg", "singapore": "sg",
    "nz": "nz", "nzl": "nz", "new zealand": "nz",
    "za": "za", "zaf": "za", "south africa": "za",
    "br": "br", "bra": "br", "brazil": "br", "brasil": "br",
    "mx": "mx", "mex": "mx", "mexico": "mx",
    "pl": "pl", "pol": "pl", "poland": "pl", "polska": "pl",
    "ch": "ch", "che": "ch", "switzerland": "ch",
}


def normalise_country(value: str | None) -> str | None:
    """'USA', 'United States', 'U.S.' -> 'us'; 'UK', 'England' -> 'gb'; 'India' -> 'in'.

    Unknown values are returned lower-cased and trimmed, so the unsupported-country guard still sees them.
    """
    if value is None:
        return None
    key = " ".join(re.sub(r"[^a-z]+", " ", value.lower()).split())
    if not key:
        return None
    return COUNTRY_ALIASES.get(key, key)
