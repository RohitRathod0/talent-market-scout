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

The main design choice is that **the model never produces a number**. Code computes a `FactsSheet`:
counts, normalised pay percentiles, merged skill counts, confidence labels and a rule-based outlook. The writer model returns prose through
`with_structured_output`. A number guard rejects any figure in that prose that is not in the facts
sheet: the writer gets one more try, then a code template takes over. Code assembles the final
`MarketBrief`, and every number traces to `postings.json`.

## Human in the loop

`clarify` calls `interrupt()` with 1–3 targeted questions when the request is ambiguous. For example,
"Engineer, Texas" asks which discipline and whether all of Texas or one city. The CLI or Streamlit UI
resumes the same thread with `Command(resume=answers)`, and an `InMemorySaver` checkpointer restores
the state.

Because a resumed node re-runs from the start, nothing has side effects before `interrupt()`.
Answers go into `qa_log` and the run notes. Vague answers get one more round; after that, defaults
are applied and logged as assumptions. An optional second pause lets the user approve or edit the
search plan. A SQLite-backed LangGraph Store remembers each user's currency and pay period across
runs.

## Failure modes

- **The model is non-deterministic even at temperature 0, and so is the planner.** The planner can
  choose different title variants, which means a different set of postings is fetched. A
  deterministic rule pins down the clear cases: a title that contains a plan variant as a whole
  phrase, or nearly equals one, is relevant without asking the model. Borderline titles ("Business
  Analyst" for a Data Analyst request) still go to the model and can flip. Three cached reruns of
  the Bangalore sample gave 67, 48 and 50 relevant postings; the rule supplied 40 each time. (The
  committed sample, run after manager titles were excluded, has 56.) Each brief's figures are exact
  for its own run, but the relevant count for borderline roles is not stable.
- **The data is thin.** Adzuna returns about 500-character snippets, so skill counts are lower
  bounds. Adzuna's predicted salaries are excluded, so pay disclosure is low: 5 of 56 postings in
  Bangalore, just enough for a low-confidence band; the brief withholds a band below 5. Pay period
  detection is a heuristic when the posting doesn't state it, and FX rates are static.
- **The outlook is a heuristic.** Postings show demand, not supply, so "Hard to fill", "Competitive"
  or "Favourable" comes from volume, freshness, employer count and pay spread.
- **Coverage gaps.** The title prefilter can drop unusual but valid titles. Agency reposts under
  different company names can survive dedupe.
- **Operational limits.** Paused threads live in memory and are lost on restart. Adzuna and model
  errors are retried, then degrade (fallback model, template brief, or an empty brief with the
  reason), and are logged in the run notes.

## What's next

1. **Persist relevance verdicts per (role, normalised title)**, so a borderline title gets the same
   answer on every run, plus a **small hand-labelled eval set** to measure relevance precision.
2. Extend that eval set to skill extraction.
3. A second data source and full job descriptions where the terms allow.
4. Supply-side signals, so the outlook is not demand-only.
5. A Postgres checkpointer so paused runs survive restarts.
