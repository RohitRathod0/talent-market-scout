import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from scout.analysis import confidence as conf
from scout.analysis.dedupe import dedupe, title_prefilter
from scout.analysis.facts import build_facts, format_money
from scout.analysis.number_guard import check, check_draft
from scout.analysis.outlook import rule_outlook
from scout.analysis.salary import compensation_facts, detect_period
from scout.analysis.skills import canonicalise, count_skills
from scout.analysis.stats import clean_company, demand_stats
from scout.schemas import (
    BriefDraft,
    CompFacts,
    DemandFacts,
    FactsSheet,
    HiringRequest,
    InsightDraft,
    PayMention,
    Posting,
    PostingExtraction,
    SkillCount,
    SkillFacts,
)

NOW = datetime(2026, 12, 13, tzinfo=UTC)
FIXTURES = Path(__file__).parent / "fixtures"


def P(id, title="Data Analyst", company="Acme", location="Bangalore", days=1, **kw):
    return Posting(id=id, title=title, company=company, location=location, created=NOW - timedelta(days=days), **kw)


def E(id, skills=(), relevant=True, pay=None):
    return PostingExtraction(posting_id=id, is_relevant=relevant, skills=list(skills), pay_in_text=pay)


# ------------------------------------------------------------------ dedupe
def test_dedupe_exact_and_near_duplicates():
    postings = [
        P("1", days=5),
        P("1", days=5),  # same id
        P("2", title="Data Analyst!", days=3),  # same normalised key as 1
        P("3", title="Data Analysts", days=2),  # newest near-dup of 1 and 2 (plural): the one kept
        P("4", company="Globex"),  # different company
        P("5", location="Pune"),  # same company, other city: kept
        P("6", title="Python Developer"),  # different job
    ]
    kept, removed = dedupe(postings)
    ids = {p.id for p in kept}
    assert ids == {"3", "4", "5", "6"}
    assert removed == 3


def test_title_prefilter_with_exclusions():
    ps = [P("1", "Software Engineer"), P("2", "Civil Engineer"), P("3", "Nurse"), P("4", "Senior Software Engineer")]
    kept, dropped = title_prefilter(ps, ["software engineer"], ["civil"])
    assert [p.id for p in kept] == ["1", "4"]
    assert dropped == 2


# ------------------------------------------------------------------ salary
def _messy():
    rows = json.loads((FIXTURES / "salary_messy.json").read_text(encoding="utf-8"))
    postings, ext = [], {}
    for r in rows:
        p = Posting(**r["posting"])
        postings.append(p)
        ext[p.id] = E(p.id, pay=PayMention(**r["pay_in_text"]) if r["pay_in_text"] else None)
    return postings, ext


def test_salary_mixed_periods_normalised():
    postings, ext = _messy()
    facts, assumptions = compensation_facts(postings, ext, "USD", "USD", "annual")
    assert facts.n_predicted_excluded == 1  # s4
    assert facts.n_outliers_removed == 1  # s7 at 1,000,000
    assert facts.n_with_pay == 5  # s1 s2 s3 s5 s6
    assert facts.n_converted_hourly == 1 and facts.n_converted_monthly == 2
    # values: 90000, 93600, 90000, 90000, 96000
    assert facts.median == pytest.approx(90000)
    assert facts.p25 == pytest.approx(90000) and facts.p75 == pytest.approx(93600)
    assert facts.disclosure_share == pytest.approx(5 / 8)
    assert any("predicted" in a for a in assumptions)


def test_salary_none_is_insufficient():
    postings = [P(str(i)) for i in range(10)]
    facts, assumptions = compensation_facts(postings, {}, "INR", "INR")
    assert facts.n_with_pay == 0 and facts.median is None and facts.p25 is None
    assert not any("disclose pay" in a for a in assumptions)  # stated once, by finalize


def test_salary_currency_conversion_and_inr_periods():
    assert detect_period(1500, "INR") == "hourly"
    assert detect_period(50_000, "INR") == "monthly"
    assert detect_period(900_000, "INR") == "annual"
    assert detect_period(150, "USD") == "hourly"
    postings = [P(str(i), salary_min=1_000_000, salary_max=1_000_000) for i in range(5)]
    facts, assumptions = compensation_facts(postings, {}, "INR", "USD")
    assert facts.n_currency_converted == 5
    assert facts.median == pytest.approx(1_000_000 * 0.0118)


