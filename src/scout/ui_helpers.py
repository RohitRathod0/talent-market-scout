"""Pure helpers for the Streamlit UI (kept out of the app file so they can be unit-tested)."""

from __future__ import annotations

import hmac
import os
from collections.abc import Mapping, MutableMapping
from typing import Any

from scout.schemas import MarketBrief

# Every setting the app reads. Provider SDKs (Gemini, Groq, ...) read their keys from os.environ, so a
# key missing here would silently break that provider on Streamlit Cloud.
SECRET_KEYS = (
    "ADZUNA_APP_ID", "ADZUNA_APP_KEY", "PRIMARY_MODEL", "FALLBACK_MODEL",
    "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY",
    "ADZUNA_CACHE", "STORE_PATH", "LOG_LEVEL", "APP_PASSCODE",
)
CONFIDENCE_COLOURS = {"High": "#1b7f3b", "Medium": "#b26a00", "Low": "#b3261e"}
OUTLOOK_COLOURS = {"Favourable": "#1b7f3b", "Competitive": "#b26a00", "Hard to fill": "#b3261e"}


def load_secrets(secrets: Mapping[str, Any], environ: MutableMapping[str, str] | None = None) -> list[str]:
    """Copy deployment secrets (st.secrets) into the environment unless already set there.

    Returns the keys that were copied. Environment variables win, so local .env runs are unaffected.
    """
    environ = os.environ if environ is None else environ
    copied = []
    for key in SECRET_KEYS:
        try:
            value = secrets.get(key)
        except Exception:  # noqa: BLE001 - st.secrets raises when no secrets file exists
            return copied
        if value not in (None, "") and not environ.get(key):
            environ[key] = str(value)
            copied.append(key)
    return copied


def passcode_ok(entered: str | None, expected: str) -> bool:
    """True if no passcode is configured, or the entered one matches (constant-time comparison)."""
    if not expected:
        return True
    return hmac.compare_digest((entered or "").encode(), expected.encode())


def split_list(text: str) -> list[str]:
    return [t.strip() for t in (text or "").replace("\n", ",").split(",") if t.strip()]


def plan_edit_payload(original: Mapping[str, Any], form: Mapping[str, Any]) -> dict:
    """Turn the plan-review form into a resume value: approve if nothing changed, else a partial edit."""
    edited: dict[str, Any] = {}
    for key in ("title_variants", "exclude_keywords"):
        if key in form:
            value = split_list(form[key]) if isinstance(form[key], str) else list(form[key])
            if value != list(original.get(key) or []):
                edited[key] = value
    if "where" in form and (form["where"] or "").strip() != (original.get("where") or ""):
        edited["where"] = (form["where"] or "").strip()
    for key in ("max_days_old", "target_postings"):
        if key in form and form[key] is not None and int(form[key]) != int(original.get(key, 0)):
            edited[key] = int(form[key])
    return {"action": "edit", "plan": edited} if edited else {"action": "approve"}


def answers_payload(questions: list[str], values: list[str]) -> dict[str, str]:
    return {q: (values[i] if i < len(values) else "").strip() for i, q in enumerate(questions)}


def insight_rows(brief: MarketBrief) -> list[dict]:
    return [
        {
            "Finding": i.finding,
            "Dimension": i.dimension,
            "Confidence": i.confidence,
            "Why": i.confidence_reason,
            "Postings": i.supporting_postings,
        }
        for i in brief.insights
    ]


def evidence_rows(state: Mapping[str, Any], limit: int = 50) -> list[dict]:
    relevant = set(state.get("relevant_ids") or [])
    rows = []
    for p in state.get("postings", []):
        if relevant and p.id not in relevant:
            continue
        rows.append({"Title": p.title, "Company": p.company or "", "Location": p.location or "",
                     "Posted": p.created.date().isoformat() if p.created else "", "Link": p.url})
        if len(rows) >= limit:
            break
    return rows


def progress_label(node: str) -> str:
    return {
        "load_preferences": "Loading your saved preferences",
        "intake": "Reading the request",
        "clarify": "Waiting for your answers",
        "plan": "Planning the search",
        "review_plan": "Waiting for plan approval",
        "fetch_agent": "Agent deciding which searches to run",
        "tools": "Fetching postings from Adzuna",
        "collect": "Removing duplicates",
        "broaden": "Too few postings: broadening the search",
        "mark_insufficient": "Proceeding with limited data",
        "analyse_batch": "Analysing a batch of postings",
        "merge_analysis": "Merging batch results",
        "compute_facts": "Computing statistics",
        "write_brief": "Writing the brief",
        "finalize": "Assembling the brief",
        "save_preferences": "Saving preferences",
    }.get(node, node)
