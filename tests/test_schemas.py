from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from scout import config
from scout.schemas import (
    BriefDraft,
    ClarityAssessment,
    HiringOutlook,
    HiringRequest,
    InsightDraft,
    MarketBrief,
    Recommendations,
    RunNotes,
    SalaryBand,
    SearchPlan,
)
from scout.state import ScoutState


def test_hiring_request_defaults():
    r = HiringRequest(raw_text="Data Analyst, Bangalore", role="Data Analyst", location="Bangalore", country_code="in")
    assert r.seniority == "any" and r.work_mode == "any" and r.pay_period == "annual"


def test_hiring_request_rejects_bad_literal():
    with pytest.raises(ValidationError):
        HiringRequest(raw_text="x", seniority="principal")


def test_clarity_rejects_more_than_three_questions():
    ClarityAssessment(is_clear=False, questions=["a", "b", "c"])
    with pytest.raises(ValidationError):
        ClarityAssessment(is_clear=False, questions=["a", "b", "c", "d"])


def test_search_plan_title_variant_bounds():
    base = dict(where="", country_code="in", max_days_old=30, target_postings=150)
    SearchPlan(title_variants=["data analyst"], **base)
    with pytest.raises(ValidationError):
        SearchPlan(title_variants=[], **base)
    with pytest.raises(ValidationError):
        SearchPlan(title_variants=[str(i) for i in range(7)], **base)


def test_outlook_label_literal_enforced():
    HiringOutlook(label="Competitive", reason="many employers")
    with pytest.raises(ValidationError):
        HiringOutlook(label="Easy", reason="x")


def _draft(**over):
    d = dict(
        summary="s",
        insights=[InsightDraft(dimension=dim, fact_key="k", finding="f") for dim in ("demand", "compensation", "skills")],
        recommended_title="Data Analyst",
        lead_skills=["SQL", "Excel", "Python"],
        outlook_label="Favourable",
        outlook_reason="r",
    )
    d.update(over)
    return d


def test_brief_draft_bounds():
    BriefDraft(**_draft())
    with pytest.raises(ValidationError):
        BriefDraft(**_draft(insights=[]))
    with pytest.raises(ValidationError):
        BriefDraft(**_draft(lead_skills=["SQL"]))
    with pytest.raises(ValidationError):
        BriefDraft(**_draft(outlook_label="Meh"))


def test_market_brief_round_trip():
    b = MarketBrief(
        role="Data Analyst",
        location="Bangalore",
        generated_at=datetime.now(UTC),
        summary="s",
        insights=[],
        recommendations=Recommendations(
            job_title="Data Analyst", salary_band=SalaryBand(currency="INR", basis="insufficient data"), top_skills=[]
        ),
        hiring_outlook=HiringOutlook(label="Favourable", reason="r"),
        run_notes=RunNotes(),
    )
    assert MarketBrief.model_validate_json(b.model_dump_json()) == b


def test_state_documents_every_field():
    doc = ScoutState.__doc__
    for field in ScoutState.__annotations__:
        assert field in doc, f"{field} not documented"


def test_config_currency_and_fx():
    assert config.currency_for("IN") == "INR"
    assert config.currency_for("xx") is None
    assert config.convert_currency(100, "USD", "USD") == 100
    assert config.convert_currency(1, "GBP", "USD") == pytest.approx(config.FX_TO_USD["GBP"])


def test_provider_keys_exported_to_environment(monkeypatch):
    import os

    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "from-env")
    config.export_provider_keys(config.Settings(_env_file=None, groq_api_key="g", google_api_key="from-file"))
    assert os.environ["GROQ_API_KEY"] == "g"
    assert os.environ["GOOGLE_API_KEY"] == "from-env"  # a real environment variable wins


@pytest.mark.parametrize("raw,code", [
    ("USA", "us"), ("US", "us"), ("U.S.", "us"), ("United States", "us"), ("united states of america", "us"),
    ("UK", "gb"), ("United Kingdom", "gb"), ("England", "gb"), ("GB", "gb"),
    ("India", "in"), ("IN", "in"), ("Germany", "de"), ("Australia", "au"), ("new zealand", "nz"),
    (" Nigeria ", "nigeria"), ("", None), (None, None),
])
def test_normalise_country(raw, code):
    assert config.normalise_country(raw) == code


def test_every_supported_country_has_its_name():
    targets = set(config.COUNTRY_ALIASES.values())
    assert targets == set(config.SUPPORTED_COUNTRIES)
