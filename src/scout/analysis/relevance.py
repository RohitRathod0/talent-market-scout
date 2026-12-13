"""Deterministic relevance by title: a posting whose title is the role (ignoring seniority words and
punctuation) is relevant without asking the model. Only borderline titles rely on the model's judgement,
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


def title_match(title: str | None, variants: list[str]) -> bool:
    t = normalise_title(title)
    if not t:
        return False
    return any(
        fuzz.token_sort_ratio(t, v) >= TITLE_MATCH_RATIO for v in {normalise_title(x) for x in variants} if v
    )
