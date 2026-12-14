"""Deterministic confidence labels for insights (R14, R18).

Thresholds and why:
- About 30 samples gives a stable median (the sampling error of a median shrinks quickly up to ~30).
- An IQR/median spread above 0.6 means the role is heterogeneous (mixed levels or roles), so pay
  evidence is "mixed" even with many samples.
- Fewer than 15 postings is directional only.
"""

from __future__ import annotations

from scout.schemas import ConfidenceLabel, FactsSheet

DEMAND_HIGH_N = 50
DEMAND_MEDIUM_N = 15
COMP_HIGH_N = 30
COMP_MAX_SPREAD = 0.6
COMP_MEDIUM_N = 10
SKILLS_HIGH_N = 40
SKILLS_HIGH_SUPPORT = 15
SKILLS_MEDIUM_N = 15
SKILLS_MEDIUM_SUPPORT = 5

_DOWN: dict[str, ConfidenceLabel] = {"High": "Medium", "Medium": "Low", "Low": "Low"}


def skill_index(fact_key: str) -> int | None:
    """'skills.top.3' or 'skills.top.3.count' -> 3."""
    parts = fact_key.split(".")
    if len(parts) >= 3 and parts[0] == "skills" and parts[1] == "top" and parts[2].isdigit():
        return int(parts[2])
    return None


def pair_index(fact_key: str) -> int | None:
    """'skills.pair.1' or 'skills.pair.1.count' -> 1."""
    parts = fact_key.split(".")
    if len(parts) >= 3 and parts[0] == "skills" and parts[1] == "pair" and parts[2].isdigit():
        return int(parts[2])
    return None


def seniority_level(fact_key: str) -> str | None:
    """'comp.seniority.senior.median' -> 'senior'."""
    parts = fact_key.split(".")
    if len(parts) >= 3 and parts[0] == "comp" and parts[1] == "seniority":
        return parts[2]
    return None


def evidence_ids(dimension: str, facts: FactsSheet, fact_key: str) -> list[str]:
    if dimension == "compensation":
        return facts.comp.sample_posting_ids[:5]
    if dimension == "skills":
        i = skill_index(fact_key)
        if i is not None and i < len(facts.skills.top_skills):
            return facts.skills.top_skills[i].sample_posting_ids[:5]
        return facts.skills.top_skills[0].sample_posting_ids[:5] if facts.skills.top_skills else []
    return facts.demand.sample_posting_ids[:5]


def confidence(
    dimension: str, facts: FactsSheet, fact_key: str, insufficient_data: bool = False
) -> tuple[ConfidenceLabel, str, int]:
    """Return (label, reason, supporting_postings) for one insight."""
    label: ConfidenceLabel
    if dimension == "demand":
        n = facts.demand.n_relevant
        if n >= DEMAND_HIGH_N:
            label, reason = "High", f"{n} relevant postings (>= {DEMAND_HIGH_N})"
        elif n >= DEMAND_MEDIUM_N:
            label, reason = "Medium", f"{n} relevant postings ({DEMAND_MEDIUM_N}-{DEMAND_HIGH_N - 1})"
        else:
            label, reason = "Low", f"only {n} relevant postings (< {DEMAND_MEDIUM_N}); directional"
    elif dimension == "compensation":
        c = facts.comp
        n = c.n_with_pay
        spread = (c.p75 - c.p25) / c.median if c.median and c.p25 is not None and c.p75 is not None else None
        level = seniority_level(fact_key)
        lv = next((s for s in c.by_seniority if s.level == level), None)
        if lv is not None:
            n = lv.n_with_pay
            spread = (lv.p75 - lv.p25) / lv.median if lv.median else None
        if n >= COMP_HIGH_N and spread is not None and spread <= COMP_MAX_SPREAD:
            label, reason = "High", f"{n} postings disclose pay and the spread is tight (IQR/median {spread:.2f})"
        elif n >= COMP_MEDIUM_N and c.median is not None:
            why = f"spread IQR/median {spread:.2f} is wide" if spread and spread > COMP_MAX_SPREAD else (
                f"fewer than {COMP_HIGH_N} pay samples"
            )
            label, reason = "Medium", f"{n} postings disclose pay; {why}"
        else:
            label, reason = "Low", (f"only {n} postings disclose pay" if n else "no postings disclose pay")
    elif dimension == "skills":
        n = facts.skills.n_analysed
        i = skill_index(fact_key)
        j = pair_index(fact_key)
        if j is not None and j < len(facts.skills.top_pairs):
            support = facts.skills.top_pairs[j].count
        elif i is not None and i < len(facts.skills.top_skills):
            support = facts.skills.top_skills[i].count
        else:
            support = facts.skills.top_skills[0].count if facts.skills.top_skills else 0
        if n >= SKILLS_HIGH_N and support >= SKILLS_HIGH_SUPPORT:
            label, reason = "High", f"{support} of {n} analysed postings mention it"
        elif n >= SKILLS_MEDIUM_N and support >= SKILLS_MEDIUM_SUPPORT:
            label, reason = "Medium", f"{support} of {n} analysed postings mention it"
        else:
            label, reason = "Low", f"{support} of {n} analysed postings mention it; directional"
        n = support
    else:
        raise ValueError(f"unknown dimension {dimension!r}")

    if insufficient_data and label != "Low":
        label = _DOWN[label]
        reason += "; downgraded because the search found too few postings"
    return label, reason, n
