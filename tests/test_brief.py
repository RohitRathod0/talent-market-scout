import re

import pytest

from conftest import load_fixture
from scout.analysis.number_guard import check
from scout.nodes.brief import compute_facts, finalize, write_brief
from scout.schemas import (
    BriefDraft,
    HiringRequest,
    InsightDraft,
    MarketBrief,
    Posting,
    PostingExtraction,
    SearchPlan,
)

REQ = HiringRequest(raw_text="Data Analyst, Bangalore", role="Data Analyst", location="Bangalore", country_code="in")
PLAN = SearchPlan(title_variants=["Data Analyst"], where="Bangalore", country_code="in", max_days_old=30,
                  target_postings=150)
SKILLS = ["SQL", "Excel", "Power BI", "Tableau", "Python", "Postgres", "PostgreSQL"]


def base_state(n=450):
    postings = [Posting.model_validate(d) for d in load_fixture("postings_450.json")[:n]]
    ext = [PostingExtraction(posting_id=p.id, is_relevant=(i % 10 != 0),
                             skills=[s for s in SKILLS if s.lower() in p.description.lower()])
           for i, p in enumerate(postings)]
    return {
        "raw_request": REQ.raw_text, "request": REQ, "plan": PLAN, "postings": postings,
        "raw_postings": postings, "duplicates_removed": 12, "batch_results": ext, "n_analysed": len(postings),
        "attempt": 0, "qa_log": [], "assumptions": [], "errors": [],
    }


def merge(state, update):
    for k, v in update.items():
        state[k] = state.get(k, []) + v if k in ("assumptions", "errors") else v
    return state


def good_draft(f):
    """Insights rest on comparative facts; the summary may use headline figures."""
    return BriefDraft(
        summary=f"There are {f['demand.n_relevant']} relevant postings and median pay is {f['comp.median']}. "
                f"Demand is broad.",
        insights=[
            InsightDraft(dimension="demand", fact_key="demand.top5_share",
                         finding=f"The five busiest employers hold {f['demand.top5_share']} of demand."),
            InsightDraft(dimension="demand", fact_key="demand.top_employer.0",
                         finding=f"{f['demand.top_employer.0']} is the most active employer."),
            InsightDraft(dimension="compensation", fact_key="comp.min",
                         finding=f"Advertised pay runs from {f['comp.min']} to {f['comp.max']}."),
            InsightDraft(dimension="skills", fact_key="skills.top.0",
                         finding=f"{f['skills.top.0']} appears in {f['skills.top.0.share']} of postings."),
            InsightDraft(dimension="skills", fact_key="skills.top.99", finding="Made-up key."),
        ],
        recommended_title="Data Analyst",
        lead_skills=[f["skills.top.0"], f["skills.top.1"], "Underwater Basket Weaving"],
        outlook_label="Competitive",
        outlook_reason=f"{f['demand.distinct_employers']} employers compete for talent.",
    )


@pytest.fixture
def state_with_facts(fake_models):
    s = base_state()
    return merge(s, compute_facts(s))


def run_brief(state):
    merge(state, write_brief(state))
    merge(state, finalize(state))
    return state


def prose_sections(md: str) -> str:
    """Summary, outlook, recommendations, top skills and the insight findings: everything the model wrote
    or that is derived from facts. Run notes hold run metadata (dates, thresholds) and are excluded."""
    keep = []
    for name in ("Summary", "Hiring outlook", "Recommendations"):
        m = re.search(rf"## {name}\n(.*?)(?=\n## )", md, re.S)
        keep.append(m.group(1))
    insights = re.search(r"## Insights\n(.*?)(?=\n## )", md, re.S).group(1)
    for row in insights.splitlines()[3:]:
        cells = [c.strip() for c in row.strip("|").split("|")]
        if len(cells) >= 4:
            keep += [cells[0], cells[3]]
    return "\n".join(keep)


def test_brief_numbers_all_trace_to_facts(state_with_facts, fake_models):
    primary, _ = fake_models
    s = state_with_facts
    primary.queue(BriefDraft, good_draft(s["facts"].formatted))
    run_brief(s)
    md = s["brief_markdown"]
    assert check(prose_sections(md), s["facts"]) == []
    for section in ("## Summary", "## Hiring outlook", "## Insights", "## Recommendations", "## Run notes"):
        assert section in md
    assert "## Evidence" in md


