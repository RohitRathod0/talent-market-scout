"""Remember user preferences (currency, pay period, country) across runs with the LangGraph Store."""

from __future__ import annotations

import logging

from langchain_core.runnables import RunnableConfig
from langgraph.store.base import BaseStore

from scout.state import ScoutState

log = logging.getLogger(__name__)

PREF_KEY = "default"
PREF_FIELDS = ("currency", "pay_period", "country_code")


def user_id_from(config: RunnableConfig | None) -> str:
    return ((config or {}).get("configurable") or {}).get("user_id") or "local"


def namespace(user_id: str) -> tuple[str, ...]:
    return ("users", user_id, "preferences")


def load_preferences(state: ScoutState, config: RunnableConfig, *, store: BaseStore) -> dict:
    """Load saved preferences into ``state["preferences"]``. A store failure means no preferences."""
    prefs: dict = {}
    if store is not None:
        try:
            item = store.get(namespace(user_id_from(config)), PREF_KEY)
            if item:
                prefs = {k: v for k, v in item.value.items() if k in PREF_FIELDS and v}
        except Exception as e:  # noqa: BLE001
            log.warning("could not load preferences: %r", e)
            return {"preferences": {}, "errors": [f"Preferences store unavailable: {type(e).__name__}"]}
    return {"preferences": prefs}


def save_preferences(state: ScoutState, config: RunnableConfig, *, store: BaseStore) -> dict:
    """Persist the currency and pay period actually used. Defaults never overwrite a stored value:
    currency is saved only when the request named one (or took it from preferences), pay period only
    when it is not the default, country only when known."""
    if store is None or "request" not in state:
        return {}
    req = state["request"]
    ns = namespace(user_id_from(config))
    try:
        current = store.get(ns, PREF_KEY)
        prefs = dict(current.value) if current else {}
        if req.currency:
            prefs["currency"] = req.currency.upper()
        if req.pay_period != "annual":
            prefs["pay_period"] = req.pay_period
        if req.country_code and not state.get("unsupported_country"):
            prefs["country_code"] = req.country_code
        if prefs:
            store.put(ns, PREF_KEY, prefs)
    except Exception as e:  # noqa: BLE001
        log.warning("could not save preferences: %r", e)
        return {"errors": [f"Could not save preferences: {type(e).__name__}"]}
    return {}
