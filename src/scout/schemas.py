"""Every Pydantic model the agent uses.

Field descriptions matter: they are what the LLM sees when a model is used for structured output.
Numbers in the final brief come only from the code-computed ``FactsSheet``; the LLM writes prose
(``BriefDraft``) and code assembles the ``MarketBrief``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Seniority = Literal["intern", "junior", "mid", "senior", "lead", "any"]
WorkMode = Literal["remote", "onsite", "hybrid", "any"]
PayPeriod = Literal["annual", "monthly", "hourly"]
OutlookLabel = Literal["Favourable", "Competitive", "Hard to fill"]
ConfidenceLabel = Literal["High", "Medium", "Low"]
Dimension = Literal["demand", "compensation", "skills"]


# ---------------------------------------------------------------- intake & planning
class HiringRequest(BaseModel):
    """A hiring request parsed into structured fields."""

    raw_text: str = Field(description="The user's original request, verbatim.")
    role: str | None = Field(None, description="Job role as the user means it, e.g. 'Data Analyst'. Null if not stated.")
    role_family: str | None = Field(
        None, description="Broad discipline, e.g. 'software', 'civil', 'data', 'nursing'. Null if unclear."
    )
    location: str | None = Field(None, description="City, state or region as the user wrote it. Null if not stated.")
    country_code: str | None = Field(
        None, description="Two-letter lowercase Adzuna country code (in, us, gb, ca, au, de, ...). Null if unknown."
    )
    location_scope: Literal["city", "state", "country", "unknown"] = Field(
        "unknown", description="Whether the location is a city, a state/region, or a whole country."
    )
    seniority: Seniority = Field("any", description="Requested seniority, or 'any' if not stated.")
    work_mode: WorkMode = Field("any", description="remote / onsite / hybrid, or 'any' if not stated.")
    currency: str | None = Field(None, description="ISO 4217 currency the user wants pay reported in. Null if not stated.")
    pay_period: PayPeriod = Field("annual", description="Pay period the user wants pay reported in.")


class ClarityAssessment(BaseModel):
    """Whether a hiring request is specific enough to search for."""

    is_clear: bool = Field(description="True if role and location are specific enough to run a search.")
    ambiguities: list[str] = Field(default_factory=list, description="What is ambiguous and why.")
    questions: list[str] = Field(
        default_factory=list, max_length=3, description="1-3 targeted questions; empty if the request is clear."
    )


class SearchPlan(BaseModel):
    """How the agent will search the job board."""

    title_variants: list[str] = Field(
        min_length=1, max_length=6, description="Job title search terms: synonyms and seniority-qualified forms."
    )
    where: str = Field(description="Adzuna 'where' string, e.g. 'Bangalore'. Empty string means the whole country.")
    country_code: str = Field(description="Two-letter lowercase Adzuna country code.")
    max_days_old: int = Field(description="Only postings created within this many days.")
    target_postings: int = Field(description="How many postings to aim for in total.")
    exclude_keywords: list[str] = Field(
        default_factory=list, description="Words that disqualify a title, e.g. ['civil'] for a software engineer."
    )
    rationale: str = Field("", description="One or two sentences on why this plan.")


# ---------------------------------------------------------------- postings
class Posting(BaseModel):
    """A job posting normalised from Adzuna."""

    id: str
    title: str
    company: str | None = None
    location: str | None = None
    created: datetime | None = None
    description: str = ""
    url: str = ""
    salary_min: float | None = None
    salary_max: float | None = None
    salary_is_predicted: bool = False
    contract_time: str | None = None
    contract_type: str | None = None
    category: str | None = None
    query_title: str = Field("", description="Which title variant fetched this posting.")


class PayMention(BaseModel):
    """Pay explicitly stated in a posting's text."""

    min: float | None = Field(None, description="Lower bound as a plain number (e.g. 800000, not '8 LPA').")
    max: float | None = Field(None, description="Upper bound as a plain number. Null if only one value is given.")
    currency: str | None = Field(None, description="ISO 4217 code if stated or obvious from a symbol, else null.")
    period: Literal["annual", "monthly", "daily", "hourly", "unknown"] = Field(
        "unknown", description="Pay period as stated; 'unknown' if not stated."
    )


class PostingExtraction(BaseModel):
    """What the LLM extracts from one posting."""

    posting_id: str = Field(description="The posting id exactly as given.")
    is_relevant: bool = Field(description="True if the posting is for the requested role (not an adjacent role).")
    seniority: Literal["intern", "junior", "mid", "senior", "lead", "unknown"] = Field(
        "unknown", description="Seniority stated or clearly implied; 'unknown' otherwise."
    )
    work_mode: Literal["remote", "onsite", "hybrid", "unknown"] = Field(
        "unknown", description="Work mode stated in the posting; 'unknown' otherwise."
    )
    skills: list[str] = Field(
        default_factory=list,
        max_length=15,
        description="Skills as written: tools, languages, frameworks, certifications, domain skills. No soft skills.",
    )
    pay_in_text: PayMention | None = Field(None, description="Only if pay is explicitly stated in the text.")


class BatchExtraction(BaseModel):
    """Extractions for one batch of postings: one item per posting id."""

    items: list[PostingExtraction]


# ---------------------------------------------------------------- facts sheet (computed in code)
class EmployerCount(BaseModel):
    name: str
    count: int