def test_insights_confidence_and_support(state_with_facts, fake_models):
    primary, _ = fake_models
    s = state_with_facts
    primary.queue(BriefDraft, good_draft(s["facts"].formatted))
    brief: MarketBrief = run_brief(s)["brief"]
    assert len(brief.insights) == 4  # the unknown fact_key was dropped
    assert any("unknown fact" in e for e in brief.run_notes.errors)
    for i in brief.insights:
        assert i.confidence in ("High", "Medium", "Low") and i.confidence_reason
        assert i.supporting_postings > 0 and i.evidence_posting_ids
    assert brief.recommendations.top_skills == [s["facts"].skills.top_skills[0].skill,
                                                s["facts"].skills.top_skills[1].skill]
    assert brief.recommendations.salary_band.min == s["facts"].comp.p25
    assert brief.run_notes.rule_outlook
    assert MarketBrief.model_validate_json(brief.model_dump_json()) == brief


def test_invented_numbers_are_reasked_then_repaired(state_with_facts, fake_models):
    primary, _ = fake_models
    s = state_with_facts
    bad = good_draft(s["facts"].formatted)
    real = {int(v[:-1]) for v in s["facts"].formatted.values() if re.fullmatch(r"\d+%", v)}
    fake_pct = next(p for p in range(97, 0, -1) if not {p - 1, p, p + 1} & real)
    bad.summary = f"Demand grew {fake_pct}% this quarter. " + bad.summary
    bad.insights[2].finding = "Median pay is ₹99 LPA."
    primary.queue(BriefDraft, bad, bad.model_copy(deep=True))  # the fix attempt repeats the mistakes
    run_brief(s)
    brief = s["brief"]
    assert primary.count("BriefDraft") == 2
    assert f"{fake_pct}%" not in brief.summary and "₹99" not in s["brief_markdown"]
    assert any("Number guard" in e for e in brief.run_notes.errors)
    assert check(prose_sections(s["brief_markdown"]), s["facts"]) == []


def test_writer_failure_uses_template(state_with_facts):
    s = state_with_facts  # nothing scripted: writer fails
    brief = run_brief(s)["brief"]
    assert {i.dimension for i in brief.insights} == {"demand", "compensation", "skills"}
    assert any("code template" in e for e in brief.run_notes.errors)
    assert check(prose_sections(s["brief_markdown"]), s["facts"]) == []


def test_no_data_brief_is_low_confidence(fake_models):
    s = base_state(0)
    merge(s, compute_facts(s))
    brief = run_brief(s)["brief"]
    assert all(i.confidence == "Low" and i.supporting_postings == 0 for i in brief.insights)
    assert brief.recommendations.salary_band.basis == "insufficient data"
    assert "No relevant postings" in brief.summary
    assert fake_models[0].count("BriefDraft") == 0


def test_data_limit_notes_always_present(state_with_facts, fake_models):
    from scout.nodes.brief import ADZUNA_SNIPPET_NOTE

    primary, _ = fake_models
    s = state_with_facts
    primary.queue(BriefDraft, good_draft(s["facts"].formatted))
    notes = run_brief(s)["brief"].run_notes.assumptions
    assert ADZUNA_SNIPPET_NOTE in notes
    assert s["facts"].comp.n_with_pay >= 5
    assert not any("disclose pay" in a for a in notes)  # enough pay data: no pay note


def test_pay_note_when_too_few_disclose(fake_models):
    from scout.nodes.brief import ADZUNA_SNIPPET_NOTE

    s = base_state(30)
    for p in s["postings"][3:]:
        p.salary_min = p.salary_max = None
    merge(s, compute_facts(s))
    n_rel = s["facts"].demand.n_relevant
    n_pay = s["facts"].comp.n_with_pay
    assert n_pay < 5
    notes = run_brief(s)["brief"].run_notes.assumptions
    assert f"Only {n_pay} of {n_rel} postings disclose pay; Adzuna-estimated salaries excluded; no salary band given." in notes
    assert notes.count(ADZUNA_SNIPPET_NOTE) == 1
    assert "Adzuna returns ~500-char description snippets" in s["brief_markdown"]


