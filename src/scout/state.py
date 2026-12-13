"""Graph state for the Talent Market Scout ``StateGraph``.

Reducer rule of thumb: fields that accumulate across nodes, loop iterations or parallel ``Send``
branches use ``operator.add`` (append); fields that represent "the current value" are overwritten.
"""

from __future__ import annotations

import operator
from typing import Annotated, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

from scout.schemas import (
    QA,
    BriefDraft,
    ClarityAssessment,
    FactsSheet,
    HiringRequest,
    MarketBrief,
    Posting,
    PostingExtraction,
    SearchPlan,
)


class ScoutState(TypedDict, total=False):
    """State shared by every node. Field by field:

    raw_request             The user's original text. Set once at START, never changed.
    request                 Structured ``HiringRequest``. Overwritten by intake each time it re-parses
                            the request together with the clarifying answers.
    clarity                 Latest ``ClarityAssessment`` from intake (is it clear, what to ask).
    clarify_rounds          How many clarification pauses have happened (0..MAX_CLARIFY_ROUNDS).
    qa_log                  Every question and answer, appended (``operator.add``) so no round is lost.
    preferences             Saved user preferences loaded from the LangGraph Store (currency,
                            pay_period, country_code). Used only to fill fields the user left out.
    unsupported_country     True if the location maps to a country Adzuna does not cover; the run
                            then skips fetching and returns a graceful brief.
    plan                    Current ``SearchPlan``. Replaced by plan, review_plan and broaden.
    plan_review             Outcome of the optional plan-review pause: "approved", "edited: ..." or None.
    fetch_messages          The fetch agent's conversation (system/human/AI/tool messages). Uses
                            ``add_messages`` so tool results append and messages can be updated by id.
    tool_calls_this_attempt Tool calls emitted in the current search attempt; capped by
                            MAX_TOOL_CALLS_PER_ATTEMPT. Reset by broaden.
    attempt_msg_start       Index into ``fetch_messages`` where the current attempt starts, so collect
                            only reads this attempt's tool results.
    raw_postings            Every posting fetched across all attempts (appended); the dedupe input.
    postings                Deduplicated, title-prefiltered postings. Overwritten by collect.
    duplicates_removed      Duplicates removed in the latest dedupe pass over ``raw_postings``.
    attempt                 0 for the first fetch, 1..MAX_BROADEN_RETRIES for broadened retries.
    search_attempts         One summary dict per attempt (plan, tool calls, fetched, new unique), appended.
    insufficient_data       True when retries are exhausted with fewer than MIN_POSTINGS postings.
    batch_results           Per-posting LLM extractions. Parallel ``Send`` branches each return a list
                            and ``operator.add`` concatenates them (the fan-in).
    relevant_ids            Posting ids judged relevant after merge_analysis.
    relevance_source        Per posting id, how relevance was decided: "title_match" (rule) or "llm".
    n_analysed              Number of postings that went through LLM analysis.
    facts                   ``FactsSheet``: every number the brief may use, computed in code.
    draft                   The writer model's ``BriefDraft`` (prose only), after the number guard.
    brief                   Final ``MarketBrief`` assembled in code.
    brief_markdown          ``brief`` rendered as Markdown.
    assumptions             Assumptions made along the way (defaults, conversions, widening), appended.
    errors                  Handled failures (API, LLM, validation), appended; shown in run notes.
    """

    raw_request: str
    request: HiringRequest
    clarity: ClarityAssessment
    clarify_rounds: int
    qa_log: Annotated[list[QA], operator.add]
    preferences: dict
    unsupported_country: bool
    plan: SearchPlan
    plan_review: str | None
    fetch_messages: Annotated[list[AnyMessage], add_messages]
    tool_calls_this_attempt: int
    attempt_msg_start: int
    raw_postings: Annotated[list[Posting], operator.add]
    postings: list[Posting]
    duplicates_removed: int
    attempt: int
    search_attempts: Annotated[list[dict], operator.add]
    insufficient_data: bool
    batch_results: Annotated[list[PostingExtraction], operator.add]
    relevant_ids: list[str]
    relevance_source: dict[str, str]
    n_analysed: int
    facts: FactsSheet
    draft: BriefDraft
    brief: MarketBrief
    brief_markdown: str
    assumptions: Annotated[list[str], operator.add]
    errors: Annotated[list[str], operator.add]


class BatchState(TypedDict):
    """Private input of ``analyse_batch``, sent by ``dispatch_batches`` via ``Send``.

    batch        The postings in this batch.
    batch_index  Position of the batch, for logging.
    request      The hiring request, so relevance is judged against the right role.
    titles       The plan's title variants: titles that count as this role when judging relevance.
    """

    batch: list[Posting]
    batch_index: int
    request: HiringRequest
    titles: list[str]
