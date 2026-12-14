"""Plan-review pause as a card: read the plan, then Approve, or Edit and save.

Role and country are read-only: the role comes from the parsed request, and the backend always keeps
the request's country (an edited country would be silently replaced), so offering it would mislead.
"""

from __future__ import annotations

import html
from collections.abc import Mapping
from typing import Any

import streamlit as st

from scout import config
from scout.ui.sidebar import chips_html
from scout.ui_helpers import plan_edit_payload

EDIT_KEY = "plan_editing"


def plan_facts(plan: Mapping[str, Any], role: str | None) -> list[tuple[str, str]]:
    """Read-only rows shown on the card."""
    return [
        ("Role", role or "—"),
        ("Country", str(plan.get("country_code") or "").upper() or "—"),
        ("Location", plan.get("where") or "whole country"),
        ("Date window", f"last {plan.get('max_days_old')} days"),
        ("Target postings", str(plan.get("target_postings"))),
    ]


def _view(plan: Mapping[str, Any], role: str | None) -> dict | None:
    rows = plan_facts(plan, role)
    cols = st.columns(len(rows))
    for col, (label, value) in zip(cols, rows, strict=True):
        col.caption(label)
        col.markdown(f"**{html.escape(value)}**")
    st.caption("Title variants")
    st.markdown(chips_html(list(plan.get("title_variants") or []), empty="none"), unsafe_allow_html=True)
    st.caption("Exclude keywords (matched against titles only)")
    st.markdown(chips_html(list(plan.get("exclude_keywords") or []), empty="none"), unsafe_allow_html=True)
    if plan.get("rationale"):
        st.caption(f"Why this plan: {plan['rationale']}")
    with st.container(horizontal=True):
        approve = st.button("Approve", type="primary", icon=":material/check:")
        edit = st.button("Edit", icon=":material/edit:")
    if approve:
        return {"action": "approve"}
    if edit:
        st.session_state[EDIT_KEY] = True
        st.rerun()
    return None


def _edit(plan: Mapping[str, Any], role: str | None) -> dict | None:
    st.caption(f"Role: **{role or '—'}** · Country: **{str(plan.get('country_code') or '').upper()}** (fixed by the request)")
    titles0 = list(plan.get("title_variants") or [])
    excl0 = list(plan.get("exclude_keywords") or [])
    with st.form("plan-edit", border=False):
        titles = st.multiselect("Title variants", titles0, default=titles0, accept_new_options=True,
                                help="Type a title and press Enter to add it.")
        where = st.text_input("Where (empty = whole country)", plan.get("where") or "")
        c1, c2 = st.columns(2)
        days = c1.number_input("Max days old", 1, max(config.BROADEN_MAX_DAYS_OLD), int(plan["max_days_old"]))
        target = c2.number_input("Target postings", config.ADZUNA_PAGE_SIZE, config.MAX_TARGET_POSTINGS,
                                 int(plan["target_postings"]), step=50)
        excludes = st.multiselect("Exclude keywords", excl0, default=excl0, accept_new_options=True,
                                  help="Postings whose title contains one of these are dropped.")
        with st.container(horizontal=True):
            save = st.form_submit_button("Save edits", type="primary", icon=":material/check:")
            cancel = st.form_submit_button("Cancel")
    if cancel:
        st.session_state[EDIT_KEY] = False
        st.rerun()
    if save:
        st.session_state[EDIT_KEY] = False
        form = {"title_variants": titles, "where": where, "max_days_old": days, "target_postings": target,
                "exclude_keywords": excludes}
        return plan_edit_payload(plan, form)
    return None


def plan_card(plan: Mapping[str, Any], role: str | None) -> dict | None:
    """Render the card. Returns the resume value (approve or edit) once the user decides, else None."""
    with st.container(border=True):
        st.subheader("Review the search plan", anchor=False)
        if st.session_state.get(EDIT_KEY):
            return _edit(plan, role)
        return _view(plan, role)
