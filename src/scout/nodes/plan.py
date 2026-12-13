"""plan: turn the structured request into a search plan (clamped in code)."""

from __future__ import annotations

import re

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from scout import config as conf
from scout import prompts
from scout.llm import LLMStructuredOutputError, structured_call
from scout.schemas import HiringRequest, SearchPlan
from scout.state import ScoutState

MAX_TITLE_VARIANTS = 5
_SENIORITY_WORDS = re.compile(r"\b(senior|sr|junior|jr|lead|principal|staff|intern|internship|mid|entry level)\b\.?",
                              re.I)


def strip_seniority(title: str) -> str:
    return re.sub(r"\s+", " ", _SENIORITY_WORDS.sub("", title)).strip(" -,")


def _target(cfg: RunnableConfig | None) -> int:
    override = ((cfg or {}).get("configurable") or {}).get("max_postings")
    return int(override) if override else conf.DEFAULT_TARGET_POSTINGS


def default_where(req: HiringRequest) -> str:
    if req.location_scope == "country" or not req.location:
        return ""
    if req.work_mode == "remote" and req.location_scope != "city":
        return ""
    return req.location


def default_plan(req: HiringRequest, target: int = conf.DEFAULT_TARGET_POSTINGS) -> SearchPlan:
    """Code-generated plan used when the planner model fails."""
    role = req.role or req.raw_text
    variants = [role]
    if req.seniority not in ("any", "mid"):
        variants.append(f"{req.seniority} {role}")
    return SearchPlan(
        title_variants=variants,
        where=default_where(req),
        country_code=req.country_code or "us",
        max_days_old=conf.DEFAULT_MAX_DAYS_OLD,
        target_postings=target,
        rationale="Default plan generated in code.",
    )


def clamp_plan(plan: SearchPlan, req: HiringRequest | None = None) -> SearchPlan:
    """Enforce limits the model may not change."""
    seen: dict[str, str] = {}
    for t in plan.title_variants:
        t = re.sub(r"\s+", " ", t).strip()
        if t and t.lower() not in seen:
            seen[t.lower()] = t
    titles = list(seen.values())[:MAX_TITLE_VARIANTS] or [(req.role if req and req.role else "jobs")]
    country = (req.country_code if req and req.country_code else plan.country_code).lower()
    return plan.model_copy(
        update={
            "title_variants": titles,
            "country_code": country,
            "max_days_old": max(1, min(int(plan.max_days_old), max(conf.BROADEN_MAX_DAYS_OLD))),
            "target_postings": max(conf.ADZUNA_PAGE_SIZE, min(int(plan.target_postings), conf.MAX_TARGET_POSTINGS)),
            "where": (plan.where or "").strip(),
            "exclude_keywords": [k.strip() for k in plan.exclude_keywords if k.strip()],
        }
    )


def apply_exclude_policy(p: SearchPlan, state: ScoutState) -> tuple[SearchPlan, str | None]:
    """Exclude keywords are allowed only when the request went through clarification (qa_log non-empty);
    otherwise the model is guessing at a disambiguation the user never asked for."""
    if p.exclude_keywords and not state.get("qa_log"):
        dropped = ", ".join(p.exclude_keywords)
        return p.model_copy(update={"exclude_keywords": []}), f"Ignored exclude keywords ({dropped}): request was not clarified."
    return p, None


def plan_summary(plan: SearchPlan) -> str:
    where = plan.where or f"all of {plan.country_code.upper()}"
    excl = f", excluding {', '.join(plan.exclude_keywords)}" if plan.exclude_keywords else ""
    return f"{' / '.join(plan.title_variants)} in {where}, last {plan.max_days_old} days, target {plan.target_postings}{excl}"


def plan(state: ScoutState, config: RunnableConfig) -> dict:
    req = state["request"]
    target = _target(config)
    msgs = [
        SystemMessage(
            prompts.PLAN.format(
                max_days_old=conf.DEFAULT_MAX_DAYS_OLD,
                target_postings=target,
                request=req.model_dump_json(exclude={"raw_text"}),
            )
        ),
        HumanMessage(f"Plan the search. Country code: {req.country_code}."),
    ]
    errors: list[str] = []
    try:
        p = structured_call(SearchPlan, msgs, purpose="plan")
        p = p.model_copy(update={"max_days_old": conf.DEFAULT_MAX_DAYS_OLD, "target_postings": target})
        if not p.where and default_where(req):
            p.where = default_where(req)
    except LLMStructuredOutputError as e:
        p = default_plan(req, target)
        errors.append(f"Planner failed ({e}); used a default plan.")
    p = clamp_plan(p, req)
    p, note = apply_exclude_policy(p, state)
    if note:
        errors.append(note)
    update = {
        "plan": p,
        "attempt": 0,
        "tool_calls_this_attempt": 0,
        "attempt_msg_start": len(state.get("fetch_messages", [])),
        "fetch_messages": [HumanMessage(f"Collect postings for this plan: {plan_summary(p)}.")],
    }
    if errors:
        update["errors"] = errors
    return update


def route_after_plan(state: ScoutState, config: RunnableConfig) -> str:
    return "review_plan" if ((config or {}).get("configurable") or {}).get("review_plan") else "fetch_agent"
