"""Parallel batch analysis: dispatch_batches (Send fan-out), analyse_batch, merge_analysis (fan-in)."""

from __future__ import annotations

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.types import Send

from scout import config, prompts
from scout.analysis.relevance import management_requested, management_word, title_match
from scout.llm import LLMStructuredOutputError, structured_call
from scout.schemas import BatchExtraction, HiringRequest, Posting, PostingExtraction
from scout.state import BatchState, ScoutState


def chunk(postings: list[Posting], size: int = config.ANALYSIS_BATCH_SIZE) -> list[list[Posting]]:
    return [postings[i : i + size] for i in range(0, len(postings), size)]


def pending_postings(state: ScoutState) -> list[Posting]:
    """Postings with no extraction yet. ``batch_results`` accumulates across passes, so it is the cache:
    after a broadened search only the new postings are sent to the model."""
    done = {e.posting_id for e in state.get("batch_results", [])}
    return [p for p in state.get("postings", []) if p.id not in done]


def dispatch_batches(state: ScoutState) -> list[Send] | str:
    """One Send per batch of ANALYSIS_BATCH_SIZE not-yet-analysed postings; straight to merge_analysis if none."""
    postings = pending_postings(state)
    if not postings:
        return "merge_analysis"
    titles = role_titles(state)
    return [
        Send("analyse_batch", {"batch": batch, "batch_index": i, "request": state["request"], "titles": titles})
        for i, batch in enumerate(chunk(postings))
    ]


def role_titles(state: ScoutState) -> list[str]:
    """Titles that count as the researched role: the plan's variants (all the same role by construction)."""
    plan = state.get("plan")
    if plan:
        return list(plan.title_variants)
    req = state.get("request")
    return [req.role] if req and req.role else []


def _serialise(postings: list[Posting]) -> str:
    def clean(s: str | None) -> str:
        return " ".join((s or "").replace("|", "/").split())

    return "\n".join(
        f"{p.id} | {clean(p.title)} | {clean(p.company) or 'unknown'} | {clean(p.description)[: config.DESC_CHAR_LIMIT]}"
        for p in postings
    )


def _messages(req: HiringRequest, postings: list[Posting], titles: list[str]) -> list:
    seniority_rule = (prompts.SENIORITY_ANY if req.seniority == "any"
                      else prompts.SENIORITY_SPECIFIC.format(seniority=req.seniority))
    return [
        SystemMessage(
            prompts.BATCH_EXTRACT.format(
                role=req.role or req.raw_text,
                seniority=req.seniority,
                location=req.location or "any",
                titles=", ".join(f'"{t}"' for t in (titles or [req.role or req.raw_text])),
                seniority_rule=seniority_rule,
                max_skills=15,
                postings=_serialise(postings),
            )
        ),
        HumanMessage("Extract one item per posting id."),
    ]


def _call(
    req: HiringRequest, postings: list[Posting], titles: list[str], purpose: str
) -> tuple[list[PostingExtraction], str | None]:
    try:
        return structured_call(BatchExtraction, _messages(req, postings, titles), purpose=purpose).items, None
    except LLMStructuredOutputError as e:
        return [], str(e)


def analyse_batch(state: BatchState) -> dict:
    batch, idx, req = state["batch"], state["batch_index"], state["request"]
    titles = state.get("titles") or []
    ids = [p.id for p in batch]
    wanted = set(ids)
    errors: list[str] = []
    got: dict[str, PostingExtraction] = {}

    def absorb(items: list[PostingExtraction]) -> None:
        for it in items:
            if it.posting_id in wanted and it.posting_id not in got:
                got[it.posting_id] = it

    items, err = _call(req, batch, titles, f"batch_{idx}")
    if err:
        errors.append(f"Batch {idx}: extraction failed ({err}).")
    absorb(items)
    if len(got) < config.BATCH_COVERAGE_MIN * len(ids):
        missing = [p for p in batch if p.id not in got]
        items, err = _call(req, missing, titles, f"batch_{idx}_missing")
        if err:
            errors.append(f"Batch {idx}: re-ask for missing ids failed ({err}).")
        absorb(items)
    still_missing = [i for i in ids if i not in got]
    if still_missing:
        errors.append(
            f"Batch {idx}: {len(still_missing)} postings not analysed by the model; counted as relevant with no skills."
        )
        for i in still_missing:
            got[i] = PostingExtraction(posting_id=i, is_relevant=True)
    update: dict = {"batch_results": [got[i] for i in ids]}
    if errors:
        update["errors"] = errors
    return update


def merge_analysis(state: ScoutState) -> dict:
    """The reducer already concatenated every batch's results; join them to postings by id and decide
    relevance, in this order:
    1. a people-management title (manager, director, head, VP, ...) is not relevant by rule
       ("title_rule"), unless the researched role is itself a management role;
    2. a title that matches a plan title is relevant by rule ("title_match");
    3. otherwise the model's verdict decides ("llm").
    The model's skills, pay and seniority are used either way."""
    by_id: dict[str, PostingExtraction] = {}
    for e in state.get("batch_results", []):
        by_id.setdefault(e.posting_id, e)
    postings = state.get("postings", [])
    variants = role_titles(state)
    req = state.get("request")
    allow_management = management_requested([*variants, req.role if req and req.role else ""])
    relevant: list[str] = []
    source: dict[str, str] = {}
    for p in postings:
        if not allow_management and management_word(p.title):
            source[p.id] = "title_rule"
        elif title_match(p.title, variants):
            source[p.id] = "title_match"
            relevant.append(p.id)
        else:
            source[p.id] = "llm"
            e = by_id.get(p.id)
            if e is None or e.is_relevant:
                relevant.append(p.id)
    return {"relevant_ids": relevant, "relevance_source": source, "n_analysed": sum(p.id in by_id for p in postings)}


def relevance_summary(state: ScoutState) -> str:
    """'N relevant by title match, M by model judgement[, K management titles excluded]' for run notes."""
    source = state.get("relevance_source") or {}
    rel = state.get("relevant_ids") or []
    by_title = sum(source.get(i) == "title_match" for i in rel)
    text = f"{by_title} relevant by title match, {len(rel) - by_title} by model judgement"
    excluded = sum(v == "title_rule" for v in source.values())
    return text + (f", {excluded} management titles excluded" if excluded else "")


def route_after_merge(state: ScoutState) -> str:
    """Sufficiency after relevance: enough relevant postings (or already flagged insufficient) -> facts;
    too few with retries left -> broaden; retries used up -> mark_insufficient."""
    if len(state.get("relevant_ids", [])) >= config.MIN_POSTINGS or state.get("insufficient_data"):
        return "compute_facts"
    if state.get("attempt", 0) < config.MAX_BROADEN_RETRIES:
        return "broaden"
    return "mark_insufficient"
