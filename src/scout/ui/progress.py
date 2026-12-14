"""Live run progress: a six-stage stepper driven by LangGraph's ``tasks`` stream.

The tracker is pure Python (no Streamlit calls) so it can be unit-tested. It records when each task
starts and ends, which gives real "running" states and timings measured in the UI; nothing is added
to the graph state.
"""

from __future__ import annotations

import html
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from scout.ui.theme import ACCENT, ACCENT_TINT, BORDER, HIGHLIGHT, HIGHLIGHT_BG, MUTED, PILL_BG, SURFACE, TEXT

# User-facing stages, in order. Every graph node belongs to exactly one stage (checked by a test
# against the compiled graph, so a renamed or added node fails loudly instead of disappearing).
STAGES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Understand", ("load_preferences", "intake", "clarify")),
    ("Plan", ("plan", "review_plan")),
    ("Fetch", ("fetch_agent", "tools", "collect", "broaden", "mark_insufficient")),
    ("Analyse", ("analyse_batch", "merge_analysis")),
    ("Compute", ("compute_facts",)),
    ("Write", ("write_brief", "finalize", "save_preferences")),
)
# Nodes that only run on some paths; shown as "skipped" in the stage details when they did not run.
CONDITIONAL = ("clarify", "review_plan", "broaden", "mark_insufficient")
STAGE_OF = {node: i for i, (_, nodes) in enumerate(STAGES) for node in nodes}

PENDING, RUNNING, WAITING, DONE, SKIPPED = "pending", "running", "waiting", "done", "skipped"
ICONS = {PENDING: "○", RUNNING: "◔", WAITING: "⏸", DONE: "✓", SKIPPED: "–"}


@dataclass
class NodeRun:
    task_id: str
    name: str
    start: float
    end: float | None = None
    error: str | None = None
    interrupted: bool = False


@dataclass
class StageView:
    name: str
    status: str
    detail: str
    seconds: float | None


@dataclass
class RunTracker:
    """Accumulates ``tasks`` stream events across the whole run, including resumes after pauses."""

    runs: list[NodeRun] = field(default_factory=list)
    finished: bool = False
    _open: dict[str, NodeRun] = field(default_factory=dict)

    # ---------------------------------------------------------------- events
    def on_event(self, event: Mapping[str, Any], now: float | None = None) -> None:
        now = time.perf_counter() if now is None else now
        name, task_id = event.get("name"), event.get("id")
        if not name or not task_id:
            return
        if "triggers" in event:  # task started
            run = NodeRun(task_id, name, now)
            self.runs.append(run)
            self._open[task_id] = run
            return
        run = self._open.pop(task_id, None)  # task finished
        if run is None:
            return
        run.end = now
        run.error = str(event["error"]) if event.get("error") else None
        run.interrupted = bool(event.get("interrupts"))

    def finish(self) -> None:
        self.finished = True

    # ---------------------------------------------------------------- queries
    def count(self, name: str, ended: bool = False) -> int:
        return sum(1 for r in self.runs if r.name == name and (r.end is not None or not ended))

    def completed_nodes(self) -> list[str]:
        """Node names in completion order (interrupted runs excluded): the node trace."""
        done = [r for r in self.runs if r.end is not None and not r.interrupted]
        return [r.name for r in sorted(done, key=lambda r: r.end)]

    def waiting_on(self) -> str | None:
        """The node paused in ``interrupt()``, if the latest run of it has not been resumed yet."""
        for run in reversed(self.runs):
            if run.interrupted:
                later = [r for r in self.runs if r.name == run.name and r.start > run.start]
                return None if later else run.name
        return None

    def attempt(self) -> int:
        """Search attempt number, 1-based: 1 + completed broaden steps."""
        return 1 + self.count("broaden", ended=True)

    def batches(self) -> tuple[int, int]:
        """(finished, started) analyse_batch tasks in the current analysis round."""
        last_broaden = max((r.end for r in self.runs if r.name == "broaden" and r.end is not None), default=-1.0)
        batch = [r for r in self.runs if r.name == "analyse_batch" and r.start > last_broaden]
        return sum(1 for r in batch if r.end is not None), len(batch)

    def busy_seconds(self, names: Iterable[str] | None = None) -> float:
        """Time when at least one task (optionally only of ``names``) was running: the union of task
        intervals. Overlapping parallel batches count once, and pauses for user input count zero."""
        wanted = set(names) if names is not None else None
        spans = sorted((r.start, r.end) for r in self.runs if r.end is not None and (wanted is None or r.name in wanted))
        total, cur_start, cur_end = 0.0, None, None
        for start, end in spans:
            if cur_end is None or start > cur_end:
                if cur_end is not None:
                    total += cur_end - cur_start
                cur_start, cur_end = start, end
            else:
                cur_end = max(cur_end, end)
        if cur_end is not None:
            total += cur_end - cur_start
        return total

    def summary_line(self) -> str:
        """One line for the finished run, e.g. '✓ Done in 42.0s · 3 search rounds · 2 batches'."""
        rounds, batches = self.count("tools", ended=True), self.count("analyse_batch", ended=True)
        parts = [f"✓ Done in {format_seconds(self.busy_seconds())}"]
        parts.append(f"{rounds} search round{'s' if rounds != 1 else ''}")
        parts.append(f"{batches} batch{'es' if batches != 1 else ''}")
        if self.attempt() > 1:
            parts.append(f"{self.attempt()} attempts")
        return " · ".join(parts)

    def stage_timings(self) -> list[tuple[str, str, float]]:
        """(stage, status, busy seconds) per stage, for the Trace tab."""
        return [(v.name, v.status, self.busy_seconds(nodes)) for v, (_, nodes) in zip(self.stages(), STAGES, strict=True)]

    def node_timings(self) -> list[tuple[str, float]]:
        """(node, seconds) for every finished task, in start order."""
        return [(r.name, r.end - r.start) for r in self.runs if r.end is not None]

    def stages(self, now: float | None = None) -> list[StageView]:
        now = time.perf_counter() if now is None else now
        waiting = self.waiting_on()
        started = [any(r.name in nodes for r in self.runs) for _, nodes in STAGES]
        views = []
        for i, (stage, nodes) in enumerate(STAGES):
            runs = [r for r in self.runs if r.name in nodes]
            later = any(started[i + 1:])
            if waiting in nodes:
                status = WAITING
            elif any(r.end is None for r in runs):
                status = RUNNING
            elif not runs:
                status = SKIPPED if (later or self.finished) else PENDING
            else:
                status = DONE if (later or self.finished) else RUNNING
            seconds = None
            if runs:
                seconds = max((r.end if r.end is not None else now) for r in runs) - min(r.start for r in runs)
            views.append(StageView(stage, status, self._detail(stage, nodes, status), seconds))
        return views

    def _detail(self, stage: str, nodes: Iterable[str], status: str) -> str:
        parts: list[str] = []
        if status == WAITING:
            parts.append("waiting for your answers" if stage == "Understand" else "waiting for your approval")
        rounds = sum(1 for r in self.runs if r.name == "clarify" and r.end is not None and not r.interrupted)
        if stage == "Understand" and rounds:
            parts.append(f"{rounds} question round(s)")
        if stage == "Fetch" and status in (RUNNING, DONE):
            parts.append(f"attempt {self.attempt()}")
            if self.count("tools", ended=True):
                parts.append(f"{self.count('tools', ended=True)} search round(s)")
        if stage == "Analyse":
            done, total = self.batches()
            if total:
                parts.append(f"batch {done}/{total}")
        if status in (DONE, SKIPPED) or self.finished:
            skipped = [n for n in nodes if n in CONDITIONAL and not self.count(n)]
            parts += [f"{n} skipped" for n in skipped]
        return " · ".join(parts)


