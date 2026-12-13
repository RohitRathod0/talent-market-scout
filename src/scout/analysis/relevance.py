"""Deterministic relevance by title: a posting whose title is the role (ignoring seniority words and
punctuation), or contains a plan variant as a whole phrase, is relevant without asking the model. Only borderline titles rely on the model's judgement,
which varies between runs."""

from __future__ import annotations

import re

from rapidfuzz import fuzz

TITLE_MATCH_RATIO = 90  # token_sort_ratio on normalised titles at which a title IS the role
SENIORITY_WORDS = ("senior", "sr", "junior", "jr", "lead", "principal", "associate", "i", "ii", "iii")
_SENIORITY = re.compile(rf"\b({'|'.join(SENIORITY_WORDS)})\b")
_NON_WORD = re.compile(r"[^a-z0-9\s]|_")


def normalise_title(title: str | None) -> str:
    """'Sr. Data Analyst II' -> 'data analyst': lowercase, punctuation removed, seniority words removed."""
    text = _NON_WORD.sub(" ", (title or "").lower())
    text = _SENIORITY.sub(" ", text)
    return " ".join(text.split())


def contains_phrase(title: str, variant: str) -> bool:
    """Whole-word phrase containment on normalised text: 'ai data analyst' contains 'data analyst',
    'data analytics engineer' does not."""
    return re.search(rf"(?<!\S){re.escape(variant)}(?!\S)", title) is not None


def title_match(title: str | None, variants: list[str]) -> bool:
    """Auto-relevant if the normalised title contains a normalised variant as a whole phrase, or is close
    to one (token_sort_ratio >= TITLE_MATCH_RATIO)."""
    t = normalise_title(title)
    if not t:
        return False
    return any(
        contains_phrase(t, v) or fuzz.token_sort_ratio(t, v) >= TITLE_MATCH_RATIO
        for v in {normalise_title(x) for x in variants}
        if v
    )
