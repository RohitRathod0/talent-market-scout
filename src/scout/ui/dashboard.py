"""Results dashboard: collapsed run summary, metric cards and the Brief / Market data / Postings / Trace tabs."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pandas as pd
import streamlit as st

from scout.ui import charts, data
from scout.ui.progress import RunTracker, format_seconds, stepper_html
from scout.ui.theme import outlook_badge_html
from scout.ui_helpers import CONFIDENCE_COLOURS, insight_rows

TABS = ("Brief", "Market data", "Postings", "Trace")
METRICS_PER_ROW = 4


def run_summary(tracker: RunTracker | None) -> None:
    """The finished stepper, collapsed into one line; expanding it shows all six stages."""
    if tracker is None:
        return
    with st.expander(tracker.summary_line()):
        st.markdown(stepper_html(tracker.stages()), unsafe_allow_html=True)


def metrics(state: Mapping[str, Any]) -> None:
    facts, brief = state["facts"], state["brief"]
    items = data.metric_items(facts, brief)
    for i in range(0, len(items), METRICS_PER_ROW):
        cols = st.columns(METRICS_PER_ROW)
        for col, m in zip(cols, items[i:i + METRICS_PER_ROW], strict=False):
            with col.container(border=True):
                st.metric(m.label, m.value, help=m.help)
    st.caption(data.provenance_caption(brief, facts) + " · every number is computed in code, not by the model")


def _brief_tab(state: Mapping[str, Any]) -> None:
    brief = state["brief"]
    with st.container(border=True):
        st.markdown(outlook_badge_html(brief.hiring_outlook.label, brief.hiring_outlook.reason),
                    unsafe_allow_html=True)
        st.subheader(f"{brief.role} in {brief.location}", anchor=False)
        st.write(brief.summary)
        if brief.run_notes.insufficient_data:
            st.warning("Too few postings even after broadening: findings are directional.")
        df = pd.DataFrame(insight_rows(brief))
        if not df.empty:
            st.dataframe(
                df.style.map(lambda v: f"color:{CONFIDENCE_COLOURS.get(v, 'inherit')};font-weight:600",
                             subset=["Confidence"]),
                width="stretch", hide_index=True,
            )
        rec = brief.recommendations
        st.markdown(f"**Recommended title:** {rec.job_title}  \n"
                    f"**Salary band:** {state['facts'].formatted.get('comp.rec_band', data.NO_PAY)} "
                    f"({rec.salary_band.period})  \n"
                    f"**Lead skills for the JD:** {', '.join(rec.top_skills) or 'none identified'}")
        st.caption(rec.salary_band.basis)
    with st.container(horizontal=True):
        st.download_button("Download as Markdown", state["brief_markdown"], "brief.md", "text/markdown",
                           type="primary", icon=":material/download:")
        st.download_button("Download JSON", brief.model_dump_json(indent=2), "brief.json", "application/json",
                           icon=":material/data_object:")
    with st.expander("Full brief (Markdown)"):
        st.markdown(state["brief_markdown"])


def _market_tab(state: Mapping[str, Any]) -> None:
    facts = state["facts"]
    st.markdown("**Pay range**")
    rows = data.pay_range_rows(facts)
    if rows:
        st.altair_chart(charts.pay_range_chart(rows), width="stretch")
    else:
        st.info(f"Not enough postings disclose pay for a range (fewer than {_min_pay()}), so none is shown.")
    st.caption(data.pay_caption(facts))
    levels = data.seniority_pay_rows(facts)
    if levels:
        st.markdown("**Pay by seniority** (levels with enough postings that disclose pay)")
        st.table(pd.DataFrame(levels).set_index("Level"))
        st.caption(f"Recommended band: {state['brief'].recommendations.salary_band.basis}.")

    left, right = st.columns(2)
    with left:
        st.markdown("**Top hiring companies**")
        emp = data.employer_rows(facts)
        if emp:
            st.altair_chart(charts.bar_chart(emp, "employer", "postings", "Relevant postings"), width="stretch")
        else:
            st.caption("No employers to show.")
    with right:
        st.markdown("**Top skills** (share of analysed postings)")
        sk = data.skill_rows(facts)
        if sk:
            st.altair_chart(charts.bar_chart(sk, "skill", "share", "Share of postings", percent=True),
                            width="stretch")
            st.caption("Lower bounds: Adzuna returns description snippets, not full job ads.")
        else:
            st.caption("No skills extracted.")
    st.markdown("**Posting age**")
    rec = data.recency_rows(facts)
    st.altair_chart(charts.bar_chart(rec, "age", "postings", "Relevant postings",
                                     sort=[r["age"] for r in rec]), width="stretch")


def _min_pay() -> int:
    from scout import config

    return config.MIN_SALARY_SAMPLES


def _postings_tab(state: Mapping[str, Any]) -> None:
    rows = data.posting_rows(state)
    with st.container(horizontal=True, vertical_alignment="bottom"):
        text = st.text_input("Filter postings", placeholder="title, company, location or skill",
                             key="postings_filter")
        relevant_only = st.toggle("Relevant only", value=True, key="postings_relevant_only")
    shown = data.filter_rows(rows, text, relevant_only)
    st.caption(f"Showing {len(shown)} of {len(rows)} analysed postings. Salaries are as Adzuna returns them; "
               "estimates are marked and excluded from pay figures.")
    st.dataframe(
        pd.DataFrame(shown, columns=list(rows[0]) if rows else None),
        width="stretch", hide_index=True,
        column_config={"Link": st.column_config.LinkColumn("Link", display_text="open"),
                       "Relevant": st.column_config.CheckboxColumn("Relevant")},
    )


def _trace_tab(state: Mapping[str, Any], tracker: RunTracker | None, original_plan: Mapping | None) -> None:
    brief, plan = state["brief"], state.get("plan")
    notes = brief.run_notes
    if plan is not None:
        st.markdown("**Search plan used**")
        st.dataframe(pd.DataFrame(data.plan_rows(plan.model_dump())), width="stretch", hide_index=True)
        if plan.rationale:
            st.caption(f"Planner's rationale: {plan.rationale}")
        st.markdown("**Plan review**")
        diff = data.plan_diff(original_plan, plan.model_dump())
        if diff:
            st.dataframe(pd.DataFrame(diff), width="stretch", hide_index=True)
        if notes.plan_review is None:
            st.caption("Plan review was off for this run.")
        elif not diff:
            st.caption(f"Plan review: {notes.plan_review} (no fields changed).")
        else:
            st.caption(f"Plan review: {notes.plan_review}")

    if notes.questions_asked:
        st.markdown("**Clarifying questions**")
        st.dataframe(pd.DataFrame([q.model_dump() for q in notes.questions_asked]), width="stretch",
                     hide_index=True)

    st.markdown("**Search attempts**")
    attempts = data.attempt_rows(brief)
    if attempts:  # st.table wraps long cells, so the full plan summary stays readable
        st.table(pd.DataFrame(attempts).set_index("Attempt"))
    st.markdown("**Raw query parameters** (every `search_jobs` call the agent made)")
    q = data.query_rows(state.get("fetch_messages") or [])
    if q:
        st.dataframe(pd.DataFrame(q), width="stretch", hide_index=True)
    else:
        st.caption("No search calls were made.")

    if tracker is not None:
        st.markdown("**Timings** (measured in the UI while streaming)")
        left, right = st.columns(2)
        left.dataframe(pd.DataFrame([{"Stage": s, "Status": st_, "Time": format_seconds(t)}
                                     for s, st_, t in tracker.stage_timings()]), width="stretch", hide_index=True)
        right.dataframe(pd.DataFrame([{"Node": n, "Time": format_seconds(t)} for n, t in tracker.node_timings()]),
                        width="stretch", hide_index=True, height=260)
        st.markdown("**Node trace**")
        st.code(" → ".join(tracker.completed_nodes()), language="text", wrap_lines=True)

    st.markdown("**Run notes**")
    st.markdown(f"- Relevance: {notes.relevance}\n- Model: {notes.model}\n- Data source: {notes.data_source}\n"
                f"- Date range: {notes.date_range}\n- Retries used: {notes.retries_used}")
    if notes.assumptions:
        st.markdown("Assumptions:\n" + "\n".join(f"- {a}" for a in notes.assumptions))
    if notes.errors:
        st.markdown("Handled errors:\n" + "\n".join(f"- {e}" for e in notes.errors))


def results(state: Mapping[str, Any], tracker: RunTracker | None, original_plan: Mapping | None) -> None:
    run_summary(tracker)
    metrics(state)
    brief_tab, market_tab, postings_tab, trace_tab = st.tabs(TABS)
    with brief_tab:
        _brief_tab(state)
    with market_tab:
        _market_tab(state)
    with postings_tab:
        _postings_tab(state)
    with trace_tab:
        _trace_tab(state, tracker, original_plan)
