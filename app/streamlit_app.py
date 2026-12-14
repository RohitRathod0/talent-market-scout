"""Streamlit UI for Talent Market Scout. Run: streamlit run app/streamlit_app.py"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

import streamlit as st
from langgraph.types import Command

# Make ``scout`` importable even if the package was not pip-installed (e.g. a hosted deployment).
_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from scout.ui.theme import LOGO_DATA_URL  # noqa: E402
from scout.ui_helpers import (  # noqa: E402
    answers_payload,
    load_secrets,
    passcode_ok,
    run_limit_message,
    runs_left,
)

st.set_page_config(page_title="Talent Market Scout", page_icon=LOGO_DATA_URL, layout="wide")

# Deployment secrets (Streamlit Community Cloud) -> os.environ, before settings are read: provider
# SDKs read their keys from the environment. Locally there is no secrets file and .env is used instead.
try:
    load_secrets(st.secrets)
except Exception:  # noqa: BLE001 - no secrets file locally is fine
    pass

from scout import config  # noqa: E402
from scout.cli import check_config  # noqa: E402
from scout.graph import build_graph, get_store, make_checkpointer, make_config, pending_interrupt  # noqa: E402
from scout.nodes.memory import PREF_KEY, namespace  # noqa: E402
from scout.tools.adzuna import AdzunaAuthError  # noqa: E402
from scout.ui.dashboard import results  # noqa: E402
from scout.ui.inputs import empty_state, request_form  # noqa: E402
from scout.ui.plan_card import EDIT_KEY, plan_card  # noqa: E402
from scout.ui.progress import RunTracker, stepper_html  # noqa: E402
from scout.ui.sidebar import sidebar  # noqa: E402
from scout.ui.theme import hero, inject_css  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

# Optional passcode gate, so strangers can't spend the free-tier quotas on a public link.
_PASSCODE = config.get_settings().app_passcode
if _PASSCODE and not st.session_state.get("unlocked"):
    st.title("Talent Market Scout", anchor=False)
    with st.form("passcode"):
        entered = st.text_input("Passcode", type="password")
        if st.form_submit_button("Enter"):
            if passcode_ok(entered, _PASSCODE):
                st.session_state["unlocked"] = True
                st.rerun()
            st.error("Wrong passcode.")
    st.stop()


@st.cache_resource
def resources():
    """One graph, checkpointer and store per server process, so pauses survive Streamlit reruns."""
    store = get_store()
    return build_graph(checkpointer=make_checkpointer(), store=store), store


inject_css()
graph, store = resources()
ss = st.session_state
ss.setdefault("thread_id", None)
ss.setdefault("cfg", None)
ss.setdefault("pending", None)
ss.setdefault("result", None)
ss.setdefault("error", None)
ss.setdefault("has_run", False)
ss.setdefault("tracker", None)
ss.setdefault("plan_original", None)
ss.setdefault("runs_used", 0)  # new runs started in this browser session; "New run" does not reset it


def reset() -> None:
    for k in ("thread_id", "cfg", "pending", "result", "error", "tracker", "plan_original"):
        ss[k] = None
    ss[EDIT_KEY] = False


def drive(value) -> None:
    """Stream the graph (``tasks`` mode: task start and end events) until it pauses or finishes,
    redrawing the stepper on every event."""
    tracker = ss.tracker or RunTracker()
    ss.tracker = tracker
    stepper = st.empty()
    try:
        for event in graph.stream(value, ss.cfg, stream_mode="tasks"):
            tracker.on_event(event)
            stepper.markdown(stepper_html(tracker.stages()), unsafe_allow_html=True)
        ss.pending = pending_interrupt(graph, ss.cfg)
        if ss.pending is None:
            tracker.finish()
            ss.result = graph.get_state(ss.cfg).values
    except AdzunaAuthError as e:
        ss.error = str(e)
    st.rerun()


# ------------------------------------------------------------------ sidebar
def _load_prefs(user_id: str):
    item = store.get(namespace(user_id), PREF_KEY)
    return item.value if item else None


user_id = sidebar(_load_prefs, reset, ROOT / "docs" / "graph.mmd", lambda: graph.get_graph().draw_mermaid())

hero()

problems = check_config()
if problems:
    st.error("Configuration needed:\n\n- " + "\n- ".join(problems))
    st.stop()
if ss.error:
    st.error(ss.error)

# ------------------------------------------------------------------ input
if ss.tracker is not None and ss.thread_id is not None and not ss.result:
    st.markdown(stepper_html(ss.tracker.stages()), unsafe_allow_html=True)

if ss.thread_id is None:
    run_limit = config.get_settings().app_max_runs
    left = runs_left(ss.runs_used, run_limit)
    if left == 0:
        st.info(run_limit_message(run_limit), icon=":material/hourglass_empty:")
        req = None
    else:
        req = request_form()
        if left is not None:
            st.caption(f"{left} of {run_limit} runs left in this session.")
    if req:
        ss.runs_used += 1
        ss.has_run = True
        ss.thread_id = str(uuid.uuid4())
        ss.cfg = make_config(ss.thread_id, user_id, req.review_plan)
        drive({"raw_request": req.text})
    if not ss.has_run:
        empty_state()

# ------------------------------------------------------------------ pauses
elif ss.pending and ss.pending["type"] == "clarification":
    p = ss.pending
    st.subheader(f"A few questions (round {p['round']})", anchor=False)
    with st.form(f"clarify-{p['round']}"):
        values = [st.text_input(q, key=f"q{p['round']}-{i}") for i, q in enumerate(p["questions"])]
        submitted = st.form_submit_button("Submit answers", type="primary")
    if submitted:
        drive(Command(resume=answers_payload(p["questions"], values)))

elif ss.pending and ss.pending["type"] == "plan_review":
    if ss.plan_original is None:  # the planner's proposal, kept (UI-only) to show edits in the Trace tab
        ss.plan_original = dict(ss.pending["plan"])
    request = graph.get_state(ss.cfg).values.get("request")
    decision = plan_card(ss.pending["plan"], request.role if request else None)
    if decision is not None:
        drive(Command(resume=decision))

# ------------------------------------------------------------------ result
elif ss.result:
    results(ss.result, ss.tracker, ss.plan_original)