# ------------------------------------------------------------------ skills
def test_skill_variants_counted_once_per_posting():
    ext = [
        E("1", ["Postgres", "PostgreSQL", "postgresql", "SQL"]),
        E("2", ["postgres", "Power BI"]),
        E("3", ["PowerBI", "python3"]),
        E("4", ["Postgres"], relevant=False),
    ]
    facts = count_skills(ext)
    counts = {s.skill: s.count for s in facts.top_skills}
    assert counts["PostgreSQL"] == 2
    assert counts["Power BI"] == 2
    assert counts["Python"] == 1
    assert facts.n_analysed == 3
    assert {"postgres", "postgresql"} <= set(facts.merged_variants["PostgreSQL"])


def test_canonicalise_aliases_and_fuzzy():
    assert canonicalise("React.js") == "React"
    assert canonicalise("node js") == "Node.js"
    assert canonicalise("k8s") == "Kubernetes"
    assert canonicalise("S3") == "S3"
    facts = count_skills([E("1", ["Stakeholder Management"]), E("2", ["stakeholder managment"])])
    assert facts.top_skills[0].count == 2


@pytest.mark.parametrize("raw,expected", [
    ("AI", "AI"), ("Artificial Intelligence", "AI"), ("artificial intelligence", "AI"), ("AI tools", "AI"),
    ("GenAI", "Generative AI"), ("Generative AI policy", "Generative AI"), ("generative ai platforms", "Generative AI"),
    ("Python frameworks", "Python"), ("Java 17", "Java"),
    ("Data engineering", "Data engineering"),  # stem is not a known skill: kept as written
])
def test_canonicalise_variants(raw, expected):
    assert canonicalise(raw) == expected


@pytest.mark.parametrize("raw", ["HackerRank", "LeetCode", "SaaS", "Full-stack", "Full Stack", "fullstack",
                                 "Software Development", "Technology", "LinkedIn"])
def test_non_skills_dropped(raw):
    assert canonicalise(raw) is None


def test_count_skills_merges_ai_and_drops_non_skills():
    facts = count_skills([E("1", ["AI", "SaaS", "Java"]), E("2", ["Artificial Intelligence", "HackerRank"]),
                          E("3", ["Generative AI policy", "Full-stack", "java"])])
    counts = {t.skill: t.count for t in facts.top_skills}
    assert counts == {"AI": 2, "Java": 2, "Generative AI": 1}


# ------------------------------------------------------------------ stats
def test_demand_stats():
    ps = [
        P("1", company="Acme Pvt Ltd", days=2),
        P("2", company="ACME", days=10),
        P("3", company="Globex Inc.", days=20),
        P("4", company=None, days=40),
    ]
    d = demand_stats(ps, n_fetched=10, duplicates_removed=3, now=NOW)
    assert d.n_relevant == 4
    assert d.recency == {"<=7d": 1, "8-14d": 1, "15-30d": 1, ">30d": 1, "unknown": 0}
    assert d.distinct_employers == 2
    assert d.top_employers[0].name == "Acme" and d.top_employers[0].count == 2
    assert d.top5_share == pytest.approx(3 / 4)
    assert d.fresh_share_14d == pytest.approx(0.5)
    assert clean_company("  ") == "Undisclosed"


# ------------------------------------------------------------------ confidence
def _facts(n_relevant=0, n_pay=0, med=None, p25=None, p75=None, n_analysed=0, top_count=0, **demand):
    return FactsSheet(
        demand=DemandFacts(n_relevant=n_relevant, **demand),
        comp=CompFacts(currency="INR", n_with_pay=n_pay, median=med, p25=p25, p75=p75),
        skills=SkillFacts(
            n_analysed=n_analysed,
            top_skills=[SkillCount(skill="SQL", count=top_count, share=0.5)] if top_count else [],
        ),
    )


@pytest.mark.parametrize("n,label", [(14, "Low"), (15, "Medium"), (49, "Medium"), (50, "High")])
def test_demand_confidence_boundaries(n, label):
    assert conf.confidence("demand", _facts(n_relevant=n), "demand.n_relevant")[0] == label


