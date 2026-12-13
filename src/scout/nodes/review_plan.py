"""review_plan: optional second pause where the user approves or edits the search plan."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.types import interrupt
from pydantic import ValidationError

from scout import prompts
from scout.llm import LLMStructuredOutputError, structured_call
from scout.nodes.plan import clamp_plan, plan_summary
from scout.schemas import SearchPlan
from scout.state import ScoutState

APPROVE_WORDS = {"", "approve", "approved", "ok", "okay", "yes", "y", "looks good", "go", "lgtm"}


def _diff(old: SearchPlan, new: SearchPlan) -> str:
    a, b = old.model_dump(), new.model_dump()
    changed = [f"{k}: {a[k]!r} -> {b[k]!r}" for k in b if a.get(k) != b[k] and k != "rationale"]
    return "; ".join(changed) or "no changes"


def apply_decision(plan: SearchPlan, decision: Any, request=None) -> tuple[SearchPlan, str, list[str]]:
    """Return (plan, plan_review note, errors) for a resume value."""
    errors: list[str] = []
    if isinstance(decision, dict):
        action = str(decision.get("action", "approve")).lower()
        if action == "approve":
            return plan, "approved", errors
        if action == "edit":
            partial = decision.get("plan") or {}
            known = set(SearchPlan.model_fields)
            unknown = sorted(set(partial) - known)
            if unknown:
                errors.append(f"Plan edit: ignored unknown fields {unknown}.")
            merged = plan.model_dump() | {k: v for k, v in partial.items() if k in known}
            try:
                new = clamp_plan(SearchPlan.model_validate(merged), request)
            except ValidationError as e:
                errors.append(f"Plan edit rejected as invalid: {e.errors()[0]['msg']}")
                return plan, "edit rejected; original plan kept", errors
            return new, f"edited: {_diff(plan, new)}", errors
        errors.append(f"Plan review: unknown action {action!r}; plan approved as is.")
        return plan, "approved", errors

    text = "" if decision is None else str(decision).strip()
    if text.lower() in APPROVE_WORDS:
        return plan, "approved", errors
    msgs = [
        SystemMessage(prompts.PLAN_EDIT.format(plan=plan.model_dump_json(), edit=text)),
        HumanMessage("Return the updated plan."),
    ]
    try:
        new = clamp_plan(structured_call(SearchPlan, msgs, purpose="plan_edit"), request)
    except LLMStructuredOutputError as e:
        errors.append(f"Could not apply the plan edit ({e}); original plan kept.")
        return plan, f"edit failed ({text!r}); original plan kept", errors
    return new, f"edited ({text!r}): {_diff(plan, new)}", errors


def review_plan(state: ScoutState) -> dict:
    # No side effects before interrupt(): this node re-runs from the top on resume.
    plan = state["plan"]
    decision = interrupt({"type": "plan_review", "plan": plan.model_dump(), "summary": plan_summary(plan)})
    new, note, errors = apply_decision(plan, decision, state.get("request"))
    update: dict = {"plan": new, "plan_review": note}
    if new != plan:
        update["fetch_messages"] = [HumanMessage(f"The user edited the plan. Use this plan: {plan_summary(new)}.")]
    if errors:
        update["errors"] = errors
    return update