def test_card_figures_in_insights_are_reasked_then_replaced(state_with_facts, fake_models):
    from scout.nodes.brief import CARD_KEYS, _replace_insights, insight_problems

    primary, _ = fake_models
    s = state_with_facts
    f = s["facts"].formatted
    bad = good_draft(f)
    bad.insights[0] = InsightDraft(dimension="demand", fact_key="demand.n_relevant",
                                   finding=f"{f['demand.n_relevant']} relevant postings were found.")
    bad.insights[2] = InsightDraft(dimension="compensation", fact_key="comp.min",
                                   finding=f"Median pay is {f['comp.median']}.")  # card value under another key
    primary.queue(BriefDraft, bad, bad.model_copy(deep=True))  # the rewrite repeats them
    brief = run_brief(s)["brief"]
    assert primary.count("BriefDraft") == 2
    assert not any(f["comp.median"] in i.finding or "relevant postings were found" in i.finding
                   for i in brief.insights)
    assert any("headline figures" in e for e in brief.run_notes.errors)
    fixed = _replace_insights(bad, s["facts"], list(insight_problems(bad, s["facts"])))
    assert insight_problems(fixed, s["facts"]) == {}
    assert not any(i.fact_key in CARD_KEYS for i in fixed.insights)
    assert check(prose_sections(s["brief_markdown"]), s["facts"]) == []


def test_clean_insights_are_not_reasked(state_with_facts, fake_models):
    primary, _ = fake_models
    s = state_with_facts
    primary.queue(BriefDraft, good_draft(s["facts"].formatted))
    brief = run_brief(s)["brief"]
    assert primary.count("BriefDraft") == 1
    assert not any("headline figures" in e for e in brief.run_notes.errors)


def test_template_insights_avoid_card_keys(state_with_facts):
    from scout.nodes.brief import CARD_KEYS, insight_problems, template_draft

    s = state_with_facts
    draft = template_draft(s, s["facts"], "Competitive", "reason")
    assert not any(i.fact_key in CARD_KEYS for i in draft.insights)
    assert insight_problems(draft, s["facts"]) == {}
    for ins in draft.insights:  # every template insight states its own figure
        assert s["facts"].formatted[ins.fact_key] in ins.finding
    assert s["facts"].formatted["demand.n_relevant"] in draft.summary  # the summary may use headline figures


def test_seniority_mix_and_skill_pair_facts(fake_models):
    s = base_state(200)
    for i, e in enumerate(s["batch_results"]):
        e.seniority = "senior" if i % 2 else "mid"
    merge(s, compute_facts(s))
    facts = s["facts"]
    f = facts.formatted
    assert sum(facts.demand.seniority_mix.values()) == facts.demand.n_relevant
    assert "demand.seniority.senior.share" in f and "demand.seniority.unknown.share" not in f
    assert facts.skills.top_pairs and facts.skills.top_pairs[0].count >= facts.skills.top_pairs[-1].count
    pair = facts.skills.top_pairs[0]
    assert f["skills.pair.0"] == f"{pair.a} and {pair.b}" and f["skills.pair.0.count"] == str(pair.count)
    counts = {t.skill: t.count for t in facts.skills.top_skills}
    assert pair.count <= min(counts[pair.a], counts[pair.b])


def test_attempts_are_numbered_from_one(state_with_facts, fake_models):
    primary, _ = fake_models
    s = state_with_facts
    s["search_attempts"] = [{"attempt": 0, "plan_summary": "Data Analyst in Bangalore", "tool_calls": 1},
                            {"attempt": 1, "plan_summary": "Broadened to Karnataka", "tool_calls": 2}]
    primary.queue(BriefDraft, good_draft(s["facts"].formatted))
    md = run_brief(s)["brief_markdown"]
    assert "- Attempt 1: Data Analyst in Bangalore" in md and "- Attempt 2: Broadened to Karnataka" in md
    assert "Attempt 0" not in md


def test_fact_key_names_in_insights_are_rewritten(state_with_facts, fake_models):
    from scout.nodes.brief import leaks_key

    primary, _ = fake_models
    s = state_with_facts
    f = s["facts"].formatted
    bad = good_draft(f)
    bad.insights[0].finding = f"The top employers hold a combined top5_share of {f['demand.top5_share']}."
    primary.queue(BriefDraft, bad, bad.model_copy(deep=True))
    brief = run_brief(s)["brief"]
    assert primary.count("BriefDraft") == 2
    assert not any(leaks_key(i.finding, s["facts"]) for i in brief.insights)
    assert any(f"The top five employers account for {f['demand.top5_share']}" in i.finding for i in brief.insights)


def test_leaks_key_ignores_ordinary_tokens(state_with_facts):
    from scout.nodes.brief import leaks_key

    facts = state_with_facts["facts"]
    assert leaks_key("Pay starts at a comp.min of the market.", facts)
    assert leaks_key("a fresh_share_14d of most listings", facts)
    assert not leaks_key("Node.js, .NET and Vue.js appear; pay is ₹7.5 LPA.", facts)


