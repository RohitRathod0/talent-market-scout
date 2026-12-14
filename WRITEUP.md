# Talent Market Scout: write-up

## Architecture

The agent is a LangGraph `StateGraph` over a typed `ScoutState`. Fields that build up over the run
use an `operator.add` reducer; fields holding the current value are overwritten.

The run moves through these steps:
- `intake` parses the request into a `HiringRequest`, and `plan` writes a `SearchPlan`.
- A tool-calling agent bound to an Adzuna `search_jobs` `@tool` decides which searches to run.
- `collect` removes duplicates and off-target titles.
- Postings are analysed in parallel batches of 40 through `Send`, merged by the reducer.

Conditional edges check for at least 30 postings after fetching and again after the relevance
check. Either can trigger `broaden` (wider titles, then longer windows), at most twice.

The main design choice is that **the model never produces a number**. Code computes a `FactsSheet`
(counts, pay percentiles, skill counts, confidence labels, a rule-based outlook). The writer returns
prose through `with_structured_output`. A number guard rejects any figure in that prose that is not
in the facts sheet: the writer gets one more try, then a code template takes over. Code assembles
the final `MarketBrief`, and every number traces to `postings.json`.

## Human in the loop

`clarify` calls `interrupt()` with 1–3 targeted questions when the request is ambiguous. For example,
"Engineer, Texas" asks which discipline and whether all of Texas or one city. The CLI or Streamlit UI
resumes the same thread with `Command(resume=answers)`, and an `InMemorySaver` checkpointer restores
the state.

A resumed node re-runs from the start, so nothing has side effects before `interrupt()`. Answers go
into `qa_log` and the run notes; vague answers get one more round, then logged defaults. An optional
second pause lets the user approve or edit the search plan. A SQLite-backed LangGraph Store
remembers each user's currency and pay period across runs.

## Failure modes

- **The model and planner are non-deterministic, even at temperature 0.** The planner can pick
  different title variants, so different postings are fetched. A rule makes clear titles relevant
  without the model, but borderline ones ("Business Analyst" for Data Analyst) can flip: three
  cached reruns of the Bangalore sample gave 67, 48 and 50 relevant postings, 40 by rule each time.
  Each brief is exact for its own run; the relevant count for borderline roles is not stable.
- **The data is thin.** Adzuna returns about 500-character snippets, so skill counts are lower
  bounds. Excluding Adzuna's predicted salaries keeps pay disclosure low (5 of 56 Bangalore
  postings, a low-confidence band; below 5, no band). Pay periods are inferred when unstated; FX
  rates are static.
- **The outlook is a heuristic.** Postings show demand, not supply, so "Hard to fill", "Competitive"
  or "Favourable" comes from volume, freshness, employer count and pay spread.
- **Coverage gaps.** The title prefilter can drop unusual but valid titles. Agency reposts under
  different company names can survive dedupe.
- **Operational limits.** Paused threads live in memory and are lost on restart. Adzuna and model
  errors are retried, then degrade (fallback model, template brief, or an empty brief with the
  reason), and are logged in the run notes.
- **Data quality.** Found and fixed six data-quality issues; on identical data, relevant postings
  226 → 211 and the pay band now uses one seniority level. See `docs/DATA_QUALITY.md`, reproducible
  with `python scripts/replay_fixes.py`.

## What's next

1. **Persist relevance verdicts per (role, normalised title)**, so a borderline title gets the same
   answer on every run, plus a **small hand-labelled eval set** to measure relevance precision.
2. Extend that eval set to skill extraction.
3. A second data source and full job descriptions where the terms allow.
4. Supply-side signals, so the outlook is not demand-only.
5. A Postgres checkpointer so paused runs survive restarts.
