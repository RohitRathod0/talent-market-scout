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
from scout.analysis.salary import band_basis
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


# ------------------------------------------------------------------ insight rules
# Headline figures already on the dashboard cards. Insights may not cite them or repeat their values;
# the summary may.
CARD_KEYS = frozenset({
    "demand.n_relevant", "demand.n_fetched", "demand.duplicates_removed", "demand.distinct_employers",
    "comp.median", "comp.band", "comp.p25", "comp.p75", "comp.disclosure_share", "comp.n_with_pay",
    "skills.n_analysed",
})


def _family(key: str, facts: FactsSheet) -> set[str]:
    """Formatted values that belong to ``key`` itself (e.g. a seniority level's own count)."""
    base = key.rsplit(".", 1)[0] if key.split(".")[-1] in ("n", "count", "share", "median", "band") else key
    return {v for k, v in facts.formatted.items() if k == base or k.startswith(base + ".")}


def restates_card(fact_key: str, finding: str, facts: FactsSheet) -> bool:
    """True if an insight cites a card key, or repeats a card value that is not its own fact's value."""
    if fact_key in CARD_KEYS:
        return True
    own = _family(fact_key, facts)
    for k in CARD_KEYS:
        v = facts.formatted.get(k)
        if v and v not in own and re.search(rf"(?<![\w.$£€₹]){re.escape(v)}(?![\w%])", finding):
            return True
    return False


_KEYLIKE = re.compile(r"[A-Za-z0-9]+(?:[._][A-Za-z0-9]+)+")


def leaks_key(text: str, facts: FactsSheet) -> bool:
    """True if prose contains a fact key or the tail of one ("top5_share", "senior.share")."""
    for token in _KEYLIKE.findall(text):
        t = token.lower()
        if not any(c.isalpha() for c in t):
            continue  # a number such as 142.5
        if "_" in t or any(k == t or k.endswith("." + t) for k in facts.formatted):
            return True
    return False


def insight_problem(fact_key: str, finding: str, facts: FactsSheet) -> str | None:
    """Why an insight breaks the insight rules, or None. Unknown fact keys are left to ``finalize``,
    which drops them."""
    value = facts.formatted.get(fact_key)
    if value is None:
        return None
    if restates_card(fact_key, finding, facts):
        return "restates a dashboard headline figure"
    if leaks_key(finding, facts):
        return "puts a fact key name in the text"
    if value not in finding:
        return f"does not state the figure of its fact: {value}"
    return None


def insight_problems(draft: BriefDraft, facts: FactsSheet) -> dict[int, str]:
    """Insight index -> problem, for insights that restate a card figure, name a fact key, or leave
    out the formatted value of the fact they cite."""
    out = {}
    for i, ins in enumerate(draft.insights):
        problem = insight_problem(ins.fact_key, ins.finding, facts)
        if problem:
            out[i] = problem
    return out


def _replace_insights(draft: BriefDraft, facts: FactsSheet, bad: list[int]) -> BriefDraft:
    """Swap the offending insights for code-written comparative ones, one fact key each."""
    d = draft.model_copy(deep=True)
    used = {ins.fact_key for i, ins in enumerate(d.insights) if i not in bad}
    for i in bad:
        dim, own = d.insights[i].dimension, d.insights[i].fact_key
        if own not in CARD_KEYS and own in facts.formatted and own not in used:
            key = own  # the fact was fine, only the wording was not: rewrite it in code
        else:
            key = next((k for k in comparative_keys(dim, facts) if k not in used), None)
        if key is None:
            continue
        used.add(key)
        d.insights[i] = InsightDraft(dimension=dim, fact_key=key, finding=fact_sentence(key, facts))
    d.insights = [ins for i, ins in enumerate(d.insights)
                  if i not in bad or insight_problem(ins.fact_key, ins.finding, facts) is None]
    return d


def comparative_keys(dimension: str, facts: FactsSheet) -> list[str]:
    """Allowed fact keys for an insight, most informative first."""
    f = facts.formatted
    if dimension == "demand":
        levels = [k[:-len(".share")] for k in f if k.startswith("demand.seniority.") and k.endswith(".share")]
        keys = ["demand.top5_share", *(k + ".share" for k in levels[:1]), "demand.top_employer.0",
                "demand.fresh_share_14d"]
    elif dimension == "compensation":
        levels = [s.level for s in sorted(facts.comp.by_seniority, key=lambda s: -s.n_with_pay)]
        keys = [f"comp.seniority.{lv}.median" for lv in levels] + ["comp.min", "comp.n_predicted_excluded"]
    else:
        keys = [f"skills.pair.{i}" for i in range(len(facts.skills.top_pairs))] + ["skills.top.0", "skills.top.1"]
    return [k for k in keys if k in f]


