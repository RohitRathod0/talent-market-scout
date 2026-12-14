# Compliance audit

Every requirement in the assessment brief, where it is met, and the evidence. Line references are
to the code at the commit that added this file.

Status: **Met**, **Partial** or **Missing**. Two deliverables are still open, and both are actions for
the author rather than code: the demo video and the deployed link (see the end).

## Agent steps

| Requirement | Where it's met | Evidence | Status |
|---|---|---|---|
| **Step 1.** Intake role, location and optional details (seniority, remote or on-site, currency) into a typed graph state | `src/scout/schemas.py:24` `HiringRequest`; `src/scout/state.py:28` `ScoutState`; `src/scout/nodes/intake.py:98` | `tests/test_intake.py`; README "State" (line 234) | Met |
| **Step 2.** Ambiguous request: pause, show 1–3 targeted questions, resume from the same point with the answers in state; skip when clear | `src/scout/nodes/clarify.py:33` `interrupt()`; `src/scout/nodes/intake.py:147` `route_after_intake`; `src/scout/graph.py:85` | `test_intake.py::test_ambiguous_request_pauses_and_resumes`, `::test_clear_request_skips_pause`; `samples/02_ambiguous_engineer-texas/questions.json` | Met |
| **Step 3.** Search plan: title variants, location, date range, target number of postings | `src/scout/schemas.py:55` `SearchPlan`; `src/scout/nodes/plan.py:84` | Run notes "Attempt 1: …" in both samples | Met |
| **Step 3.** Fetch real postings by tool calling, then remove duplicates | `src/scout/tools/adzuna.py:320` `@tool search_jobs`; `src/scout/llm.py:102` `bind_tools`; `src/scout/nodes/fetch.py:21` `ToolNode`; `src/scout/analysis/dedupe.py:36` | `tests/test_fetch.py`; `test_analysis.py::test_dedupe_*`; funnel in `samples/README.md` | Met |
| **Step 3.** Too few relevant postings: broaden and retry at most twice, then continue and say so in the brief | `src/scout/nodes/collect.py:70`; `src/scout/nodes/broaden.py:55`; `src/scout/config.py:60` `MAX_BROADEN_RETRIES = 2`; `src/scout/schemas.py:280` `insufficient_data` | `test_graph_e2e.py::test_insufficient_data_run`, `::test_too_few_relevant_after_analysis_broadens_without_reanalysing` | Met |
| **Step 4.** Analyse postings with an LLM; over 200 postings are split into batches and merged | `src/scout/nodes/analyse.py:33` `Send`; `src/scout/config.py:80` batch size 40; `src/scout/nodes/analyse.py:121` `merge_analysis` | `test_large_volume.py::test_450_postings_dispatch_12_batches_and_merge_all` | Met |
| **Step 4.** Demand: relevant postings, recency, top hiring employers | `src/scout/analysis/stats.py:35` `demand_stats` | Dashboard metric cards; `samples/README.md` spot-check | Met |
| **Step 4.** Pay: median, middle 50%, share disclosing pay, one currency and one period | `src/scout/analysis/salary.py:58` `normalise_pay`, `:148` `compensation_facts` | `test_analysis.py::test_salary_*`; sample 02 spot-check | Met |
| **Step 4.** Skills: most requested, counted once per posting, variants merged ("Postgres" = "PostgreSQL") | `src/scout/analysis/skills.py:18` aliases, `:172` `count_skills` | `test_analysis.py` (Postgres case), `::test_canonicalise_variants` | Met |
| **Step 5.** Brief as JSON and Markdown | `src/scout/nodes/brief.py:387` `finalize`; `src/scout/render.py:16` | `samples/*/brief.json`, `samples/*/brief.md` | Met |
| Summary: 2–3 sentences | `src/scout/schemas.py:228`; checked in code at `src/scout/nodes/brief.py:200` `summary_problem` (re-ask, then template) | `test_brief.py::test_long_summary_is_reasked_then_fixed`, `::test_one_sentence_summary_falls_back_to_template` | Met |
| Insights: each with a confidence tag and the number of supporting postings | `src/scout/schemas.py:241` `Insight`; `src/scout/analysis/confidence.py:62`; insight rules at `src/scout/nodes/brief.py:140` | `test_brief.py::test_insights_confidence_and_support` | Met |
| Recommendations: job title, salary band, top skills for the JD | `src/scout/schemas.py:258` `Recommendations` | Both samples | Met |
| Hiring outlook: exactly one of Favourable / Competitive / Hard to fill, with a one-line reason | `src/scout/schemas.py:18` `OutlookLabel`; `src/scout/analysis/outlook.py:19` | Both samples; README "Outlook heuristic" (line 409) | Met |
| Run notes: questions and answers, postings analysed, assumptions | `src/scout/schemas.py:275` `RunNotes` | Run notes in both samples | Met |
| Confidence thresholds set and justified | `src/scout/analysis/confidence.py`, `src/scout/config.py` | README "Confidence thresholds" (line 396); `WRITEUP.md` | Met |
| **Step 6.** More than 200 postings | Batching (above) | `test_large_volume.py` | Met |
| **Step 6.** Niche roles or small locations | Broaden loop; low-confidence brief | `test_graph_e2e.py::test_insufficient_data_run` | Met |
| **Step 6.** Vague request, or vague answer to a question | `src/scout/config.py:62` `MAX_CLARIFY_ROUNDS = 2`, then logged defaults | `test_intake.py::test_vague_answers_twice_then_defaults` | Met |
| **Step 6.** Missing or inconsistent salary (hourly vs annual, none) | `src/scout/analysis/salary.py:58` | `test_analysis.py::test_salary_mixed_periods_normalised`, `::test_salary_none_is_insufficient` | Met |
| **Step 6.** Jobs API rate limits, timeouts and errors | `src/scout/tools/adzuna.py` (throttle, backoff honouring `Retry-After`, errors returned to the agent as text) | `test_adzuna.py::test_429_then_200_is_retried`, `::test_timeouts_return_error_string`; `test_graph_e2e.py::test_adzuna_down_still_produces_brief` | Met |