class DemandFacts(BaseModel):
    n_fetched: int = 0
    n_dupes_removed: int = 0
    n_relevant: int = 0
    recency: dict[str, int] = Field(
        default_factory=dict, description="Posting counts by age bucket: '<=7d', '8-14d', '15-30d', '>30d', 'unknown'."
    )
    fresh_share_14d: float = 0.0
    median_age_days: float | None = None
    distinct_employers: int = 0
    top_employers: list[EmployerCount] = Field(default_factory=list)
    top5_share: float = 0.0
    sample_posting_ids: list[str] = Field(default_factory=list)
    # Relevant postings by the model's seniority level (including "unknown").
    seniority_mix: dict[str, int] = Field(default_factory=dict)


class SeniorityPay(BaseModel):
    """Pay for one seniority level (from the model's per-posting seniority), after outlier removal."""

    level: str
    n_with_pay: int
    median: float
    p25: float
    p75: float


class CompFacts(BaseModel):
    currency: str
    period: PayPeriod = "annual"
    n_with_pay: int = 0
    disclosure_share: float = 0.0
    n_predicted_excluded: int = 0
    n_outliers_removed: int = 0
    median: float | None = None
    p25: float | None = None
    p75: float | None = None
    min: float | None = None
    max: float | None = None
    n_converted_hourly: int = 0
    n_converted_monthly: int = 0
    n_converted_daily: int = 0
    n_currency_converted: int = 0
    sample_posting_ids: list[str] = Field(default_factory=list)
    # Levels with at least MIN_SALARY_SAMPLES disclosed-pay postings ("unknown" is never a level).
    by_seniority: list[SeniorityPay] = Field(default_factory=list)
    # The recommended band: one level's P25-P75 (requested level, else the most common), else all levels.
    band_p25: float | None = None
    band_p75: float | None = None
    band_level: str | None = None
    band_n: int = 0
    band_reason: str = ""


class SkillCount(BaseModel):
    skill: str
    count: int
    share: float
    sample_posting_ids: list[str] = Field(default_factory=list)


class SkillPair(BaseModel):
    a: str
    b: str
    count: int  # relevant postings that ask for both


class SkillFacts(BaseModel):
    n_analysed: int = 0
    top_skills: list[SkillCount] = Field(default_factory=list)
    top_pairs: list[SkillPair] = Field(default_factory=list)
    merged_variants: dict[str, list[str]] = Field(default_factory=dict)


class FactsSheet(BaseModel):
    """Every number the brief may use, computed in code."""

    demand: DemandFacts
    comp: CompFacts
    skills: SkillFacts
    formatted: dict[str, str] = Field(
        default_factory=dict, description="Pre-formatted values keyed by stable id, e.g. 'comp.median': '₹8.5 LPA'."
    )


# ---------------------------------------------------------------- LLM draft
class InsightDraft(BaseModel):
    dimension: Dimension = Field(description="Which dimension this insight is about.")
    fact_key: str = Field(description="The key in the facts sheet's 'formatted' map this insight rests on.")
    finding: str = Field(description="One sentence. Numbers only as written in 'formatted', verbatim.")


class BriefDraft(BaseModel):
    """The writer model's draft. Code attaches counts and confidence afterwards."""

    summary: str = Field(description="2-3 sentences for a recruiter. Numbers only from 'formatted', verbatim.")
    insights: list[InsightDraft] = Field(
        min_length=3, max_length=8, description="3-8 insights, at least one per dimension."
    )
    recommended_title: str = Field(description="The job title to post the role under.")
    lead_skills: list[str] = Field(
        min_length=3, max_length=8, description="3-8 skills for the JD, chosen only from the facts' top skills."
    )
    outlook_label: OutlookLabel = Field(description="Exactly one of Favourable / Competitive / Hard to fill.")
    outlook_reason: str = Field(description="One line that cites a signal from the facts.")


# ---------------------------------------------------------------- final brief
class Insight(BaseModel):
    dimension: Dimension
    finding: str
    confidence: ConfidenceLabel
    confidence_reason: str
    supporting_postings: int
    evidence_posting_ids: list[str] = Field(default_factory=list, max_length=5)


class SalaryBand(BaseModel):
    min: float | None = None
    max: float | None = None
    currency: str
    period: PayPeriod = "annual"
    basis: str = Field(description="'P25-P75 of N disclosed postings' or 'insufficient data'.")


class Recommendations(BaseModel):
    job_title: str
    salary_band: SalaryBand
    top_skills: list[str]


class HiringOutlook(BaseModel):
    label: OutlookLabel
    reason: str


class QA(BaseModel):
    question: str
    answer: str
    round: int


class RunNotes(BaseModel):
    questions_asked: list[QA] = Field(default_factory=list)
    plan_review: str | None = None
    search_attempts: list[dict] = Field(default_factory=list)
    retries_used: int = 0
    insufficient_data: bool = False
    postings_fetched: int = 0
    duplicates_removed: int = 0
    postings_analysed: int = 0
    date_range: str = ""
    assumptions: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    rule_outlook: str = ""
    relevance: str = Field("", description="How relevance was decided, e.g. '30 relevant by title match, 11 by model judgement'.")
    data_source: str = "Adzuna job search API"
    model: str = ""


class MarketBrief(BaseModel):
    role: str
    location: str
    generated_at: datetime
    summary: str
    insights: list[Insight]
    recommendations: Recommendations
    hiring_outlook: HiringOutlook
    run_notes: RunNotes
