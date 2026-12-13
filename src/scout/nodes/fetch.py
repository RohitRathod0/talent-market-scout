"""fetch_agent: the model decides how to call the search_jobs tool to fill the plan."""

from __future__ import annotations

import logging

from langchain_core.messages import AIMessage, SystemMessage
from langgraph.prebuilt import ToolNode

from scout import config, prompts
from scout.llm import tool_model
from scout.state import ScoutState
from scout.tools.adzuna import search_jobs

log = logging.getLogger(__name__)
TOOLS = [search_jobs]


def make_tool_node() -> ToolNode:
    # The tool returns "ERROR: ..." strings for API failures; auth errors propagate (nothing can fix them).
    return ToolNode(TOOLS, messages_key="fetch_messages")


def _system(state: ScoutState) -> SystemMessage:
    p = state["plan"]
    return SystemMessage(
        prompts.FETCH_AGENT_SYSTEM.format(
            titles=", ".join(f'"{t}"' for t in p.title_variants),
            where=p.where,
            country_code=p.country_code,
            max_days_old=p.max_days_old,
            exclude=" ".join(p.exclude_keywords),
            target=p.target_postings,
            page_size=config.ADZUNA_PAGE_SIZE,
            max_calls=config.MAX_TOOL_CALLS_PER_ATTEMPT,
        )
    )


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return " ".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


def fetch_agent(state: ScoutState) -> dict:
    used = state.get("tool_calls_this_attempt", 0)
    remaining = config.MAX_TOOL_CALLS_PER_ATTEMPT - used
    if remaining <= 0:
        return {"fetch_messages": [AIMessage("Tool-call limit for this attempt reached; stopping.")]}
    try:
        ai = tool_model(TOOLS).invoke([_system(state), *state.get("fetch_messages", [])])
    except Exception as e:  # noqa: BLE001 - a dead model must not kill the run; collect's safety net takes over
        log.warning("fetch agent model failed: %r", e)
        return {
            "fetch_messages": [AIMessage("The fetch model failed; stopping this attempt.")],
            "errors": [f"Fetch agent model failed: {type(e).__name__}"],
        }
    update: dict = {}
    if len(ai.tool_calls) > remaining:
        # Rebuild the message so no unexecuted tool call is left dangling in the history.
        ai = AIMessage(content=_text(ai.content), tool_calls=ai.tool_calls[:remaining], id=ai.id)
        update["errors"] = [f"Tool-call cap ({config.MAX_TOOL_CALLS_PER_ATTEMPT}) reached; extra calls dropped."]
    update["fetch_messages"] = [ai]
    update["tool_calls_this_attempt"] = used + len(ai.tool_calls)
    return update


def route_after_fetch_agent(state: ScoutState) -> str:
    """tools while the last AI message asks for tool calls (already capped), else collect."""
    msgs = state.get("fetch_messages") or []
    last = msgs[-1] if msgs else None
    if isinstance(last, AIMessage) and last.tool_calls and (
        state.get("tool_calls_this_attempt", 0) <= config.MAX_TOOL_CALLS_PER_ATTEMPT
    ):
        return "tools"
    return "collect"
