"""Interactive CLI: python -m scout.cli "Data Analyst, Bangalore" [--review-plan] [--out DIR]."""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from langgraph.types import Command

from scout import config
from scout.graph import build_graph, make_config, pending_interrupt
from scout.nodes.clarify import normalise_answers
from scout.tools.adzuna import AdzunaAuthError

EXIT_OK, EXIT_ERROR, EXIT_CONFIG = 0, 1, 2


class RunLog(logging.Handler):
    """Collects node sequence, tool calls, retries and errors for run_log.txt."""

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(f"{datetime.now():%H:%M:%S} {record.levelname:<7} {record.name}: {record.getMessage()}")

    def note(self, text: str) -> None:
        self.lines.append(f"{datetime.now():%H:%M:%S} NODE    {text}")


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "run"


def check_config() -> list[str]:
    s = config.get_settings()
    problems = []
    if not s.primary_model:
        problems.append("PRIMARY_MODEL is not set (e.g. anthropic:<model> or openai:<model>).")
    if not (s.adzuna_app_id and s.adzuna_app_key):
        problems.append("ADZUNA_APP_ID / ADZUNA_APP_KEY are not set (free keys at https://developer.adzuna.com/).")
    return problems


def answers_for(questions: list[str], given: Any) -> list[str]:
    """Map --answers onto the questions: by exact question, else by position."""
    if isinstance(given, dict) and not any(q in given for q in questions):
        given = list(given.values())
    return normalise_answers(questions, given)


def prompt(text: str) -> str:
    """input() that treats a closed stdin (non-interactive run) as an empty answer."""
    try:
        return input(text).strip()
    except EOFError:
        print("(no input available; leaving it blank)")
        return ""


def ask_clarification(payload: dict, given: Any) -> dict[str, str]:
    questions = payload["questions"]
    print(f"\nI need a little more detail (round {payload['round']}):")
    if given is not None:
        answers = answers_for(questions, given)
        for q, a in zip(questions, answers, strict=True):
            print(f"  ? {q}\n  > {a}")
        return dict(zip(questions, answers, strict=True))
    out = {}
    for q in questions:
        out[q] = prompt(f"  ? {q}\n  > ")
    return out


def ask_plan_review(payload: dict, auto_approve: bool) -> Any:
    plan = payload["plan"]
    print("\nSearch plan:")
    for k in ("title_variants", "where", "country_code", "max_days_old", "target_postings", "exclude_keywords"):
        print(f"  {k}: {plan.get(k)}")
    if auto_approve:
        print("  > approve")
        return {"action": "approve"}
    text = prompt("Press Enter to approve, or describe a change (e.g. 'also search BI analyst'): ")
    return {"action": "approve"} if not text else text


def posting_rows(state: dict) -> list[dict]:
    """The evidence trail: each analysed posting with what the model extracted from it, so every number
    in the brief (pay median, skill counts) can be re-derived by hand from this file."""
    relevant = set(state.get("relevant_ids") or [])
    source = state.get("relevance_source") or {}
    extractions = {}
    for e in state.get("batch_results", []):
        extractions.setdefault(e.posting_id, e)
    rows = []
    for p in state.get("postings", []):
        e = extractions.get(p.id)
        rows.append({
            "id": p.id, "title": p.title, "company": p.company, "location": p.location, "url": p.url,
            "created": p.created.isoformat() if p.created else None,
            "salary_min": p.salary_min, "salary_max": p.salary_max, "salary_is_predicted": p.salary_is_predicted,
            "relevant": p.id in relevant,
            "relevance_source": source.get(p.id),
            "seniority": e.seniority if e else None,
            "work_mode": e.work_mode if e else None,
            "skills": list(e.skills) if e else [],
            "pay_in_text": e.pay_in_text.model_dump() if e and e.pay_in_text else None,
        })
    return rows


