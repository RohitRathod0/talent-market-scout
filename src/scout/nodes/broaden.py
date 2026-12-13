"""broaden: widen the search when too few postings were found (at most MAX_BROADEN_RETRIES times)."""

from __future__ import annotations

from langchain_core.messages import HumanMessage, SystemMessage

from scout import config, prompts
from scout.llm import LLMStructuredOutputError, structured_call
from scout.nodes.collect import found_label
from scout.nodes.plan import (
    MAX_TITLE_VARIANTS,
    apply_exclude_policy,
    clamp_plan,
    plan_summary,
    strip_seniority,
)
from scout.schemas import SearchPlan
from scout.state import ScoutState


def _dedupe_titles(titles: list[str]) -> list[str]:
    out: dict[str, str] = {}
    for t in titles:
        if t and t.lower() not in out:
            out[t.lower()] = t
    return list(out.values())


def enforce_ladder(old: SearchPlan, proposed: SearchPlan, attempt: int) -> SearchPlan:
    """Apply the broaden ladder in code, whatever the model proposed.

    Retry 1: keep location; drop seniority qualifiers; add broader/adjacent titles; 60 days.
    Retry 2: keep titles; widen location one level (or whole country); 90 days.
    """
    if attempt == 1:
        stripped = [strip_seniority(t) for t in old.title_variants]
        added = [strip_seniority(t) for t in proposed.title_variants]
        titles = _dedupe_titles(stripped + added)
        # keep the original titles first, then up to three new ones
        n_old = len(_dedupe_titles(stripped))
        titles = titles[: min(MAX_TITLE_VARIANTS + 1, n_old + 3)]
        return proposed.model_copy(
            update={"title_variants": titles, "where": old.where, "max_days_old": config.BROADEN_MAX_DAYS_OLD[0],
                    "country_code": old.country_code}
        )
    where = proposed.where.strip()
    if not old.where or where.lower() == old.where.lower():
        where = ""  # the model didn't widen: go to the whole country
    return proposed.model_copy(
        update={"title_variants": old.title_variants, "where": where, "max_days_old": config.BROADEN_MAX_DAYS_OLD[1],
                "country_code": old.country_code, "exclude_keywords": old.exclude_keywords}
    )


def broaden(state: ScoutState) -> dict:
    attempt = state.get("attempt", 0) + 1
    old = state["plan"]
    counts = (state.get("search_attempts") or [{}])[-1].get("per_title", {})
    step = (prompts.BROADEN_STEP_1 if attempt == 1 else prompts.BROADEN_STEP_2).format(
        max_days_old=config.BROADEN_MAX_DAYS_OLD[attempt - 1]
    )
    msgs = [
        SystemMessage(
            prompts.BROADEN.format(
                ladder=step,
                plan=old.model_dump_json(),
                counts=counts or "none",
                request=state["request"].model_dump_json(exclude={"raw_text"}),
            )
        ),
        HumanMessage("Return the broadened plan."),
    ]
    errors: list[str] = []
    try:
        proposed = structured_call(SearchPlan, msgs, purpose=f"broaden_{attempt}")
    except LLMStructuredOutputError as e:
        proposed = old
        errors.append(f"Broaden planner failed ({e}); widened in code.")
    new = clamp_plan(enforce_ladder(old, proposed, attempt), state.get("request"))
    new, note = apply_exclude_policy(new, state)
    if note:
        errors.append(note)

    n = found_label(state)
    if attempt == 1:
        note = (
            f"Only {n} found; search widened to titles {', '.join(new.title_variants)} "
            f"and the last {new.max_days_old} days."
        )
    else:
        frm = old.where or f"all of {old.country_code.upper()}"
        to = new.where or f"all of {new.country_code.upper()}"
        note = f"Still only {n}; search widened from {frm} to {to}, last {new.max_days_old} days."
    update: dict = {
        "plan": new,
        "attempt": attempt,
        "tool_calls_this_attempt": 0,
        "attempt_msg_start": len(state.get("fetch_messages", [])),
        "fetch_messages": [HumanMessage(f"Too few postings so far. Search again with the new plan: {plan_summary(new)}.")],
        "assumptions": [note],
    }
    if errors:
        update["errors"] = errors
    return update
