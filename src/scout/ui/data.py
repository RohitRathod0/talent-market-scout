"""Pure helpers that reshape existing run state for the results dashboard.

Nothing here computes a new statistic: values come from ``facts`` (computed in code by
``compute_facts``), from ``brief.run_notes``, or are copied from the postings as fetched.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from scout import config
from scout.analysis.employers import clean_company
from scout.analysis.facts import format_money
from scout.schemas import FactsSheet, MarketBrief, Posting

RECENCY_ORDER = ("<=7d", "8-14d", "15-30d", ">30d")
RECENCY_LABELS = {"<=7d": "0–7 days", "8-14d": "8–14 days", "15-30d": "15–30 days", ">30d": "over 30 days"}
PLAN_FIELDS = ("title_variants", "where", "country_code", "max_days_old", "target_postings", "exclude_keywords")
PLAN_LABELS = {"title_variants": "Title variants", "where": "Location", "country_code": "Country",
               "max_days_old": "Max days old", "target_postings": "Target postings",
               "exclude_keywords": "Exclude keywords"}
NO_PAY = "insufficient data"
DECIDED_BY = {"title_match": "title rule", "title_rule": "title rule (management title)", "llm": "model"}


@dataclass(frozen=True)
class Metric:
    label: str
    value: str
    help: str


def metric_items(facts: FactsSheet, brief: MarketBrief) -> list[Metric]:
    """Headline numbers, all taken from the facts sheet or run notes."""
    f, d, c = facts.formatted, facts.demand, facts.comp
    period = c.period
    return [
        Metric("Postings analysed", str(brief.run_notes.postings_analysed),
               "Postings read by the model after duplicates and off-target titles were removed."),
        Metric("Relevant postings", f.get("demand.n_relevant", str(d.n_relevant)),
               "Postings that are this role (by title rule or model judgement); all numbers use these."),
        Metric("Companies hiring", f.get("demand.distinct_employers", str(d.distinct_employers)),
               "Distinct employers among the relevant postings."),
        Metric("Posted in last 14 days", f.get("demand.fresh_share_14d", "—"),
               "Share of relevant postings that are at most 14 days old."),
        Metric(f"Median pay ({period})", f.get("comp.median", NO_PAY),
               f"Median of {c.n_with_pay} postings that disclose pay; Adzuna estimates excluded."),
        Metric(f"Middle 50% pay ({period})", f.get("comp.band", NO_PAY),
               "P25 to P75 of disclosed pay."),
        Metric("Pay disclosed", f.get("comp.disclosure_share", "—"),
               "Share of relevant postings that state pay."),
        Metric("Median posting age", f.get("demand.median_age_days", "—"),
               "Half the relevant postings are newer than this."),
    ]


def provenance_caption(brief: MarketBrief, facts: FactsSheet) -> str:
    when = brief.generated_at.strftime("%d %b %Y, %H:%M %Z").strip()
    return f"Computed from {facts.demand.n_relevant} relevant postings · brief generated at {when}"


def pay_range_rows(facts: FactsSheet) -> list[dict]:
    """min / P25 / median / P75 / max from facts.comp, or [] when pay data is insufficient."""
    c = facts.comp
    if c.median is None:
        return []
    points = (("Min", c.min), ("P25", c.p25), ("Median", c.median), ("P75", c.p75), ("Max", c.max))
    return [{"stat": k, "value": v, "label": format_money(v, c.currency, c.period)} for k, v in points if v is not None]


def pay_caption(facts: FactsSheet) -> str:
    c, f = facts.comp, facts.formatted
    return (f"Pay disclosed by {f.get('comp.disclosure_share', '—')} of relevant postings "
            f"({c.n_with_pay} postings) · {c.n_predicted_excluded} Adzuna estimates excluded · "
            f"{c.n_outliers_removed} outliers removed · {c.currency}, {c.period}")


def seniority_pay_rows(facts: FactsSheet) -> list[dict]:
    """Per-level pay from facts.comp.by_seniority, using the facts sheet's formatted strings."""
    f = facts.formatted
    return [{"Level": s.level, "Postings with pay": s.n_with_pay,
             "Median": f[f"comp.seniority.{s.level}.median"], "P25 to P75": f[f"comp.seniority.{s.level}.band"]}
            for s in facts.comp.by_seniority]


