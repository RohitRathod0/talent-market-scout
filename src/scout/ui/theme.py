"""Page header and the small amount of CSS the theme can't express."""

from __future__ import annotations

import streamlit as st

ACCENT = "#4F46E5"  # same as primaryColor in .streamlit/config.toml
ACCENT_BG = "#EEF0FF"
TITLE = "🔎 Talent Market Scout"
SUBTITLE = "A market brief for any role and location, built from real job postings."
SOURCE_BADGE = "Powered by live Adzuna postings"

CSS = f"""
<style>
.block-container, [data-testid="stMainBlockContainer"] {{ padding-top: 2rem; }}
.tms-chip {{
  display: inline-block; background: {ACCENT_BG}; color: {ACCENT}; border-radius: 999px;
  padding: 2px 10px; margin: 0 4px 4px 0; font-size: 0.8rem; font-weight: 500; line-height: 1.5;
}}
.tms-chip.muted {{ background: #F1F2F6; color: #6B7280; }}
</style>
"""


def inject_css() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def hero() -> None:
    st.title(TITLE)
    st.caption(SUBTITLE)
    st.badge(SOURCE_BADGE, icon=":material/bolt:", color="violet")
