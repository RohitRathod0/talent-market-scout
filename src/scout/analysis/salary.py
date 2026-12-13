"""Pay normalisation: one currency, one period, outliers removed, then median and P25-P75."""

from __future__ import annotations

import statistics
from dataclasses import dataclass

from scout import config
from scout.schemas import CompFacts, PayPeriod, Posting, PostingExtraction

OUTLIER_LOW = 0.2  # drop points below 0.2x the median ...
OUTLIER_HIGH = 5.0  # ... or above 5x: almost always a period or unit mistake in the source

_PER_YEAR = {
    "annual": 1,
    "monthly": config.MONTHS_PER_YEAR,
    "daily": config.DAYS_PER_YEAR,
    "hourly": config.HOURS_PER_YEAR,
}


@dataclass
class PayPoint:
    posting_id: str
    value: float  # in target currency and target period
    source: str  # "adzuna" | "text"
    source_period: str
    converted_currency: bool


def detect_period(value: float, currency: str) -> str:
    """Guess the pay period from magnitude when the source doesn't say.

    INR: < 2,000 hourly; 2,000-3,00,000 monthly; else annual.
    Others: converted to USD, then < 200 hourly; 200-20k monthly; else annual.
    """
    if currency == "INR":
        if value < 2_000:
            return "hourly"
        if value <= 300_000:
            return "monthly"
        return "annual"
    usd = value * config.FX_TO_USD.get(currency, 1.0)
    if usd < 200:
        return "hourly"
    if usd <= 20_000:
        return "monthly"
    return "annual"


def _point(lo: float | None, hi: float | None) -> float | None:
    vals = [v for v in (lo, hi) if v is not None and v > 0]
    if not vals:
        return None
    return sum(vals) / len(vals)


def normalise_pay(
    posting: Posting,
    extraction: PostingExtraction | None,
    market_currency: str,
    target_currency: str,
    target_period: PayPeriod,
) -> tuple[PayPoint | None, str]:
    """Return (pay point or None, status). Status is "ok", "predicted", "none" or "unknown_currency".

    Source priority: Adzuna salary where not predicted, then pay stated in the text, else none.
    Adzuna's predicted salaries are excluded.
    """
    value: float | None = None
    period = "unknown"
    currency = market_currency
    source = ""
    if (posting.salary_min or posting.salary_max) and not posting.salary_is_predicted:
        value = _point(posting.salary_min, posting.salary_max)
        source = "adzuna"
    elif extraction is not None and extraction.pay_in_text is not None:
        pm = extraction.pay_in_text
        value = _point(pm.min, pm.max)
        period = pm.period
        currency = (pm.currency or market_currency).upper()
        source = "text"
    if value is None:
        return None, ("predicted" if posting.salary_is_predicted and posting.salary_min else "none")
    if currency not in config.FX_TO_USD:
        return None, "unknown_currency"
    if period not in _PER_YEAR:
        period = detect_period(value, currency)
    annual = value * _PER_YEAR[period]
    converted = currency != target_currency
    if converted:
        annual = config.convert_currency(annual, currency, target_currency)
    out = annual / _PER_YEAR[target_period]
    return PayPoint(posting.id, out, source, period, converted), "ok"


def compensation_facts(
    postings: list[Posting],
    extractions: dict[str, PostingExtraction],
    market_currency: str,
    target_currency: str,
    target_period: PayPeriod = "annual",
) -> tuple[CompFacts, list[str]]:
    """Compute compensation facts over the (already relevance-filtered) postings.

    Returns the facts and a list of assumptions to show in run notes.
    """
    points: list[PayPoint] = []
    n_predicted = 0
    n_unknown_ccy = 0
    for p in postings:
        pt, status = normalise_pay(p, extractions.get(p.id), market_currency, target_currency, target_period)
        if pt:
            points.append(pt)
        elif status == "predicted":
            n_predicted += 1
        elif status == "unknown_currency":
            n_unknown_ccy += 1

    n_outliers = 0
    if points:
        med = statistics.median(pt.value for pt in points)
        kept = [pt for pt in points if OUTLIER_LOW * med <= pt.value <= OUTLIER_HIGH * med]
        n_outliers = len(points) - len(kept)
        points = kept

    n = len(points)
    facts = CompFacts(
        currency=target_currency,
        period=target_period,
        n_with_pay=n,
        disclosure_share=(n / len(postings)) if postings else 0.0,
        n_predicted_excluded=n_predicted,
        n_outliers_removed=n_outliers,
        n_converted_hourly=sum(pt.source_period == "hourly" and target_period != "hourly" for pt in points),
        n_converted_monthly=sum(pt.source_period == "monthly" and target_period != "monthly" for pt in points),
        n_converted_daily=sum(pt.source_period == "daily" for pt in points),
        n_currency_converted=sum(pt.converted_currency for pt in points),
        sample_posting_ids=[pt.posting_id for pt in points[:5]],
    )
    if n >= config.MIN_SALARY_SAMPLES:
        values = sorted(pt.value for pt in points)
        q1, q2, q3 = statistics.quantiles(values, n=4, method="inclusive")
        facts.median, facts.p25, facts.p75 = q2, q1, q3
        facts.min, facts.max = values[0], values[-1]

    assumptions: list[str] = []
    if n_predicted:
        assumptions.append(
            f"{n_predicted} postings carried only Adzuna-predicted salaries; these were excluded from pay figures."
        )
    if facts.n_converted_hourly or facts.n_converted_monthly or facts.n_converted_daily:
        assumptions.append(
            f"Pay converted to {target_period}: hourly x {config.HOURS_PER_YEAR} h/yr, monthly x 12, "
            f"daily x {config.DAYS_PER_YEAR} days/yr; periods not stated were inferred from magnitude."
        )
    if facts.n_currency_converted:
        assumptions.append(
            f"{facts.n_currency_converted} pay values converted to {target_currency} at static FX rates."
        )
    if n_outliers:
        assumptions.append(f"{n_outliers} pay outliers outside 0.2x-5x the median were dropped.")
    if n_unknown_ccy:
        assumptions.append(f"{n_unknown_ccy} pay values in an unrecognised currency were ignored.")
    if n < config.MIN_SALARY_SAMPLES:
        assumptions.append(
            f"Fewer than {config.MIN_SALARY_SAMPLES} postings disclosed pay, so no median or band is reported."
        )
    return facts, assumptions
