"""Altair charts for the Market data tab. One accent colour; data comes only from ``scout.ui.data``."""

from __future__ import annotations

import altair as alt
import pandas as pd

from scout.ui.theme import ACCENT, ACCENT_TINT, BORDER, HIGHLIGHT, MUTED, TEXT


def _base(chart: alt.Chart, height: int) -> alt.Chart:
    return chart.properties(height=height).configure_axis(grid=False, labelColor=TEXT, titleColor=MUTED,
                                                          domainColor=BORDER).configure_view(strokeWidth=0)


def pay_range_chart(rows: list[dict]) -> alt.Chart:
    """Min–max line, P25–P75 bar and stat ticks, all from facts.comp. The median tick is the chart's one
    amber highlight; everything else is teal."""
    by = {r["stat"]: r for r in rows}
    span = pd.DataFrame([{"lo": by["Min"]["value"], "hi": by["Max"]["value"], "y": "Pay"}]) if (
        "Min" in by and "Max" in by) else None
    box = pd.DataFrame([{"lo": by["P25"]["value"], "hi": by["P75"]["value"], "y": "Pay",
                         "label": f"{by['P25']['label']} to {by['P75']['label']}"}])
    points = pd.DataFrame([{**r, "y": "Pay"} for r in rows])
    x = alt.X("value:Q", title=None, axis=alt.Axis(format="~s"))
    layers = []
    if span is not None:
        layers.append(alt.Chart(span).mark_rule(color=ACCENT_TINT, strokeWidth=2).encode(
            x=alt.X("lo:Q", title=None), x2="hi:Q", y=alt.Y("y:N", title=None, axis=None)))
    layers.append(alt.Chart(box).mark_bar(color=ACCENT, opacity=0.25, height=28, cornerRadius=4).encode(
        x="lo:Q", x2="hi:Q", y=alt.Y("y:N", axis=None), tooltip=[alt.Tooltip("label:N", title="Middle 50%")]))
    tooltip = [alt.Tooltip("stat:N", title=""), alt.Tooltip("label:N", title="Pay")]
    others, median = points[points["stat"] != "Median"], points[points["stat"] == "Median"]
    layers.append(alt.Chart(others).mark_tick(color=ACCENT, thickness=3, size=34).encode(
        x=x, y=alt.Y("y:N", axis=None), tooltip=tooltip))
    layers.append(alt.Chart(median).mark_tick(color=HIGHLIGHT, thickness=4, size=38).encode(
        x=x, y=alt.Y("y:N", axis=None), tooltip=tooltip))
    layers.append(alt.Chart(points).mark_text(dy=-26, fontSize=11, color=TEXT).encode(
        x="value:Q", y=alt.Y("y:N", axis=None), text="stat:N"))
    return _base(alt.layer(*layers), 110)


def bar_chart(rows: list[dict], category: str, value: str, value_title: str, percent: bool = False,
              sort: str | list | None = "-x") -> alt.Chart:
    df = pd.DataFrame(rows)
    fmt = ".0%" if percent else "d"
    tooltip = [alt.Tooltip(f"{category}:N", title=category.capitalize()),
               alt.Tooltip(f"{value}:Q", title=value_title, format=fmt)]
    if "postings" in df.columns and value != "postings":
        tooltip.append(alt.Tooltip("postings:Q", title="Postings"))
    chart = alt.Chart(df).mark_bar(color=ACCENT, cornerRadiusEnd=3).encode(
        y=alt.Y(f"{category}:N", sort=sort, title=None, axis=alt.Axis(labelLimit=220)),
        x=alt.X(f"{value}:Q", title=value_title,
                axis=alt.Axis(format=fmt) if percent else alt.Axis(format=fmt, tickMinStep=1)),
        tooltip=tooltip,
    )
    return _base(chart, max(120, 26 * len(df)))
