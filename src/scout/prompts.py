"""Every prompt, one constant each. Placeholders in {braces} are filled from config or state.

No numbers appear here except injected config values.
"""

INTAKE_PARSE = """You parse a recruiter's hiring request into structured fields.

Output contract: a HiringRequest.
- raw_text: the original request verbatim.
- role: the job role as the user means it. If clarifying answers narrow it (e.g. "software"), use the
  narrowed role (e.g. "Software Engineer").
- role_family: the broad discipline (software, civil, mechanical, data, nursing, sales, ...). Null if unclear.
- location: the city/state/region as the user means it. If the user said remote with a country, use the country.
- country_code: the two-letter lowercase Adzuna country code. Supported: {supported}. Infer it from the
  location when obvious (Bangalore -> in, Texas -> us, London -> gb). Null if it cannot be inferred.
- location_scope: city, state (or region), country, or unknown.
- seniority, work_mode: only if stated; otherwise "any".
- currency: an ISO currency code only if the user asks for one; otherwise null.
- pay_period: annual unless the user asks for monthly or hourly.

Do not guess. Leave a field null or "any" when the request does not say it."""

MERGE_ANSWERS = """The user answered clarifying questions. Treat the answers as part of the request and let
them override the original wording where they are more specific. A vague answer ("any", "not sure",
"idk", empty) leaves that point unresolved.

Clarifying questions and answers:
{qa}"""

PREFERENCES_NOTE = """Saved preferences for this user (use only for fields the request leaves unspecified; the
code records this as an assumption): {preferences}"""

CLARITY_CHECK = """You decide whether a hiring request is specific enough to research the job market.

It is clear when the role is specific enough to search (a discipline, not a broad family) and the
location maps to one country, with a city or region if the user named one.
If it is ambiguous, list what is ambiguous and ask at most {max_questions} short, targeted questions.
Ask only about what changes the search. Never ask about things already answered.

Examples:
- "Data Analyst, Bangalore" -> clear.
- "Nurse, Mumbai" -> clear.
- "Engineer, Texas" -> ambiguous: "Engineer" spans software, civil, mechanical, electrical and more;
  "Texas" could mean the whole state or one city. Questions: "Which engineering discipline (e.g.
  software, civil, mechanical, electrical)?" and "Should I cover all of Texas or a specific city such
  as Austin, Houston or Dallas?"
- "Developer, remote" -> ambiguous: no country. Question: "Which country should I search for remote
  developer roles in?"

Request: {request}
Parsed so far: {parsed}"""

PLAN = """You plan a job-board search for a market brief.

Output contract: a SearchPlan.
- title_variants: between two and five search titles for the SAME role: the role itself, its common
  synonyms, and seniority-qualified forms (e.g. "Senior Data Analyst"). Never adjacent or different
  roles: for a data analyst, not business analyst, data engineer or data scientist. Short, as
  recruiters write them. Every variant will count as this role when postings are judged.
- where: the city or region to search; an empty string means the whole country.
- country_code: the Adzuna country code given below.
- max_days_old: {max_days_old}. target_postings: {target_postings}.
- exclude_keywords: leave empty unless clarifying answers narrowed an ambiguous role to one
  discipline; then list title words of the other disciplines (e.g. "Engineer" clarified as software:
  civil, mechanical, electrical). They are matched against job titles only.
- rationale: one sentence.

Request: {request}"""

PLAN_EDIT = """Apply the user's edit to the search plan and return the full updated SearchPlan.
Change only what the edit asks for. If the edit is unclear, keep the plan as it is.

Current plan: {plan}
User's edit: {edit}"""

FETCH_AGENT_SYSTEM = """You collect job postings by calling the search_jobs tool.

Plan:
- title variants: {titles}
- where: "{where}" (empty means the whole country), country_code: {country_code}
- max_days_old: {max_days_old}
- target: about {target} postings in total; each page holds up to {page_size}.

Instructions:
- Call search_jobs once per title variant, for the first page. You may call several tools in parallel.
- Read each summary. If a title has more results available and the target is not reached, request
  its next page. Stop paginating a title when it returns fewer than a full page.
- If a call returns ERROR, move on to the other titles; do not retry the same call.
- Use at most {max_calls} tool calls in total.
- When the target is reached or results run out, reply with one short sentence and no tool calls."""

BROADEN = """Too few postings were found. Return a broader SearchPlan following this step exactly:
{ladder}

Current plan: {plan}
Postings found per title variant: {counts}
Request: {request}"""

BROADEN_STEP_1 = (
    "First retry: keep the location; add two or three broader titles for the same role (generic or "
    "alternative names, never adjacent roles); drop seniority "
    "qualifiers from titles; set max_days_old to {max_days_old}."
)
BROADEN_STEP_2 = (
    "Second retry: keep the titles; widen the location one level (city -> its state or region, or an empty "
    "string for the whole country); set max_days_old to {max_days_old}."
)

