import re
import uuid

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from conftest import load_fixture
from scout import config
from scout.nodes.analyse import analyse_batch, dispatch_batches, merge_analysis
from scout.schemas import BatchExtraction, HiringRequest, Posting, PostingExtraction
from scout.state import ScoutState

REQ = HiringRequest(raw_text="Data Analyst, Bangalore", role="Data Analyst", location="Bangalore", country_code="in")
ID_LINE = re.compile(r"^(\S+) \| ", re.M)


def postings_450():
    return [Posting.model_validate(d) for d in load_fixture("postings_450.json")]


def ids_in(messages) -> list[str]:
    return ID_LINE.findall(messages[0].content)


def extract_all(messages):
    return BatchExtraction(items=[PostingExtraction(posting_id=i, is_relevant=True, skills=["SQL"])
                                  for i in ids_in(messages)])


def analysis_graph():
    g = StateGraph(ScoutState)
    g.add_node("start", lambda s: {})
    g.add_node("analyse_batch", analyse_batch)
    g.add_node("merge_analysis", merge_analysis)
    g.add_edge(START, "start")
    g.add_conditional_edges("start", dispatch_batches, ["analyse_batch", "merge_analysis"])
    g.add_edge("analyse_batch", "merge_analysis")
    g.add_edge("merge_analysis", END)
    return g.compile(checkpointer=InMemorySaver())


def cfg():
    return {"configurable": {"thread_id": str(uuid.uuid4())}}


def test_450_postings_dispatch_12_batches_and_merge_all(fake_models):
    primary, _ = fake_models
    primary.respond(BatchExtraction, extract_all)
    postings = postings_450()
    sends = dispatch_batches({"postings": postings, "request": REQ})
    assert isinstance(sends, list) and all(isinstance(s, Send) for s in sends)
    assert len(sends) == 12  # ceil(450 / 40)
    assert max(len(s.arg["batch"]) for s in sends) == config.ANALYSIS_BATCH_SIZE

    out = analysis_graph().invoke({"postings": postings, "request": REQ}, cfg())
    assert primary.count("BatchExtraction") == 12
    assert len(out["batch_results"]) == 450
    assert {e.posting_id for e in out["batch_results"]} == {p.id for p in postings}
    assert out["n_analysed"] == 450 and len(out["relevant_ids"]) == 450


def test_batch_missing_ids_reasks_then_degrades(fake_models):
    primary, _ = fake_models
    batch = postings_450()[:10]

    def first(messages):  # covers only 5 of 10 -> below 90%
        return BatchExtraction(items=[PostingExtraction(posting_id=i, is_relevant=False) for i in ids_in(messages)[:5]]
                               + [PostingExtraction(posting_id="not-in-batch", is_relevant=True)])

    def second(messages):  # re-ask: returns 3 of the 5 missing
        assert len(ids_in(messages)) == 5
        return BatchExtraction(items=[PostingExtraction(posting_id=i, is_relevant=True) for i in ids_in(messages)[:3]])

    primary.queue(BatchExtraction, first, second)
    out = analyse_batch({"batch": batch, "batch_index": 0, "request": REQ})
    items = out["batch_results"]
    assert [e.posting_id for e in items] == [p.id for p in batch]  # unknown id dropped, order kept
    assert sum(not e.is_relevant for e in items) == 5
    degraded = items[8:]
    assert all(e.is_relevant and e.skills == [] for e in degraded)
    assert any("2 postings not analysed" in e for e in out["errors"])


def test_batch_total_failure_degrades(fake_models):
    batch = postings_450()[:4]  # nothing scripted: model fails every time
    out = analyse_batch({"batch": batch, "batch_index": 3, "request": REQ})
    assert len(out["batch_results"]) == 4
    assert len(out["errors"]) == 3


def test_zero_postings_goes_straight_to_merge(fake_models):
    assert dispatch_batches({"postings": [], "request": REQ}) == "merge_analysis"
    out = analysis_graph().invoke({"postings": [], "request": REQ}, cfg())
    assert out["n_analysed"] == 0 and out["relevant_ids"] == []