# ------------------------------------------------------------------ summary rule
SUMMARY_MIN_SENTENCES, SUMMARY_MAX_SENTENCES = 2, 3
_ABBREVIATIONS = re.compile(r"\b(e\.g|i\.e|etc|vs|approx|U\.S|U\.K|Inc|Ltd|Co|Sr|Jr|St)\.", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[.!?]+[\"')\]]*(?=\s|$)")


def count_sentences(text: str) -> int:
    """Sentences in prose. A full stop inside a number ("9.0 LPA") or after a common abbreviation
    ("e.g.") does not end a sentence."""
    masked = _ABBREVIATIONS.sub(lambda m: m.group(0)[:-1] + "\u2024", text.strip())
    ends = _SENTENCE_END.findall(masked)
    tail = _SENTENCE_END.split(masked)[-1].strip()
    return len(ends) + (1 if tail else 0)


def summary_problem(summary: str) -> str | None:
    n = count_sentences(summary)
    if SUMMARY_MIN_SENTENCES <= n <= SUMMARY_MAX_SENTENCES:
        return None
    return f"the summary has {n} sentences"


# ------------------------------------------------------------------ code-generated prose
def fact_sentence(key: str, facts: FactsSheet) -> str:
    f = facts.formatted
    v = f.get(key, "")
    if key.startswith("demand.seniority.") and key.endswith(".share"):
        level = key.split(".")[2]
        return f"{v} of relevant postings are {level}-level roles."
    if key.startswith("comp.seniority."):
        level = key.split(".")[2]
        base = f"comp.seniority.{level}"
        return (f"{level.capitalize()} roles advertise a median of {f[base + '.median']}, with the middle half "
                f"at {f[base + '.band']} ({f[base + '.n']} postings with pay).")
    if key in ("comp.min", "comp.max"):
        return f"Advertised pay ranges from {f['comp.min']} to {f['comp.max']} ({f['comp.period']})."
    if key == "comp.n_predicted_excluded":
        return f"{v} postings carried only Adzuna salary estimates, which are excluded from pay figures."
    if key.startswith("skills.pair.") and not key.endswith(".count"):
        return f"{v} are requested together in {f.get(key + '.count', '')} postings."
    if key == "demand.n_relevant":
        return f"{v} relevant postings were found in the last {f['demand.window_days']}."
    if key.startswith("demand.top_employer.") and not key.endswith(".count"):
        rank = "the most active employer" if key.endswith(".0") else "one of the most active employers"
        return f"{v} is {rank}, with {f.get(key + '.count', '')} postings."
    if key == "demand.fresh_share_14d":
        return f"{v} of postings are less than two weeks old."
    if key == "demand.distinct_employers":
        return f"{v} distinct employers are hiring."
    if key == "demand.top5_share":
        return f"The top five employers account for {v} of postings."
    if key in ("comp.median", "comp.band"):
        if "comp.median" in f:
            return (f"Median advertised pay is {f['comp.median']} ({f['comp.period']}), with the middle half "
                    f"at {f['comp.band']}, from {f['comp.n_with_pay']} postings that disclose pay.")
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
    """The insight a code-written brief uses for a dimension: the first comparative fact available.
    Card figures are a last resort, for runs with almost no data."""
    keys = comparative_keys(dimension, facts)
    if keys:
        return keys[0]
    if dimension == "demand":
        return "demand.n_relevant"
    if dimension == "compensation":
        return "comp.n_with_pay"
    return "skills.n_analysed"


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
                   + fact_sentence("comp.median", facts)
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
        bad = insight_problems(draft, facts)
        if bad:
            offending = [{"fact_key": draft.insights[i].fact_key, "problem": why} for i, why in bad.items()]
            msgs += [
                AIMessage(draft.model_dump_json()),
                HumanMessage(prompts.WRITE_BRIEF_INSIGHTS_FIX.format(offending=json.dumps(offending))),
            ]
            fixed = structured_call(BriefDraft, msgs, purpose="write_brief_insights")
            if check_draft(fixed, facts):
                fixed = draft  # the rewrite invented numbers: keep the checked draft and fix it in code
            bad = insight_problems(fixed, facts)
            if bad:
                fixed = _replace_insights(fixed, facts, list(bad))
                errors.append("Insights: replaced ones that restated headline figures, named fact keys or left "
                              "out their figure with code-generated insights.")
            draft = fixed
        problem = summary_problem(draft.summary)
        if problem:
            msgs += [
                AIMessage(draft.model_dump_json()),
                HumanMessage(prompts.WRITE_BRIEF_SUMMARY_FIX.format(problem=problem)),
            ]
            fixed = structured_call(BriefDraft, msgs, purpose="write_brief_summary")
            if summary_problem(fixed.summary) is None and not check_draft(
                draft.model_copy(update={"summary": fixed.summary}), facts
            ):
                draft = draft.model_copy(update={"summary": fixed.summary})  # keep the checked rest of the draft
            else:
                draft = draft.model_copy(update={"summary": template_draft(state, facts, label, reason).summary})
                errors.append("Summary: replaced with a code-generated summary because it was not two or three "
                              "sentences.")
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
    band = SalaryBand(min=c.band_p25, max=c.band_p75, currency=c.currency, period=c.period,
                      basis=band_basis(c))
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