def test_comp_confidence_boundaries():
    tight = dict(med=100, p25=80, p75=140)  # spread 0.6 exactly -> still tight
    assert conf.confidence("compensation", _facts(n_pay=30, **tight), "comp.median")[0] == "High"
    assert conf.confidence("compensation", _facts(n_pay=29, **tight), "comp.median")[0] == "Medium"
    wide = dict(med=100, p25=50, p75=150)
    assert conf.confidence("compensation", _facts(n_pay=40, **wide), "comp.median")[0] == "Medium"
    assert conf.confidence("compensation", _facts(n_pay=10, **tight), "comp.median")[0] == "Medium"
    assert conf.confidence("compensation", _facts(n_pay=9, **tight), "comp.median")[0] == "Low"
    assert conf.confidence("compensation", _facts(), "comp.median")[0] == "Low"


def test_skills_confidence_boundaries_and_downgrade():
    assert conf.confidence("skills", _facts(n_analysed=40, top_count=15), "skills.top.0")[0] == "High"
    assert conf.confidence("skills", _facts(n_analysed=40, top_count=14), "skills.top.0")[0] == "Medium"
    assert conf.confidence("skills", _facts(n_analysed=15, top_count=5), "skills.top.0")[0] == "Medium"
    assert conf.confidence("skills", _facts(n_analysed=14, top_count=5), "skills.top.0")[0] == "Low"
    label, reason, n = conf.confidence("skills", _facts(n_analysed=40, top_count=15), "skills.top.0", True)
    assert label == "Medium" and "downgraded" in reason and n == 15
    assert conf.confidence("demand", _facts(n_relevant=20), "x", True)[0] == "Low"


# ------------------------------------------------------------------ outlook
def test_outlook_rules():
    assert rule_outlook(_facts(n_relevant=10), insufficient_data=True)[0] == "Hard to fill"
    hot = _facts(n_relevant=120, med=100, p25=60, p75=120, fresh_share_14d=0.6, distinct_employers=40)
    assert rule_outlook(hot, False)[0] == "Hard to fill"
    comp = _facts(n_relevant=80, med=100, p25=80, p75=120, fresh_share_14d=0.6, distinct_employers=30)
    assert rule_outlook(comp, False)[0] == "Competitive"
    label, signals = rule_outlook(_facts(n_relevant=40, distinct_employers=10), False)
    assert label == "Favourable" and "rule" in signals


# ------------------------------------------------------------------ formatting & number guard
def test_format_money():
    assert format_money(850_000, "INR") == "₹8.5 LPA"
    assert format_money(85_000, "USD") == "$85k"
    assert format_money(25, "USD", "hourly") == "$25/hr"
    assert format_money(95_000, "CHF") == "CHF 95k"


def _guard_facts():
    postings = [P(str(i), salary_min=800_000 + i * 10_000, salary_max=900_000 + i * 10_000) for i in range(6)]
    ext = [E(str(i), ["SQL", "Excel"]) for i in range(6)]
    req = HiringRequest(raw_text="x", role="Data Analyst", country_code="in")
    facts, _ = build_facts(
        postings, ext, req, country_code="in", n_fetched=10, duplicates_removed=4, max_days_old=30, now=NOW
    )
    return facts


def test_number_guard_accepts_facts_and_catches_inventions():
    facts = _guard_facts()
    median = facts.formatted["comp.median"]
    assert median == "₹8.8 LPA"
    ok = f"Median pay is {median} across {facts.formatted['comp.n_with_pay']} postings; SQL appears in 100% of them."
    assert check(ok, facts) == []
    assert check("Median pay is ₹8.8L, P25 and P75 shown.", facts) == []
    assert check("Median pay is ₹12 LPA.", facts) == ["₹12 LPA"]
    assert check("About 37 employers are hiring.", facts) == ["37"]
    assert check("Postings rose 55%.", facts) == ["55%"]


def test_check_draft_reports_fields():
    facts = _guard_facts()
    draft = BriefDraft(
        summary="There are 6 relevant postings.",
        insights=[
            InsightDraft(dimension="demand", fact_key="demand.n_relevant", finding="6 postings."),
            InsightDraft(dimension="compensation", fact_key="comp.median", finding="Median ₹99 LPA."),
            InsightDraft(dimension="skills", fact_key="skills.top.0", finding="SQL leads."),
        ],
        recommended_title="Data Analyst",
        lead_skills=["SQL", "Excel", "Python"],
        outlook_label="Favourable",
        outlook_reason="Only 6 postings.",
    )
    assert check_draft(draft, facts) == {"insights[1]": ["₹99 LPA"]}


