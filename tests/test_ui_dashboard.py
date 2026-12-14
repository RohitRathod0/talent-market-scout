"""Dashboard data helpers: they reshape existing state only, so their output must equal the facts."""

from datetime import UTC, datetime

from langchain_core.messages import AIMessage

from scout.graph import make_config
from scout.schemas import Posting
from scout.ui import data
from scout.ui.progress import RunTracker
from test_graph_e2e import new_graph, posting, world  # noqa: F401


def finished_state(world, n=60):  # noqa: F811
    primary, board, _ = world
    board[("Data Analyst", "Bangalore")] = [posting(i) for i in range(n)]
    g, cfg = new_graph(), make_config("t-dash", "u", False)
    tracker = RunTracker()
    for ev in g.stream({"raw_request": "Data Analyst, Bangalore"}, cfg, stream_mode="tasks"):
        tracker.on_event(ev)
    tracker.finish()
    return g.get_state(cfg).values, tracker


def test_metrics_and_charts_equal_the_facts(world):  # noqa: F811
    state, _ = finished_state(world)
    facts, brief = state["facts"], state["brief"]
    m = {x.label: x.value for x in data.metric_items(facts, brief)}
    assert m["Relevant postings"] == facts.formatted["demand.n_relevant"]
    assert m["Companies hiring"] == str(facts.demand.distinct_employers)
    assert m["Postings analysed"] == str(brief.run_notes.postings_analysed)
    pay = data.pay_range_rows(facts)
    if facts.comp.median is None:
        assert pay == [] and m[f"Median pay ({facts.comp.period})"] == data.NO_PAY
    else:
        assert {r["stat"]: r["value"] for r in pay}["Median"] == facts.comp.median
    assert [r["postings"] for r in data.employer_rows(facts)] == [e.count for e in facts.demand.top_employers]
    assert [r["share"] for r in data.skill_rows(facts)] == [s.share for s in facts.skills.top_skills]
    assert sum(r["postings"] for r in data.recency_rows(facts)) == sum(facts.demand.recency.values())
    cap = data.provenance_caption(brief, facts)
    assert cap.startswith(f"Computed from {facts.demand.n_relevant} relevant postings · brief generated at ")


def test_posting_rows_and_filter(world):  # noqa: F811
    state, _ = finished_state(world)
    rows = data.posting_rows(state)
    assert len(rows) == len(state["postings"])
    assert sum(r["Relevant"] for r in rows) == len(state["relevant_ids"])
    assert {r["Decided by"] for r in rows if r["Relevant"]} <= {"title rule", "model"}
    assert all(r["Link"].startswith("http") for r in rows)
    one = rows[0]["Company"]
    assert all(one.lower() in (r["Company"] + r["Title"] + r["Location"] + r["Skills"]).lower()
               for r in data.filter_rows(rows, one, relevant_only=False))
    assert data.filter_rows(rows, "zzz-no-match", relevant_only=False) == []


def test_raw_salary_marks_estimates():
    ts = datetime(2026, 12, 1, tzinfo=UTC)
    real = Posting(id="1", title="A", url="https://x/1", created=ts, salary_min=500000, salary_max=700000)
    est = Posting(id="2", title="B", url="https://x/2", created=ts, salary_min=600000, salary_max=600000,
                  salary_is_predicted=True)
    assert data._raw_salary(real, "INR") == "INR 500,000–700,000"
    assert data._raw_salary(est, "INR") == "INR 600,000 (estimate, excluded)"
    assert data._raw_salary(Posting(id="3", title="C", url="https://x/3"), "INR") == ""


def test_plan_diff_and_query_rows():
    original = {"title_variants": ["Data Analyst"], "where": "Bangalore", "country_code": "in",
                "max_days_old": 30, "target_postings": 150, "exclude_keywords": []}
    final = dict(original, where="Mumbai", title_variants=["Data Analyst", "BI Analyst"])
    diff = data.plan_diff(original, final)
    assert diff == [{"Field": "Title variants", "Original": "Data Analyst", "Edited": "Data Analyst, BI Analyst"},
                    {"Field": "Location", "Original": "Bangalore", "Edited": "Mumbai"}]
    assert data.plan_diff(None, final) == [] and data.plan_diff(original, original) == []
    msg = AIMessage("", tool_calls=[{"name": "search_jobs", "id": "c1",
                                      "args": {"title": "Data Analyst", "where": "Bangalore", "page": 2}}])
    assert data.query_rows([msg]) == [{"tool": "search_jobs", "title": "Data Analyst", "where": "Bangalore",
                                       "page": "2"}]


