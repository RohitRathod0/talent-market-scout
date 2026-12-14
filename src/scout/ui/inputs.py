"""Request input: text box, example chips, plan-review toggle and Run button."""

from __future__ import annotations

from dataclasses import dataclass

import streamlit as st

REQUEST_KEY = "request_text"
REVIEW_KEY = "review_plan"
EXAMPLES = (
    "Data Analyst, Bangalore",
    "ML Engineer, Remote India",
    "Backend Engineer, Pune",
    "Product Manager, Mumbai",
)


@dataclass
class RunRequest:
    text: str
    review_plan: bool


def can_run(text: str | None) -> bool:
    return bool((text or "").strip())


def _fill(example: str) -> None:
    """Chip callback: runs before the rerun, so the text box shows the example."""
    st.session_state[REQUEST_KEY] = example


def request_form() -> RunRequest | None:
    """Render the input block. Returns the request when Run is clicked, else None."""
    st.text_input(
        "Hiring request",
        key=REQUEST_KEY,
        placeholder="Role, location (e.g. Data Analyst, Bangalore) and press Enter",
    )
    with st.container(horizontal=True, gap="small"):
        for i, example in enumerate(EXAMPLES):
            st.button(example, key=f"example-{i}", on_click=_fill, args=(example,), type="tertiary",
                      icon=":material/north_east:")
    text = st.session_state.get(REQUEST_KEY, "")
    with st.container(horizontal=True, vertical_alignment="center"):
        review = st.toggle("Review search plan before fetching", key=REVIEW_KEY,
                           help="Pause after planning so you can approve or edit the search.")
        run = st.button("Run", type="primary", disabled=not can_run(text), icon=":material/play_arrow:")
    if run and can_run(text):
        return RunRequest(text=text.strip(), review_plan=bool(review))
    return None
