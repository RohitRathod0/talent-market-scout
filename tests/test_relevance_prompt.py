"""Fix 1: the planner and the relevance check agree on what counts as the role."""


from scout import prompts
from scout.nodes.analyse import analyse_batch, dispatch_batches
from scout.schemas import BatchExtraction, HiringRequest, Posting, PostingExtraction, SearchPlan

PLAN = SearchPlan(title_variants=["Data Analyst", "Senior Data Analyst", "Analytics Analyst"], where="Bangalore",
                  country_code="in", max_days_old=30, target_postings=150)


def req(seniority="any"):
    return HiringRequest(raw_text="Data Analyst, Bangalore", role="Data Analyst", location="Bangalore",
                         country_code="in", seniority=seniority)


def captured_prompt(fake_models, request, titles):
    primary, _ = fake_models
    seen = []

    def respond(messages):
        seen.append(messages[0].content)
        return BatchExtraction(items=[PostingExtraction(posting_id="p1", is_relevant=True)])

    primary.queue(BatchExtraction, respond)
    analyse_batch({"batch": [Posting(id="p1", title="Data Analyst")], "batch_index": 0, "request": request,
                   "titles": titles})
    return seen[0]


def test_planner_prompt_requires_same_role():
    text = prompts.PLAN
    assert "SAME role" in text and "Never adjacent or different" in text
    assert "adjacent" not in prompts.BROADEN_STEP_1.replace("never adjacent", "")


def test_plan_titles_reach_relevance_prompt(fake_models):
    sends = dispatch_batches({"postings": [Posting(id="p1", title="x")], "request": req(), "plan": PLAN})
    assert sends[0].arg["titles"] == PLAN.title_variants
    prompt = captured_prompt(fake_models, req(), PLAN.title_variants)
    assert 'Titles that count as this role: "Data Analyst", "Senior Data Analyst", "Analytics Analyst".' in prompt


def test_seniority_any_forbids_level_rejection(fake_models):
    prompt = captured_prompt(fake_models, req("any"), PLAN.title_variants)
    assert prompts.SENIORITY_ANY in prompt
    prompt = captured_prompt(fake_models, req("senior"), PLAN.title_variants)
    assert prompts.SENIORITY_ANY not in prompt and "requested seniority is senior" in prompt


def test_titles_fall_back_to_role_without_plan(fake_models):
    sends = dispatch_batches({"postings": [Posting(id="p1", title="x")], "request": req()})
    assert sends[0].arg["titles"] == ["Data Analyst"]