## Technical requirements

| Requirement | Where it's met | Evidence | Status |
|---|---|---|---|
| **Must.** LangGraph `StateGraph` with a typed state explainable field by field | `src/scout/graph.py:65`; `src/scout/state.py:28` (docstring per field) | README "State" (line 234) | Met |
| **Must.** The Step 2 pause with `interrupt()`, resumed with `Command(resume=...)` | `src/scout/nodes/clarify.py:33`; `src/scout/cli.py:164`; `app/streamlit_app.py:157` | `test_graph_e2e.py::test_ambiguous_run_pauses_and_resumes`; `test_streamlit_app.py::test_clarify_pause_then_brief` | Met |
| **Must.** Checkpointer so a paused run resumes on the same thread | `src/scout/graph.py:42` `InMemorySaver` | Same tests | Met |
| **Must.** Conditional edges: clarify or skip; enough postings or fetch again | `src/scout/graph.py:85` (intake), `:91` (collect), `:97` (merge) | `test_graph_e2e.py` | Met |
| **Must.** Jobs API as a LangChain `@tool` bound to the model | `src/scout/tools/adzuna.py:320`; `src/scout/llm.py:102` | `test_fetch.py` | Met |
| **Must.** Brief through Pydantic models, not parsed from free text | `src/scout/llm.py:81` `with_structured_output`; `src/scout/schemas.py` | `test_schemas.py`; `test_brief.py` | Met |
| Good to have: minimal web UI that handles the pause | `app/streamlit_app.py`; `src/scout/ui/` | `tests/test_streamlit_app.py` | Met |
| Good to have: deployed app with a link | Deploy steps in README "Deploy (Streamlit Community Cloud)" (line 304); `.streamlit/secrets.toml.example`; per-session run limit (`app/streamlit_app.py:132`) | README "Live app" line is a placeholder | **Missing** (deploy, then add the link) |
| Good to have: second pause to approve or edit the search plan | `src/scout/nodes/review_plan.py:67`; `src/scout/ui/plan_card.py` | `test_graph_e2e.py::test_plan_review_run_has_two_pauses`; `test_streamlit_app.py::test_plan_review_pause_with_edit` | Met |
| Good to have: parallel batch analysis with `Send` | `src/scout/nodes/analyse.py:33` | `test_large_volume.py` | Met |
| Good to have: retries or a fallback model on malformed output | `src/scout/llm.py:81-86` (`with_retry`, `with_fallbacks`) | `test_llm.py`; `test_brief.py::test_writer_failure_uses_template` | Met |
| Stretch: a LangGraph Store remembering preferences such as currency across runs | `src/scout/nodes/memory.py:26`; `src/scout/graph.py:56` `SqliteStore` | `test_store.py::test_currency_preference_survives_a_new_process`; `test_graph_e2e.py::test_preferences_persist_across_threads` | Met |
| Language: Python | `pyproject.toml` (`requires-python >= 3.11`) | | Met |
| Frameworks: LangGraph and LangChain | `pyproject.toml`; `src/scout/graph.py`, `src/scout/llm.py` | | Met |
| LLM provider key in `.env`, never committed | `.env.example`; `.gitignore` (`.env`, `.streamlit/secrets.toml`) | `.env` never in git history | Met |
| Jobs data: a public jobs API, no scraping | Adzuna `/search` only: `src/scout/tools/adzuna.py:228` | README data source line | Met |

