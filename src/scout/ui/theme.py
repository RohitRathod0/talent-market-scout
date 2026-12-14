"""Page header: title, one-line subtitle and data-source badge."""

from __future__ import annotations

import streamlit as st

ACCENT = "#4F46E5"  # same as primaryColor in .streamlit/config.toml
TITLE = "🔎 Talent Market Scout"
SUBTITLE = "A market brief for any role and location, built from real job postings."
SOURCE_BADGE = "Powered by live Adzuna postings"


def hero() -> None:
    st.title(TITLE)
    st.caption(SUBTITLE)
    st.badge(SOURCE_BADGE, icon=":material/bolt:", color="violet")
