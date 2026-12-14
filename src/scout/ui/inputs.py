"""Request card: text box, plan-review toggle and Run (one form), example pills, and the empty state."""

from __future__ import annotations

from dataclasses import dataclass

import streamlit as st

REQUEST_KEY = "request_text"
REVIEW_KEY = "review_plan"
EXAMPLES_KEY = "example_pick"
EMPTY_WARNING = "Enter a role and location, e.g. Data Analyst, Bangalore"
EXAMPLES = (
    "Data Analyst, Bangalore",
    "ML Engineer, Remote India",
    "Backend Engineer, Pune",
    "Product Manager, Mumbai",
)
PREVIEW_CARDS = (
    ("Pay range", "Median and middle-50% salary from postings that disclose pay, in one currency and period."),
    ("Who's hiring", "How many employers are hiring, the most active ones, and how fresh the postings are."),
    ("Top skills", "The skills employers ask for most, counted once per posting with spelling variants merged."),
)


@dataclass
class RunRequest:
    text: str
    review_plan: bool


def can_run(text: str | None) -> bool:
    return bool((text or "").strip())


def _pick_example() -> None:
    """Pill callback (runs before the rerun): copy the example into the text box, then clear the pill."""
    pick = st.session_state.get(EXAMPLES_KEY)
    if pick:
        st.session_state[REQUEST_KEY] = pick
    st.session_state[EXAMPLES_KEY] = None


def request_form() -> RunRequest | None:
    """Render the request card. Returns the request when Run is submitted with text, else None."""
    with st.container(border=True):
        with st.form("request", border=False, clear_on_submit=False):
            st.text_input("Hiring request", key=REQUEST_KEY,
                          placeholder="Role, location (e.g. Data Analyst, Bangalore)")
            with st.container(horizontal=True, vertical_alignment="center"):
                st.toggle("Review search plan before fetching", key=REVIEW_KEY,
                          help="Pause after planning so you can approve or edit the search.")
                submitted = st.form_submit_button("Run", type="primary", icon=":material/play_arrow:")
        with st.container(horizontal=True, horizontal_alignment="left", vertical_alignment="center",
                          gap="small", wrap=True):
            st.caption("Try:", width="content")
            st.pills("Examples", EXAMPLES, key=EXAMPLES_KEY, on_change=_pick_example,
                     label_visibility="collapsed", width="content")
    if not submitted:
        return None
    text = st.session_state.get(REQUEST_KEY, "")
    if not can_run(text):
        st.warning(EMPTY_WARNING)
        return None
    return RunRequest(text=text.strip(), review_plan=bool(st.session_state.get(REVIEW_KEY)))


def empty_state() -> None:
    """Static preview of what a brief contains, shown before the first run. No numbers."""
    cols = st.columns(len(PREVIEW_CARDS))
    for col, (title, text) in zip(cols, PREVIEW_CARDS, strict=True):
        with col.container(border=True):
            st.markdown(f"**{title}**")
            st.caption(text)
