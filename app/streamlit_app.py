"""Streamlit UI for Talent Market Scout. Run: streamlit run app/streamlit_app.py"""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import pandas as pd
import streamlit as st
from langgraph.types import Command

# Make ``scout`` importable even if the package was not pip-installed (e.g. a hosted deployment).
_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from scout.ui_helpers import (  # noqa: E402
    CONFIDENCE_COLOURS,
    OUTLOOK_COLOURS,
    answers_payload,
    evidence_rows,
    insight_rows,
    load_secrets,
    passcode_ok,
    plan_edit_payload,
    progress_label,
)

st.set_page_config(page_title="Talent Market Scout", page_icon="🔎", layout="wide")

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

ROOT = Path(__file__).resolve().parent.parent

# Optional passcode gate, so strangers can't spend the free-tier quotas on a public link.
_PASSCODE = config.get_settings().app_passcode
if _PASSCODE and not st.session_state.get("unlocked"):
    st.title("Talent Market Scout")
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


graph, store = resources()
ss = st.session_state
ss.setdefault("thread_id", None)
ss.setdefault("cfg", None)
ss.setdefault("pending", None)
ss.setdefault("result", None)
ss.setdefault("progress", [])
ss.setdefault("error", None)


def reset() -> None:
    for k in ("thread_id", "cfg", "pending", "result", "error"):
        ss[k] = None
    ss["progress"] = []


def drive(value) -> None:
    """Stream the graph until it pauses or finishes."""
    try:
        with st.status("Working…", expanded=True) as status:
            for update in graph.stream(value, ss.cfg, stream_mode="updates"):
                for node in update:
                    if node != "__interrupt__":
                        ss.progress.append(node)
                        status.write(progress_label(node))
            ss.pending = pending_interrupt(graph, ss.cfg)
            if ss.pending is None:
                ss.result = graph.get_state(ss.cfg).values
                status.update(label="Brief ready", state="complete", expanded=False)
            else:
                status.update(label="Waiting for your input", state="running", expanded=False)
    except AdzunaAuthError as e:
        ss.error = str(e)
    st.rerun()


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.header("Talent Market Scout")
    if st.button("New run", use_container_width=True):
        reset()
        st.rerun()
    user_id = st.text_input("User id", value="demo", help="Preferences such as currency are remembered per user id.")
    try:
        saved = store.get(namespace(user_id), PREF_KEY)
        st.caption("Saved preferences: " + (json.dumps(saved.value) if saved else "none yet"))
    except Exception:  # noqa: BLE001
        st.caption("Saved preferences: unavailable")
    with st.expander("Agent graph"):
        mmd = ROOT / "docs" / "graph.mmd"
        st.code(mmd.read_text(encoding="utf-8") if mmd.exists() else graph.get_graph().draw_mermaid(),
                language="text")
    if ss.progress:
        with st.expander("Node trace"):
            st.write(" → ".join(ss.progress))

st.title("🔎 Talent Market Scout")
st.caption("Turns a hiring request into a market brief built from live job postings (Adzuna). "
           "Every number is computed from the postings; the model only writes the prose.")

problems = check_config()
if problems:
    st.error("Configuration needed:\n\n- " + "\n- ".join(problems))
    st.stop()
if ss.error:
    st.error(ss.error)

# ------------------------------------------------------------------ input
if ss.thread_id is None:
    with st.form("request"):
        text = st.text_input("Hiring request", placeholder="e.g. Data Analyst, Bangalore  ·  Engineer, Texas")
        review = st.checkbox("Review search plan before fetching")
        go = st.form_submit_button("Run", type="primary")
    if go and text.strip():
        ss.thread_id = str(uuid.uuid4())
        ss.cfg = make_config(ss.thread_id, user_id or "demo", review)
        drive({"raw_request": text.strip()})

# ------------------------------------------------------------------ pauses
elif ss.pending and ss.pending["type"] == "clarification":
    p = ss.pending
    st.subheader(f"A few questions (round {p['round']})")
    with st.form(f"clarify-{p['round']}"):
        values = [st.text_input(q, key=f"q{p['round']}-{i}") for i, q in enumerate(p["questions"])]
        submitted = st.form_submit_button("Submit answers", type="primary")
    if submitted:
        drive(Command(resume=answers_payload(p["questions"], values)))

elif ss.pending and ss.pending["type"] == "plan_review":
    plan = ss.pending["plan"]
    st.subheader("Review the search plan")
    with st.form("plan-review"):
        titles = st.text_area("Title variants (comma separated)", ", ".join(plan["title_variants"]))
        where = st.text_input("Where (empty = whole country)", plan["where"])
        c1, c2 = st.columns(2)
        days = c1.number_input("Max days old", 1, 90, int(plan["max_days_old"]))
        target = c2.number_input("Target postings", config.ADZUNA_PAGE_SIZE, config.MAX_TARGET_POSTINGS,
                                 int(plan["target_postings"]), step=50)
        exclude = st.text_input("Exclude keywords (comma separated)", ", ".join(plan["exclude_keywords"]))
        b1, b2 = st.columns(2)
        approve = b1.form_submit_button("Approve", type="primary")
        save = b2.form_submit_button("Save edits")
    if approve:
        drive(Command(resume={"action": "approve"}))
    elif save:
        form = {"title_variants": titles, "where": where, "max_days_old": days, "target_postings": target,
                "exclude_keywords": exclude}
        drive(Command(resume=plan_edit_payload(plan, form)))

# ------------------------------------------------------------------ result
elif ss.result:
    state = ss.result
    brief = state["brief"]
    colour = OUTLOOK_COLOURS[brief.hiring_outlook.label]
    st.markdown(
        f"<span style='background:{colour};color:white;padding:4px 10px;border-radius:12px;font-weight:600'>"
        f"{brief.hiring_outlook.label}</span> &nbsp; {brief.hiring_outlook.reason}",
        unsafe_allow_html=True,
    )
    st.subheader(f"{brief.role} in {brief.location}")
    st.write(brief.summary)
    if brief.run_notes.insufficient_data:
        st.warning("Too few postings even after broadening: findings are directional.")

    df = pd.DataFrame(insight_rows(brief))
    if not df.empty:
        st.dataframe(
            df.style.map(lambda v: f"color:{CONFIDENCE_COLOURS.get(v, 'inherit')};font-weight:600",
                         subset=["Confidence"]),
            use_container_width=True, hide_index=True,
        )
    rec = brief.recommendations
    c1, c2, c3 = st.columns(3)
    c1.metric("Recommended title", rec.job_title)
    band = state["facts"].formatted.get("comp.band", "insufficient data")
    c2.metric(f"Salary band ({rec.salary_band.period})", band)
    c3.metric("Postings analysed", brief.run_notes.postings_analysed)
    st.write("**Lead skills:** " + (", ".join(rec.top_skills) or "none identified"))

    d1, d2 = st.columns(2)
    d1.download_button("Download JSON", brief.model_dump_json(indent=2), "brief.json", "application/json")
    d2.download_button("Download Markdown", state["brief_markdown"], "brief.md", "text/markdown")

    with st.expander("Full brief (Markdown)"):
        st.markdown(state["brief_markdown"])
    with st.expander("Run notes"):
        st.json(brief.run_notes.model_dump(mode="json"))
    with st.expander("Evidence postings"):
        st.dataframe(pd.DataFrame(evidence_rows(state)), hide_index=True, use_container_width=True,
                     column_config={"Link": st.column_config.LinkColumn("Link")})
    with st.expander("Raw JSON"):
        st.json(brief.model_dump(mode="json"))
