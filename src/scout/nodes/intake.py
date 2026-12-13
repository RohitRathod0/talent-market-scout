"""intake: parse the request (with any clarifying answers) and decide whether it is clear enough."""

from __future__ import annotations

import json
import re

from langchain_core.messages import HumanMessage, SystemMessage

from scout import config, prompts
from scout.llm import LLMStructuredOutputError, structured_call
from scout.schemas import QA, ClarityAssessment, HiringRequest
from scout.state import ScoutState

GENERIC_QUESTION_ROLE = "Which role are you hiring for (job title and discipline)?"
GENERIC_QUESTION_LOCATION = "Which city or region, and in which country, should I search?"
# Single-word roles whose most common reading is software (applied after clarification runs out).
SOFTWARE_DEFAULT_ROLES = {"engineer": "Software Engineer", "developer": "Software Developer",
                          "programmer": "Software Developer"}
_PERIOD_WORDS = re.compile(r"\b(annual|annually|yearly|per year|monthly|per month|hourly|per hour|/hr|lpa)\b", re.I)


def format_qa(qa_log: list[QA]) -> str:
    return "\n".join(f"- (round {q.round}) Q: {q.question}\n  A: {q.answer or '(no answer)'}" for q in qa_log)


def _user_text(state: ScoutState) -> str:
    return " ".join([state.get("raw_request", "")] + [q.answer for q in state.get("qa_log", [])])


def _parse(state: ScoutState) -> tuple[HiringRequest, list[str]]:
    raw = state.get("raw_request", "")
    system = prompts.INTAKE_PARSE.format(supported=", ".join(sorted(config.SUPPORTED_COUNTRIES)))
    msgs = [SystemMessage(system)]
    if state.get("qa_log"):
        msgs.append(SystemMessage(prompts.MERGE_ANSWERS.format(qa=format_qa(state["qa_log"]))))
    msgs.append(HumanMessage(raw))
    try:
        req = structured_call(HiringRequest, msgs, purpose="intake_parse")
        req.raw_text = raw
        return req, []
    except LLMStructuredOutputError as e:
        return HiringRequest(raw_text=raw), [f"Request parsing failed ({e}); asked generic questions."]


def _apply_preferences(req: HiringRequest, prefs: dict, user_text: str) -> list[str]:
    """Fill fields the user did not specify from saved preferences; return the assumptions made."""
    notes: list[str] = []
    if not req.currency and prefs.get("currency"):
        req.currency = prefs["currency"]
        notes.append(f"Currency {req.currency} taken from your saved preferences.")
    if prefs.get("pay_period") and prefs["pay_period"] != req.pay_period and not _PERIOD_WORDS.search(user_text):
        req.pay_period = prefs["pay_period"]
        notes.append(f"Pay period {req.pay_period} taken from your saved preferences.")
    if req.location and not req.country_code and prefs.get("country_code"):
        req.country_code = prefs["country_code"]
        notes.append(f"Country '{req.country_code}' taken from your saved preferences.")
    return notes


def _assess(state: ScoutState, req: HiringRequest) -> tuple[ClarityAssessment, list[str]]:
    msgs = [
        SystemMessage(
            prompts.CLARITY_CHECK.format(
                max_questions=config.MAX_QUESTIONS,
                request=state.get("raw_request", ""),
                parsed=req.model_dump_json(exclude={"raw_text"}),
            )
        )
    ]
    if state.get("qa_log"):
        msgs.append(SystemMessage(prompts.MERGE_ANSWERS.format(qa=format_qa(state["qa_log"]))))
    msgs.append(HumanMessage("Assess the request."))
    try:
        return structured_call(ClarityAssessment, msgs, purpose="clarity_check"), []
    except LLMStructuredOutputError as e:
        return ClarityAssessment(is_clear=False, ambiguities=["could not assess"]), [f"Clarity check failed ({e})."]


def _apply_defaults(req: HiringRequest, raw: str) -> list[str]:
    """Documented defaults used when clarification rounds run out and the request is still ambiguous."""
    notes: list[str] = []
    role = (req.role or "").strip()
    if role.lower() in SOFTWARE_DEFAULT_ROLES and req.role_family in (None, "", "engineering", "unknown"):
        req.role = SOFTWARE_DEFAULT_ROLES[role.lower()]
        req.role_family = "software"
        notes.append(f"Discipline still unclear; assumed '{req.role}' (the most common reading).")
    if not req.role:
        req.role = raw.split(",")[0].strip() or raw.strip()
        notes.append(f"Role still unclear; searched for '{req.role}' as written.")
    if req.location and req.location_scope in ("state", "unknown"):
        notes.append(f"Location scope still unclear; searched all of '{req.location}' as given.")
    if req.seniority == "any":
        notes.append("Seniority not specified; all levels included.")
    return notes


def intake(state: ScoutState) -> dict:
    rounds = state.get("clarify_rounds", 0)
    req, errors = _parse(state)
    req.country_code = config.normalise_country(req.country_code)  # "USA" -> "us" before any guard
    assumptions = _apply_preferences(req, state.get("preferences") or {}, _user_text(state))
    clarity, errs = _assess(state, req)
    errors += errs

    # deterministic guards on top of the LLM
    questions = list(clarity.questions)
    unsupported = bool(req.country_code) and req.country_code not in config.SUPPORTED_COUNTRIES
    if not req.role:
        clarity.is_clear = False
        if not questions:
            questions.append(GENERIC_QUESTION_ROLE)
    if not req.country_code:
        clarity.is_clear = False
        if not any("countr" in q.lower() or "where" in q.lower() for q in questions):
            questions.append(GENERIC_QUESTION_LOCATION)
    if unsupported:
        clarity.is_clear = False
        questions = [
            f"My job data source does not cover '{req.location or req.country_code}'. Which of these countries "
            f"should I search instead: {', '.join(sorted(config.SUPPORTED_COUNTRIES))}?"
        ]
    if clarity.is_clear:
        questions = []
    elif not questions:
        questions = [GENERIC_QUESTION_ROLE if not req.role else GENERIC_QUESTION_LOCATION]
    clarity.questions = questions[: config.MAX_QUESTIONS]

    update: dict = {"request": req, "clarity": clarity, "clarify_rounds": rounds}
    if unsupported and rounds >= 1:
        update["unsupported_country"] = True
        assumptions.append(
            f"No supported job data source covers '{req.location or req.country_code}'; no postings were fetched."
        )
    elif not clarity.is_clear and rounds >= config.MAX_CLARIFY_ROUNDS:
        assumptions += _apply_defaults(req, state.get("raw_request", ""))
        if not req.country_code:
            update["unsupported_country"] = True
            assumptions.append("Country could not be determined after clarification; no postings were fetched.")
    if assumptions:
        update["assumptions"] = assumptions
    if errors:
        update["errors"] = errors
    return update


def route_after_intake(state: ScoutState) -> str:
    """clear -> plan; ambiguous with rounds left -> clarify; rounds exhausted -> plan (defaults applied);
    no data source for the location -> compute_facts (a graceful, data-less brief)."""
    if state.get("unsupported_country"):
        return "compute_facts"
    if state["clarity"].is_clear:
        return "plan"
    if state.get("clarify_rounds", 0) < config.MAX_CLARIFY_ROUNDS:
        return "clarify"
    return "plan"


def request_summary(state: ScoutState) -> str:
    req = state.get("request")
    return json.dumps(req.model_dump(exclude={"raw_text"}) if req else {}, default=str)