def format_seconds(seconds: float | None) -> str:
    if seconds is None:
        return ""
    return f"{seconds:.1f}s" if seconds < 60 else f"{int(seconds // 60)}m {int(seconds % 60):02d}s"


STEPPER_CSS = f"""
<style>
.tms-stepper {{ display: flex; gap: 6px; margin: 4px 0 8px 0; }}
.tms-step {{ flex: 1; border: 1px solid {BORDER}; border-radius: 10px; padding: 8px 10px; background: {SURFACE}; min-width: 0; }}
.tms-step .head {{ font-weight: 600; font-size: 0.9rem; white-space: nowrap; color: {TEXT}; }}
.tms-step .icon {{ display: inline-block; width: 1.2em; }}
.tms-step .detail {{ font-size: 0.75rem; color: {MUTED}; margin-top: 2px; min-height: 1.1em; }}
.tms-step .time {{ font-size: 0.72rem; color: {MUTED}; float: right; font-weight: 400; }}
.tms-step.done {{ border-color: {ACCENT_TINT}; background: {PILL_BG}; }}
.tms-step.done .icon {{ color: {ACCENT}; }}
.tms-step.running {{ border-color: {ACCENT}; box-shadow: 0 0 0 2px {PILL_BG}; }}
.tms-step.running .icon {{ color: {ACCENT}; animation: tms-pulse 1s ease-in-out infinite; }}
.tms-step.waiting {{ border-color: {HIGHLIGHT}; background: {HIGHLIGHT_BG}; }}
.tms-step.waiting .icon {{ color: {HIGHLIGHT}; }}
.tms-step.skipped {{ opacity: 0.55; }}
.tms-step.pending, .tms-step.pending .head {{ color: {MUTED}; }}
@keyframes tms-pulse {{ 50% {{ opacity: 0.3; }} }}
</style>
"""


def stepper_html(views: list[StageView]) -> str:
    """The stepper as HTML (rendered with unsafe_allow_html). All text is escaped."""
    cells = []
    for v in views:
        t = format_seconds(v.seconds) if v.status != PENDING else ""
        cells.append(
            f'<div class="tms-step {v.status}" title="{html.escape(v.status)}">'
            f'<div class="head"><span class="icon">{ICONS[v.status]}</span>{html.escape(v.name)}'
            f'<span class="time">{html.escape(t)}</span></div>'
            f'<div class="detail">{html.escape(v.detail)}</div></div>'
        )
    return STEPPER_CSS + '<div class="tms-stepper">' + "".join(cells) + "</div>"
