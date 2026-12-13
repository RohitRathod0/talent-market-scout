"""End-to-end runs of the compiled graph with fake models and a fake job board. No network."""

import json
import re
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from langchain_core.messages import AIMessage
from langgraph.store.memory import InMemoryStore

from scout import cli, config
from scout.graph import build_graph, export_mermaid, make_checkpointer
from scout.nodes import collect as collect_mod
from scout.schemas import (
    BatchExtraction,
    BriefDraft,
    ClarityAssessment,
    HiringRequest,
    PostingExtraction,
    SearchPlan,
)
from scout.tools import adzuna

NOW = datetime.now(UTC)
SKILLS = ["SQL", "Excel", "Power BI", "Python", "Tableau"]


def posting(i, title="Data Analyst", where="Bangalore"):
    return {
        "id": f"{where[:3]}{i}", "title": title, "company": f"Employer {i}", "location": where,
        "created": (NOW - timedelta(days=i % 25)).isoformat(),
        "description": "Needs " + ", ".join(SKILLS[: 2 + i % 4]), "url": f"https://example.test/{i}",
        "salary_min": 600000 + (i % 7) * 50000 if i % 3 == 0 else None,
        "salary_max": 900000 + (i % 7) * 50000 if i % 3 == 0 else None,
        "salary_is_predicted": False, "contract_time": None, "contract_type": None, "category": None,
        "query_title": title,
    }


# ------------------------------------------------------------------ fake world
def text_of(messages):
    return "\n".join(str(m.content) for m in messages)


def parse(messages):
    t = text_of(messages)
    if "Engineer, Texas" in t:
        if "A: Software" in t:
            return HiringRequest(raw_text="", role="Software Engineer", role_family="software", location="Austin",
                                 country_code="us", location_scope="city")
        return HiringRequest(raw_text="", role="Engineer", location="Texas", country_code="us", location_scope="state")
    m = re.search(r"^(.+), (\w+)$", t.strip().splitlines()[-1])
    role, loc = (m.group(1), m.group(2)) if m else ("Data Analyst", "Bangalore")
    return HiringRequest(raw_text="", role=role, location=loc, country_code="in", location_scope="city")


def clarity(messages):
    t = text_of(messages)
    if '"role":"Engineer"' in t:
        return ClarityAssessment(is_clear=False, ambiguities=["discipline"],
                                 questions=["Which engineering discipline?", "All of Texas or one city?"])
    return ClarityAssessment(is_clear=True)


def plan_for(messages):
    t = text_of(messages)
    role = re.search(r'"role":"([^"]+)"', t).group(1)
    loc = re.search(r'"location":"([^"]+)"', t).group(1)
    cc = re.search(r'"country_code":"([^"]+)"', t).group(1)
    return SearchPlan(title_variants=[role], where=loc, country_code=cc, max_days_old=30, target_postings=150)


def extract(messages):
    ids = re.findall(r"^(\S+) \| ", messages[0].content, re.M)
    desc = dict(re.findall(r"^(\S+) \| .*\| Needs (.*)$", messages[0].content, re.M))
    return BatchExtraction(items=[PostingExtraction(posting_id=i, is_relevant=True,
                                                    skills=desc.get(i, "").split(", ")) for i in ids])


def draft(messages):
    facts = json.loads(messages[0].content.split("Facts sheet (JSON):\n", 1)[1])
    f = facts["formatted"]
    pay = f"median pay is {f['comp.median']}" if "comp.median" in f else "pay data is thin"
    top = f.get("skills.top.0", "SQL")
    skills = [f[k] for k in ("skills.top.0", "skills.top.1", "skills.top.2") if k in f] or ["SQL", "Excel", "Python"]
    return BriefDraft(
        summary=f"{f['demand.n_relevant']} relevant postings were found and {pay}.",
        insights=[
            {"dimension": "demand", "fact_key": "demand.n_relevant", "finding": f"{f['demand.n_relevant']} postings."},
            {"dimension": "compensation", "fact_key": "comp.n_with_pay",
             "finding": f"{f['comp.n_with_pay']} postings disclose pay."},
            {"dimension": "skills", "fact_key": "skills.top.0" if "skills.top.0" in f else "skills.n_analysed",
             "finding": f"{top} leads."},
        ],
        recommended_title="Data Analyst", lead_skills=skills, outlook_label="Competitive",
        outlook_reason=f"{f['demand.distinct_employers']} employers are hiring.",
    )


