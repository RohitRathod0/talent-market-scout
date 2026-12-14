from datetime import UTC, datetime

from scout.schemas import Posting
from scout.ui_helpers import (
    answers_payload,
    evidence_rows,
    load_secrets,
    plan_edit_payload,
    progress_label,
    split_list,
)

PLAN = {"title_variants": ["Data Analyst", "BI Analyst"], "where": "Bangalore", "country_code": "in",
        "max_days_old": 30, "target_postings": 150, "exclude_keywords": []}


def test_plan_form_unchanged_is_approve():
    form = {"title_variants": "Data Analyst, BI Analyst", "where": "Bangalore", "max_days_old": 30,
            "target_postings": 150, "exclude_keywords": ""}
    assert plan_edit_payload(PLAN, form) == {"action": "approve"}


def test_plan_form_edits_only_changed_fields():
    form = {"title_variants": "Data Analyst,\nReporting Analyst", "where": " Mumbai ", "max_days_old": 60,
            "target_postings": 150, "exclude_keywords": "intern"}
    assert plan_edit_payload(PLAN, form) == {
        "action": "edit",
        "plan": {"title_variants": ["Data Analyst", "Reporting Analyst"], "exclude_keywords": ["intern"],
                 "where": "Mumbai", "max_days_old": 60},
    }


def test_answers_payload_and_split():
    assert answers_payload(["a?", "b?"], [" x ", ""]) == {"a?": "x", "b?": ""}
    assert answers_payload(["a?"], []) == {"a?": ""}
    assert split_list(" a, ,b\nc ") == ["a", "b", "c"]


def test_load_secrets_env_wins():
    env = {"PRIMARY_MODEL": "local:model"}
    copied = load_secrets({"PRIMARY_MODEL": "cloud:model", "ADZUNA_APP_ID": "abc", "UNRELATED": "x"}, env)
    assert copied == ["ADZUNA_APP_ID"]
    assert env == {"PRIMARY_MODEL": "local:model", "ADZUNA_APP_ID": "abc"}


def test_load_secrets_tolerates_missing_secrets_file():
    class Broken:
        def get(self, key):
            raise FileNotFoundError("no secrets.toml")

    assert load_secrets(Broken(), {}) == []


def test_evidence_rows_only_relevant():
    ps = [Posting(id=str(i), title=f"T{i}", url=f"https://x/{i}", created=datetime(2026, 12, 1, tzinfo=UTC))
          for i in range(3)]
    rows = evidence_rows({"postings": ps, "relevant_ids": ["0", "2"]})
    assert [r["Title"] for r in rows] == ["T0", "T2"] and rows[0]["Posted"] == "2026-12-01"


def test_progress_label():
    assert progress_label("broaden").startswith("Too few")
    assert progress_label("unknown_node") == "unknown_node"


def test_load_secrets_exports_every_provider_key():
    """Provider SDKs read keys from os.environ; Groq was once missing from this list."""
    secrets = {k: f"value-{k}" for k in ("GOOGLE_API_KEY", "GROQ_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY",
                                          "ADZUNA_APP_ID", "ADZUNA_APP_KEY", "APP_PASSCODE")}
    env: dict[str, str] = {}
    load_secrets(secrets, env)
    assert env == secrets


def test_passcode_ok():
    from scout.ui_helpers import passcode_ok

    assert passcode_ok(None, "")  # no passcode configured: no gate
    assert passcode_ok("anything", "")
    assert passcode_ok("s3cret", "s3cret")
    assert not passcode_ok("wrong", "s3cret")
    assert not passcode_ok("", "s3cret")
    assert not passcode_ok(None, "s3cret")


def test_preference_chips():
    from scout.ui.sidebar import preference_chips

    assert preference_chips(None) == []
    assert preference_chips({}) == []
    chips = preference_chips({"pay_period": "annual", "currency": "inr", "country_code": "in", "extra_pref": "x"})
    assert chips == ["Currency · INR", "Pay period · annual", "Country · IN", "Extra pref · x"]
    assert preference_chips({"currency": None, "pay_period": ""}) == []


def test_can_run():
    from scout.ui.inputs import can_run

    assert not can_run(None) and not can_run("") and not can_run("   ")
    assert can_run("Data Analyst, Bangalore")


def test_chips_html_escapes_and_handles_empty():
    from scout.ui.sidebar import chips_html

    assert chips_html([]) == '<span class="tms-chip muted">none yet</span>'
    out = chips_html(["Currency · INR", "<b>x</b>"])
    assert out.count('class="tms-chip"') == 2 and "&lt;b&gt;x&lt;/b&gt;" in out and "<b>" not in out
