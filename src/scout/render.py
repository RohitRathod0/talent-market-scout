"""MarketBrief -> Markdown."""

from __future__ import annotations

from scout.analysis.facts import format_money
from scout.schemas import FactsSheet, MarketBrief, Posting

OUTLOOK_BADGE = {"Favourable": "🟢 Favourable", "Competitive": "🟠 Competitive", "Hard to fill": "🔴 Hard to fill"}
CONFIDENCE_BADGE = {"High": "High", "Medium": "Medium", "Low": "Low"}


def _cell(text: str) -> str:
    return " ".join(str(text).replace("|", "/").split())


def to_markdown(brief: MarketBrief, facts: FactsSheet | None = None, postings: list[Posting] | None = None) -> str:
    rn = brief.run_notes
    rec = brief.recommendations
    band = rec.salary_band
    out: list[str] = [f"# Market brief: {brief.role} in {brief.location}", ""]
    out += [f"_Generated {brief.generated_at:%Y-%m-%d %H:%M} UTC from {rn.data_source}._", ""]
    if rn.insufficient_data:
        out += ["> **Directional only:** too few postings were found even after broadening the search.", ""]

    out += ["## Summary", "", brief.summary, ""]
    out += ["## Hiring outlook", "", f"**{OUTLOOK_BADGE[brief.hiring_outlook.label]}**: {brief.hiring_outlook.reason}", ""]

    out += ["## Insights", "", "| Finding | Dimension | Confidence | Postings |", "|---|---|---|---|"]
    for i in brief.insights:
        out.append(f"| {_cell(i.finding)} | {i.dimension} | {i.confidence} ({_cell(i.confidence_reason)}) | "
                   f"{i.supporting_postings} |")
    out.append("")

    out += ["## Recommendations", "", f"- **Job title:** {rec.job_title}"]
    if band.min is not None and band.max is not None:
        out.append(f"- **Salary band:** {format_money(band.min, band.currency, band.period)} to "
                   f"{format_money(band.max, band.currency, band.period)} ({band.period})")
    else:
        out.append("- **Salary band:** insufficient pay data to recommend a band")
    out.append(f"- **Lead skills for the JD:** {', '.join(rec.top_skills) or 'none identified'}")
    out += ["", f"_Salary basis: {band.basis}._", ""]
    if facts is not None and facts.comp.by_seniority:
        out += ["### Pay by seniority", "", "| Level | Postings with pay | Median | P25 to P75 |", "|---|---|---|---|"]
        f = facts.formatted
        for s in facts.comp.by_seniority:
            k = f"comp.seniority.{s.level}"
            out.append(f"| {s.level} | {f[k + '.n']} | {f[k + '.median']} | {f[k + '.band']} |")
        out.append("")

    if facts and facts.skills.top_skills:
        out += ["### Top skills", "", "| Skill | Postings | Share |", "|---|---|---|"]
        for s in facts.skills.top_skills[:10]:
            out.append(f"| {_cell(s.skill)} | {s.count} | {round(s.share * 100)}% |")
        out.append("")

    out += ["## Run notes", ""]
    if rn.questions_asked:
        out.append("**Clarifying questions**")
        out += [f"- (round {q.round}) {q.question} → _{q.answer or 'no answer'}_" for q in rn.questions_asked]
    else:
        out.append("- The request was clear; no clarifying questions were asked.")
    if rn.plan_review:
        out.append(f"- Search plan review: {rn.plan_review}")
    out += [
        f"- Postings fetched: {rn.postings_fetched}; duplicates removed: {rn.duplicates_removed}; "
        f"postings analysed: {rn.postings_analysed}",
        f"- Date range: {rn.date_range}",
        f"- Broadened searches used: {rn.retries_used}",
        f"- Rule-based outlook: {rn.rule_outlook}",
        f"- Relevance: {rn.relevance or 'n/a'}",
        f"- Model: {rn.model}",
    ]
    for a in rn.search_attempts:
        out.append(f"- Attempt {a.get('attempt', 0) + 1}: {a.get('plan_summary')}; {a.get('tool_calls')} tool calls, "
                   f"{a.get('fetched')} fetched, {a.get('new_unique')} new")
    if rn.assumptions:
        out += ["", "**Assumptions**"] + [f"- {x}" for x in rn.assumptions]
    if rn.errors:
        out += ["", "**Handled errors**"] + [f"- {x}" for x in rn.errors]
    out.append("")

    if postings:
        ids = list(dict.fromkeys(pid for i in brief.insights for pid in i.evidence_posting_ids))
        by_id = {p.id: p for p in postings}
        evidence = [by_id[i] for i in ids if i in by_id][:10]
        if evidence:
            out += ["## Evidence", ""]
            out += [f"- [{_cell(p.title)}]({p.url}) at {p.company or 'undisclosed employer'} ({p.id})" for p in evidence]
            out.append("")
    return "\n".join(out)
