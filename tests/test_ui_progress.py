"""Stepper tracker: stage mapping against the real graph, and states driven by tasks-stream events."""

from scout.graph import build_graph, make_config
from scout.ui.progress import (
    CONDITIONAL,
    DONE,
    PENDING,
    RUNNING,
    SKIPPED,
    STAGE_OF,
    STAGES,
    WAITING,
    RunTracker,
    format_seconds,
    stepper_html,
)
from test_graph_e2e import new_graph, posting, world  # noqa: F401


def test_every_graph_node_is_in_exactly_one_stage():
    nodes = {n for n in build_graph().get_graph().nodes if not n.startswith("__")}
    mapped = [n for _, ns in STAGES for n in ns]
    assert sorted(mapped) == sorted(set(mapped))  # no node in two stages
    assert set(mapped) == nodes
    assert set(CONDITIONAL) <= nodes
    assert len(STAGES) == 6


class Clock:
    def __init__(self):
        self.t = 0.0
        self.n = 0

    def start(self, tr, name):
        self.n += 1
        self.t += 1
        tid = f"{name}-{self.n}"
        tr.on_event({"id": tid, "name": name, "triggers": ["x"]}, now=self.t)
        return tid

    def end(self, tr, tid, name, interrupts=()):
        self.t += 1
        tr.on_event({"id": tid, "name": name, "error": None, "interrupts": list(interrupts), "result": {}},
                    now=self.t)

    def node(self, tr, name, interrupts=()):
        self.end(tr, self.start(tr, name), name, interrupts)


def status(tr):
    return {v.name: v.status for v in tr.stages(now=999)}


def detail(tr, stage):
    return next(v.detail for v in tr.stages(now=999) if v.name == stage)


def test_running_then_done_and_skipped_conditionals():
    tr, c = RunTracker(), Clock()
    assert set(status(tr).values()) == {PENDING}
    c.node(tr, "load_preferences")
    tid = c.start(tr, "intake")
    assert status(tr)["Understand"] == RUNNING and status(tr)["Plan"] == PENDING
    c.end(tr, tid, "intake")
    c.node(tr, "plan")
    assert status(tr)["Understand"] == DONE
    assert "clarify skipped" in detail(tr, "Understand")
    c.node(tr, "fetch_agent")
    assert status(tr)["Plan"] == DONE and "review_plan skipped" in detail(tr, "Plan")
    assert status(tr)["Fetch"] == RUNNING and detail(tr, "Fetch") == "attempt 1"


def test_clarify_pause_is_waiting_then_resumes():
    tr, c = RunTracker(), Clock()
    c.node(tr, "load_preferences")
    c.node(tr, "intake")
    c.node(tr, "clarify", interrupts=[{"value": "q"}])
    assert tr.waiting_on() == "clarify"
    assert status(tr)["Understand"] == WAITING
    assert "waiting for your answers" in detail(tr, "Understand")
    assert "clarify" not in tr.completed_nodes()  # an interrupted run is not a completed node
    c.node(tr, "clarify")  # resumed
    assert tr.waiting_on() is None
    assert status(tr)["Understand"] == RUNNING
    assert "1 question round(s)" in detail(tr, "Understand")


def test_batches_and_attempts():
    tr, c = RunTracker(), Clock()
    for n in ("load_preferences", "intake", "plan", "fetch_agent", "tools", "fetch_agent", "collect"):
        c.node(tr, n)
    ids = [c.start(tr, "analyse_batch") for _ in range(3)]
    assert detail(tr, "Analyse") == "batch 0/3"
    c.end(tr, ids[0], "analyse_batch")
    assert detail(tr, "Analyse") == "batch 1/3" and status(tr)["Analyse"] == RUNNING
    for i in ids[1:]:
        c.end(tr, i, "analyse_batch")
    c.node(tr, "merge_analysis")
    c.node(tr, "broaden")  # too few relevant: second attempt, new analysis round
    c.node(tr, "fetch_agent")
    assert detail(tr, "Fetch").startswith("attempt 2") and "1 search round(s)" in detail(tr, "Fetch")
    c.node(tr, "collect")
    c.start(tr, "analyse_batch")
    assert detail(tr, "Analyse") == "batch 0/1"


def test_finish_marks_unvisited_stages_skipped():
    tr, c = RunTracker(), Clock()
    for n in ("load_preferences", "intake", "compute_facts", "write_brief", "finalize", "save_preferences"):
        c.node(tr, n)  # unsupported-country path: no plan, fetch or analysis
    tr.finish()
    s = status(tr)
    assert s["Plan"] == s["Fetch"] == s["Analyse"] == SKIPPED
    assert s["Write"] == DONE
    assert [n for n, _ in tr.node_timings()][:2] == ["load_preferences", "intake"]


def test_real_stream_drives_tracker_to_done(world):  # noqa: F811
    primary, board, _ = world
    board[("Data Analyst", "Bangalore")] = [posting(i) for i in range(90)]
    g, tr = new_graph(), RunTracker()
    for ev in g.stream({"raw_request": "Data Analyst, Bangalore"}, make_config("t", "u", False),
                       stream_mode="tasks"):
        tr.on_event(ev)
    tr.finish()
    s = status(tr)
    assert s["Understand"] == s["Plan"] == s["Fetch"] == s["Analyse"] == s["Compute"] == s["Write"] == DONE
    done, total = tr.batches()
    assert total >= 1 and done == total
    assert tr.completed_nodes()[-1] == "save_preferences"
    assert all(STAGE_OF[n] is not None for n in tr.completed_nodes())


def test_stepper_html_escapes_and_formats():
    tr = RunTracker()
    out = stepper_html(tr.stages())
    assert out.count('class="tms-step pending"') == 6
    assert "Understand" in out and "Write" in out
    assert format_seconds(None) == "" and format_seconds(2.34) == "2.3s" and format_seconds(75) == "1m 15s"
