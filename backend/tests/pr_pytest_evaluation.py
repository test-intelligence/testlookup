"""Prepare the pinned PR set and summarize private, case-level pytest evidence.

No calls to model endpoints or test runners. A missing case or an unchecked
result stays unmeasured. Never consume Python source or raw runner output.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.services.generated_test_files import CheckResults
from app.services.prompt_registry import get_prompt
from app.services.pytest_author import PROMPT
from app.services.pytest_author_jobs import source_samples
from tests.pr_draft_benchmark import ROOT, inputs, samples
from tests.pr_draft_replay import historical_input


class Score(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    run_id: UUID
    pr: int = Field(gt=0)
    head: str
    prompt: str
    case_id: UUID
    outcome: Literal["proposed", "abstained", "failed"]
    checks: CheckResults | None = None


def prepare() -> dict:
    details = []
    for row in samples():
        data = inputs(row)
        fetched = historical_input(row["pr"], data, ())
        changes, examples = source_samples(fetched)
        details.append(
            {
                "pr": row["pr"],
                "head": data["head"],
                "python_changes": len(changes),
                "test_examples": len(examples),
            }
        )
    return {"prompt": get_prompt(PROMPT).version_tag, "samples": details}


def score(plan: dict, evidence: list[Score]) -> dict:
    eligible = {r["pr"]: r["head"] for r in plan["samples"] if r["python_changes"]}
    seen = set()
    reviewed = set()
    measured = passed = proposed = abstained = failures = 0
    if len({r.run_id for r in evidence}) > 1:
        raise ValueError("Score one run at a time.")
    for row in evidence:
        if (
            row.prompt != plan["prompt"]
            or eligible.get(row.pr) != row.head
            or row.case_id in seen
        ):
            raise ValueError("Duplicate case or mismatched prompt, PR or revision.")
        seen.add(row.case_id)
        reviewed.add(row.pr)
        if row.outcome != "proposed":
            if row.checks is not None:
                raise ValueError("Only proposed files can have checks.")
            abstained += row.outcome == "abstained"
            failures += row.outcome == "failed"
            continue
        proposed += 1
        if not row.checks:
            continue
        results = row.checks
        if "not_checked" in (
            results.discovery,
            results.stability,
            results.mutation,
            results.added_value,
        ):
            continue
        measured += 1
        passed += results.passed()
    return {
        "prompt": plan["prompt"],
        "historical_prs": len(plan["samples"]),
        "eligible_prs": len(eligible),
        "prs_with_evidence": len(reviewed),
        "cases": len(seen),
        "proposed": proposed,
        "abstained": abstained,
        "author_errors": failures,
        "incomplete_checks": proposed - measured,
        "fully_measured": measured,
        "passed_all": passed,
        "pass_rate_percent": round(100 * passed / measured, 2) if measured else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scores", type=Path)
    args = parser.parse_args()
    evidence = []
    if args.scores:
        if (
            args.scores.resolve().is_relative_to(ROOT.resolve())
            or args.scores.stat().st_size > 2_000_000
        ):
            parser.error("Use a private score sheet outside the checkout, up to 2 MB.")
        try:
            evidence = [
                Score.model_validate_json(line)
                for line in args.scores.read_bytes().splitlines()
            ]
        except ValueError:
            parser.error("Invalid evidence. Supply one score object per line.")
    print(json.dumps(score(prepare(), evidence), sort_keys=True))


if __name__ == "__main__":
    main()
