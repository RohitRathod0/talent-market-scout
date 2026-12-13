import pytest
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import ValidationError

from scout import llm, prompts
from scout.llm import LLMStructuredOutputError, structured_call
from scout.schemas import ClarityAssessment

MSG = [HumanMessage("Data Analyst, Bangalore")]
CLEAR = {"is_clear": True, "ambiguities": [], "questions": []}


def test_malformed_first_output_is_retried(fake_models):
    primary, fallback = fake_models
    primary.queue(ClarityAssessment, {"is_clear": "not-a-bool"}, CLEAR)  # first fails validation
    out = structured_call(ClarityAssessment, MSG, purpose="test")
    assert out.is_clear is True
    assert primary.count("ClarityAssessment") == 2
    assert fallback.count("ClarityAssessment") == 0


def test_primary_always_fails_uses_fallback(fake_models):
    primary, fallback = fake_models
    primary.queue(ClarityAssessment, *[ValueError("boom")] * 3)
    fallback.queue(ClarityAssessment, CLEAR)
    out = structured_call(ClarityAssessment, MSG, purpose="test")
    assert out.is_clear is True
    assert primary.count("ClarityAssessment") == 3  # RETRY_ATTEMPTS
    assert fallback.count("ClarityAssessment") == 1


def test_both_fail_raise_structured_output_error(fake_models):
    primary, fallback = fake_models
    primary.queue(ClarityAssessment, *[ValueError("boom")] * 3)
    fallback.queue(ClarityAssessment, {"is_clear": True, "questions": ["a", "b", "c", "d"]})  # > 3 questions
    with pytest.raises(LLMStructuredOutputError) as ei:
        structured_call(ClarityAssessment, MSG, purpose="clarity")
    assert "clarity" in str(ei.value)
    assert isinstance(ei.value.__cause__, ValidationError | ValueError)


def test_missing_primary_model_raises(fake_models, monkeypatch):
    from scout import config

    monkeypatch.setattr(llm, "get_settings", lambda: config.Settings(_env_file=None, primary_model=""))
    with pytest.raises(LLMStructuredOutputError):
        structured_call(ClarityAssessment, MSG, purpose="x")
    assert llm.model_label() == "unconfigured"


def test_tool_model_returns_scripted_tool_calls(fake_models):
    primary, _ = fake_models
    primary.script_tools(AIMessage("", tool_calls=[{"name": "search_jobs", "args": {}, "id": "1"}]))
    out = llm.tool_model([]).invoke(MSG)
    assert out.tool_calls[0]["name"] == "search_jobs"
    assert llm.tool_model([]).invoke(MSG).content == "done"


def test_prompts_format_and_contain_no_literal_numbers():
    import re

    names = [
        "INTAKE_PARSE", "CLARITY_CHECK", "MERGE_ANSWERS", "PLAN", "PLAN_EDIT", "FETCH_AGENT_SYSTEM",
        "BROADEN", "BATCH_EXTRACT", "WRITE_BRIEF", "WRITE_BRIEF_FIX",
    ]
    for name in names:
        text = getattr(prompts, name)
        assert not re.search(r"\d", text), f"{name} contains a literal number"
