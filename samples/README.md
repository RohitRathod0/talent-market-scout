# Sample runs

Two real runs of the CLI against the live Adzuna API, with `google_genai:gemini-2.5-flash` as the model
(fallback `groq:openai/gpt-oss-120b`, not needed in either run). Each folder holds:

| File | What it is |
|---|---|
| `brief.json` | The `MarketBrief` (Pydantic), as produced |
| `brief.md` | The same brief rendered as Markdown |
| `questions.json` | Clarifying questions and the answers given (`paused: false` with a note if none) |
| `postings.json` | The evidence trail: every analysed posting with its link, pay, relevance verdict, `relevance_source` (`title_match` or `llm`) and extracted skills |
| `run_log.txt` | Node sequence, every tool call the model made, and handled errors |

Both runs used `--max-postings 300` (the default target is 150) to give the samples more evidence.

## 01 — clear request: "Data Analyst, Bangalore"

```
python -m scout.cli "Data Analyst, Bangalore" --out samples/01_clear_data-analyst-bangalore --max-postings 300
```

- **No pause.** The request names a specific role and a city, so it was judged clear.
- **Funnel:** 228 fetched → 33 duplicates removed → 84 dropped by the title filter (off-target titles from
  Adzuna's keyword search) → 111 analysed → **56 relevant** (39 by title match, 17 by model judgement;
  6 manager, director or VP titles excluded because the request did not ask for one).
  Adzuna had only about 200 "Data Analyst" postings in Bangalore in the last 30 days, so the 300 target
  could not be reached.
- **Pay:** 5 of 56 postings disclose pay (Adzuna's own salary estimates are excluded), just enough for a
  band: ₹11.0–16.0 LPA, median ₹14.5 LPA. No single seniority level has enough pay data, so the basis
  is "all levels" and the brief says so; confidence is Low.
- **Outlook:** Favourable (56 postings, 48 employers).
- **Note:** the planner proposed exclude keywords; they were dropped because the request was never
  clarified (logged under handled errors).

## 02 — ambiguous request: "Engineer, Texas"

```
python -m scout.cli "Engineer, Texas" --out samples/02_ambiguous_engineer-texas --max-postings 300 \
    --answers '["Software engineering", "Austin"]'
```

- **Paused once** with two questions: which engineering discipline, and all of Texas or one city.
  Answers: "Software engineering" and "Austin". The run resumed on the same thread and searched for
  Software Engineer in Austin.
- **Funnel:** 483 fetched → 150 duplicates removed → 59 dropped by the title filter → 274 analysed →
  **219 relevant** (133 by title match, 86 by model judgement; 23 manager, director or coach titles
  excluded).
- **Pay:** 69 postings disclose pay (65 in Adzuna's salary fields, 4 stated only in the description
  text); one outlier dropped, leaving 68: median $169k, P25–P75 $142k–$187k (annual). 150 postings
  carried only Adzuna-estimated salaries and were excluded.
- **Recommended band:** $143k–$198k, from the 29 senior postings that disclose pay. No level was
  requested, so the band uses the most common level. Mid (6 postings, median $155k) and lead
  (11 postings, median $173k) are shown alongside.
- **Skills:** AI 27, Java 25, .NET 11, Generative AI 6, Python 6.
- **Outlook:** Competitive (219 postings from 105 employers; the top five hold 36%, led by Oracle and
  Visa).

## Spot-check (Phase 12 acceptance)

Recomputed by hand from `postings.json` alone, independent of the facts sheet:

| Run | Check | By hand | In the brief |
|---|---|---|---|
| 01 | Pay | 5 postings disclose pay: P25 ₹11.0 LPA, median ₹14.5 LPA, P75 ₹16.0 LPA | ₹11.0–16.0 LPA, basis "P25-P75 of 5 postings … (all levels …)" |
| 02 | Employers | 105 after removing legal suffixes; top five Oracle 26, Visa 21, Charles Schwab 15, Amazon 9, Elastic 8 (36%) | 105 employers; "The top five employers hold 36%" |
| 02 | Senior band | 29 senior postings with pay (27 salary fields + 2 text): P25 $142,750, median $156,000, P75 $197,750 | $143k–$198k, basis "P25-P75 of 29 senior postings" |
| 02 | Top skill | AI 27, all tagged "AI" | AI 27 |

## Known limitations visible in these runs

- **Skill counts are low.** Adzuna returns about 500 characters of each description, mostly company
  boilerplate, so skills are under-counted; the briefs say counts are lower bounds.
- **Indian postings rarely disclose pay.** Bangalore has 5 postings with pay, the minimum for a band,
  so its band is low confidence; earlier runs of the same request had 4 and no band.
- **The relevant count still varies between runs.** A title that is the role, or contains a plan
  variant as a whole phrase (after removing seniority words), is relevant by rule; only the other
  titles go to the model. Before manager titles were excluded, run 01 was generated three times
  from cached Adzuna responses:

  | Run | Plan's fourth title variant | Fetched | Analysed | By title match | By model | Relevant |
  |---|---|---|---|---|---|---|
  | 1 | Lead Data Analyst | 229 | 109 | 40 | 27 | 67 |
  | 2 | Data Analytics Specialist | 228 | 111 | 40 | 8 | 48 |
  | 3 | Data Analytics Specialist | 228 | 111 | 40 | 10 | 50 |

  The title-match count was 40 every time. The rest varies for two reasons, both outside the counting
  code: the model's verdict on borderline titles is not deterministic even at temperature 0 (runs 2
  and 3 had identical inputs), and the planner can pick different title variants, which changes the
  postings fetched (run 1). The committed run, with manager and head titles excluded, has 39 by title
  match and 17 by model judgement: 56 relevant. The figures in each brief are exact for its own run.
  Sample 02 shows the planner effect too: this run chose "Full Stack Engineer" as its fourth variant
  where the run before the fixes chose "Junior Software Engineer", and it fetched 483 postings
  instead of 453. For a comparison of the fixes
  on identical data, see `python scripts/replay_fixes.py` and
  [`docs/DATA_QUALITY.md`](../docs/DATA_QUALITY.md).