@pytest.mark.parametrize("title", [
    "IND_Analyst_Statistical Modeling_Advance Quantitative Analysis",
    "Data-Analyst",
    "Analyst/Data Analyst",
    "Data Analyst|Remote",
    "Sr_Data_Analyst",
])
def test_title_prefilter_splits_separators(title):
    from scout.analysis.dedupe import _norm

    assert "_" not in _norm(title) and "|" not in _norm(title)
    kept, dropped = title_prefilter([P("1", title)], ["Data Analyst", "Analyst"], [])
    assert len(kept) == 1, title


def test_underscored_title_was_the_real_case():
    kept, _ = title_prefilter([P("1", "IND_Analyst_Statistical Modeling_Advance Quantitative Analysis")],
                              ["Data Analyst", "Business Analyst", "Data Analytics Specialist", "BI Analyst"], [])
    assert len(kept) == 1


@pytest.mark.parametrize("kept_title,other_title", [
    ("Senior IT Business Analyst", "SAP Senior Business Systems Analyst"),  # Zimmer Biomet, live run
    ("BI Data Analyst - Power Platform", "BI Analyst"),
    ("Data Analyst", "Senior Data Analyst"),
    ("Data Analyst - Bangalore", "Data Analyst"),
])
def test_near_dupe_must_not_merge_distinct_titles(kept_title, other_title):
    ps = [P("1", kept_title, company="Zimmer Biomet", days=1), P("2", other_title, company="Zimmer Biomet", days=2)]
    kept, removed = dedupe(ps)
    assert removed == 0 and len(kept) == 2


@pytest.mark.parametrize("a,b", [("Data Analyst", "Analyst, Data"), ("Senior Data Analyst", "Senior Data Analysts")])
def test_near_dupe_merges_reorders_and_plurals(a, b):
    kept, removed = dedupe([P("1", a, days=1), P("2", b, days=2)])
    assert removed == 1 and kept[0].id == "1"


def test_near_dupe_needs_same_company_and_location():
    assert dedupe([P("1", "Data Analysts"), P("2", "Data Analyst", company="Other")])[1] == 0
    assert dedupe([P("1", "Data Analysts"), P("2", "Data Analyst", location="Pune")])[1] == 0


# ------------------------------------------------------------------ employer normalisation
@pytest.mark.parametrize("raw, clean", [
    ("Oracle Corporation", "Oracle"), ("Oracle", "Oracle"), ("Compunnel Inc.", "Compunnel"),
    ("Fortive Corporation", "Fortive"), ("HP Inc.", "HP"), ("Acme, L.L.C.", "Acme"), ("Acme Co.", "Acme"),
    ("Infosys Pvt Ltd", "Infosys"), ("Accenture LLP", "Accenture"), ("Costco", "Costco"),
    ("Cognizant Technology Solutions", "Cognizant Technology Solutions"), ("Company", "Company"),
    ("", "Undisclosed"), (None, "Undisclosed"),
])
def test_clean_company_strips_trailing_legal_suffixes(raw, clean):
    from scout.analysis.employers import clean_company

    assert clean_company(raw) == clean


def test_company_key_merges_case_and_punctuation():
    from scout.analysis.employers import company_key

    assert company_key("ORACLE CORPORATION") == company_key("Oracle") == "oracle"
    assert company_key("Ernst & Young LLP") == "ernst & young"
    assert company_key("Compunnel, Inc.") == company_key("compunnel")


def test_cross_posts_with_suffix_variants_are_deduped_but_not_across_locations():
    ps = [
        P("1", "Software Engineer", company="Oracle", location="Austin", days=1),
        P("2", "Software Engineer", company="Oracle Corporation", location="Austin", days=2),
        P("3", "Software Engineer", company="ORACLE CORP.", location="Austin", days=3),
        P("4", "Software Engineer", company="Oracle Corporation", location="Dallas", days=1),
    ]
    kept, removed = dedupe(ps)
    assert [p.id for p in kept] == ["1", "4"] and removed == 2


