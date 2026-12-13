import uuid

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command

from scout.nodes.clarify import clarify, normalise_answers
from scout.nodes.intake import intake, route_after_intake
from scout.nodes.memory import load_preferences, namespace, save_preferences
from scout.schemas import ClarityAssessment, HiringRequest
from scout.state import ScoutState


def mini_graph(store=None):
    """START -> load_preferences -> intake -> (clarify -> intake | plan stub) -> save_preferences -> END."""
    g = StateGraph(ScoutState)
    g.add_node("load_preferences", load_preferences)
    g.add_node("intake", intake)
    g.add_node("clarify", clarify)
    g.add_node("plan", lambda s: {})
    g.add_node("compute_facts", lambda s: {})
    g.add_node("save_preferences", save_preferences)
    g.add_edge(START, "load_preferences")
    g.add_edge("load_preferences", "intake")
    g.add_conditional_edges("intake", route_after_intake, ["plan", "clarify", "compute_facts"])
    g.add_edge("clarify", "intake")
    g.add_edge("plan", "save_preferences")
    g.add_edge("compute_facts", "save_preferences")
    g.add_edge("save_preferences", END)
    return g.compile(checkpointer=InMemorySaver(), store=store or InMemoryStore())


def cfg(user="u1"):
    return {"configurable": {"thread_id": str(uuid.uuid4()), "user_id": user}}


def _text(messages):
    return "\n".join(str(m.content) for m in messages)


def parse_responder(messages):
    t = _text(messages)
    if "Data Analyst, Bangalore" in t:
        return HiringRequest(raw_text="", role="Data Analyst", location="Bangalore", country_code="in",
                             location_scope="city")
    if "Engineer, Texas" in t:
        marker = "Clarifying questions and answers:"
        if marker in t and "A: Software" in t.split(marker)[-1]:
            return HiringRequest(raw_text="", role="Software Engineer", role_family="software", location="Austin",
                                 country_code="us", location_scope="city")
        return HiringRequest(raw_text="", role="Engineer", location="Texas", country_code="us",
                             location_scope="state")
    if "Analyst, Lagos" in t:
        return HiringRequest(raw_text="", role="Analyst", location="Lagos", country_code="ng")
    return HiringRequest(raw_text="")


def clarity_responder(messages):
    t = _text(messages)
    if '"role":"Software Engineer"' in t or '"role":"Data Analyst"' in t:
        return ClarityAssessment(is_clear=True)
    return ClarityAssessment(
        is_clear=False,
        ambiguities=["discipline", "scope of Texas"],
        questions=["Which engineering discipline?", "All of Texas or a specific city?"],
    )


@pytest.fixture
def scripted(fake_models):
    primary, _ = fake_models
    primary.respond(HiringRequest, parse_responder).respond(ClarityAssessment, clarity_responder)
    return primary


def test_clear_request_skips_pause(scripted):
    g, c = mini_graph(), cfg()
    out = g.invoke({"raw_request": "Data Analyst, Bangalore"}, c)
    assert "__interrupt__" not in out
    assert out["request"].role == "Data Analyst"
    assert out["clarify_rounds"] == 0
    assert out.get("qa_log", []) == []
    assert route_after_intake(out) == "plan"


def test_ambiguous_request_pauses_and_resumes(scripted):
    g, c = mini_graph(), cfg()
    out = g.invoke({"raw_request": "Engineer, Texas"}, c)
    payload = out["__interrupt__"][0].value
    assert payload["type"] == "clarification"
    assert 1 <= len(payload["questions"]) <= 3
    assert payload["round"] == 1
    answers = {payload["questions"][0]: "Software", payload["questions"][1]: "Austin"}
    out = g.invoke(Command(resume=answers), c)
    assert "__interrupt__" not in out
    assert [q.answer for q in out["qa_log"]] == ["Software", "Austin"]
    assert out["request"].role == "Software Engineer"
    assert out["request"].location == "Austin"


def test_vague_answers_twice_then_defaults(scripted):
    g, c = mini_graph(), cfg()
    out = g.invoke({"raw_request": "Engineer, Texas"}, c)
    assert "__interrupt__" in out
    out = g.invoke(Command(resume="idk"), c)
    assert out["__interrupt__"][0].value["round"] == 2
    out = g.invoke(Command(resume="any"), c)
    assert "__interrupt__" not in out  # no third pause
    assert out["clarify_rounds"] == 2
    assert len(out["qa_log"]) == 4
    assert out["request"].role == "Software Engineer"
    joined = " ".join(out["assumptions"])
    assert "most common reading" in joined and "all of 'Texas'" in joined


def test_preferences_fill_currency_and_are_saved(scripted):
    store = InMemoryStore()
    store.put(namespace("u1"), "default", {"currency": "USD"})
    g, c = mini_graph(store), cfg("u1")
    out = g.invoke({"raw_request": "Data Analyst, Bangalore"}, c)
    assert out["preferences"] == {"currency": "USD"}
    assert out["request"].currency == "USD"
    assert any("saved preferences" in a for a in out["assumptions"])
    saved = store.get(namespace("u1"), "default").value
    assert saved["currency"] == "USD" and saved["country_code"] == "in"


def test_unsupported_country_asks_once_then_ends_gracefully(scripted):
    g, c = mini_graph(), cfg()
    out = g.invoke({"raw_request": "Analyst, Lagos"}, c)
    q = out["__interrupt__"][0].value["questions"]
    assert len(q) == 1 and "does not cover" in q[0]
    out = g.invoke(Command(resume="Lagos please"), c)
    assert "__interrupt__" not in out
    assert out["unsupported_country"] is True
    assert any("No supported job data source" in a for a in out["assumptions"])


def test_llm_failure_degrades_to_generic_question(fake_models):
    primary, fallback = fake_models  # nothing scripted: every call fails
    g, c = mini_graph(), cfg()
    out = g.invoke({"raw_request": "something"}, c)
    assert out["__interrupt__"][0].value["questions"]
    assert out["errors"]


def test_normalise_answers_shapes():
    qs = ["a?", "b?"]
    assert normalise_answers(qs, {"a?": "x"}) == ["x", ""]
    assert normalise_answers(qs, ["x", "y"]) == ["x", "y"]
    assert normalise_answers(qs, "same") == ["same", "same"]
    assert normalise_answers(qs, None) == ["", ""]


def test_country_name_from_model_is_normalised(fake_models):
    primary, _ = fake_models
    primary.respond(HiringRequest, lambda m: HiringRequest(raw_text="", role="Welder", location="Houston",
                                                           country_code="USA", location_scope="city"))
    primary.respond(ClarityAssessment, lambda m: ClarityAssessment(is_clear=True))
    out = mini_graph().invoke({"raw_request": "Welder, Houston"}, cfg())
    assert out["request"].country_code == "us"
    assert "__interrupt__" not in out and not out.get("unsupported_country")
