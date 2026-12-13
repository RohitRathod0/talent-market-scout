"""collect: gather this attempt's tool artifacts, dedupe across attempts, prefilter titles, decide what next."""

from __future__ import annotations

from collections import Counter

from langchain_core.messages import ToolMessage

from scout import config
from scout.analysis.dedupe import dedupe, title_prefilter
from scout.nodes.plan import plan_summary
from scout.schemas import Posting
from scout.state import ScoutState
from scout.tools.adzuna import run_search


def _safety_net(state: ScoutState) -> tuple[list[Posting], list[str]]:
    """The model made no tool calls: run the plan directly, page 1 per title variant."""
    p = state["plan"]
    postings: list[Posting] = []
    errors = ["Model made no tool calls; executed plan directly."]
    for title in p.title_variants:
        content, artifact = run_search(title, p.where, p.country_code, p.max_days_old, 1, " ".join(p.exclude_keywords))
        if content.startswith("ERROR"):
            errors.append(f"search_jobs({title!r}) {content}")
        postings += [Posting.model_validate(d) for d in artifact]
    return postings, errors


def collect(state: ScoutState) -> dict:
    msgs = state.get("fetch_messages", [])[state.get("attempt_msg_start", 0):]
    tool_msgs = [m for m in msgs if isinstance(m, ToolMessage)]
    new: list[Posting] = []
    errors: list[str] = []
    for m in tool_msgs:
        if isinstance(m.content, str) and m.content.startswith("ERROR"):
            errors.append(f"search_jobs: {m.content}")
        new += [Posting.model_validate(d) for d in (m.artifact or [])]
    if not tool_msgs:
        new, errs = _safety_net(state)
        errors += errs

    plan = state["plan"]
    previous = state.get("postings", [])
    all_raw = state.get("raw_postings", []) + new
    unique, n_dupes = dedupe(all_raw)
    kept, n_dropped = title_prefilter(unique, plan.title_variants, plan.exclude_keywords)
    prev_ids = {p.id for p in previous}
    attempt = state.get("attempt", 0)
    entry = {
        "attempt": attempt,
        "plan_summary": plan_summary(plan),
        "tool_calls": len(tool_msgs),
        "fetched": len(new),
        "new_unique": sum(p.id not in prev_ids for p in kept),
        "title_filter_dropped": n_dropped,
        "per_title": dict(Counter(p.query_title for p in new)),
    }
    update: dict = {
        "raw_postings": new,
        "postings": kept,
        "duplicates_removed": n_dupes,
        "search_attempts": [entry],
    }
    if errors:
        update["errors"] = errors
    return update


def route_after_collect(state: ScoutState):
    """enough -> Send batches; too few with retries left -> broaden; else mark_insufficient."""
    from scout.nodes.analyse import dispatch_batches

    if len(state.get("postings", [])) >= config.MIN_POSTINGS:
        return dispatch_batches(state)
    if state.get("attempt", 0) < config.MAX_BROADEN_RETRIES:
        return "broaden"
    return "mark_insufficient"


def found_label(state: ScoutState) -> str:
    """'12 relevant postings' once the relevance check has run, else '12 postings'."""
    if "relevant_ids" in state:
        return f"{len(state['relevant_ids'])} relevant postings"
    return f"{len(state.get('postings', []))} postings"


def mark_insufficient(state: ScoutState) -> dict:
    """Reached from collect (too few postings) or from merge_analysis (too few relevant ones)."""
    return {
        "insufficient_data": True,
        "assumptions": [
            f"Only {found_label(state)} found after {config.MAX_BROADEN_RETRIES} broadened searches; "
            "findings are directional."
        ],
    }