@pytest.fixture
def world(fake_models, monkeypatch):
    primary, _ = fake_models
    (primary.respond(HiringRequest, parse).respond(ClarityAssessment, clarity).respond(SearchPlan, plan_for)
     .respond(BatchExtraction, extract).respond(BriefDraft, draft))
    board: dict = {}
    calls: list = []

    def run_search(title, where, country_code, max_days_old=30, page=1, exclude=""):
        calls.append((title, where, page))
        items = board.get((title, where), [])[(page - 1) * 50: page * 50]
        return f"{len(items)} returned", items

    monkeypatch.setattr(adzuna, "run_search", run_search)
    monkeypatch.setattr(collect_mod, "run_search", run_search)
    return primary, board, calls


def tool_calls(*args):
    return AIMessage("", tool_calls=[{"name": "search_jobs", "id": uuid.uuid4().hex[:8],
                                      "args": {"title": t, "where": w, "country_code": "in", "page": p}}
                                     for t, w, p in args])


def new_graph(store=None):
    return build_graph(checkpointer=make_checkpointer(), store=store or InMemoryStore())


def resumes(log: cli.RunLog) -> list[str]:
    return [line for line in log.lines if "resume" in line]


# ------------------------------------------------------------------ tests
def test_clear_run_end_to_end(world, tmp_path):
    primary, board, calls = world
    board[("Data Analyst", "Bangalore")] = [posting(i) for i in range(120)]
    primary.script_tools(tool_calls(("Data Analyst", "Bangalore", 1), ("Data Analyst", "Bangalore", 2)),
                         tool_calls(("Data Analyst", "Bangalore", 3)))
    log = cli.RunLog()
    state = cli.run("Data Analyst, Bangalore", graph=new_graph(), run_log=log)
    brief = state["brief"]
    assert resumes(log) == []
    assert brief.run_notes.questions_asked == []
    assert brief.run_notes.postings_fetched == 120 and brief.run_notes.postings_analysed == 120
    assert {i.dimension for i in brief.insights} == {"demand", "compensation", "skills"}
    assert brief.recommendations.salary_band.min is not None
    assert len(calls) == 3
    cli.write_outputs(tmp_path, state, log)
    for name in ("brief.json", "brief.md", "questions.json", "postings.json", "run_log.txt"):
        assert (tmp_path / name).exists()
    q = json.loads((tmp_path / "questions.json").read_text(encoding="utf-8"))
    assert q["questions"] == [] and "no pause" in q["note"]
    assert "tool call search_jobs" in (tmp_path / "run_log.txt").read_text(encoding="utf-8")
    rows = json.loads((tmp_path / "postings.json").read_text(encoding="utf-8"))
    assert len(rows) == 120 and all(r["skills"] for r in rows)
    assert {"seniority", "work_mode", "pay_in_text", "relevant"} <= set(rows[0])
    # the top skill count in the brief can be re-derived from postings.json alone
    top = state["facts"].skills.top_skills[0]
    assert sum(top.skill in r["skills"] for r in rows if r["relevant"]) == top.count


def test_ambiguous_run_pauses_and_resumes(world):
    primary, board, _ = world
    board[("Software Engineer", "Austin")] = [posting(i, "Software Engineer", "Austin") for i in range(60)]
    log = cli.RunLog()
    state = cli.run("Engineer, Texas", answers=["Software", "Austin"], graph=new_graph(), run_log=log)
    assert len(resumes(log)) == 1
    qa = state["brief"].run_notes.questions_asked
    assert [q.answer for q in qa] == ["Software", "Austin"]
    assert state["brief"].role == "Software Engineer"


