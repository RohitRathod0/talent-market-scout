"""Drive the real Streamlit script with fake models and a fake job board (Streamlit AppTest)."""

from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from scout import config
from test_graph_e2e import posting, world  # noqa: F401 - world is a fixture

APP = str(Path(__file__).resolve().parent.parent / "app" / "streamlit_app.py")


@pytest.fixture
def app_env(world, monkeypatch, tmp_path):  # noqa: F811
    settings = config.get_settings().model_copy(update={"store_path": str(tmp_path / "store.sqlite"), "app_passcode": ""})
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    st.cache_resource.clear()  # a fresh graph and store per test
    return world


def test_missing_config_shows_error(monkeypatch):
    monkeypatch.setattr(config, "get_settings", lambda: config.Settings(_env_file=None))
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert any("Configuration needed" in e.value for e in at.error)


def by_label(elements, label):
    return next(e for e in elements if e.label == label)


def test_clarify_pause_then_brief(app_env):
    primary, board, _ = app_env
    board[("Software Engineer", "Austin")] = [posting(i, "Software Engineer", "Austin") for i in range(60)]
    at = AppTest.from_file(APP, default_timeout=60).run()
    by_label(at.text_input, "Hiring request").input("Engineer, Texas")
    by_label(at.button, "Run").click().run()
    assert "A few questions" in at.subheader[0].value
    questions = [t for t in at.text_input if t.label != "User id"]
    questions[0].input("Software")
    questions[1].input("Austin")
    by_label(at.button, "Submit answers").click().run()
    assert not at.exception
    assert any("Software Engineer" in s.value for s in at.subheader)
    assert len(at.dataframe) >= 1


def test_plan_review_pause_with_edit(app_env):
    primary, board, calls = app_env
    board[("Data Analyst", "Mumbai")] = [posting(i, "Data Analyst", "Mumbai") for i in range(40)]
    at = AppTest.from_file(APP, default_timeout=60).run()
    by_label(at.text_input, "Hiring request").input("Data Analyst, Bangalore")
    by_label(at.toggle, "Review search plan before fetching").set_value(True)
    by_label(at.button, "Run").click().run()
    assert at.subheader[0].value == "Review the search plan"
    by_label(at.button, "Edit").click().run()
    by_label(at.text_input, "Where (empty = whole country)").input("Mumbai")
    by_label(at.button, "Save edits").click().run()
    assert not at.exception
    assert any(where == "Mumbai" for _, where, _ in calls)
    assert any(d.label == "Download JSON" for d in at.get("download_button"))


def test_passcode_gate_blocks_until_correct(app_env, monkeypatch):
    settings = config.get_settings().model_copy(update={"app_passcode": "open-sesame"})
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not any(t.label == "Hiring request" for t in at.text_input)
    gate = by_label(at.text_input, "Passcode")
    gate.input("wrong")
    at.button[0].click().run()
    assert any("Wrong passcode" in e.value for e in at.error)
    assert not any(t.label == "Hiring request" for t in at.text_input)
    by_label(at.text_input, "Passcode").input("open-sesame")
    at.button[0].click().run()
    assert not at.exception
    assert any(t.label == "Hiring request" for t in at.text_input)


def test_no_passcode_means_no_gate(app_env):
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not any(t.label == "Passcode" for t in at.text_input)
    assert any(t.label == "Hiring request" for t in at.text_input)


def test_empty_submit_warns_and_does_not_run(app_env):
    from scout.ui.inputs import EMPTY_WARNING

    at = AppTest.from_file(APP, default_timeout=30).run()
    by_label(at.button, "Run").click().run()
    assert any(w.value == EMPTY_WARNING for w in at.warning)
    assert at.session_state["thread_id"] is None
    by_label(at.text_input, "Hiring request").input("   ")
    by_label(at.button, "Run").click().run()
    assert any(w.value == EMPTY_WARNING for w in at.warning)
    assert at.session_state["thread_id"] is None


def test_single_click_runs_typed_request(app_env):
    """Typing then clicking Run once (no Enter, no rerun in between) starts the graph."""
    primary, board, _ = app_env
    board[("Data Analyst", "Bangalore")] = [posting(i) for i in range(40)]
    at = AppTest.from_file(APP, default_timeout=60).run()
    by_label(at.text_input, "Hiring request").input("Data Analyst, Bangalore")
    by_label(at.button, "Run").click().run()
    assert not at.exception
    assert at.session_state["thread_id"] is not None
    assert not at.warning


def test_example_pill_fills_the_request(app_env):
    from scout.ui.inputs import EXAMPLES

    at = AppTest.from_file(APP, default_timeout=30).run()
    at.pills[0].set_value(EXAMPLES[2]).run()
    assert by_label(at.text_input, "Hiring request").value == EXAMPLES[2]
    assert at.pills[0].value is None  # the pill clears so it can be picked again


def test_empty_state_only_before_first_run(app_env):
    from scout.ui.inputs import PREVIEW_CARDS

    primary, board, _ = app_env
    board[("Data Analyst", "Bangalore")] = [posting(i) for i in range(40)]
    at = AppTest.from_file(APP, default_timeout=60).run()
    shown = [m.value for m in at.markdown]
    assert all(f"**{title}**" in shown for title, _ in PREVIEW_CARDS)
    by_label(at.text_input, "Hiring request").input("Data Analyst, Bangalore")
    by_label(at.button, "Run").click().run()
    by_label(at.sidebar.button, "New run").click().run()
    assert not any(m.value == f"**{PREVIEW_CARDS[0][0]}**" for m in at.markdown)


