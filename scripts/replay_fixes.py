"""Before and after of the data-quality fixes on identical data, with no model or Adzuna calls.

Usage (from the repo root): python scripts/replay_fixes.py

It reads sample 02's postings.json and brief.json as committed before the fixes (BEFORE_COMMIT), and
replays them through two versions of the facts code: that commit's (checked out into a temporary git
worktree, removed afterwards) and the current working tree's. Each posting's stored model verdict,
seniority, skills and stated pay are reused, so the only difference between the two columns is code:
dedupe, relevance rules, salary, skills and facts. The relevance prompt is not replayed: it only
affects new model calls.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BEFORE_COMMIT = "795d97b"
SAMPLE = "samples/02_ambiguous_engineer-texas"


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout


def replay(payload: dict) -> dict:
    """Runs inside a child process whose PYTHONPATH selects the code version."""
    from collections import Counter
    from datetime import datetime

    from scout.analysis.dedupe import dedupe
    from scout.analysis.facts import build_facts
    from scout.nodes.analyse import merge_analysis
    from scout.schemas import HiringRequest, PayMention, Posting, PostingExtraction, SearchPlan

    rows, meta = payload["postings"], payload["meta"]
    req = HiringRequest(raw_text=meta["raw_text"], role=meta["role"], location=meta["location"],
                        country_code=meta["country_code"])
    plan = SearchPlan(title_variants=meta["variants"], where=meta["location"], country_code=meta["country_code"],
                      max_days_old=meta["max_days_old"], target_postings=300)
    postings = [Posting(id=r["id"], title=r["title"], company=r["company"], location=r["location"],
                        created=r["created"], url=r["url"], salary_min=r["salary_min"], salary_max=r["salary_max"],
                        salary_is_predicted=r["salary_is_predicted"]) for r in rows]
    ext = [PostingExtraction(posting_id=r["id"], is_relevant=r["relevant"], seniority=r["seniority"],
                             work_mode=r["work_mode"], skills=r["skills"],
                             pay_in_text=PayMention(**r["pay_in_text"]) if r["pay_in_text"] else None)
           for r in rows]
    unique, extra_dupes = dedupe(postings)
    merged = merge_analysis({"request": req, "plan": plan, "postings": unique, "batch_results": ext})
    facts, _ = build_facts(unique, ext, req, country_code=meta["country_code"], n_fetched=meta["n_fetched"],
                           duplicates_removed=meta["duplicates_removed"] + extra_dupes,
                           max_days_old=meta["max_days_old"], now=datetime.fromisoformat(meta["now"]),
                           relevant_ids=merged["relevant_ids"])
    source = merged["relevance_source"]
    by = Counter(source[i] for i in merged["relevant_ids"])
    c = facts.comp
    if getattr(c, "band_p25", None) is not None:  # current code: level-specific band
        from scout.analysis.salary import band_basis
        band, basis = (c.band_p25, c.band_p75), band_basis(c)
    else:
        band, basis = (c.p25, c.p75), f"P25-P75 of {c.n_with_pay} postings that disclose pay"
    return {
        "relevant": facts.demand.n_relevant, "by_title": by.get("title_match", 0), "by_model": by.get("llm", 0),
        "management_excluded": sum(v == "title_rule" for v in source.values()), "extra_dupes": extra_dupes,
        "employers": facts.demand.distinct_employers, "n_with_pay": c.n_with_pay, "median": c.median,
        "band": band, "basis": basis, "top5": [(s.skill, s.count) for s in facts.skills.top_skills[:5]],
        "by_level": [(s.level, s.n_with_pay, s.median) for s in getattr(c, "by_seniority", [])],
        "excluded_titles": sorted(p.title for p in unique if source.get(p.id) == "title_rule"),
    }


def run_version(src: Path, payload: dict) -> dict:
    env = dict(os.environ, PYTHONPATH=str(src), PYTHONIOENCODING="utf-8")
    out = subprocess.run([sys.executable, __file__, "--child"], input=json.dumps(payload), env=env, cwd=ROOT,
                         check=True, capture_output=True, text=True, encoding="utf-8")
    return json.loads(out.stdout)


def money(v: float) -> str:
    return f"${v / 1000:.0f}k"


def main() -> None:
    rows = json.loads(git("show", f"{BEFORE_COMMIT}:{SAMPLE}/postings.json"))
    brief = json.loads(git("show", f"{BEFORE_COMMIT}:{SAMPLE}/brief.json"))
    rn = brief["run_notes"]
    first = rn["search_attempts"][0]["plan_summary"]
    meta = {
        "raw_text": "Engineer, Texas", "role": brief["role"], "location": brief["location"], "country_code": "us",
        "variants": [t.strip() for t in first.split(" in ")[0].split(" / ")], "max_days_old": 30,
        "n_fetched": rn["postings_fetched"], "duplicates_removed": rn["duplicates_removed"],
        "now": brief["generated_at"].replace("Z", "+00:00"),
    }
    payload = {"postings": rows, "meta": meta}
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "before"
        git("worktree", "add", "--detach", "-q", str(tree), BEFORE_COMMIT)
        try:
            before = run_version(tree / "src", payload)
        finally:
            git("worktree", "remove", "--force", str(tree))
    after = run_version(ROOT / "src", payload)

    def rel(r: dict) -> str:
        return f"{r['relevant']} ({r['by_title']} title match, {r['by_model']} model)"

    def skills(r: dict) -> str:
        return ", ".join(f"{s} {n}" for s, n in r["top5"])

    print(f"{len(rows)} analysed postings from {SAMPLE} at {BEFORE_COMMIT}; no model or Adzuna calls.\n")
    print("| | Before | After |\n|---|---|---|")
    for label, fn in [
        ("Relevant postings", rel),
        ("Employers", lambda r: str(r["employers"])),
        ("Recommended band", lambda r: f"{money(r['band'][0])}–{money(r['band'][1])}"),
        ("Band basis", lambda r: r["basis"]),
        ("Overall median", lambda r: money(r["median"])),
        ("Pay by seniority", lambda r: "; ".join(f"{lv} {n} with pay, median {money(m)}" for lv, n, m in r["by_level"])
         or "not computed"),
        ("Top 5 skills", skills),
    ]:
        print(f"| {label} | {fn(before)} | {fn(after)} |")
    print(f"\nManagement titles excluded: {after['management_excluded']}; "
          f"extra cross-posts merged: {after['extra_dupes']}")
    for t in after["excluded_titles"]:
        print(f"  - {t}")


if __name__ == "__main__":
    if "--child" in sys.argv:
        print(json.dumps(replay(json.load(sys.stdin)), ensure_ascii=False))
    else:
        main()
