"""Rejects prose that contains numbers not present in the facts sheet.

Tokens: optional currency prefix, a number, optional unit (%, k, L, LPA, lakh, Cr, M). Numbers glued to
letters (P25, S3, Python3) are names, not quantities, and are ignored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from scout.schemas import BriefDraft, FactsSheet

PCT_TOLERANCE = 1.0  # percentage points
MONEY_TOLERANCE = 0.02  # relative

_TOKEN = re.compile(
    r"(?<![\w.])"
    r"(?P<prefix>₹|\$|£|€|(?:[A-Z]{1,2}\$)|(?:Rs\.?|INR|USD|GBP|EUR|CAD|AUD|SGD|NZD|ZAR|BRL|MXN|PLN|CHF)\s?)?"
    r"(?P<num>\d[\d,]*(?:\.\d+)?)"
    r"(?:(?P<pct>\s?%)|\s?(?P<word>LPA|lakhs?|lacs?|crores?|Cr|million|mn)\b|(?P<unit>[kKLM])\b)?",
)
_MULT = {"k": 1e3, "K": 1e3, "L": 1e5, "lpa": 1e5, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5,
         "cr": 1e7, "crore": 1e7, "crores": 1e7, "M": 1e6, "million": 1e6, "mn": 1e6}


@dataclass(frozen=True)
class Num:
    kind: str  # "pct" | "money" | "plain"
    value: float
    text: str


def extract(text: str) -> list[Num]:
    out: list[Num] = []
    for m in _TOKEN.finditer(text or ""):
        raw = m.group("num").replace(",", "")
        try:
            v = float(raw)
        except ValueError:
            continue
        if m.group("pct"):
            out.append(Num("pct", v, m.group(0)))
            continue
        unit = m.group("word") or m.group("unit")
        if unit:
            mult = _MULT.get(unit) or _MULT.get(unit.lower(), 1.0)
            out.append(Num("money", v * mult, m.group(0)))
        elif m.group("prefix"):
            out.append(Num("money", v, m.group(0)))
        else:
            out.append(Num("plain", v, m.group(0)))
    return out


def allowed_numbers(facts: FactsSheet) -> list[Num]:
    allowed: list[Num] = []
    for value in facts.formatted.values():
        for n in extract(value):
            allowed.append(n)
            # the bare numeral is also fine ("8.5" from "₹8.5 LPA")
            num_only = re.search(r"\d[\d,]*(?:\.\d+)?", n.text)
            if num_only:
                allowed.append(Num("plain", float(num_only.group(0).replace(",", "")), num_only.group(0)))
    return allowed


def _close(a: float, b: float, rel: float) -> bool:
    return abs(a - b) <= rel * max(abs(a), abs(b), 1e-9)


def _matches(tok: Num, allowed: list[Num]) -> bool:
    for a in allowed:
        if tok.kind == "pct":
            if a.kind == "pct" and abs(tok.value - a.value) <= PCT_TOLERANCE:
                return True
        elif tok.kind == "money":
            if a.kind in ("money", "plain") and _close(tok.value, a.value, MONEY_TOLERANCE):
                return True
        else:  # plain
            if a.kind == "plain" and tok.value == a.value:
                return True
            if a.kind == "money" and _close(tok.value, a.value, MONEY_TOLERANCE):
                return True
    return False


def check(text: str, facts: FactsSheet) -> list[str]:
    """Return the numeric tokens in ``text`` that don't appear in ``facts.formatted``."""
    allowed = allowed_numbers(facts)
    return [tok.text.strip() for tok in extract(text) if not _matches(tok, allowed)]


def check_draft(draft: BriefDraft, facts: FactsSheet) -> dict[str, list[str]]:
    """Violations per field of a draft: {"summary": [...], "insights[2]": [...], ...}; empty when clean."""
    fields = {"summary": draft.summary, "outlook_reason": draft.outlook_reason}
    fields.update({f"insights[{i}]": ins.finding for i, ins in enumerate(draft.insights)})
    out = {}
    for name, text in fields.items():
        bad = check(text, facts)
        if bad:
            out[name] = bad
    return out
