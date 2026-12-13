import uuid
from datetime import UTC, datetime, timedelta

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from scout import config
from scout.nodes import collect as collect_mod
from scout.nodes.broaden import broaden
from scout.nodes.collect import collect, mark_insufficient, route_after_collect
from scout.nodes.fetch import fetch_agent, make_tool_node, route_after_fetch_agent
from scout.nodes.plan import plan, route_after_plan
from scout.nodes.review_plan import apply_decision, review_plan
from scout.schemas import HiringRequest, SearchPlan
from scout.state import ScoutState
from scout.tools import adzuna

NOW = datetime.now(UTC)
REQ = HiringRequest(raw_text="Data Analyst, Bangalore", role="Data Analyst", location="Bangalore",
                    country_code="in", location_scope="city")
PLAN = SearchPlan(title_variants=["Data Analyst", "Business Analyst"], where="Bangalore", country_code="in",
                  max_days_old=30, target_postings=150)


def posting_dict(i, title="Data Analyst", company=None, query_title="Data Analyst"):
    return {
        "id": f"p{i}", "title": title, "company": company or f"Company {i}", "location": "Bangalore",
        "created": (NOW - timedelta(days=i % 20)).isoformat(), "description": "SQL, Excel", "url": f"https://x/{i}",
        "salary_min": None, "salary_max": None, "salary_is_predicted": False, "contract_time": None,
        "contract_type": None, "category": None, "query_title": query_title,
    }


@pytest.fixture
def fake_search(monkeypatch):
    """Replace the Adzuna call: results[(title, where, page)] -> list of posting dicts."""
    calls = []
    results: dict = {}

    def run(title, where, country_code, max_days_old=30, page=1, exclude=""):
        calls.append({"title": title, "where": where, "page": page, "max_days_old": max_days_old})
        items = results.get((title, where, page), [])
        return f"title={title!r}: {len(items)} returned", items

    monkeypatch.setattr(adzuna, "run_search", run)
    monkeypatch.setattr(collect_mod, "run_search", run)
    return results, calls


def tc(*calls):
    return AIMessage("", tool_calls=[
        {"name": "search_jobs", "id": f"c{uuid.uuid4().hex[:6]}",
         "args": {"title": t, "where": w, "country_code": "in", "page": pg}} for t, w, pg in calls
    ])


def fetch_graph():
    g = StateGraph(ScoutState)
    g.add_node("plan", plan)
    g.add_node("review_plan", review_plan)
    g.add_node("fetch_agent", fetch_agent)
    g.add_node("tools", make_tool_node())
    g.add_node("collect", collect)
    g.add_node("broaden", broaden)
    g.add_node("mark_insufficient", mark_insufficient)
    g.add_node("analyse_batch", lambda s: {})
    g.add_node("merge_analysis", lambda s: {})
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", route_after_plan, ["review_plan", "fetch_agent"])
    g.add_edge("review_plan", "fetch_agent")
    g.add_conditional_edges("fetch_agent", route_after_fetch_agent, ["tools", "collect"])
    g.add_edge("tools", "fetch_agent")
    g.add_conditional_edges("collect", route_after_collect, ["broaden", "mark_insufficient", "analyse_batch",
                                                             "merge_analysis"])
    g.add_edge("broaden", "fetch_agent")
    g.add_edge("mark_insufficient", "merge_analysis")
    g.add_edge("analyse_batch", "merge_analysis")
    g.add_edge("merge_analysis", END)
    return g.compile(checkpointer=InMemorySaver())


def cfg(**extra):
    return {"configurable": {"thread_id": str(uuid.uuid4()), "user_id": "t", **extra}}


@pytest.fixture
def models(fake_models):
    primary, _ = fake_models
    primary.respond(SearchPlan, lambda m: PLAN)
    return primary


def test_two_tool_calls_collected_and_deduped(models, fake_search):
    results, calls = fake_search
    results[("Data Analyst", "Bangalore", 1)] = [posting_dict(i) for i in range(25)]
    # Business Analyst page shares 5 ids with the first page -> duplicates
    results[("Business Analyst", "Bangalore", 1)] = [posting_dict(i, "Business Analyst", query_title="Business Analyst")
                                                     for i in range(20, 40)]
    models.script_tools(tc(("Data Analyst", "Bangalore", 1), ("Business Analyst", "Bangalore", 1)))
    out = fetch_graph().invoke({"raw_request": "x", "request": REQ}, cfg())
    assert len(calls) == 2
    assert len(out["raw_postings"]) == 45
    assert len(out["postings"]) == 40
    assert out["duplicates_removed"] == 5
    assert out["search_attempts"][0]["tool_calls"] == 2
    assert out.get("insufficient_data") is not True


