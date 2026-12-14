# Talent Market Scout

A human-in-the-loop LangGraph agent that turns a hiring request such as "Data Analyst, Bangalore" into a
market brief built from real job postings. It covers demand, pay, top skills and a hiring outlook.

Every number in the brief is computed in Python from the fetched postings. The language model plans
the search, calls the jobs API, reads postings and writes the prose. It never produces a figure:
a number guard rejects any figure in its prose that is not in the computed facts.

- **Data source:** [Adzuna](https://developer.adzuna.com/) job search API (`/search` endpoint only, no scraping).
- **Stack:** Python 3.11+, LangGraph, LangChain, Pydantic, Streamlit.
- **Models:** any `provider:model` that `init_chat_model` accepts. Developed with Gemini 2.5 Flash as
  the primary model and Groq `openai/gpt-oss-120b` as the fallback (both have free tiers).
- **Live app:** _link to be added once deployed (see [Deploy](#deploy-streamlit-community-cloud))_.
- **Samples:** two real runs, one clear and one ambiguous, in [`samples/`](samples/README.md).
- **Write-up:** [`WRITEUP.md`](WRITEUP.md) (architecture, human-in-the-loop, failure modes, what's next).
- **Demo:** video link to be added; the script is in [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md).

## Setup and run

**You need:**
- Python 3.11 or later (tested on 3.12).
- Free Adzuna keys from <https://developer.adzuna.com/> (sign up, then create an application).
- A key for one model provider. Gemini's free tier works: create a key at
  <https://aistudio.google.com/apikey>.
- Optional: a Groq key (also free) for the fallback model.

**Install.** Setup takes 5–10 minutes depending on your connection (most of it is `pip install`).

```bash
git clone https://github.com/RohitRathod0/talent-market-scout.git
cd talent-market-scout
python -m venv .venv
# Activate the venv. macOS / Linux:
source .venv/bin/activate
# Windows PowerShell instead:   .venv\Scripts\Activate.ps1
# Windows Command Prompt:       .venv\Scripts\activate.bat
pip install -e ".[dev]"
cp .env.example .env               # Windows Command Prompt: copy .env.example .env
```

**Fill in `.env`** (it is git-ignored; never commit keys):

```ini
ADZUNA_APP_ID=...
ADZUNA_APP_KEY=...
PRIMARY_MODEL=google_genai:gemini-2.5-flash
GOOGLE_API_KEY=...
# optional fallback
FALLBACK_MODEL=groq:openai/gpt-oss-120b
GROQ_API_KEY=...
```

- `PRIMARY_MODEL` and `FALLBACK_MODEL` take any `provider:model` that `init_chat_model` accepts; set
  the API key for each provider you use (`GOOGLE_API_KEY`, `GROQ_API_KEY`, `ANTHROPIC_API_KEY` or
  `OPENAI_API_KEY`).
- `ADZUNA_CACHE=1` (the default) caches Adzuna responses on disk for 24 hours.

**Check the install** (offline, no keys needed): run `pytest`; all tests pass offline.

**Web UI:**

```bash
streamlit run app/streamlit_app.py      # opens http://localhost:8501
```

1. Type a request, e.g. `Data Analyst, Bangalore` (clear) or `Engineer, Texas` (ambiguous), or pick
   an example, and click **Run**. A six-stage stepper shows progress.
2. **Clarifying pause:** for an ambiguous request the app shows "A few questions". Answer them and
   click **Submit answers**; the run resumes on the same thread.
3. **Plan review (optional):** turn on **Review search plan before fetching** before running. You
   can then **Approve** the plan, or **Edit** the title variants, location, date window, target or
   exclude keywords and **Save edits**.
4. **The results:** metric cards across the top, then four tabs:
   - **Brief:** the hiring outlook, recommended title, salary band and its basis, the insights
     with confidence, **Download as Markdown** and **Download JSON**, and the full Markdown brief.
   - **Market data:** pay range, pay by seniority, top hiring companies, top skills, posting age.
   - **Postings:** every analysed posting with its link, filterable.
   - **Trace:** the search plan and any edits, clarifying questions, search attempts, raw query
     parameters, timings, the node trace and the run notes.
5. **Sidebar:** **New run** starts over; **User id** sets whose saved preferences (such as currency)
   are used; **How it works** shows the agent graph.

**CLI (same agent, in the terminal):**

```bash
python -m scout.cli "Data Analyst, Bangalore"      # no pause
python -m scout.cli "Engineer, Texas"              # asks clarifying questions in the terminal
python -m scout.cli "Nurse, Sydney" --review-plan  # also pauses on the search plan
```

Each run writes `brief.json`, `brief.md`, `questions.json`, `postings.json` and `run_log.txt` to
`runs/<timestamp>_<slug>/`. More options are under [Running](#running).

**Rate limits and speed:**
- A run takes about 1–2 minutes, mostly model calls.
- Adzuna requests are throttled to 1 per second and retried with backoff on 429 and 5xx errors.
- `ADZUNA_CACHE=1` (the default) caches responses for 24 hours, so reruns are fast and use no Adzuna
  quota.
- Gemini's free tier sometimes returns 429. The call is retried and then falls back to the second
  model, so an occasional slow run is expected.

**Trade-offs worth knowing:**
- Every number is computed in Python; the model only writes prose, and a number guard rejects any
  figure that isn't in the computed facts.
- Adzuna returns about 500-character description snippets, so skill counts are lower bounds.
- Indian postings rarely disclose pay. The Bangalore sample has exactly 5 postings with pay, the
  minimum for a band, so its band is low confidence; below 5 the brief gives no band, by design.
- Manager, director, head, VP and coach titles are excluded unless the request asks for one, so a
  "Software Engineer" brief doesn't mix in engineering managers' pay.
- Titles that clearly match the role are judged relevant by a deterministic rule. Borderline titles
  go to the model, whose verdict can vary between runs even at temperature 0. See
  [Known limitations](#known-limitations) and [`WRITEUP.md`](WRITEUP.md).

## What a run looks like

1. **Intake:** parses the request into a typed `HiringRequest` (role, location, country, seniority,
   work mode, currency).
2. **Clarify:** if the request is ambiguous ("Engineer, Texas"), the graph pauses with 1–3 questions
   (`interrupt()`). It resumes on the same thread with the answers (`Command(resume=...)`). Clear
   requests skip the pause.
3. **Plan:** builds a `SearchPlan` (title variants, location, date range, target postings). The
   plan can optionally pause for approval or edits.
4. **Fetch:** a tool-calling agent decides which `search_jobs` calls to make.
5. **Collect:** removes duplicates and filters out off-target titles. If too few postings remain, it
   broadens the search and retries (at most twice), otherwise continues and says so in the brief.
6. **Analyse:** postings go to the model in parallel batches (`Send`), which extracts relevance,
   skills, seniority, work mode and pay stated in the text.
7. **Facts:** code computes every number (counts, median, P25–P75, pay by seniority, the
   recommended band, seniority mix, skill counts and pairs, confidence labels, outlook).
8. **Brief:** the model writes the prose around those facts, the number guard checks it, and code
   assembles the final `MarketBrief`. Insights compare and concentrate (top-employer share,
   seniority mix, pay by level, skill pairs); they don't repeat the headline figures already on the
   dashboard cards, and each one states the figure of the fact it cites (checked in code). Output
   is JSON plus Markdown.

## UI

A Streamlit app (`app/streamlit_app.py`, components in `src/scout/ui/`).

**Landing:** type a request or pick an example, optionally turn on plan review, and click Run.

![Landing page: request card with example pills and plan-review toggle](docs/img/landing.png)

**Dashboard:** while the agent runs, a six-stage stepper (Understand → Plan → Fetch → Analyse →
Compute → Write) shows live progress, then collapses to one line. Metric cards and charts use only
the computed facts. Tabs: Brief, Market data, Postings and Trace.

![Results dashboard: metric cards and the Market data tab](docs/img/dashboard.png)

**Trace:** the search plan used, any plan edits (original vs edited), every search call's raw
parameters, per-stage and per-node timings, and the run notes.

![Trace tab: plan, plan edits, raw query parameters and timings](docs/img/trace.png)

## Architecture

The agent is a LangGraph `StateGraph`. Dashed edges are conditional. Sufficiency is checked twice:
after fetching (`collect`: are there enough postings?) and after the relevance check
(`merge_analysis`: are enough of them relevant?). Either can trigger `broaden`, at most twice in
total; a broadened pass only sends new postings to the model. This diagram is generated from the
compiled graph (`docs/graph.mmd`, via `scout.graph.export_mermaid`).

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	load_preferences(load_preferences)
	intake(intake)
	clarify(clarify)
	plan(plan)
	review_plan(review_plan)
	fetch_agent(fetch_agent)
	tools(tools<hr/><small><em>__tools = search_jobs</em></small>)
	collect(collect)
	broaden(broaden)
	mark_insufficient(mark_insufficient)
	analyse_batch(analyse_batch)
	merge_analysis(merge_analysis)
	compute_facts(compute_facts)
	write_brief(write_brief)
	finalize(finalize)
	save_preferences(save_preferences)
	__end__([<p>__end__</p>]):::last
	__start__ --> load_preferences;
	analyse_batch --> merge_analysis;
	broaden --> fetch_agent;
	clarify --> intake;
	collect -.-> analyse_batch;
	collect -.-> broaden;
	collect -.-> mark_insufficient;
	collect -.-> merge_analysis;
	compute_facts --> write_brief;
	fetch_agent -.-> collect;
	fetch_agent -.-> tools;
	finalize --> save_preferences;
	intake -.-> clarify;
	intake -.-> compute_facts;
	intake -.-> plan;
	load_preferences --> intake;
	mark_insufficient -.-> analyse_batch;
	mark_insufficient -.-> merge_analysis;
	merge_analysis -.-> broaden;
	merge_analysis -.-> compute_facts;
	merge_analysis -.-> mark_insufficient;
	plan -.-> fetch_agent;
	plan -.-> review_plan;
	review_plan --> fetch_agent;
	tools --> fetch_agent;
	write_brief --> finalize;
	save_preferences --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

| Node | Does |
|---|---|
| `load_preferences` / `save_preferences` | Read and write the user's saved currency, pay period and country in a persistent SQLite LangGraph Store |
| `intake` | Structured parse of the request and answers; judges whether it is clear |
| `clarify` | `interrupt()` with 1–3 questions; at most 2 rounds, then defaults are applied and logged as assumptions |
| `plan` / `review_plan` | Build the `SearchPlan`; optional second pause to approve or edit it |
| `fetch_agent` + `tools` | Model bound to the `search_jobs` `@tool`; `ToolNode` runs the calls (capped at 12 per attempt) |
| `collect` | Dedupe, title prefilter, the "enough postings?" decision |
| `broaden` | Wider titles, then a longer date window (60, then 90 days) |
| `analyse_batch` (×N via `Send`) / `merge_analysis` | Parallel extraction; fan-in with an `operator.add` reducer; the "enough relevant?" decision |
| `mark_insufficient` | Retries exhausted: continue with what there is and flag it |
| `compute_facts` / `write_brief` / `finalize` | Facts in code, prose by the model, number guard, final assembly |

### State

`ScoutState` (`src/scout/state.py`) is a `TypedDict`. Fields that accumulate across nodes, loops or
parallel branches use a reducer (`operator.add`, or `add_messages` for the fetch conversation); the
rest are overwritten with the current value.

| Field | Type | Reducer | Meaning |
|---|---|---|---|
| `raw_request` | `str` | overwrite | The user's original text; set once |
| `request` | `HiringRequest` | overwrite | Structured request, re-parsed after each round of answers |
| `clarity` | `ClarityAssessment` | overwrite | Is it clear, and what to ask |
| `clarify_rounds` | `int` | overwrite | Pauses so far (max 2) |
| `qa_log` | `list[QA]` | `operator.add` | Every question and answer, so no round is lost |
| `preferences` | `dict` | overwrite | Saved preferences from the Store; only fill gaps the user left |
| `unsupported_country` | `bool` | overwrite | Location outside Adzuna's coverage; skip fetching, return a graceful brief |
| `plan` | `SearchPlan` | overwrite | Current plan; replaced by `plan`, `review_plan`, `broaden` |
| `plan_review` | `str \| None` | overwrite | "approved", "edited: ..." or none |
| `fetch_messages` | `list[AnyMessage]` | `add_messages` | The fetch agent's conversation, tool results included |
| `tool_calls_this_attempt` | `int` | overwrite | Tool calls in this attempt (cap 12) |
| `attempt_msg_start` | `int` | overwrite | Where this attempt starts in `fetch_messages` |
| `raw_postings` | `list[Posting]` | `operator.add` | Everything fetched across attempts; dedupe input |
| `postings` | `list[Posting]` | overwrite | Deduplicated, title-filtered postings |
| `duplicates_removed` | `int` | overwrite | Duplicates removed in the latest pass |
| `attempt` | `int` | overwrite | 0 for the first fetch, then 1..2 |
| `search_attempts` | `list[dict]` | `operator.add` | One summary per attempt (plan, calls, counts) |
| `insufficient_data` | `bool` | overwrite | Retries exhausted with too few postings |
| `batch_results` | `list[PostingExtraction]` | `operator.add` | Per-posting extractions; parallel branches concatenate here (the fan-in) |
| `relevant_ids` | `list[str]` | overwrite | Postings judged relevant |
| `relevance_source` | `dict[str, str]` | overwrite | Per posting: `title_match` (rule) or `llm` |
| `n_analysed` | `int` | overwrite | Postings the model analysed |
| `facts` | `FactsSheet` | overwrite | Every number the brief may use |
| `draft` | `BriefDraft` | overwrite | The model's prose, after the number guard |
| `brief` | `MarketBrief` | overwrite | Final brief, assembled in code |
| `brief_markdown` | `str` | overwrite | The brief as Markdown |
| `assumptions` | `list[str]` | `operator.add` | Defaults, conversions, widening |
| `errors` | `list[str]` | `operator.add` | Handled failures, shown in the run notes |

## Running

**CLI.** The CLI asks clarifying questions in the terminal. It writes `brief.json`, `brief.md`,
`questions.json`, `postings.json` and `run_log.txt` to `runs/<timestamp>_<slug>/`, or to `--out`.

```bash
python -m scout.cli "Data Analyst, Bangalore"
python -m scout.cli "Engineer, Texas"                      # pauses with questions
python -m scout.cli "Engineer, Texas" --answers '["Software engineering", "Austin"]'   # non-interactive
python -m scout.cli "Nurse, Sydney" --review-plan          # also pause to approve or edit the plan
python -m scout.cli "Welder, Houston" --max-postings 300 --user-id alice
```

The exit code is 2 for configuration or Adzuna authentication errors.

**Web UI.**

```bash
streamlit run app/streamlit_app.py
```

Type a request. Answer the questions when it pauses, optionally approve or edit the plan, then read
or download the brief. A step-by-step guide is in [Setup and run](#setup-and-run).

**LangGraph Studio:** `langgraph dev` (uses `langgraph.json`).

**Tests:**

```bash
pytest          # all tests pass offline: no network or API keys needed (fake models, mocked HTTP)
ruff check .
```

## Deploy (Streamlit Community Cloud)

The app is a single Streamlit script (`app/streamlit_app.py`). `requirements.txt` holds the runtime
dependencies, pinned from the tested venv. The app adds `src/` to the import path itself, so the
package does not need to be installed.

**Before you start:** have your Adzuna app id and key, a Gemini API key, and (optional) a Groq key
ready. The repo must be public on GitHub with your latest commits pushed.

**Deploy, click by click:**

1. Open <https://share.streamlit.io> and click **Continue with GitHub**. Authorise Streamlit to see
   your repositories if GitHub asks.
2. On your workspace page, click **Create app** (top right).
3. Choose **Deploy a public app from GitHub** (the option that deploys from an existing repo).
4. Fill in the form:
   - **Repository:** `RohitRathod0/talent-market-scout`
   - **Branch:** `main`
   - **Main file path:** `app/streamlit_app.py`
   - **App URL (optional):** pick a subdomain, e.g. `talent-market-scout`.
5. Click **Advanced settings**:
   - **Python version:** 3.12 (the version the pins were tested on).
   - **Secrets:** open [`.streamlit/secrets.toml.example`](.streamlit/secrets.toml.example), copy
     everything, paste it into the box, and replace the placeholder values with your keys. Keep
     every key top-level (no `[section]` headers).
   - Click **Save**.
6. Click **Deploy**. The first build installs the requirements and takes a few minutes; the log
   panel shows progress.
7. **Check it works:** when the app opens, run `Data Analyst, Bangalore`. You should see the
   stepper, then the dashboard with four tabs. Then run `Engineer, Texas` and check that the
   clarifying questions appear and the run resumes after you answer.
8. Copy the app URL from the browser and put it in the "Live app" line at the top of this README.

**Protecting your quotas on a public link:**
- `APP_MAX_RUNS` (default 3) caps new runs per browser session. When the cap is hit, the app shows
  a short message instead of the Run form. Answering a clarifying question does not count as a run,
  and **New run** does not reset the count. A visitor can get a fresh session by reloading the
  page, so this slows casual use rather than stopping a determined one.
- `APP_PASSCODE` is the stronger guard: when set, nobody can run anything without it. Share it only
  with reviewers.
- Set `APP_MAX_RUNS = 0` to remove the cap (for example, locally).

**If something goes wrong:**
- **"Configuration needed" on the page:** a required secret is missing or misspelt. Fix it under
  **App settings → Secrets**.
- **Build fails:** open **Manage app** (bottom right) to read the log. Check the Python version is
  3.12.
- **Gemini 429 errors:** the free tier is rate-limited; the app retries and then uses the fallback
  model, so set `FALLBACK_MODEL` and `GROQ_API_KEY`.

**How the secrets reach the code:**
- At startup the app copies these values from `st.secrets` into the environment. Provider SDKs
  (Gemini, Groq and others) read their keys from the environment, not from the app's settings.
- Environment variables that are already set take precedence. Locally there is no secrets file, and
  the app reads `.env` as the CLI does.
- With no `.env` (as on Streamlit Cloud), every setting comes from the secrets.
- To test the deployed configuration locally, copy `.streamlit/secrets.toml.example` to
  `.streamlit/secrets.toml` (git-ignored), fill it in, and move `.env` aside.

**What persists on Streamlit Cloud:**
- The container's disk is temporary, so saved preferences (`.cache/store.sqlite`) and the Adzuna
  cache last until the app restarts.
- Runs paused for answers live in memory and are lost on a restart.
- If the filesystem refuses writes, the Adzuna cache switches itself off and searches carry on
  uncached.

**Changing secrets later:** go to **App settings → Secrets** and save. The app restarts with the new
values.

**After changing dependencies:** run
`python scripts/export_requirements.py > requirements.txt` in the venv.

## Design decisions

**Numbers in code, prose by the model.** `compute_facts` builds a `FactsSheet` holding every figure
and its formatted text. The writer model gets that sheet and returns a `BriefDraft` through
`with_structured_output`. Code then assembles the `MarketBrief`: confidence labels, supporting counts,
salary band and outlook all come from code, never from the model.

**Number guard.** Every number in the draft (money in ₹/$/£, k/L/LPA/Cr, percentages, plain counts)
must match a figure in the facts sheet: within 2% for money, within 1 percentage point for
percentages. On a violation the writer is asked once more. If it still invents numbers, the offending
fields are replaced with sentences generated from code, and the run notes say so.

**Relevance.** Adzuna's keyword search returns many adjacent roles, so relevance is decided in two
layers:
- A rule comes first. After removing seniority words and punctuation, a title that contains a plan
  title variant as a whole phrase, or scores `token_sort_ratio ≥ 90` against one, is relevant.
  ("Sr. Data Analyst" and "AI Data Analyst" match; "Data Engineer" doesn't.)
- Only the remaining titles get the model's verdict. Each posting records which layer decided
  (`relevance_source`).

**Confidence thresholds** (`analysis/confidence.py`, `config.py`):

| Dimension | High | Medium | Otherwise | Why |
|---|---|---|---|---|
| Demand | ≥ 50 relevant postings | ≥ 15 | Low ("directional") | Below 15 a single employer's batch of postings can dominate |
| Pay | ≥ 30 postings disclose pay **and** IQR/median ≤ 0.6 | ≥ 10 with a median | Low | A median is stable around 30 samples; a wider spread means mixed levels or roles |
| Skill | ≥ 40 analysed **and** ≥ 15 mention it | ≥ 15 analysed and ≥ 5 mention it | Low | A skill named by a handful of postings is anecdote |

Other thresholds:
- If the search ran out of retries, every label drops one level.
- Fewer than 5 postings with pay (`MIN_SALARY_SAMPLES`) means no salary band at all.
- 30 postings (`MIN_POSTINGS`) is the bar for "enough data" before and after the relevance check.

**Outlook heuristic** (`analysis/outlook.py`). Postings show demand, not supply, so the outlook is
built from demand proxies. The first rule that matches wins:

| Rule | Outlook |
|---|---|
| Retries exhausted and fewer than 20 relevant postings (niche or scarce) | **Hard to fill** |
| At least 100 postings, at least half posted in the last 14 days, and P75/P25 ≥ 1.8 (employers paying premiums) | **Hard to fill** |
| At least 60 postings from at least 25 employers | **Competitive** |
| Anything else | **Favourable** |

The writer model may phrase the reason, but the label is the rule's.

**Batching.** The assessment requires batching above 200 postings. This agent batches every 40
postings (`ANALYSIS_BATCH_SIZE`), because per-posting extraction is more reliable on shorter inputs.
Batches run in parallel through `Send`. A batch that misses more than 10% of its posting ids is asked
again once for the missing ones. Any still missing are counted as relevant with no skills, and the
gap is logged in the run notes.

**Model resilience.** Each structured call is retried three times on the primary model, then sent to
the fallback model. If both fail, the node degrades rather than crashing: intake asks a generic
question, a batch is marked unanalysed, or the brief is written from a code template.

**Preferences (Store).** A SQLite-backed LangGraph Store remembers each user's currency, pay period
and country across runs and processes, keyed by `--user-id`. Saved preferences only fill fields the
request leaves out.

## Edge cases

| Case | Handling | Test |
|---|---|---|
| More than 200 postings | Parallel batches of 40 via `Send`, merged by an `operator.add` reducer | `test_large_volume.py` (450 postings → 12 batches) |
| Niche role or small location | Broaden titles, then dates (60 → 90 days), at most twice; then continue, flag `insufficient_data`, downgrade confidence | `test_graph_e2e.py::test_insufficient_data_run`, `::test_too_few_relevant_after_analysis_broadens_without_reanalysing` |
| Vague request, or vague answers | Up to 2 rounds of questions, then sensible defaults recorded as assumptions | `test_intake.py::test_vague_answers_twice_then_defaults` |
| Location Adzuna doesn't cover | Asks once, then returns a brief that says there is no data source | `test_intake.py::test_unsupported_country_asks_once_then_ends_gracefully` |
| Missing or inconsistent salary | Hourly ×2080, monthly ×12, daily ×260; unstated periods inferred from magnitude; Adzuna's predicted salaries excluded; currencies converted at a static rate; band withheld below 5 samples; the recommended band uses the requested seniority, else the most common level with enough pay data, and states its basis | `test_analysis.py::test_salary_*` |
| API rate limits, timeouts, 5xx | Client throttle (1 request/s), exponential backoff honouring `Retry-After`; errors come back to the agent as text, never as a crash | `test_adzuna.py` |
| Adzuna completely down | Run finishes with an empty, low-confidence brief that says why | `test_graph_e2e.py::test_adzuna_down_still_produces_brief` |
| Bad keys or missing config | Clear message, exit code 2 | `test_adzuna.py::test_401_raises_auth_error`, `test_graph_e2e.py::test_missing_config_exits_2` |
| Malformed model output | Retry, then fallback model, then degrade | `test_llm.py`, `test_brief.py::test_writer_failure_uses_template` |
| Duplicates and reposts | Same Adzuna id, or same title, company (legal suffixes such as Inc or Pvt Ltd removed) and location; plus same company, same location and title `token_sort_ratio ≥ 95` | `test_analysis.py::test_dedupe_*`, `::test_near_dupe_*` |

## Known limitations

- **Skills are under-counted.** Adzuna returns about 500 characters of each description, much of it
  company boilerplate, so skill counts are lower bounds.
- **Pay disclosure can be low**, especially in India, because Adzuna's own salary predictions are
  excluded. The Bangalore sample has 5 postings with pay, just enough for a low-confidence band.
- **Pay period detection is heuristic** when a posting does not state hourly, monthly or annual.
- **No supply-side data,** so the outlook rests on demand proxies only.
- **The title prefilter** can drop valid postings with unusual titles.
- **Relevance for borderline titles can flip between runs.** Rule-matched titles are stable, but the
  model's verdict on borderline titles is not deterministic even at temperature 0. The planner also
  varies (different title variants mean different postings fetched). Three cached reruns of the
  Bangalore sample gave 67, 48 and 50 relevant postings; the title rule supplied 40 each time. The
  committed run, which also excludes manager titles, has 56 (see `samples/README.md`). The model
  can also misclassify adjacent roles.
- **FX rates are static** (`config.FX_TO_USD`).
- **Paused threads live in memory** (`InMemorySaver`), so a restart loses a run waiting for answers.
  Saved preferences persist in SQLite.
- **Single data source:** agency reposts of the same job under different company names can survive
  dedupe.

## Project layout

```
src/scout/
  graph.py          StateGraph assembly, checkpointer, store, mermaid export
  state.py          ScoutState and BatchState
  schemas.py        Pydantic models (HiringRequest, SearchPlan, Posting, FactsSheet, MarketBrief, ...)
  config.py         Settings and every threshold, with the reason for each
  llm.py            Structured calls with retry and fallback
  prompts.py        All prompts (no literal numbers; enforced by a test)
  nodes/            One module per graph step
  analysis/         Dedupe, relevance, salary, skills, stats, confidence, outlook, number guard
  tools/adzuna.py   The search_jobs @tool and the HTTP client (retries, throttle, cache)
  cli.py, render.py, ui_helpers.py
app/streamlit_app.py
.streamlit/config.toml  Streamlit settings (no secrets)
requirements.txt    Pinned runtime dependencies for deployment
scripts/export_requirements.py
samples/            Two real runs with briefs, questions, postings and logs
tests/              Offline test suite
```