def write_outputs(out_dir: Path, state: dict, run_log: RunLog) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    brief = state["brief"]
    (out_dir / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")
    (out_dir / "brief.md").write_text(state["brief_markdown"], encoding="utf-8")
    qa = [q.model_dump() for q in state.get("qa_log", [])]
    questions = {"paused": bool(qa), "questions": qa}
    if not qa:
        questions["note"] = "request was clear — no pause"
    (out_dir / "questions.json").write_text(json.dumps(questions, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "postings.json").write_text(json.dumps(posting_rows(state), indent=2, ensure_ascii=False),
                                           encoding="utf-8")
    (out_dir / "run_log.txt").write_text("\n".join(run_log.lines) + "\n", encoding="utf-8")


def run(request: str, *, review: bool = False, user_id: str = "local", answers: Any = None,
        approve_plan: bool = False, max_postings: int | None = None, graph=None,
        run_log: RunLog | None = None) -> dict:
    """Drive the graph to completion, handling every pause. Returns the final state."""
    graph = graph or build_graph()
    run_log = run_log or RunLog()
    cfg = make_config(str(uuid.uuid4()), user_id, review, max_postings)
    value: Any = {"raw_request": request}
    while True:
        for update in graph.stream(value, cfg, stream_mode="updates"):
            for node, delta in update.items():
                if node == "__interrupt__":
                    continue
                run_log.note(node)
                if node == "fetch_agent":
                    for m in (delta or {}).get("fetch_messages", []):
                        for call in getattr(m, "tool_calls", []) or []:
                            run_log.note(f"  tool call search_jobs({json.dumps(call['args'])})")
                for err in (delta or {}).get("errors", []) if isinstance(delta, dict) else []:
                    run_log.note(f"  handled error: {err}")
                print(f"  · {node}", flush=True)
        payload = pending_interrupt(graph, cfg)
        if payload is None:
            return graph.get_state(cfg).values
        if payload["type"] == "clarification":
            resume = ask_clarification(payload, answers)
        else:
            resume = ask_plan_review(payload, approve_plan)
        run_log.note(f"resume {payload['type']}: {json.dumps(resume, ensure_ascii=False)}")
        value = Command(resume=resume)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="python -m scout.cli", description="Talent Market Scout")
    ap.add_argument("request", help='e.g. "Data Analyst, Bangalore"')
    ap.add_argument("--review-plan", action="store_true", help="pause to approve or edit the search plan")
    ap.add_argument("--approve-plan", action="store_true", help="auto-approve the plan (non-interactive)")
    ap.add_argument("--user-id", default="local", help="whose saved preferences to use")
    ap.add_argument("--answers", help='JSON answers for clarifying questions: {"question": "answer"}, a list, or a '
                                      "string applied to every question")
    ap.add_argument("--out", help="output folder (default runs/<timestamp>_<slug>/)")
    ap.add_argument("--max-postings", type=int, help=f"target postings (cap {config.MAX_TARGET_POSTINGS})")
    args = ap.parse_args(argv)

    run_log = RunLog()
    logging.basicConfig(level=config.get_settings().log_level.upper(), format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger().addHandler(run_log)
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    problems = check_config()
    if problems:
        print("Configuration error:\n  - " + "\n  - ".join(problems) + "\nCopy .env.example to .env and fill it in.")
        return EXIT_CONFIG

    answers: Any = None
    if args.answers:
        try:
            answers = json.loads(args.answers)
        except json.JSONDecodeError:
            answers = args.answers

    print(f"Researching: {args.request}")
    try:
        state = run(args.request, review=args.review_plan, user_id=args.user_id, answers=answers,
                    approve_plan=args.approve_plan, max_postings=args.max_postings, run_log=run_log)
    except AdzunaAuthError as e:
        print(f"\nAdzuna error: {e}")
        return EXIT_CONFIG
    except KeyboardInterrupt:
        print("\nCancelled.")
        return EXIT_ERROR

    out_dir = Path(args.out or f"runs/{datetime.now():%Y%m%d-%H%M%S}_{slugify(args.request)}")
    write_outputs(out_dir, state, run_log)
    brief = state["brief"]
    print("\n" + state["brief_markdown"])
    print(f"\nOutlook: {brief.hiring_outlook.label}. Saved to {out_dir}/")
    if brief.run_notes.postings_analysed == 0:
        print("No postings were analysed; see the run notes for why.")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
