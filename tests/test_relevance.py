"""Deterministic relevance by title match; the model judges only borderline titles."""

import pytest

from scout.analysis.facts import build_facts
from scout.analysis.relevance import normalise_title, title_match
from scout.nodes.analyse import merge_analysis, relevance_summary
from scout.schemas import HiringRequest, Posting, PostingExtraction, SearchPlan

VARIANTS = ["Data Analyst", "Senior Data Analyst", "Junior Data Analyst"]


@pytest.mark.parametrize("title", ["Sr. Data Analyst", "Data Analyst II", "Data Analyst", "SENIOR DATA ANALYST",
                                   "Data Analyst - III", "Associate Data Analyst", "Lead Data Analyst",
                                   "Data_Analyst", "Analyst, Data",
                                   # phrase match: the variant appears as a whole phrase
                                   "Data Analyst- Finance", "AI Data Analyst",
                                   "Senior Data Analyst, Ingredients (6 Months Fixed Contract)",
                                   "Clinical Data Analyst", "Data Analyst Manager", "DATA ANALYST L3"])
def test_auto_relevant(title):
    assert title_match(title, VARIANTS), title


@pytest.mark.parametrize("title", ["Data Engineer", "Data Analytics Engineer", "Data Scientist",
                                   "Business Analyst", "Data Analytics Consultant", "Metadata Analyst",
                                   "Senior", ""])
def test_not_auto_relevant(title):
    assert not title_match(title, VARIANTS), title


def test_contains_phrase_respects_word_boundaries():
    from scout.analysis.relevance import contains_phrase

    assert contains_phrase("ai data analyst", "data analyst")
    assert contains_phrase("data analyst", "data analyst")
    assert not contains_phrase("data analytics engineer", "data analyst")
    assert not contains_phrase("bigdata analyst", "data analyst")


def test_normalise_title():
    assert normalise_title("Sr. Data Analyst II") == "data analyst"
    assert normalise_title("Principal Data-Analyst (I)") == "data analyst"
    assert normalise_title(None) == ""


def _state():
    postings = [
        Posting(id="a", title="Sr. Data Analyst", salary_min=900000, salary_max=900000),
        Posting(id="b", title="Data Engineer"),
        Posting(id="c", title="Data Analytics Consultant"),
    ]
    ext = [
        # the model wrongly rejects "a"; its skills must still be used
        PostingExtraction(posting_id="a", is_relevant=False, seniority="senior", skills=["SQL", "Tableau"]),
        PostingExtraction(posting_id="b", is_relevant=False, skills=["Spark"]),
        PostingExtraction(posting_id="c", is_relevant=True, skills=["SQL"]),
    ]
    plan = SearchPlan(title_variants=VARIANTS, where="Bangalore", country_code="in", max_days_old=30,
                      target_postings=150)
    req = HiringRequest(raw_text="Data Analyst, Bangalore", role="Data Analyst", country_code="in")
    return {"postings": postings, "batch_results": ext, "plan": plan, "request": req}


def test_title_match_overrides_model_and_model_decides_the_rest():
    s = _state()
    out = merge_analysis(s)
    assert out["relevant_ids"] == ["a", "c"]
    assert out["relevance_source"] == {"a": "title_match", "b": "llm", "c": "llm"}
    s.update(out)
    assert relevance_summary(s) == "1 relevant by title match, 1 by model judgement"


def test_facts_follow_merge_decision_and_keep_model_extraction():
    s = _state()
    s.update(merge_analysis(s))
    facts, _ = build_facts(s["postings"], s["batch_results"], s["request"], country_code="in", n_fetched=3,
                           duplicates_removed=0, max_days_old=30, relevant_ids=s["relevant_ids"])
    assert facts.demand.n_relevant == 2
    counts = {k.skill: k.count for k in facts.skills.top_skills}
    assert counts == {"SQL": 2, "Tableau": 1}  # "a"'s skills counted though the model said irrelevant
    assert "Spark" not in counts
    assert facts.comp.n_with_pay == 1  # "a"'s pay used


# ------------------------------------------------------------------ management titles
@pytest.mark.parametrize("title, word", [
    ("Senior Director, Full-stack Engineer (Remote-Eligible) - Global Payment Network", "director"),
    ("Sr. Manager, Software Engineering", "manager"), ("Software Engineer Manager", "manager"),
    ("Head of Platform Engineering", "head"), ("VP, Software Engineering", "vp"),
    ("Vice President - Engineering", "vice president"), ("Agile Coach", "coach"),
    ("CTO", "cto"),
])
def test_management_titles_are_detected(title, word):
    from scout.analysis.relevance import management_word

    assert management_word(title) == word


@pytest.mark.parametrize("title", [
    "Senior Software Engineer", "Lead Software Engineer", "Principal Engineer", "Staff Software Engineer",
    "Data Management Analyst", "Headless CMS Developer", "Software Engineer, Engineering Productivity",
    "Chief Software Engineer, Database Architecture", "Chief Architect",
])
def test_individual_contributor_titles_are_not_management(title):
    from scout.analysis.relevance import management_word

    assert management_word(title) is None


def _se_state(titles, verdicts, role="Software Engineer"):
    postings = [Posting(id=str(i), title=t) for i, t in enumerate(titles)]
    ext = [PostingExtraction(posting_id=str(i), is_relevant=v) for i, v in enumerate(verdicts)]
    plan = SearchPlan(title_variants=["Software Engineer", "Full-stack Engineer"], where="Austin",
                      country_code="us", max_days_old=30, target_postings=150)
    req = HiringRequest(raw_text=f"{role}, Austin", role=role, country_code="us")
    return {"postings": postings, "batch_results": ext, "plan": plan, "request": req}


def test_management_title_is_excluded_even_when_title_rule_and_model_say_relevant():
    s = _se_state(["Senior Director, Full-stack Engineer", "Sr. Manager, Software Engineering",
                   "Senior Software Engineer", "Platform Developer"], [True, True, True, True])
    out = merge_analysis(s)
    assert out["relevant_ids"] == ["2", "3"]
    assert out["relevance_source"] == {"0": "title_rule", "1": "title_rule", "2": "title_match", "3": "llm"}
    s.update(out)
    assert relevance_summary(s) == "1 relevant by title match, 1 by model judgement, 2 management titles excluded"


def test_chief_engineer_title_stays_relevant():
    s = _se_state(["Chief Software Engineer, Database Architecture", "Engineering Manager"], [True, True])
    out = merge_analysis(s)
    assert out["relevant_ids"] == ["0"]
    assert out["relevance_source"] == {"0": "title_match", "1": "title_rule"}


def test_management_titles_allowed_when_the_role_is_a_management_role():
    s = _se_state(["Engineering Manager", "Senior Manager, Software Engineering"], [True, True],
                  role="Engineering Manager")
    s["plan"] = s["plan"].model_copy(update={"title_variants": ["Engineering Manager", "Software Engineering Manager"]})
    out = merge_analysis(s)
    assert out["relevant_ids"] == ["0", "1"] and "title_rule" not in out["relevance_source"].values()


def test_relevance_prompts_carry_the_management_rule():
    from scout import prompts

    assert prompts.MANAGEMENT_RULE in prompts.SENIORITY_ANY
    assert prompts.MANAGEMENT_RULE in prompts.SENIORITY_SPECIFIC.format(seniority="senior")
    assert "manager or director of the same role are all relevant" not in prompts.SENIORITY_ANY