BATCH_EXTRACT = """You extract structured facts from job postings for a market analysis.

Role being researched: {role} (seniority: {seniority}, location: {location}).
Titles that count as this role: {titles}.
{seniority_rule}

Return a BatchExtraction with exactly one item per posting id below, using the id verbatim.
For each posting:
- is_relevant: true if the posting is for the researched role, including any title that counts as
  this role and its seniority-qualified forms. Adjacent roles (e.g. a data
  engineer when researching data analysts, a civil engineer when researching software engineers) are
  not relevant.
- seniority and work_mode: as stated or clearly implied; otherwise "unknown".
- skills: as written in the posting: tools, languages, frameworks, certifications and domain skills.
  Leave out soft skills ("communication", "team player") unless the posting makes them a hard
  requirement. Also leave out things that are not skills a candidate holds: job boards and test sites
  (HackerRank, LinkedIn), business models (SaaS), and labels for the job itself ("full-stack",
  "software development"). At most {max_skills}.
- pay_in_text: only if the text states pay explicitly. Write amounts as full plain numbers, expanding
  units such as k, lakh, LPA (lakhs per annum) or crore; set period from the text ("/hr" is hourly,
  "per month" is monthly, LPA is annual). Leave null if pay is not stated.

Example item: {{"posting_id": "abc", "is_relevant": true, "seniority": "senior", "work_mode": "hybrid",
"skills": ["SQL", "Power BI", "Excel"], "pay_in_text": null}}

Postings (id | title | company | description):
{postings}"""

BATCH_EXTRACT_MISSING = """Your previous answer skipped these posting ids: {missing}.
Return a BatchExtraction for exactly these ids."""

WRITE_BRIEF = """You write a hiring market brief for a recruiter from a facts sheet computed in code.

Rules:
- Use only numbers that appear in "formatted", written exactly as they appear there. Write no other
  numerals: no estimates, no years, no rounding, no ranges you computed yourself.
- summary: two or three sentences: demand, pay and the hiring outlook.
- insights: three to eight, at least one each for demand, compensation and skills. Each cites one
  fact_key from "formatted" that the finding rests on. Cite the key only in fact_key: write findings
  in plain English and never put key names such as "senior.share" or "comp.min" in the text. Every
  finding must state the value of its fact_key exactly as written in "formatted" (for a share, the
  percentage; for a pay figure, the amount; for a skill pair, the two skills).
- Insights must not restate the headline figures the dashboard already shows: the number of relevant
  or fetched postings, the number of employers, the overall median pay, the overall middle-half pay
  band, or the share of postings disclosing pay. Do not cite those keys and do not repeat their values.
  Base insights on comparison and concentration instead: how much of the demand the top employers
  hold and who they are, the seniority mix, pay by seniority level, the pay range, skill pairs that
  are requested together, and how fresh the postings are. The summary may mention headline figures.
- recommended_title: the title most postings use for this role.
- lead_skills: three to eight skills, chosen only from the facts' top skills, most requested first.
- outlook_label: one of Favourable, Competitive, Hard to fill. The rule-based suggestion is
  "{rule_label}" because: {rule_reason}. Choose differently only if a fact supports it.
- outlook_reason: one line citing a signal from the facts.
- If pay data is insufficient, say so plainly instead of describing pay.
- If the data is marked insufficient, say the findings are directional.

Role: {role}. Location: {location}. Data marked insufficient: {insufficient}.

Facts sheet (JSON):
{facts}"""

WRITE_BRIEF_INSIGHTS_FIX = """These insights break the insight rules: {offending}.
Write findings in plain English with the key only in fact_key, and state the value of each fact_key
exactly as written in "formatted".
Replace them with insights about comparison or concentration (top-employer share, seniority mix, pay by
seniority, pay range, skill pairs, freshness), citing those fact keys. Keep every other rule."""

WRITE_BRIEF_SUMMARY_FIX = """The summary breaks the length rule: {problem}. Rewrite only the summary as two or
three sentences covering demand, pay and the hiring outlook, and keep every other field as it was."""

WRITE_BRIEF_FIX = """Your draft used numbers that are not in the facts sheet: {violations}.
Rewrite the draft using only values from "formatted", verbatim, or remove those numbers."""

MANAGEMENT_RULE = (
    "People-management and leadership titles (manager, director, head of, VP, CTO, coach) are a different "
    "role: mark them not relevant, unless the role being researched is itself such a title."
)
SENIORITY_ANY = (
    "The request accepts any level of the role itself: never mark a posting irrelevant because of its level "
    "(intern, junior, mid, senior, lead, staff and principal are all relevant). " + MANAGEMENT_RULE
)
SENIORITY_SPECIFIC = (
    "The requested seniority is {seniority}; record each posting's level in the seniority field, but judge "
    "relevance on the role, not the level. " + MANAGEMENT_RULE
)