def test_no_tool_calls_triggers_safety_net(models, fake_search):
    results, calls = fake_search
    results[("Data Analyst", "Bangalore", 1)] = [posting_dict(i) for i in range(40)]
    out = fetch_graph().invoke({"raw_request": "x", "request": REQ}, cfg())  # model replies "done"
    assert [c["title"] for c in calls] == ["Data Analyst", "Business Analyst"]
    assert len(out["postings"]) == 40
    assert any("no tool calls" in e for e in out["errors"])


def test_too_few_postings_broadens_twice_then_insufficient(models, fake_search):
    results, calls = fake_search
    results[("Data Analyst", "Bangalore", 1)] = [posting_dict(i) for i in range(5)]
    models.queue(SearchPlan,
                 SearchPlan(title_variants=["Senior Data Analyst", "Data Specialist", "Reporting Analyst"],
                            where="Bangalore", country_code="in", max_days_old=30, target_postings=150),
                 SearchPlan(title_variants=["anything"], where="Bangalore", country_code="in", max_days_old=30,
                            target_postings=150))
    # queue[0] is used by plan, so put PLAN first
    models.queues["SearchPlan"].appendleft(PLAN)
    out = fetch_graph().invoke({"raw_request": "x", "request": REQ}, cfg())
    assert out["attempt"] == 2
    assert len(out["search_attempts"]) == 3
    assert out["insufficient_data"] is True
    p = out["plan"]
    assert p.where == "" and p.max_days_old == 90  # retry 2: widened to the whole country
    assert "Data Specialist" in p.title_variants and "Senior Data Analyst" not in p.title_variants
    assert models.count("SearchPlan") == 3  # plan + 2 broadens
    assert any("Only 5 postings found after" in a for a in out["assumptions"])
    assert any("widened from Bangalore to all of IN" in a for a in out["assumptions"])


def test_tool_call_cap_enforced(models, fake_search, monkeypatch):
    monkeypatch.setattr(config, "MAX_TOOL_CALLS_PER_ATTEMPT", 3)
    results, calls = fake_search
    many = tc(*[("Data Analyst", "Bangalore", pg) for pg in range(1, 6)])
    models.script_tools(many, tc(("Data Analyst", "Bangalore", 9)))
    out = fetch_graph().invoke({"raw_request": "x", "request": REQ}, cfg())
    assert [c["page"] for c in calls[:3]] == [1, 2, 3]
    assert not any(c["page"] in (4, 5) for c in calls)  # the two calls over the cap never ran
    assert 9 in [c["page"] for c in calls]  # the next attempt starts with a fresh budget
    assert any("cap" in e for e in out["errors"])


def test_plan_review_approve_and_structured_edit(models, fake_search):
    results, _ = fake_search
    results[("Data Analyst", "Bangalore", 1)] = [posting_dict(i) for i in range(40)]
    g, c = fetch_graph(), cfg(review_plan=True)
    out = g.invoke({"raw_request": "x", "request": REQ}, c)
    payload = out["__interrupt__"][0].value
    assert payload["type"] == "plan_review" and payload["plan"]["where"] == "Bangalore"
    out = g.invoke(Command(resume={"action": "approve"}), c)
    assert out["plan_review"] == "approved"

    g, c = fetch_graph(), cfg(review_plan=True)
    g.invoke({"raw_request": "x", "request": REQ}, c)
    out = g.invoke(Command(resume={"action": "edit", "plan": {"where": "Mumbai", "bogus": 1}}), c)
    assert "Mumbai" in out["search_attempts"][0]["plan_summary"]  # first fetch used the edited plan
    assert out["plan_review"].startswith("edited") and "Mumbai" in out["plan_review"]
    assert any("bogus" in e for e in out["errors"])


def test_plan_review_free_text_and_invalid_edit(models):
    edited = PLAN.model_copy(update={"title_variants": ["Data Analyst", "BI Analyst"]})
    models.queue(SearchPlan, edited)
    new, note, errors = apply_decision(PLAN, "add BI Analyst instead of business analyst", REQ)
    assert new.title_variants == ["Data Analyst", "BI Analyst"] and note.startswith("edited")
    same, note, errors = apply_decision(PLAN, {"action": "edit", "plan": {"title_variants": []}}, REQ)
    assert same == PLAN and "rejected" in note and errors
    assert apply_decision(PLAN, "ok", REQ)[1] == "approved"


def test_planner_failure_uses_default_plan(fake_models, fake_search):
    results, calls = fake_search  # no SearchPlan scripted -> planner fails
    out = fetch_graph().invoke({"raw_request": "x", "request": REQ}, cfg())
    assert out["plan"].title_variants[0] == "Data Analyst"
    assert any("default plan" in e for e in out["errors"])