## Deliverables

| Requirement | Where it's met | Evidence | Status |
|---|---|---|---|
| Clean, well-structured code with meaningful commit messages | Repo layout (README "Project layout"); Conventional Commit messages | `ruff check .` clean | Met |
| README: what it does, setup, how to run, known limitations | `README.md` intro; "Setup and run" (line 19); "Running"; "Known limitations" (line 450) | Fresh-clone check (below) | Met |
| `.env.example`, no keys or secrets in the repo | `.env.example`; `.streamlit/secrets.toml.example` (placeholders only) | Secrets scan of samples and history: 0 key values | Met |
| Public repository that can be cloned and run | <https://github.com/RohitRathod0/talent-market-scout> | Fresh-clone check (below) | Met |
| Two sample runs with brief JSON, Markdown and questions: one clear, one ambiguous | `samples/01_clear_data-analyst-bangalore/`, `samples/02_ambiguous_engineer-texas/` | `samples/README.md` with hand spot-checks | Met |
| One-page write-up: architecture, human-in-the-loop, failure modes, what's next | `WRITEUP.md` (all four sections, about 600 words); detail in `docs/DATA_QUALITY.md` | | Met |
| 2–3 minute demo walkthrough (video link) | Script: `docs/DEMO_SCRIPT.md` | README "Demo" line is a placeholder | **Missing** (record and link) |

## Rules

| Rule | How it's followed | Status |
|---|---|---|
| No off-the-shelf labour-market or salary product as the core | Adzuna is used only for raw postings (`/search`); no `/histogram`, `/top_companies`, `/geodata` or `/history`. All statistics are computed in `src/scout/analysis/`; a number guard (`src/scout/analysis/number_guard.py:88`) rejects any figure in the model's prose that is not in the computed facts | Met |
| Keep the repo public; do not commit the assessment document | Repo is public; `.gitignore` excludes `*.pdf` and the planning document; neither appears in git history | Met |
| Live walkthrough: run on any role and location given on the spot | CLI and web UI accept any request; unsupported countries are handled (`test_intake.py::test_unsupported_country_asks_once_then_ends_gracefully`); a fresh clone ran a live request end to end | Met |

## Fresh-clone check

Cloned the public repo into an empty folder and followed README "Setup and run" on Windows with
Python 3.12:

- `python -m venv .venv`, activate, `pip install -e ".[dev]"`: worked (about 7 minutes, mostly
  downloads).
- `cp .env.example .env` with no keys, then `pytest`: all tests passed offline. `ruff check .` was
  clean.
- With no keys, the CLI printed what was missing and exited with code 2; the web UI showed a
  "Configuration needed" message without crashing.
- With keys, `streamlit run app/streamlit_app.py` passed its health check, and a live "Data Analyst,
  Bangalore" run finished in under a minute with the full dashboard and both downloads.

## Open items

1. **Demo video:** record the 2–3 minute walkthrough from `docs/DEMO_SCRIPT.md`, upload it unlisted,
   and replace the "Demo" placeholder at the top of the README.
2. **Deployed link:** follow README "Deploy (Streamlit Community Cloud)", then replace the "Live app"
   placeholder at the top of the README.