def test_plan_review_run_has_two_pauses(world):
    primary, board, _ = world
    board[("Software Engineer", "Austin")] = [posting(i, "Software Engineer", "Austin") for i in range(60)]
    log = cli.RunLog()
    state = cli.run("Engineer, Texas", review=True, approve_plan=True, answers={"x": "Software", "y": "Austin"},
                    graph=new_graph(), run_log=log)
    kinds = [line.split("resume ")[1].split(":")[0] for line in resumes(log)]
    assert kinds == ["clarification", "plan_review"]
    assert state["brief"].run_notes.plan_review == "approved"


def test_insufficient_data_run(world):
    primary, board, _ = world
    board[("Blockchain Auditor", "Pune")] = [posting(i, "Blockchain Auditor", "Pune") for i in range(8)]
    state = cli.run("Blockchain Auditor, Pune", graph=new_graph())
    brief = state["brief"]
    assert brief.run_notes.insufficient_data is True
    assert brief.run_notes.retries_used == 2
    assert all(i.confidence == "Low" for i in brief.insights)
    assert brief.hiring_outlook.label in ("Favourable", "Competitive", "Hard to fill")
    assert brief.run_notes.rule_outlook.startswith("Hard to fill")
    assert any("directional" in a for a in brief.run_notes.assumptions)


@respx.mock
def test_adzuna_down_still_produces_brief(fake_models, no_network_adzuna):
    primary, _ = fake_models
    (primary.respond(HiringRequest, parse).respond(ClarityAssessment, clarity).respond(SearchPlan, plan_for)
     .respond(BriefDraft, draft))
    respx.get(url__startswith=config.ADZUNA_BASE_URL).mock(return_value=httpx.Response(503))
    primary.script_tools(tool_calls(("Data Analyst", "Bangalore", 1)))
    state = cli.run("Data Analyst, Bangalore", graph=new_graph())
    brief = state["brief"]
    assert brief.run_notes.postings_analysed == 0
    assert all(i.confidence == "Low" and i.supporting_postings == 0 for i in brief.insights)
    assert any("ERROR" in e for e in brief.run_notes.errors)
    assert brief.run_notes.insufficient_data is True


def test_preferences_persist_across_threads(world):
    primary, board, _ = world
    board[("Data Analyst", "Bangalore")] = [posting(i) for i in range(40)]
    store = InMemoryStore()
    from scout.nodes.memory import namespace

    store.put(namespace("rohit"), "default", {"currency": "USD"})
    state = cli.run("Data Analyst, Bangalore", user_id="rohit", graph=new_graph(store))
    assert state["brief"].recommendations.salary_band.currency == "USD"
    assert any("saved preferences" in a for a in state["brief"].run_notes.assumptions)


def test_missing_config_exits_2(monkeypatch, capsys):
    monkeypatch.setattr(config, "get_settings", lambda: config.Settings(_env_file=None))
    assert cli.main(["Data Analyst, Bangalore"]) == cli.EXIT_CONFIG
    assert "PRIMARY_MODEL" in capsys.readouterr().out


def test_mermaid_export(tmp_path):
    text = export_mermaid(tmp_path / "graph.mmd")
    for node in ("intake", "clarify", "fetch_agent", "analyse_batch", "write_brief"):
        assert node in text


def test_too_few_relevant_after_analysis_broadens_without_reanalysing(world):
    """88 postings pass the fetch check but only 20 are relevant: broaden twice, flag insufficient,
    and never send the same posting to the model twice."""
    primary, board, calls = world
    # 20 exact titles (relevant by title match) + 68 borderline titles the model rejects
    first = [posting(i) if i < 20 else posting(i, title="Data Analytics Consultant") for i in range(88)]
    board[("Data Analyst", "Bangalore")] = first
    board[("Data Analyst", "")] = first[:40] + [posting(i, where="Whole") for i in range(200, 205)]
    relevant = {p["id"] for p in first[:20]}
    analysed: list[str] = []

    def extract_20(messages):
        ids = re.findall(r"^(\S+) \| ", messages[0].content, re.M)
        analysed.extend(ids)
        return BatchExtraction(items=[PostingExtraction(posting_id=i, is_relevant=i in relevant or i.startswith("Who"),
                                                        skills=["SQL"]) for i in ids])

    primary.respond(BatchExtraction, extract_20)
    primary.script_tools(tool_calls(("Data Analyst", "Bangalore", 1), ("Data Analyst", "Bangalore", 2)))
    log = cli.RunLog()
    state = cli.run("Data Analyst, Bangalore", graph=new_graph(), run_log=log)

    nodes = [line.split("NODE    ")[1] for line in log.lines if "NODE    " in line and "tool call" not in line]
    assert nodes.count("broaden") == 2
    assert nodes.count("merge_analysis") >= 3  # once per pass
    assert len(analysed) == len(set(analysed)), "a posting was analysed twice"
    assert set(analysed) == {p["id"] for p in first} | {f"Who{i}" for i in range(200, 205)}
    brief = state["brief"]
    assert brief.run_notes.insufficient_data is True
    assert brief.run_notes.retries_used == 2
    assert len(state["relevant_ids"]) == 25
    assert any("Only 25 relevant postings found after 2 broadened searches" in a for a in brief.run_notes.assumptions)
    assert any("Only 20 relevant postings found; search widened" in a for a in brief.run_notes.assumptions)
    assert all(i.confidence != "High" for i in brief.insights)