def test_insight_without_its_figure_is_reasked_then_templated(state_with_facts, fake_models):
    from scout.nodes.brief import fact_sentence

    primary, _ = fake_models
    s = state_with_facts
    f = s["facts"].formatted
    bad = good_draft(f)
    bad.insights[0].finding = "A notable portion of demand is concentrated among the top employers."
    primary.queue(BriefDraft, bad, bad.model_copy(deep=True))  # the rewrite still leaves the figure out
    brief = run_brief(s)["brief"]
    assert primary.count("BriefDraft") == 2
    assert brief.insights[0].finding == fact_sentence("demand.top5_share", s["facts"])
    assert f["demand.top5_share"] in brief.insights[0].finding
    assert any("left out their figure" in e for e in brief.run_notes.errors)


def test_insight_figure_fixed_on_reask_keeps_model_wording(state_with_facts, fake_models):
    primary, _ = fake_models
    s = state_with_facts
    f = s["facts"].formatted
    bad = good_draft(f)
    bad.insights[0].finding = "A notable portion of demand sits with the top employers."
    fixed = good_draft(f)
    fixed.insights[0].finding = f"The five busiest employers post {f['demand.top5_share']} of the roles."
    primary.queue(BriefDraft, bad, fixed)
    brief = run_brief(s)["brief"]
    assert brief.insights[0].finding == fixed.insights[0].finding
    assert not any("left out their figure" in e for e in brief.run_notes.errors)


def test_insight_problem_reasons(state_with_facts):
    from scout.nodes.brief import insight_problem

    facts = state_with_facts["facts"]
    f = facts.formatted
    assert insight_problem("demand.top5_share", f"Top five hold {f['demand.top5_share']}.", facts) is None
    assert "figure" in insight_problem("demand.top5_share", "Top five hold a lot.", facts)
    assert "headline" in insight_problem("demand.n_relevant", f"{f['demand.n_relevant']} postings.", facts)
    assert "key name" in insight_problem("demand.top5_share", f"top5_share is {f['demand.top5_share']}.", facts)
    assert insight_problem("skills.top.99", "Made-up key.", facts) is None  # finalize drops unknown keys


@pytest.mark.parametrize("text, n", [
    ("Demand is strong. Pay is high.", 2),
    ("Median pay is ₹9.0 LPA (annual). Senior roles lead, e.g. in Austin. The outlook is competitive.", 3),
    ("One sentence only, with $163k pay", 1),
    ("A. B. C. D.", 4),
    ("Pay is $142k to $188k! Is it fair? Yes.", 3),
    ("", 0),
])
def test_count_sentences(text, n):
    from scout.nodes.brief import count_sentences

    assert count_sentences(text) == n


def test_long_summary_is_reasked_then_fixed(state_with_facts, fake_models):
    primary, _ = fake_models
    s = state_with_facts
    f = s["facts"].formatted
    bad = good_draft(f)
    bad.summary = "Demand is broad. Pay is varied. Skills are mixed. Employers are many. The outlook is competitive."
    fixed = good_draft(f)
    fixed.summary = "Demand is broad. The outlook is competitive."
    fixed.insights = []  # only the summary may change on this re-ask
    primary.queue(BriefDraft, bad, fixed)
    brief = run_brief(s)["brief"]
    assert primary.count("BriefDraft") == 2
    assert brief.summary == "Demand is broad. The outlook is competitive."
    assert len(brief.insights) == 4  # insights from the first draft are kept
    assert not any("Summary:" in e for e in brief.run_notes.errors)


def test_one_sentence_summary_falls_back_to_template(state_with_facts, fake_models):
    from scout.nodes.brief import count_sentences, template_draft

    primary, _ = fake_models
    s = state_with_facts
    bad = good_draft(s["facts"].formatted)
    bad.summary = "Demand is broad"
    primary.queue(BriefDraft, bad, bad.model_copy(deep=True))
    brief = run_brief(s)["brief"]
    label, reason = brief.hiring_outlook.label, brief.run_notes.rule_outlook
    assert brief.summary == template_draft(s, s["facts"], label, reason).summary
    assert 2 <= count_sentences(brief.summary) <= 3
    assert any("Summary: replaced" in e for e in brief.run_notes.errors)


def test_template_summaries_are_two_or_three_sentences(state_with_facts, fake_models):
    from scout.nodes.brief import count_sentences, template_draft

    s = state_with_facts
    assert 2 <= count_sentences(template_draft(s, s["facts"], "Competitive", "r").summary) <= 3
    empty = base_state(0)
    merge(empty, compute_facts(empty))
    assert 2 <= count_sentences(template_draft(empty, empty["facts"], "Hard to fill", "r").summary) <= 3
