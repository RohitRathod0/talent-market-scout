# Sample runs

Two real runs of the CLI against the live Adzuna API, with `google_genai:gemini-2.5-flash` as the model
(fallback `groq:openai/gpt-oss-120b`, not needed in either run). Each folder holds:

| File | What it is |
|---|---|
| `brief.json` | The `MarketBrief` (Pydantic), as produced |
| `brief.md` | The same brief rendered as Markdown |
| `questions.json` | Clarifying questions and the answers given (`paused: false` with a note if none) |
| `postings.json` | The evidence trail: every analysed posting with its link, pay, relevance verdict and extracted skills |
| `run_log.txt` | Node sequence, every tool call the model made, and handled errors |

Both runs used `--max-postings 300` (the default target is 150) to give the samples more evidence.

## 01 — clear request: "Data Analyst, Bangalore"

```
python -m scout.cli "Data Analyst, Bangalore" --out samples/01_clear_data-analyst-bangalore --max-postings 300
```

- **No pause.** The request names a specific role and a city, so it was judged clear.
- **Funnel:** 228 fetched → 33 duplicates removed → 84 dropped by the title filter (off-target titles from
  Adzuna's keyword search) → 111 analysed → **41 relevant**. Adzuna had only about 200 "Data Analyst"
  postings in Bangalore in the last 30 days, so the 300 target could not be reached.
- **Pay:** only 4 of 41 postings disclose pay (Adzuna's own salary estimates are excluded), so the brief
  gives no salary band and says so.
- **Outlook:** Favourable (41 postings, 36 employers).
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
- **Funnel:** 468 fetched → 144 duplicates removed → 66 dropped by the title filter → 258 analysed →
  **213 relevant**.
- **Pay:** 68 postings disclose pay; median $169k, P25–P75 $142k–$192k (annual). 145 postings carried only
  Adzuna-estimated salaries and were excluded.
- **Outlook:** Competitive (213 postings from 101 employers).

## Spot-check (Phase 12 acceptance)

Recomputed by hand from `postings.json` alone, independent of the facts sheet:

| Run | Check | By hand | In the brief |
|---|---|---|---|
| 01 | Pay | 4 postings disclose pay, below the minimum of 5 | "insufficient data", no band |
| 01 | Top skill | Business intelligence 4, Data Analysis 4 | Business intelligence 4, Data Analysis 4 |
| 02 | Pay band | P25 $142k, median $169k, P75 $192k (n = 68) | $142k–$192k, basis "P25-P75 of 68 postings" |
| 02 | Top skill | AI 41, Java 19 | AI 41, Java 19 |

## Known limitations visible in these runs

- **Skill counts are low.** Adzuna returns about 500 characters of each description, mostly company
  boilerplate, so skills are under-counted; the briefs say counts are lower bounds.
- **Indian postings rarely disclose pay**, so Bangalore has no salary band.
- **The relevance judgement varies between runs.** Run 01 was generated three times on the same
  111 postings (Adzuna responses cached); the model judged 54, 66 and 41 of them relevant, at
  temperature 0. The numbers in each brief are exact for its own run, but the relevant count for
  borderline roles is not stable. This is the model's judgement, not the counting code.