def test_blank_companies_are_not_merged_with_each_other():
    ps = [P("1", "Software Engineer", company=None, location="Austin"),
          P("2", "Software Engineers", company="", location="Austin", days=2)]
    kept, _ = dedupe(ps)
    assert len(kept) == 2


def test_demand_stats_count_suffix_variants_as_one_employer():
    from scout.analysis.stats import demand_stats

    ps = [P("1", company="Oracle"), P("2", company="Oracle Corporation"), P("3", company="Fortive Corporation"),
          P("4", company="Fortive"), P("5", company="Compunnel Inc.")]
    d = demand_stats(ps, 5, 0, now=NOW)
    assert d.distinct_employers == 3
    assert {(e.name, e.count) for e in d.top_employers} == {("Oracle", 2), ("Fortive", 2), ("Compunnel", 1)}


# ------------------------------------------------------------------ pay by seniority
def _levels(spec):
    """spec: [(level, [annual pay, ...]), ...] -> postings with Adzuna pay and extractions with that level."""
    from scout.schemas import PostingExtraction

    postings, ext, i = [], {}, 0
    for level, pays in spec:
        for pay in pays:
            i += 1
            postings.append(P(str(i), salary_min=pay, salary_max=pay))
            ext[str(i)] = PostingExtraction(posting_id=str(i), is_relevant=True, seniority=level)
    return postings, ext


SPEC = [("senior", [150e3, 160e3, 170e3, 180e3, 190e3, 200e3]), ("junior", [80e3, 85e3, 90e3, 95e3, 100e3]),
        ("lead", [210e3, 220e3]), ("unknown", [120e3, 125e3, 130e3, 135e3, 140e3])]


def test_seniority_buckets_need_five_disclosed_postings():
    postings, ext = _levels(SPEC)
    facts, _ = compensation_facts(postings, ext, "USD", "USD")
    assert [(s.level, s.n_with_pay) for s in facts.by_seniority] == [("junior", 5), ("senior", 6)]  # lead: 2
    senior = next(s for s in facts.by_seniority if s.level == "senior")
    assert senior.median == pytest.approx(175e3)
    assert facts.n_with_pay == 18  # overall figures still use every level, unknown included


@pytest.mark.parametrize("requested, level, reason_part", [
    ("junior", "junior", "requested seniority"),
    ("any", "senior", "most common level; none requested"),
    ("lead", "senior", "too few lead postings disclose pay"),
])
def test_recommended_band_level(requested, level, reason_part):
    from scout.analysis.salary import band_basis

    postings, ext = _levels(SPEC)
    facts, _ = compensation_facts(postings, ext, "USD", "USD", requested_seniority=requested)
    chosen = next(s for s in facts.by_seniority if s.level == level)
    assert (facts.band_p25, facts.band_p75, facts.band_level) == (chosen.p25, chosen.p75, level)
    assert reason_part in facts.band_reason
    assert band_basis(facts).startswith(f"P25-P75 of {chosen.n_with_pay} {level} postings that disclose pay")


def test_band_falls_back_to_all_levels_when_no_level_has_enough():
    from scout.analysis.salary import band_basis

    postings, ext = _levels([("senior", [150e3, 160e3]), ("unknown", [100e3, 110e3, 120e3, 130e3])])
    facts, _ = compensation_facts(postings, ext, "USD", "USD")
    assert facts.by_seniority == [] and facts.band_level is None
    assert (facts.band_p25, facts.band_p75) == (facts.p25, facts.p75)
    assert "all levels" in band_basis(facts)


def test_seniority_pay_is_in_formatted_facts_and_passes_the_guard():
    from scout.schemas import HiringRequest

    postings, ext = _levels(SPEC)
    req = HiringRequest(raw_text="Software Engineer, Austin", role="Software Engineer", country_code="us")
    facts, _ = build_facts(postings, list(ext.values()), req, country_code="us", n_fetched=len(postings),
                           duplicates_removed=0, max_days_old=30, relevant_ids=[p.id for p in postings])
    f = facts.formatted
    assert f["comp.seniority.senior.n"] == "6" and f["comp.rec_band.level"] == "senior"
    sentence = (f"Senior roles pay a median of {f['comp.seniority.senior.median']}, with the middle half "
                f"between {f['comp.seniority.senior.band']}.")
    assert check(sentence, facts) == []
