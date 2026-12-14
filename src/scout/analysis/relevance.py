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


# People-management and leadership titles are a different role from the individual-contributor role
# being researched ("Senior Director, Full-stack Engineer" is not a full-stack engineer posting).
# Individual-contributor levels (lead, principal, staff, senior) are not in this list.
# "chief" is not here: "Chief Software Engineer" and "Chief Architect" are individual-contributor titles.
# The executive roles it would catch are covered by "cto" and "cio".
MANAGEMENT_WORDS = ("manager", "managers", "director", "head", "vp", "vice president", "coach", "cto", "cio")
_MANAGEMENT = re.compile(rf"\b({'|'.join(re.escape(w) for w in MANAGEMENT_WORDS)})\b")


def management_word(title: str | None) -> str | None:
    """The management word in a title ("Sr. Manager, Software Engineering" -> "manager"), else None."""
    m = _MANAGEMENT.search(_NON_WORD.sub(" ", (title or "").lower()))
    return m.group(1) if m else None


def management_requested(role_texts: list[str]) -> bool:
    """True if the researched role is itself a management role (e.g. "Engineering Manager")."""
    return any(management_word(t) for t in role_texts if t)
