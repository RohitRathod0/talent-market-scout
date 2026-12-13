"""compute_facts -> write_brief -> finalize: numbers from code, prose from the model, assembly in code."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from scout import config, llm, prompts
from scout.analysis.confidence import confidence, evidence_ids
from scout.analysis.facts import build_facts
from scout.analysis.number_guard import check, check_draft
from scout.analysis.outlook import rule_outlook
from scout.llm import LLMStructuredOutputError, structured_call
from scout.nodes.analyse import relevance_summary
from scout.render import to_markdown
from scout.schemas import (
    BriefDraft,
    FactsSheet,
    HiringOutlook,
    Insight,
    InsightDraft,
    MarketBrief,
    Recommendations,
    RunNotes,
    SalaryBand,
)
from scout.state import ScoutState

DIMENSIONS = ("demand", "compensation", "skills")
ADZUNA_SNIPPET_NOTE = "Adzuna returns ~500-char description snippets, so skill counts are lower bounds."


def data_limit_notes(facts: FactsSheet, data_source: str) -> list[str]:
    """Limits of the data source, always stated in run notes (no new behaviour, just honesty)."""
    notes = []
    if data_source.lower().startswith("adzuna"):
        notes.append(ADZUNA_SNIPPET_NOTE)
    if facts.comp.n_with_pay < config.MIN_SALARY_SAMPLES:
        notes.append(
            f"Only {facts.comp.n_with_pay} of {facts.demand.n_relevant} postings disclose pay; "
            "Adzuna-estimated salaries excluded; no salary band given."
        )
    return notes
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(i for i in items if i))


def location_label(state: ScoutState) -> str:
    req = state.get("request")
    plan = state.get("plan")
    if req and req.location:
        return req.location
    if plan and plan.where:
        return plan.where
    code = (plan.country_code if plan else None) or (req.country_code if req else None)
    return f"all of {code.upper()}" if code else "unknown location"


# ------------------------------------------------------------------ compute_facts
def compute_facts(state: ScoutState) -> dict:
    req = state["request"]
    plan = state.get("plan")
    facts, assumptions = build_facts(
        state.get("postings", []),
        state.get("batch_results", []),
        req,
        country_code=(plan.country_code if plan else req.country_code) or "us",
        n_fetched=len(state.get("raw_postings", [])),
        duplicates_removed=state.get("duplicates_removed", 0),
        max_days_old=plan.max_days_old if plan else config.DEFAULT_MAX_DAYS_OLD,
        relevant_ids=state.get("relevant_ids"),
    )
    return {"facts": facts, "assumptions": assumptions}


# ------------------------------------------------------------------ code-generated prose
def fact_sentence(key: str, facts: FactsSheet) -> str:
    f = facts.formatted
    v = f.get(key, "")
    if key == "demand.n_relevant":
        return f"{v} relevant postings were found in the last {f['demand.window_days']}."
    if key.startswith("demand.top_employer.") and not key.endswith(".count"):
        return f"{v} is the most active employer with {f.get(key + '.count', '')} postings."
    if key == "demand.fresh_share_14d":
        return f"{v} of postings are less than two weeks old."
    if key == "demand.distinct_employers":
        return f"{v} distinct employers are hiring."
    if key == "demand.top5_share":
        return f"The top five employers account for {v} of postings."
    if key in ("comp.median", "comp.band"):
        if "comp.median" in f:
            return (f"Median advertised pay is {f['comp.median']} ({f['comp.period']}), with the middle half "
                    f"between {f['comp.band']}, from {f['comp.n_with_pay']} postings that disclose pay.")
        return f"Only {f['comp.n_with_pay']} postings disclose pay, too few for a reliable figure."
    if key in ("comp.n_with_pay", "comp.disclosure_share"):
        return f"{f['comp.n_with_pay']} postings ({f['comp.disclosure_share']}) disclose pay."
    if key.startswith("skills.top."):
        base = ".".join(key.split(".")[:3])
        if base in f:
            return f"{f[base]} is requested in {f[base + '.share']} of analysed postings ({f[base + '.count']})."
    if key == "skills.n_analysed":
        return f"{v} postings were analysed for skills."
    return f"{key.split('.')[-1].replace('_', ' ').capitalize()}: {v}."


def default_key(dimension: str, facts: FactsSheet) -> str:
    f = facts.formatted
    if dimension == "demand":
        return "demand.n_relevant"
    if dimension == "compensation":
        return "comp.median" if "comp.median" in f else "comp.n_with_pay"
    return "skills.top.0" if "skills.top.0" in f else "skills.n_analysed"


def template_draft(state: ScoutState, facts: FactsSheet, rule_label: str, rule_reason: str) -> BriefDraft:
    """A complete draft written by code; used when the writer model fails or there is no data."""
    f = facts.formatted
    role = state["request"].role or state["request"].raw_text
    loc = location_label(state)
    if facts.demand.n_relevant == 0:
        summary = (f"No relevant postings for {role} in {loc} were found, so this brief has no market figures. "
                   "Try a broader title or location.")
    else:
        summary = (f"{f['demand.n_relevant']} relevant postings for {role} in {loc} were found. "
                   + fact_sentence(default_key("compensation", facts), facts)
                   + f" The hiring outlook is {rule_label.lower()}.")
    insights = [InsightDraft(dimension=d, fact_key=default_key(d, facts),
                             finding=fact_sentence(default_key(d, facts), facts)) for d in DIMENSIONS]
    skills = [s.skill for s in facts.skills.top_skills[:5]]
    return BriefDraft.model_construct(  # no validation: zero-data runs may have fewer than three skills
        summary=summary,
        insights=insights,
        recommended_title=role,
        lead_skills=skills,
        outlook_label=rule_label,
        outlook_reason=rule_reason,
    )


def _repair(draft: BriefDraft, facts: FactsSheet, violations: dict, rule_reason: str) -> BriefDraft:
    """Replace any prose that still contains invented numbers with code-generated sentences."""
    d = draft.model_copy(deep=True)
    if "summary" in violations:
        kept = [s for s in _SENTENCE.split(d.summary) if not check(s, facts)]
        d.summary = " ".join(kept) or fact_sentence("demand.n_relevant", facts)
    for name in violations:
        if name.startswith("insights["):
            i = int(name[9:-1])
            ins = d.insights[i]
            key = ins.fact_key if ins.fact_key in facts.formatted else default_key(ins.dimension, facts)
            d.insights[i] = InsightDraft(dimension=ins.dimension, fact_key=key, finding=fact_sentence(key, facts))
    if "outlook_reason" in violations:
        d.outlook_reason = rule_reason
    return d


# ------------------------------------------------------------------ write_brief
def write_brief(state: ScoutState) -> dict:
    facts: FactsSheet = state["facts"]
    insufficient = bool(state.get("insufficient_data"))
    label, signals = rule_outlook(facts, insufficient)
    reason = signals["rule"]
    if facts.demand.n_relevant == 0:
        return {"draft": template_draft(state, facts, label, reason)}

    req = state["request"]
    system = prompts.WRITE_BRIEF.format(
        rule_label=label,
        rule_reason=reason,
        role=req.role or req.raw_text,
        location=location_label(state),
        insufficient=insufficient,
        facts=json.dumps(facts.model_dump(mode="json"), ensure_ascii=False),
    )
    msgs: list = [SystemMessage(system), HumanMessage("Write the brief draft.")]
    errors: list[str] = []
    try:
        draft = structured_call(BriefDraft, msgs, purpose="write_brief")
        violations = check_draft(draft, facts)
        if violations:
            msgs += [
                AIMessage(draft.model_dump_json()),
                HumanMessage(prompts.WRITE_BRIEF_FIX.format(violations=json.dumps(violations, ensure_ascii=False))),
            ]
            draft = structured_call(BriefDraft, msgs, purpose="write_brief_fix")
            violations = check_draft(draft, facts)
            if violations:
                draft = _repair(draft, facts, violations, reason)
                errors.append(f"Number guard: replaced prose with code-generated sentences in {sorted(violations)}.")
    except LLMStructuredOutputError as e:
        draft = template_draft(state, facts, label, reason)
        errors.append(f"Brief writer failed ({e}); brief written from the code template.")
    update: dict = {"draft": draft}
    if errors:
        update["errors"] = errors
    return update


# ------------------------------------------------------------------ finalize
def _match_skills(wanted: list[str], facts: FactsSheet) -> list[str]:
    top = {s.skill.lower(): s.skill for s in facts.skills.top_skills}
    picked = _unique([top[w.lower()] for w in wanted if w.lower() in top])
    return picked or [s.skill for s in facts.skills.top_skills[:5]]


def finalize(state: ScoutState) -> dict:
    facts: FactsSheet = state["facts"]
    draft: BriefDraft = state["draft"]
    insufficient = bool(state.get("insufficient_data"))
    rule_label, signals = rule_outlook(facts, insufficient)
    errors: list[str] = []

    insights: list[Insight] = []
    for ins in draft.insights:
        if ins.fact_key not in facts.formatted:
            errors.append(f"Dropped an insight citing unknown fact '{ins.fact_key}'.")
            continue
        label, why, n = confidence(ins.dimension, facts, ins.fact_key, insufficient)
        insights.append(Insight(dimension=ins.dimension, finding=ins.finding, confidence=label,
                                confidence_reason=why, supporting_postings=n,
                                evidence_posting_ids=evidence_ids(ins.dimension, facts, ins.fact_key)))
    for dim in DIMENSIONS:  # at least one insight per dimension
        if not any(i.dimension == dim for i in insights):
            key = default_key(dim, facts)
            label, why, n = confidence(dim, facts, key, insufficient)
            insights.append(Insight(dimension=dim, finding=fact_sentence(key, facts), confidence=label,
                                    confidence_reason=why, supporting_postings=n,
                                    evidence_posting_ids=evidence_ids(dim, facts, key)))

    c = facts.comp
    band = SalaryBand(
        min=c.p25, max=c.p75, currency=c.currency, period=c.period,
        basis=(f"P25-P75 of {c.n_with_pay} postings that disclose pay" if c.median is not None
               else "insufficient data"),
    )
    plan = state.get("plan")
    window = plan.max_days_old if plan else config.DEFAULT_MAX_DAYS_OLD
    today = datetime.now(UTC).date()
    notes = RunNotes(
        questions_asked=state.get("qa_log", []),
        plan_review=state.get("plan_review"),
        search_attempts=state.get("search_attempts", []),
        retries_used=state.get("attempt", 0),
        insufficient_data=insufficient,
        postings_fetched=len(state.get("raw_postings", [])),
        duplicates_removed=state.get("duplicates_removed", 0),
        postings_analysed=state.get("n_analysed", 0),
        date_range=f"last {window} days ({today - timedelta(days=window)} to {today})",
        assumptions=_unique(state.get("assumptions", []) + data_limit_notes(facts, RunNotes().data_source)),
        errors=_unique(state.get("errors", []) + errors),
        rule_outlook=f"{rule_label}: {signals['rule']}",
        relevance=relevance_summary(state),
        model=llm.model_label(),
    )
    req = state["request"]
    brief = MarketBrief(
        role=req.role or req.raw_text,
        location=location_label(state),
        generated_at=datetime.now(UTC),
        summary=draft.summary,
        insights=insights,
        recommendations=Recommendations(job_title=draft.recommended_title or req.role or req.raw_text,
                                        salary_band=band, top_skills=_match_skills(draft.lead_skills, facts)),
        hiring_outlook=HiringOutlook(label=draft.outlook_label, reason=draft.outlook_reason),
        run_notes=notes,
    )
    update: dict = {"brief": brief, "brief_markdown": to_markdown(brief, facts, state.get("postings", []))}
    if errors:
        update["errors"] = errors
    return update
