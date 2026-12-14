# Demo script (2–3 minutes)

**Before recording:**
- Set `ADZUNA_CACHE=1` in `.env`, so the Adzuna part of the run is fast and repeatable.
- Run `python -m scout.cli "Engineer, Texas" --answers '["Software engineering", "Austin"]'` once to
  warm the cache.
- Open these: the Streamlit app (`streamlit run app/streamlit_app.py`), the README architecture
  diagram (or `langgraph dev` for Studio), and `samples/02_ambiguous_engineer-texas/brief.md`.

---

**0:00 — The problem** (on the app's start screen)

> A recruiter asks: "what does the market look like for this role?" Answering means pulling postings,
> removing duplicates, normalising pay, and counting skills. That takes hours by hand and is easy to
> get wrong. Talent Market Scout does it in about a minute from real Adzuna postings. When the
> request is unclear, it stops and asks.

**0:20 — The graph and state** (the mermaid diagram or Studio)

> This is a LangGraph StateGraph. Intake parses the request. If it's ambiguous, `clarify` pauses
> with `interrupt()`. Then the planner writes a search plan, and a tool-calling agent decides which
> Adzuna searches to run. Collect removes duplicates. These two dashed edges are the sufficiency
> checks, before and after relevance: if there's too little data, broaden and retry, at most twice.
> Analysis fans out in parallel batches with Send.

(Scroll to the state table.)

> The state is typed. Lists that accumulate, such as answers, postings and batch results, use an
> `operator.add` reducer; that's how the parallel batches merge. Everything else is overwritten.

**0:50 — Live run with a pause** (the app)

- Type **"Engineer, Texas"** and run.

  > "Engineer" could be any discipline, and Texas is huge, so it pauses and asks.

- Answer **"Software engineering"** and **"Austin"**, then submit.

  > That's `Command(resume=...)` on the same thread. The checkpointer restored the state, and the
  > answers are now in it.

- While it runs, point at the status panel: planning, the agent choosing searches, fetching,
  removing duplicates, then several "Analysing a batch" lines (the parallel Send branches). The
  sidebar's "Node trace" shows the full path afterwards.

**1:40 — The brief** (the result page)

- **Summary and outlook:**

  > The outlook comes from a documented rule, not from the model: Competitive means at least 60
  > postings from at least 25 employers.

- **Insights table:**

  > Every insight has a confidence label, the reason for it, and its number of supporting postings.
  > In the sample run the overall pay figure is High: 50 postings disclose pay and the spread is
  > tight. The senior band is Medium, because only 25 senior postings disclose pay.

- **Traceability:**

  > Every number is computed in Python. The model writes only the prose, and a number guard rejects
  > any figure that isn't in the facts. "Evidence postings" links to the postings behind the brief.
  > The saved `postings.json` also has each posting's extracted skills, and whether relevance was
  > decided by the title rule or by the model.

- **Run notes:**

  > The questions and answers, every search attempt, and the assumptions, such as "Adzuna gives
  > 500-character snippets, so skill counts are lower bounds."

**2:15 — Decisions and limitations** (the README "Known limitations" section)

> Three decisions:
> - Numbers in code, prose from the model.
> - Clear titles are judged relevant by a deterministic rule, and only borderline titles go to the model.
> - Every failure degrades gracefully: retries, a fallback model, then a template.
>
> And honestly, the limits:
> - Snippets under-count skills.
> - Indian postings rarely disclose pay.
> - The model's verdict on borderline titles can flip between runs even at temperature 0.
>
> Next, I'd store those verdicts and build a small labelled eval set to measure relevance
> precision.

(End at about 2:45.)