def test_hero_and_sidebar(app_env):
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert at.title[0].value.endswith("Talent Market Scout")
    assert any("Adzuna" in b.proto.label for b in at.get("badge")) or any(
        "Adzuna" in m.value for m in at.markdown)
    assert any(e.label == "How it works" for e in at.sidebar.expander)
    assert not at.exception


def test_plan_card_shows_plan_and_approve_runs(app_env):
    primary, board, calls = app_env
    board[("Data Analyst", "Bangalore")] = [posting(i) for i in range(40)]
    at = AppTest.from_file(APP, default_timeout=60).run()
    by_label(at.text_input, "Hiring request").input("Data Analyst, Bangalore")
    by_label(at.toggle, "Review search plan before fetching").set_value(True)
    by_label(at.button, "Run").click().run()
    shown = " ".join(m.value for m in at.markdown)
    assert "**Data Analyst**" in shown and "**IN**" in shown  # role and country, read-only
    assert "tms-step waiting" in shown  # the stepper shows the Plan stage waiting
    assert not calls  # nothing fetched before approval
    by_label(at.button, "Approve").click().run()
    assert not at.exception and calls
    assert "tms-step done" in " ".join(m.value for m in at.markdown)


def test_plan_card_cancel_returns_to_view(app_env):
    at = AppTest.from_file(APP, default_timeout=60).run()
    by_label(at.text_input, "Hiring request").input("Data Analyst, Bangalore")
    by_label(at.toggle, "Review search plan before fetching").set_value(True)
    by_label(at.button, "Run").click().run()
    by_label(at.button, "Edit").click().run()
    assert any(t.label == "Where (empty = whole country)" for t in at.text_input)
    by_label(at.button, "Cancel").click().run()
    assert any(b.label == "Approve" for b in at.button)


def test_clarify_pause_shows_waiting_stepper(app_env):
    at = AppTest.from_file(APP, default_timeout=60).run()
    by_label(at.text_input, "Hiring request").input("Engineer, Texas")
    by_label(at.button, "Run").click().run()
    shown = " ".join(m.value for m in at.markdown)
    assert "tms-step waiting" in shown and "waiting for your answers" in shown


def test_results_dashboard(app_env):
    from scout.ui.dashboard import TABS

    primary, board, _ = app_env
    board[("Data Analyst", "Bangalore")] = [posting(i) for i in range(60)]
    at = AppTest.from_file(APP, default_timeout=60).run()
    by_label(at.text_input, "Hiring request").input("Data Analyst, Bangalore")
    by_label(at.button, "Run").click().run()
    assert not at.exception
    assert [t.label for t in at.tabs] == list(TABS)
    assert len(at.metric) == 8
    assert any(c.value.startswith("Computed from ") and "brief generated at" in c.value for c in at.caption)
    assert any(e.label.startswith("✓ Done in") for e in at.expander)
    assert not any("tms-step running" in m.value for m in at.markdown)
    assert any(d.label == "Download as Markdown" for d in at.get("download_button"))
    attempts = next(t.value for t in at.table if t.value.index.name == "Attempt")
    assert list(attempts.index)[0] == 1 and "Plan" in attempts.columns  # 1-based, full text in st.table
    filt = by_label(at.text_input, "Filter postings")
    filt.input("zzz-no-match").run()
    assert any(c.value.startswith("Showing 0 of ") for c in at.caption)


def test_trace_shows_plan_edits(app_env):
    primary, board, _ = app_env
    board[("Data Analyst", "Mumbai")] = [posting(i, "Data Analyst", "Mumbai") for i in range(40)]
    at = AppTest.from_file(APP, default_timeout=60).run()
    by_label(at.text_input, "Hiring request").input("Data Analyst, Bangalore")
    by_label(at.toggle, "Review search plan before fetching").set_value(True)
    by_label(at.button, "Run").click().run()
    by_label(at.button, "Edit").click().run()
    by_label(at.text_input, "Where (empty = whole country)").input("Mumbai")
    by_label(at.button, "Save edits").click().run()
    assert not at.exception
    frames = [d.value for d in at.dataframe]
    diff = next(f for f in frames if list(f.columns) == ["Field", "Original", "Edited"])
    assert diff.to_dict("records") == [{"Field": "Location", "Original": "Bangalore", "Edited": "Mumbai"}]
    assert any("Stage" in f.columns for f in frames) and any("Node" in f.columns for f in frames)


def test_run_limit_blocks_new_runs_after_the_cap(app_env, monkeypatch):
    from scout.ui_helpers import run_limit_message

    settings = config.get_settings().model_copy(update={"app_max_runs": 1})
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    primary, board, _ = app_env
    board[("Data Analyst", "Bangalore")] = [posting(i) for i in range(40)]
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert any(c.value == "1 of 1 runs left in this session." for c in at.caption)
    by_label(at.text_input, "Hiring request").input("Data Analyst, Bangalore")
    by_label(at.button, "Run").click().run()
    assert not at.exception and at.session_state["runs_used"] == 1
    by_label(at.button, "New run").click().run()  # starting over does not reset the count
    assert any(i.value == run_limit_message(1) for i in at.info)
    assert not any(t.label == "Hiring request" for t in at.text_input)
    assert at.session_state["thread_id"] is None


def test_no_run_limit_when_zero(app_env, monkeypatch):
    settings = config.get_settings().model_copy(update={"app_max_runs": 0})
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not any("runs left" in c.value for c in at.caption)
    assert any(t.label == "Hiring request" for t in at.text_input)
