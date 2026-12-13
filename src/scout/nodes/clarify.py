"""clarify: pause the graph, ask 1-3 questions, resume with the answers."""

from __future__ import annotations

from typing import Any

from langgraph.types import interrupt

from scout.schemas import QA
from scout.state import ScoutState


def normalise_answers(questions: list[str], answers: Any) -> list[str]:
    """Accept a dict {question: answer}, a list of answers, or one string applied to every question."""
    if isinstance(answers, dict):
        by_index = {str(i): q for i, q in enumerate(questions)}
        out = []
        for i, q in enumerate(questions):
            v = answers.get(q, answers.get(str(i), answers.get(by_index.get(str(i), ""), "")))
            out.append("" if v is None else str(v).strip())
        return out
    if isinstance(answers, list | tuple):
        return [str(answers[i]).strip() if i < len(answers) and answers[i] is not None else "" for i in
                range(len(questions))]
    text = "" if answers is None else str(answers).strip()
    return [text] * len(questions)


def clarify(state: ScoutState) -> dict:
    # No side effects before interrupt(): on resume LangGraph re-runs this node from the top.
    questions = list(state["clarity"].questions)
    n = state.get("clarify_rounds", 0) + 1
    answers = interrupt({"type": "clarification", "questions": questions, "round": n})
    # Vague answers ("idk", "any", "") are recorded as-is; intake re-assesses them.
    qa = [QA(question=q, answer=a, round=n) for q, a in zip(questions, normalise_answers(questions, answers),
                                                             strict=True)]
    return {"qa_log": qa, "clarify_rounds": n}
