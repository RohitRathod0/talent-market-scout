"""Page header and the small amount of CSS the theme can't express."""

from __future__ import annotations

import base64
import html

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
DANGER = "#B45454"  # muted red, only for the "Hard to fill" outlook

# Outlook badge: (border/dot colour, text colour, light background) from the same colour families.
# Amber text uses the darker amber so it stays readable on the light background.
OUTLOOK_STYLES = {
    "Favourable": (ACCENT, ACCENT, PILL_BG),
    "Competitive": (HIGHLIGHT, HIGHLIGHT_TEXT, HIGHLIGHT_BG),
    "Hard to fill": (DANGER, DANGER, "#F8E9E9"),
}

# Logo mark: a magnifying glass with a tiny ascending bar chart in the lens. Flat, 40x40, no text.
LOGO_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" width="40" height="40">'
    f'<line x1="25.5" y1="25.5" x2="35.5" y2="35.5" stroke="{ACCENT}" stroke-width="5" stroke-linecap="round"/>'
    f'<circle cx="17" cy="17" r="12" fill="#FFFFFF" stroke="{ACCENT}" stroke-width="3.5"/>'
    f'<rect x="10.5" y="18" width="3.6" height="5" rx="0.8" fill="{ACCENT}"/>'
    f'<rect x="15.2" y="15" width="3.6" height="8" rx="0.8" fill="{ACCENT}"/>'
    f'<rect x="19.9" y="11.5" width="3.6" height="11.5" rx="0.8" fill="{HIGHLIGHT}"/>'
    "</svg>"
)
LOGO_DATA_URL = "data:image/svg+xml;base64," + base64.b64encode(LOGO_SVG.encode()).decode()
TITLE = "Talent Market Scout"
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


def outlook_badge_html(label: str, reason: str) -> str:
    border, text, bg = OUTLOOK_STYLES.get(label, (MUTED, MUTED, SURFACE))
    return (f'<span style="background:{bg};color:{text};border:1px solid {border};padding:2px 10px;'
            f'border-radius:999px;font-weight:600;font-size:0.85rem">'
            f'<span style="color:{border}">●</span> {html.escape(label)}</span>&nbsp; {html.escape(reason)}')


def hero() -> None:
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        st.image(LOGO_SVG, width=44)
        st.title(TITLE, anchor=False, width="content")
    st.caption(SUBTITLE)
    st.markdown(f'<span class="tms-badge">⚡ {SOURCE_BADGE}</span>', unsafe_allow_html=True)
