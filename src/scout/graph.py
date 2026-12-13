"""Graph assembly: build_graph(checkpointer, store), the persistent store, and pause helpers."""

from __future__ import annotations

import inspect
import logging
import sqlite3
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore

from scout import config, schemas
from scout.nodes.analyse import analyse_batch, dispatch_batches, merge_analysis, route_after_merge
from scout.nodes.brief import compute_facts, finalize, write_brief
from scout.nodes.broaden import broaden
from scout.nodes.clarify import clarify
from scout.nodes.collect import collect, mark_insufficient, route_after_collect
from scout.nodes.fetch import fetch_agent, make_tool_node, route_after_fetch_agent
from scout.nodes.intake import intake, route_after_intake
from scout.nodes.memory import load_preferences, save_preferences
from scout.nodes.plan import plan, route_after_plan
from scout.nodes.review_plan import review_plan
from scout.state import ScoutState

log = logging.getLogger(__name__)

# Our Pydantic state types, allow-listed so checkpoints deserialise them without warnings.
_SCHEMA_TYPES = [
    ("scout.schemas", name)
    for name, obj in vars(schemas).items()
    if inspect.isclass(obj) and issubclass(obj, schemas.BaseModel) and obj.__module__ == "scout.schemas"
]


def make_checkpointer() -> InMemorySaver:
    """MemorySaver (InMemorySaver) that knows our state types."""
    return InMemorySaver(serde=JsonPlusSerializer(allowed_msgpack_modules=_SCHEMA_TYPES))


def get_store(path: str | None = None) -> BaseStore:
    """Persistent SQLite store (langgraph-checkpoint-sqlite) so preferences survive separate runs.

    Falls back to an in-memory store if the SQLite store can't be opened.
    """
    path = path or config.get_settings().store_path
    try:
        from langgraph.store.sqlite import SqliteStore

        Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        store = SqliteStore(conn)
        store.setup()
        return store
    except Exception as e:  # noqa: BLE001
        log.warning("SQLite store unavailable (%r); preferences will not persist across runs", e)
        return InMemoryStore()


def builder() -> StateGraph:
    g = StateGraph(ScoutState)
    g.add_node("load_preferences", load_preferences)
    g.add_node("intake", intake)
    g.add_node("clarify", clarify)
    g.add_node("plan", plan)
    g.add_node("review_plan", review_plan)
    g.add_node("fetch_agent", fetch_agent)
    g.add_node("tools", make_tool_node())
    g.add_node("collect", collect)
    g.add_node("broaden", broaden)
    g.add_node("mark_insufficient", mark_insufficient)
    g.add_node("analyse_batch", analyse_batch)
    g.add_node("merge_analysis", merge_analysis)
    g.add_node("compute_facts", compute_facts)
    g.add_node("write_brief", write_brief)
    g.add_node("finalize", finalize)
    g.add_node("save_preferences", save_preferences)

    g.add_edge(START, "load_preferences")
    g.add_edge("load_preferences", "intake")
    g.add_conditional_edges("intake", route_after_intake, ["plan", "clarify", "compute_facts"])
    g.add_edge("clarify", "intake")
    g.add_conditional_edges("plan", route_after_plan, ["review_plan", "fetch_agent"])
    g.add_edge("review_plan", "fetch_agent")
    g.add_conditional_edges("fetch_agent", route_after_fetch_agent, ["tools", "collect"])
    g.add_edge("tools", "fetch_agent")
    g.add_conditional_edges(
        "collect", route_after_collect, ["broaden", "mark_insufficient", "analyse_batch", "merge_analysis"]
    )
    g.add_edge("broaden", "fetch_agent")
    g.add_conditional_edges("mark_insufficient", dispatch_batches, ["analyse_batch", "merge_analysis"])
    g.add_edge("analyse_batch", "merge_analysis")
    g.add_conditional_edges("merge_analysis", route_after_merge, ["compute_facts", "broaden", "mark_insufficient"])
    g.add_edge("compute_facts", "write_brief")
    g.add_edge("write_brief", "finalize")
    g.add_edge("finalize", "save_preferences")
    g.add_edge("save_preferences", END)
    return g


def build_graph(checkpointer: Any = None, store: BaseStore | None = None):
    """Compiled graph with a checkpointer (default MemorySaver) and a store (default: persistent SQLite)."""
    return builder().compile(
        checkpointer=checkpointer if checkpointer is not None else make_checkpointer(),
        store=store if store is not None else get_store(),
    )


def make_config(thread_id: str, user_id: str = "local", review_plan: bool = False, max_postings: int | None = None):
    cfg = {"thread_id": thread_id, "user_id": user_id, "review_plan": review_plan}
    if max_postings:
        cfg["max_postings"] = max_postings
    return {"configurable": cfg, "recursion_limit": 100}


def pending_interrupt(graph, cfg: dict, result: dict | None = None) -> dict | None:
    """The payload of the pause the thread is waiting on, or None if it finished."""
    if result and result.get("__interrupt__"):
        return result["__interrupt__"][0].value
    snap = graph.get_state(cfg)
    interrupts = list(getattr(snap, "interrupts", ()) or ())
    if not interrupts:
        for task in getattr(snap, "tasks", ()) or ():
            interrupts += list(getattr(task, "interrupts", ()) or ())
    return interrupts[0].value if interrupts else None


def export_mermaid(path: str | Path = "docs/graph.mmd") -> str:
    text = builder().compile().get_graph().draw_mermaid()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")
    return text


# Module-level graph for LangGraph Studio (`langgraph dev`), which supplies its own checkpointer and store.
graph = builder().compile()
