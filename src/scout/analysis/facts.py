"""Builds the FactsSheet: every number the brief may use, plus pre-formatted strings for the LLM."""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from scout import config
from scout.analysis.salary import compensation_facts
from scout.analysis.skills import count_skills
from scout.analysis.stats import demand_stats
from scout.schemas import FactsSheet, HiringRequest, PayPeriod, Posting, PostingExtraction

SYMBOLS = {"USD": "$", "GBP": "£", "EUR": "€", "INR": "₹", "CAD": "C$", "AUD": "A$", "SGD": "S$", "NZD": "NZ$"}
_PERIOD_SUFFIX = {"annual": "", "monthly": "/month", "hourly": "/hr"}


def pct(share: float) -> str:
    return f"{round(share * 100)}%"


def format_money(value: float, currency: str, period: PayPeriod = "annual") -> str:
    """₹8.5 LPA for annual INR, $85k for annual USD, $25/hr hourly, CHF 95k for codes without a symbol."""
    sym = SYMBOLS.get(currency)
    prefix = sym if sym else f"{currency} "
    if currency == "INR":
        if period == "annual":
            return f"₹{value / 1e5:.1f} LPA"
        return f"₹{value:,.0f}{_PERIOD_SUFFIX[period]}"
    if period == "hourly":
        return f"{prefix}{value:,.0f}/hr"
    if value >= 10_000:
        body = f"{value / 1000:,.0f}k"
    elif value >= 1_000:
        body = f"{value / 1000:.1f}k"
    else:
        body = f"{value:,.0f}"
    return f"{prefix}{body}{_PERIOD_SUFFIX[period]}"


def build_facts(
    postings: list[Posting],
    extractions: list[PostingExtraction],
    request: HiringRequest,
    *,
    country_code: str,
    n_fetched: int,
    duplicates_removed: int,
    max_days_old: int,
    now: datetime | None = None,
    relevant_ids: list[str] | None = None,
) -> tuple[FactsSheet, list[str]]:
    """Compute demand, compensation and skill facts over the relevant postings."""
    assumptions: list[str] = []
    ext_by_id = {e.posting_id: e for e in extractions}
    if relevant_ids is None:  # no merge decision available: fall back to the model's verdicts
        relevant = [p for p in postings if (e := ext_by_id.get(p.id)) is None or e.is_relevant]
    else:
        keep = set(relevant_ids)
        relevant = [p for p in postings if p.id in keep]
    # relevance was decided by merge_analysis (title match or model); mark the kept extractions relevant
    relevant_ext = [ext_by_id[p.id].model_copy(update={"is_relevant": True}) for p in relevant if p.id in ext_by_id]

    market_ccy = config.currency_for(country_code) or "USD"
    target_ccy = (request.currency or market_ccy).upper()
    if target_ccy not in config.FX_TO_USD:
        assumptions.append(f"Currency {target_ccy} is not supported; pay is shown in {market_ccy}.")
        target_ccy = market_ccy
    elif target_ccy != market_ccy:
        assumptions.append(
            f"Pay converted from {market_ccy} to {target_ccy} at static FX rates (see config.FX_TO_USD)."
        )

    demand = demand_stats(relevant, n_fetched, duplicates_removed, now=now)
    demand.seniority_mix = dict(Counter(e.seniority for e in relevant_ext))
    comp, comp_assumptions = compensation_facts(relevant, ext_by_id, market_ccy, target_ccy, request.pay_period,
                                                requested_seniority=request.seniority)
    assumptions += comp_assumptions
    skills = count_skills(relevant_ext)

    f: dict[str, str] = {
        "demand.n_relevant": str(demand.n_relevant),
        "demand.n_fetched": str(demand.n_fetched),
        "demand.duplicates_removed": str(demand.n_dupes_removed),
        "demand.window_days": f"{max_days_old} days",
        "demand.fresh_share_14d": pct(demand.fresh_share_14d),
        "demand.distinct_employers": str(demand.distinct_employers),
        "demand.top5_share": pct(demand.top5_share),
    }
    for bucket, key in (("<=7d", "le7d"), ("8-14d", "8_14d"), ("15-30d", "15_30d"), (">30d", "gt30d")):
        f[f"demand.recency.{key}"] = str(demand.recency.get(bucket, 0))
    for level, count in sorted(demand.seniority_mix.items(), key=lambda kv: -kv[1]):
        if level != "unknown" and demand.n_relevant:
            f[f"demand.seniority.{level}.share"] = pct(count / demand.n_relevant)
            f[f"demand.seniority.{level}.n"] = str(count)
    if demand.median_age_days is not None:
        f["demand.median_age_days"] = f"{round(demand.median_age_days)} days"
    for i, emp in enumerate(demand.top_employers[:5]):
        f[f"demand.top_employer.{i}"] = emp.name
        f[f"demand.top_employer.{i}.count"] = str(emp.count)

    f["comp.currency"] = comp.currency
    f["comp.period"] = comp.period
    f["comp.n_with_pay"] = str(comp.n_with_pay)
    f["comp.disclosure_share"] = pct(comp.disclosure_share)
    f["comp.n_predicted_excluded"] = str(comp.n_predicted_excluded)
    if comp.median is not None:
        f["comp.median"] = format_money(comp.median, comp.currency, comp.period)
        f["comp.p25"] = format_money(comp.p25, comp.currency, comp.period)
        f["comp.p75"] = format_money(comp.p75, comp.currency, comp.period)
        f["comp.band"] = f"{f['comp.p25']} to {f['comp.p75']}"
        f["comp.min"] = format_money(comp.min, comp.currency, comp.period)
        f["comp.max"] = format_money(comp.max, comp.currency, comp.period)
    for s in comp.by_seniority:
        k = f"comp.seniority.{s.level}"
        f[f"{k}.median"] = format_money(s.median, comp.currency, comp.period)
        f[f"{k}.band"] = (f"{format_money(s.p25, comp.currency, comp.period)} to "
                          f"{format_money(s.p75, comp.currency, comp.period)}")
        f[f"{k}.n"] = str(s.n_with_pay)
    if comp.band_p25 is not None:
        f["comp.rec_band"] = (f"{format_money(comp.band_p25, comp.currency, comp.period)} to "
                              f"{format_money(comp.band_p75, comp.currency, comp.period)}")
        if comp.band_level:
            f["comp.rec_band.level"] = comp.band_level

    f["skills.n_analysed"] = str(skills.n_analysed)
    for i, s in enumerate(skills.top_skills[:10]):
        f[f"skills.top.{i}"] = s.skill
        f[f"skills.top.{i}.count"] = str(s.count)
        f[f"skills.top.{i}.share"] = pct(s.share)
    for i, pair in enumerate(skills.top_pairs):
        f[f"skills.pair.{i}"] = f"{pair.a} and {pair.b}"
        f[f"skills.pair.{i}.count"] = str(pair.count)

    return FactsSheet(demand=demand, comp=comp, skills=skills, formatted=f), assumptions
