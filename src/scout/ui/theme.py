"""Page header and the small amount of CSS the theme can't express."""

from __future__ import annotations

import streamlit as st

# "Teal market" palette. Keep in step with [theme] in .streamlit/config.toml.
ACCENT = "#0F766E"  # teal: primaryColor, all chart bars, done/running steps
ACCENT_TINT = "#9FCFC8"  # lighter teal for secondary chart marks
HIGHLIGHT = "#D97706"  # amber: at most one highlight per chart, waiting steps, medium confidence
HIGHLIGHT_BG = "#FEF3C7"
HIGHLIGHT_TEXT = "#92400E"
BORDER = "#DDE5E2"
MUTED = "#5B6B66"
TEXT = "#10231F"
PILL_BG = "#E6F2EF"
PILL_TEXT = "#0F5F58"
SURFACE = "#FFFFFF"
TITLE = "🔎 Talent Market Scout"
SUBTITLE = "A market brief for any role and location, built from real job postings."
SOURCE_BADGE = "Powered by live Adzuna postings"

CSS = f"""
<style>
.block-container, [data-testid="stMainBlockContainer"] {{ padding-top: 2rem; }}
.tms-chip {{
  display: inline-block; background: {PILL_BG}; color: {PILL_TEXT}; border-radius: 999px;
  padding: 2px 10px; margin: 0 4px 4px 0; font-size: 0.8rem; font-weight: 500; line-height: 1.5;
}}
.tms-chip.muted {{ background: {SURFACE}; color: {MUTED}; border: 1px solid {BORDER}; }}
.tms-badge {{
  display: inline-block; background: {HIGHLIGHT_BG}; color: {HIGHLIGHT_TEXT}; border-radius: 999px;
  padding: 2px 10px; font-size: 0.8rem; font-weight: 600;
}}
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p {{ color: {MUTED}; }}
[data-testid="stButtonGroup"] button {{
  background: {PILL_BG}; color: {PILL_TEXT}; border-color: {PILL_BG}; border-radius: 999px;
}}
[data-testid="stButtonGroup"] button:hover {{ border-color: {ACCENT}; color: {ACCENT}; }}
</style>
"""


def inject_css() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def hero() -> None:
    st.title(TITLE, anchor=False)
    st.caption(SUBTITLE)
    st.markdown(f'<span class="tms-badge">⚡ {SOURCE_BADGE}</span>', unsafe_allow_html=True)
