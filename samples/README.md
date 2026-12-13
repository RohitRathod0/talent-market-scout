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
  Adzuna's keyword search) → 111 analysed → **50 relevant** (40 by title match, 10 by model judgement).
  Adzuna had only about 200 "Data Analyst" postings in Bangalore in the last 30 days, so the 300 target
  could not be reached.
- **Pay:** only 4 of 50 postings disclose pay (Adzuna's own salary estimates are excluded), so the brief
  gives no salary band and says so.
- **Outlook:** Favourable (50 postings, 43 employers).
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
- **Funnel:** 453 fetched → 135 duplicates removed → 62 dropped by the title filter → 256 analysed → **226 relevant** (132 by title match,
  94 by model judgement).
- **Pay:** 67 postings disclose pay (65 in Adzuna's salary fields, 2 stated only in the description text);
  median $169k, P25–P75 $143k–$190k (annual). 159 postings carried only Adzuna-estimated salaries and
  were excluded.
- **Outlook:** Competitive (226 postings from 105 employers).

## Spot-check (Phase 12 acceptance)

Recomputed by hand from `postings.json` alone, independent of the facts sheet:

| Run | Check | By hand | In the brief |
|---|---|---|---|
| 01 | Pay | 4 postings disclose pay, below the minimum of 5 | "insufficient data", no band |
| 01 | Top skill | SQL 5 of 50 | SQL 5 (10%) |
| 02 | Pay band | P25 $142,750, median $169,050, P75 $189,500 (n = 67) | $143k–$190k, median $169k, basis "P25-P75 of 67 postings" |
| 02 | Top skill | Java 18 (17 tagged "Java" + 1 "Core Java", merged by alias) | Java 18 |

## Known limitations visible in these runs

- **Skill counts are low.** Adzuna returns about 500 characters of each description, mostly company
  boilerplate, so skills are under-counted; the briefs say counts are lower bounds.
- **Indian postings rarely disclose pay**, so Bangalore has no salary band.
- **The relevant count still varies between runs.** A title that is the role, or contains a plan
  variant as a whole phrase (after removing seniority words), is relevant by rule; only the other
  titles go to the model. Run 01 was generated three times from cached Adzuna responses:

  | Run | Plan's fourth title variant | Fetched | Analysed | By title match | By model | Relevant |
  |---|---|---|---|---|---|---|
  | 1 | Lead Data Analyst | 229 | 109 | 40 | 27 | 67 |
  | 2 | Data Analytics Specialist | 228 | 111 | 40 | 8 | 48 |
  | 3 (committed) | Data Analytics Specialist | 228 | 111 | 40 | 10 | 50 |

  The title-match count was 40 every time. The rest varies for two reasons, both outside the counting
  code: the model's verdict on borderline titles is not deterministic even at temperature 0 (runs 2
  and 3 had identical inputs), and the planner can pick different title variants, which changes the
  postings fetched (run 1). The figures in each brief are exact for its own run.
