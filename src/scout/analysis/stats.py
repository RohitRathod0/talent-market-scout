"""Demand statistics: counts, recency and top employers."""

from __future__ import annotations

import re
import statistics
from collections import Counter
from datetime import UTC, datetime

from scout.schemas import DemandFacts, EmployerCount, Posting

UNDISCLOSED = "Undisclosed"
TOP_EMPLOYERS = 10
RECENCY_BUCKETS = ("<=7d", "8-14d", "15-30d", ">30d", "unknown")

_SUFFIX = re.compile(
    r"[,.]?\s*\b(pvt|private|ltd|limited|inc|incorporated|llc|llp|corp|corporation|co|plc|gmbh|pte)\b\.?",
    re.IGNORECASE,
)


def clean_company(name: str | None) -> str:
    """Display name with legal suffixes removed; "Undisclosed" for blanks."""
    if not name or not name.strip():
        return UNDISCLOSED
    cleaned = _SUFFIX.sub("", name).strip(" ,.-")
    return re.sub(r"\s+", " ", cleaned) or name.strip()


def company_key(name: str | None) -> str:
    return clean_company(name).casefold()


def _age_days(created: datetime | None, now: datetime) -> float | None:
    if created is None:
        return None
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return max(0.0, (now - created).total_seconds() / 86400)


def _bucket(age: float | None) -> str:
    if age is None:
        return "unknown"
    if age <= 7:
        return "<=7d"
    if age <= 14:
        return "8-14d"
    if age <= 30:
        return "15-30d"
    return ">30d"


def demand_stats(
    relevant: list[Posting], n_fetched: int, duplicates_removed: int, now: datetime | None = None
) -> DemandFacts:
    """Demand facts over relevant postings (after dedupe, prefilter and the LLM relevance check)."""
    now = now or datetime.now(UTC)
    ages = [_age_days(p.created, now) for p in relevant]
    recency = dict.fromkeys(RECENCY_BUCKETS, 0)
    for a in ages:
        recency[_bucket(a)] += 1
    dated = [a for a in ages if a is not None]

    keys: Counter[str] = Counter()
    display: dict[str, str] = {}
    for p in relevant:
        k = company_key(p.company)
        if k == UNDISCLOSED.casefold():
            continue
        keys[k] += 1
        display.setdefault(k, clean_company(p.company))
    top = sorted(keys.items(), key=lambda kv: (-kv[1], kv[0]))
    n = len(relevant)
    return DemandFacts(
        n_fetched=n_fetched,
        n_dupes_removed=duplicates_removed,
        n_relevant=n,
        recency=recency,
        fresh_share_14d=((recency["<=7d"] + recency["8-14d"]) / len(dated)) if dated else 0.0,
        median_age_days=statistics.median(dated) if dated else None,
        distinct_employers=len(keys),
        top_employers=[EmployerCount(name=display[k], count=c) for k, c in top[:TOP_EMPLOYERS]],
        top5_share=(sum(c for _, c in top[:5]) / n) if n else 0.0,
        sample_posting_ids=[p.id for p in relevant[:5]],
    )