def test_enough_relevant_after_analysis_skips_broaden(world):
    primary, board, _ = world
    board[("Data Analyst", "Bangalore")] = [posting(i) for i in range(45)]
    log = cli.RunLog()
    state = cli.run("Data Analyst, Bangalore", graph=new_graph(), run_log=log)
    assert not any("broaden" in line for line in log.lines)
    assert state["brief"].run_notes.insufficient_data is False


def _plan_with_excludes(messages):
    plan = plan_for(messages)
    return plan.model_copy(update={"exclude_keywords": ["civil", "mechanical"]})


def test_clear_request_never_gets_excludes(world):
    primary, board, calls = world
    primary.respond(SearchPlan, _plan_with_excludes)  # the model tries to add excludes anyway
    board[("Data Analyst", "Bangalore")] = [posting(i) for i in range(40)] + [
        posting(99, title="Data Analyst - Civil Infrastructure")]
    state = cli.run("Data Analyst, Bangalore", graph=new_graph())
    assert state["plan"].exclude_keywords == []
    assert any("Ignored exclude keywords (civil, mechanical)" in e for e in state["brief"].run_notes.errors)
    assert "Ban99" in {p.id for p in state["postings"]}  # nothing was excluded


def test_clarified_request_applies_excludes_to_titles_only(world):
    primary, board, calls = world
    primary.respond(SearchPlan, _plan_with_excludes)
    software = [posting(i, "Software Engineer", "Austin") for i in range(40)]
    civil_title = posting(50, "Civil Engineer", "Austin") | {"query_title": "Software Engineer"}
    mentions_civil = posting(51, "Software Engineer", "Austin") | {
        "company": "Bridgeworks", "description": "Build software for civil and mechanical engineering clients"}
    board[("Software Engineer", "Austin")] = software + [civil_title, mentions_civil]
    state = cli.run("Engineer, Texas", answers=["Software", "Austin"], graph=new_graph())
    assert state["plan"].exclude_keywords == ["civil", "mechanical"]
    ids = {p.id for p in state["postings"]}
    assert "Aus50" not in ids  # "Civil Engineer" title excluded in code
    assert "Aus51" in ids  # a software title whose description mentions civil is kept


def test_relevance_source_in_outputs(world, tmp_path):
    primary, board, _ = world
    board[("Data Analyst", "Bangalore")] = [posting(i) for i in range(35)] + [
        posting(i, title="Data Analytics Consultant") for i in range(35, 40)]
    log = cli.RunLog()
    state = cli.run("Data Analyst, Bangalore", graph=new_graph(), run_log=log)
    assert state["brief"].run_notes.relevance == "35 relevant by title match, 5 by model judgement"
    assert "Relevance: 35 relevant by title match, 5 by model judgement" in state["brief_markdown"]
    cli.write_outputs(tmp_path, state, log)
    rows = json.loads((tmp_path / "postings.json").read_text(encoding="utf-8"))
    sources = {r["title"]: r["relevance_source"] for r in rows}
    assert sources == {"Data Analyst": "title_match", "Data Analytics Consultant": "llm"}