def test_summary_line_and_busy_time_excludes_pauses():
    tr = RunTracker()
    tr.on_event({"id": "a", "name": "intake", "triggers": ["x"]}, now=0)
    tr.on_event({"id": "a", "name": "intake", "error": None, "interrupts": []}, now=2)
    tr.on_event({"id": "b", "name": "clarify", "triggers": ["x"]}, now=2)
    tr.on_event({"id": "b", "name": "clarify", "error": None, "interrupts": [1]}, now=3)
    # user thinks for 100 s
    tr.on_event({"id": "c", "name": "tools", "triggers": ["x"]}, now=103)
    tr.on_event({"id": "c", "name": "tools", "error": None, "interrupts": []}, now=105)
    for i, (s, _e) in enumerate(((105, 110), (106, 112))):  # two parallel batches overlap
        tr.on_event({"id": f"bt{i}", "name": "analyse_batch", "triggers": ["x"]}, now=s)
    for i, (_s, e) in enumerate(((105, 110), (106, 112))):
        tr.on_event({"id": f"bt{i}", "name": "analyse_batch", "error": None, "interrupts": []}, now=e)
    tr.finish()
    assert tr.busy_seconds() == 3 + 2 + 7  # 0-3, 103-105, 105-112
    assert tr.summary_line() == "✓ Done in 12.0s · 1 search round · 2 batches"


def test_every_chart_builds_a_valid_vega_spec():
    from scout.ui import charts

    pay = [{"stat": k, "value": v, "label": f"${v / 1000:.0f}k"}
           for k, v in (("Min", 90e3), ("P25", 140e3), ("Median", 165e3), ("P75", 190e3), ("Max", 240e3))]
    specs = [
        charts.pay_range_chart(pay),
        charts.pay_range_chart([r for r in pay if r["stat"] not in ("Min", "Max")]),
        charts.bar_chart([{"employer": "Acme", "postings": 3}], "employer", "postings", "Relevant postings"),
        charts.bar_chart([{"skill": "SQL", "share": 0.4, "postings": 8}], "skill", "share", "Share", percent=True),
        charts.bar_chart([{"age": "0–7 days", "postings": 2, "order": 0}], "age", "postings", "Postings",
                         sort=["0–7 days"]),
    ]
    for chart in specs:
        assert chart.to_dict()["$schema"].startswith("https://vega.github.io/schema/vega-lite/")


def test_pay_chart_has_exactly_one_amber_highlight_the_median():
    import json

    from scout.ui import charts
    from scout.ui.theme import ACCENT, HIGHLIGHT

    pay = [{"stat": k, "value": v, "label": str(v)}
           for k, v in (("Min", 1.0), ("P25", 2.0), ("Median", 3.0), ("P75", 4.0), ("Max", 5.0))]
    spec = charts.pay_range_chart(pay).to_dict()
    layers = spec["layer"]
    amber = [lyr for lyr in layers if json.dumps(lyr["mark"]).count(HIGHLIGHT)]
    assert len(amber) == 1 and amber[0]["mark"]["type"] == "tick"
    median_data = spec["datasets"][amber[0]["data"]["name"]]
    assert [r["stat"] for r in median_data] == ["Median"]
    bars = charts.bar_chart([{"skill": "SQL", "share": 0.4, "postings": 8}], "skill", "share", "Share",
                            percent=True).to_dict()
    assert bars["mark"]["color"] == ACCENT and HIGHLIGHT not in json.dumps(bars)


def test_no_indigo_left_in_ui_code():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    files = [*(root / "src" / "scout" / "ui").glob("*.py"), root / "src" / "scout" / "ui_helpers.py",
             root / "app" / "streamlit_app.py", root / ".streamlit" / "config.toml"]
    old = re.compile(r"4F46E5|4b3fd6|EEF0FF|C7CBFA|F5F6FF|E0E3FF|F5F6FB|violet", re.IGNORECASE)
    assert [str(f) for f in files if old.search(f.read_text(encoding="utf-8"))] == []


def test_logo_svg_is_flat_40x40_with_one_amber_bar():
    import base64
    import xml.etree.ElementTree as ET

    from scout.ui.theme import ACCENT, HIGHLIGHT, LOGO_DATA_URL, LOGO_SVG

    root = ET.fromstring(LOGO_SVG)
    assert root.get("viewBox") == "0 0 40 40"
    ns = "{http://www.w3.org/2000/svg}"
    assert not list(root.iter(f"{ns}text"))
    assert "Gradient" not in LOGO_SVG and "<text" not in LOGO_SVG
    bars = list(root.iter(f"{ns}rect"))
    assert len(bars) == 3
    heights = [float(b.get("height")) for b in bars]
    assert heights == sorted(heights)  # ascending
    assert [b.get("fill") for b in bars] == [ACCENT, ACCENT, HIGHLIGHT]  # tallest is amber
    assert next(root.iter(f"{ns}circle")).get("stroke") == ACCENT
    assert base64.b64decode(LOGO_DATA_URL.split(",", 1)[1]).decode() == LOGO_SVG


def test_outlook_badge_colours():
    from scout.ui.theme import OUTLOOK_STYLES, outlook_badge_html

    assert OUTLOOK_STYLES["Favourable"][0] == "#0F766E"
    assert OUTLOOK_STYLES["Competitive"][0] == "#D97706"
    assert OUTLOOK_STYLES["Hard to fill"][0] == "#B45454"
    out = outlook_badge_html("Hard to fill", "<few> postings")
    assert "#B45454" in out and "&lt;few&gt;" in out
