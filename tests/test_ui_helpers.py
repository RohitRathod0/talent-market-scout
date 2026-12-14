
from scout.ui_helpers import (
    answers_payload,
    load_secrets,
    plan_edit_payload,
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


def test_runs_left():
    from scout.ui_helpers import runs_left

    assert runs_left(0, 3) == 3 and runs_left(2, 3) == 1 and runs_left(3, 3) == 0 and runs_left(5, 3) == 0
    assert runs_left(10, 0) is None  # 0 = no limit


def test_run_limit_message_is_friendly_and_singular_aware():
    from scout.ui_helpers import run_limit_message

    assert "the 3 runs" in run_limit_message(3) and "the 1 run " in run_limit_message(1)
    assert "locally" in run_limit_message(3)


def test_app_max_runs_is_copied_from_secrets():
    env = {}
    load_secrets({"APP_MAX_RUNS": 2}, env)
    assert env["APP_MAX_RUNS"] == "2"


def test_settings_come_from_secrets_when_there_is_no_env_file(monkeypatch, tmp_path):
    import os

    from scout.config import Settings

    monkeypatch.chdir(tmp_path)  # no .env here
    for key in ("ADZUNA_APP_ID", "PRIMARY_MODEL", "APP_MAX_RUNS"):
        monkeypatch.delenv(key, raising=False)
    copied = load_secrets({"ADZUNA_APP_ID": "from-secrets", "PRIMARY_MODEL": "google_genai:x",
                           "APP_MAX_RUNS": 2}, os.environ)
    try:
        s = Settings()
        assert (s.adzuna_app_id, s.primary_model, s.app_max_runs) == ("from-secrets", "google_genai:x", 2)
    finally:
        for key in copied:
            os.environ.pop(key, None)
