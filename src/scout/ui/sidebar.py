"""Sidebar: new run, user id, saved preferences as chips, and a 'How it works' panel."""

from __future__ import annotations

import html
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import streamlit as st

PREF_LABELS = {"currency": "Currency", "pay_period": "Pay period", "country_code": "Country"}

HOW_IT_WORKS = """\
1. **Understand**: the request is parsed; if it is ambiguous the agent pauses and asks.
2. **Plan**: title variants, location and date window (optionally approved by you).
3. **Fetch**: a tool-calling agent searches Adzuna; duplicates and off-target titles are removed.
4. **Analyse**: postings are read in parallel batches for relevance, skills and pay.
5. **Compute**: every number is calculated in Python from the postings.
6. **Write**: the model writes the prose; a number guard rejects any figure not in the facts.
"""


def preference_chips(prefs: Mapping[str, Any] | None) -> list[str]:
    """{'currency': 'INR'} -> ['Currency · INR'] (known keys first, in a fixed order)."""
    if not prefs:
        return []
    keys = [k for k in PREF_LABELS if prefs.get(k)] + sorted(k for k in prefs if k not in PREF_LABELS and prefs[k])
    chips = []
    for k in keys:
        label = PREF_LABELS.get(k, k.replace("_", " ").capitalize())
        value = str(prefs[k]).upper() if k in ("currency", "country_code") else str(prefs[k])
        chips.append(f"{label} · {value}")
    return chips


def chips_html(chips: list[str], empty: str = "none yet") -> str:
    """Pill markup (styled by .tms-chip in theme.CSS). Values are escaped: they come from the store."""
    if not chips:
        return f'<span class="tms-chip muted">{html.escape(empty)}</span>'
    return "".join(f'<span class="tms-chip">{html.escape(c)}</span>' for c in chips)


def sidebar(load_prefs: Callable[[str], Mapping[str, Any] | None], on_new_run: Callable[[], None],
            mermaid_path: Path, mermaid_fallback: Callable[[], str], node_trace: list[str]) -> str:
    """Render the sidebar and return the user id."""
    with st.sidebar:
        st.header("Talent Market Scout")
        if st.button("New run", use_container_width=True, icon=":material/refresh:"):
            on_new_run()
            st.rerun()
        user_id = st.text_input("User id", value="demo",
                                help="Preferences such as currency are remembered per user id.") or "demo"
        st.caption("Saved preferences")
        try:
            markup = chips_html(preference_chips(load_prefs(user_id)))
        except Exception:  # noqa: BLE001 - the store is optional
            markup = chips_html([], empty="unavailable")
        st.markdown(markup, unsafe_allow_html=True)
        if node_trace:
            with st.expander("Node trace"):
                st.write(" → ".join(node_trace))
        with st.expander("How it works", icon=":material/info:"):
            st.markdown(HOW_IT_WORKS)
            st.caption("Agent graph (LangGraph, Mermaid)")
            st.code(mermaid_path.read_text(encoding="utf-8") if mermaid_path.exists() else mermaid_fallback(),
                    language="text")
    return user_id
