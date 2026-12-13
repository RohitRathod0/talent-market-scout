"""Rule-based hiring outlook (a documented heuristic).

Postings show demand only; supply of candidates is not observable from them, so the outlook is
built from demand proxies: volume, freshness, employer count and pay spread.
"""

from __future__ import annotations

from scout.schemas import FactsSheet, OutlookLabel

SCARCE_N = 20  # with insufficient data and < 20 postings the role is niche/scarce
HOT_N = 100  # >= 100 postings ...
HOT_FRESH_SHARE = 0.5  # ... at least half posted in the last 14 days ...
HOT_PAY_RATIO = 1.8  # ... and P75/P25 >= 1.8 (employers paying premiums) -> hot market
COMPETITIVE_N = 60
COMPETITIVE_EMPLOYERS = 25


def rule_outlook(facts: FactsSheet, insufficient_data: bool) -> tuple[OutlookLabel, dict]:
    """Return (label, signals) where signals holds the inputs and the rule that fired."""
    d, c = facts.demand, facts.comp
    pay_ratio = (c.p75 / c.p25) if c.p25 and c.p75 else None
    signals: dict = {
        "n_relevant": d.n_relevant,
        "distinct_employers": d.distinct_employers,
        "fresh_share_14d": round(d.fresh_share_14d, 2),
        "pay_p75_p25_ratio": round(pay_ratio, 2) if pay_ratio else None,
        "insufficient_data": insufficient_data,
    }
    if insufficient_data and d.n_relevant < SCARCE_N:
        signals["rule"] = f"few postings even after broadening (< {SCARCE_N}): niche or scarce role"
        return "Hard to fill", signals
    if (
        d.n_relevant >= HOT_N
        and d.fresh_share_14d >= HOT_FRESH_SHARE
        and pay_ratio is not None
        and pay_ratio >= HOT_PAY_RATIO
    ):
        signals["rule"] = "high, fresh demand with wide premium pay spread"
        return "Hard to fill", signals
    if d.n_relevant >= COMPETITIVE_N and d.distinct_employers >= COMPETITIVE_EMPLOYERS:
        signals["rule"] = f">= {COMPETITIVE_N} postings from >= {COMPETITIVE_EMPLOYERS} employers competing"
        return "Competitive", signals
    signals["rule"] = "moderate demand from a limited set of employers"
    return "Favourable", signals
