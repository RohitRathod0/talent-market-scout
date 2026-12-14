"""Duplicate removal and title prefiltering for fetched postings."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from rapidfuzz import fuzz

from scout.analysis.employers import company_key, is_disclosed
from scout.schemas import Posting

# token_sort_ratio at which two titles at the same employer and location count as the same job.
# token_sort (not token_set): token_set scores 100 whenever one title's words are contained in the other's,
# which merged distinct jobs such as "SAP Senior Business Systems Analyst" / "Senior IT Business Analyst".
NEAR_DUP_TITLE_RATIO = 95
TITLE_PREFILTER_RATIO = 60  # permissive on purpose: the LLM relevance check does the fine filtering

_SEPARATORS = re.compile(r"[_\-/|]+")  # word separators in titles such as "IND_Analyst_Statistical"
_PUNCT = re.compile(r"[^\w\s]")
_SPACES = re.compile(r"\s+")
_EPOCH = datetime.min.replace(tzinfo=UTC)


def _norm(s: str | None) -> str:
    text = _SEPARATORS.sub(" ", (s or "").lower())
    return _SPACES.sub(" ", _PUNCT.sub(" ", text)).strip()


def _created(p: Posting) -> datetime:
    if p.created is None:
        return _EPOCH
    return p.created if p.created.tzinfo else p.created.replace(tzinfo=UTC)


def dedupe(postings: list[Posting]) -> tuple[list[Posting], int]:
    """Remove duplicates, keeping the newest copy. Returns (unique postings newest-first, n removed).

    1. same Adzuna id;
    2. same normalised (title, company, location);
    3. near-duplicates: same company AND same location AND title token_sort_ratio >= 95
    Companies are compared by ``company_key`` ("Oracle" == "Oracle Corporation"); location stays in the
    key because one employer often has several genuine openings with the same title in different cities.
       (catches reposts that differ only in punctuation, plurals or word order).
    """
    ordered = sorted(postings, key=_created, reverse=True)
    seen_ids: set[str] = set()
    seen_keys: set[tuple[str, str, str]] = set()
    by_employer: dict[tuple[str, str], list[str]] = {}
    kept: list[Posting] = []
    for p in ordered:
        if p.id in seen_ids:
            continue
        seen_ids.add(p.id)
        title, location = _norm(p.title), _norm(p.location)
        company = company_key(p.company) if is_disclosed(p.company) else ""
        key = (title, company, location)
        if key in seen_keys:
            continue
        if company:
            titles = by_employer.setdefault((company, location), [])
            if any(fuzz.token_sort_ratio(title, t) >= NEAR_DUP_TITLE_RATIO for t in titles):
                continue
            titles.append(title)
        seen_keys.add(key)
        kept.append(p)
    return kept, len(postings) - len(kept)


def _has_keyword(title: str, keyword: str) -> bool:
    kw = _norm(keyword)
    return bool(kw) and re.search(rf"\b{re.escape(kw)}\b", title) is not None


def title_prefilter(
    postings: list[Posting], title_variants: list[str], exclude_keywords: list[str]
) -> tuple[list[Posting], int]:
    """Keep postings whose title fuzzy-matches a variant (>= 60) and contains no excluded keyword."""
    variants = [_norm(v) for v in title_variants if _norm(v)]
    kept: list[Posting] = []
    for p in postings:
        title = _norm(p.title)
        if any(_has_keyword(title, k) for k in exclude_keywords):
            continue
        if variants and not any(fuzz.token_set_ratio(v, title) >= TITLE_PREFILTER_RATIO for v in variants):
            continue
        kept.append(p)
    return kept, len(postings) - len(kept)
