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
    by_label(at.checkbox, "Review search plan before fetching").check()
    by_label(at.button, "Run").click().run()
    assert at.subheader[0].value == "Review the search plan"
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