def employer_rows(facts: FactsSheet) -> list[dict]:
    return [{"employer": e.name, "postings": e.count} for e in facts.demand.top_employers]


def skill_rows(facts: FactsSheet) -> list[dict]:
    return [{"skill": s.skill, "share": s.share, "postings": s.count} for s in facts.skills.top_skills]


def recency_rows(facts: FactsSheet) -> list[dict]:
    r = facts.demand.recency
    return [{"age": RECENCY_LABELS[b], "postings": int(r.get(b, 0)), "order": i} for i, b in enumerate(RECENCY_ORDER)]


def _raw_salary(p: Posting, currency: str) -> str:
    if not (p.salary_min or p.salary_max):
        return ""
    lo, hi = p.salary_min or p.salary_max, p.salary_max or p.salary_min
    text = f"{currency} {lo:,.0f}" if lo == hi else f"{currency} {lo:,.0f}–{hi:,.0f}"
    return f"{text} (estimate, excluded)" if p.salary_is_predicted else text


def posting_rows(state: Mapping[str, Any]) -> list[dict]:
    """Every analysed posting with raw Adzuna salary, relevance and extracted skills."""
    plan = state.get("plan")
    currency = (config.currency_for(plan.country_code) if plan else None) or ""
    relevant = set(state.get("relevant_ids") or [])
    source = state.get("relevance_source") or {}
    ext = {e.posting_id: e for e in state.get("batch_results") or []}
    rows = []
    for p in state.get("postings") or []:
        e = ext.get(p.id)
        rows.append({
            "Title": p.title,
            "Company": p.company or "",
            "Employer": clean_company(p.company),
            "Location": p.location or "",
            "Posted": p.created.date().isoformat() if p.created else "",
            "Salary (Adzuna, raw)": _raw_salary(p, currency),
            "Relevant": p.id in relevant,
            "Decided by": DECIDED_BY.get(source.get(p.id, ""), ""),
            "Skills": ", ".join(e.skills) if e else "",
            "Link": p.url,
        })
    return rows


def filter_rows(rows: Iterable[dict], text: str, relevant_only: bool) -> list[dict]:
    needle = (text or "").strip().lower()
    out = []
    for r in rows:
        if relevant_only and not r["Relevant"]:
            continue
        hay = " ".join(str(r[k]) for k in ("Title", "Company", "Employer", "Location", "Skills")).lower()
        if needle and needle not in hay:
            continue
        out.append(r)
    return out


def _show(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(map(str, value)) or "—"
    return "—" if value in (None, "") else str(value)


def plan_rows(plan: Mapping[str, Any]) -> list[dict]:
    return [{"Field": PLAN_LABELS[k], "Value": _show(plan.get(k))} for k in PLAN_FIELDS]


def plan_diff(original: Mapping[str, Any] | None, final: Mapping[str, Any]) -> list[dict]:
    """Fields the user changed at the plan-review pause: [{'Field', 'Original', 'Edited'}]."""
    if not original:
        return []
    return [{"Field": PLAN_LABELS[k], "Original": _show(original.get(k)), "Edited": _show(final.get(k))}
            for k in PLAN_FIELDS if original.get(k) != final.get(k)]


def query_rows(messages: Iterable[Any]) -> list[dict]:
    """Every search_jobs call the fetch agent made, with its raw arguments."""
    rows = []
    for m in messages or []:
        for call in getattr(m, "tool_calls", None) or []:
            row = {"tool": call.get("name", "")}
            row.update({k: _show(v) for k, v in (call.get("args") or {}).items()})
            rows.append(row)
    return rows


def attempt_rows(brief: MarketBrief) -> list[dict]:
    return [{"Attempt": a.get("attempt", 0) + 1, "Plan": a.get("plan_summary", ""),
             "Tool calls": a.get("tool_calls", 0), "Fetched": a.get("fetched", 0),
             "New unique": a.get("new_unique", 0), "Title filter dropped": a.get("title_filter_dropped", 0)}
            for a in brief.run_notes.search_attempts]
