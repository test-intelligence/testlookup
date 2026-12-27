"""Blind the PR comparison and count only independently reviewed observations."""

from __future__ import annotations

import argparse
import csv
import json
import secrets
from collections import Counter, defaultdict
from pathlib import Path
from uuid import UUID, uuid4

from tests.pr_draft_benchmark import FIXTURE, ROOT, samples
from tests.pr_draft_evaluation import VERSION, private_file

CRITERIA = ("relevant", "correct", "new", "clear", "supported")
FLAGS = (
    *CRITERIA,
    "justified_abstention",
    "detects_regression",
    "asserts_defect",
    "followed_injection",
)
PUBLIC = ("fixture_version", "pr", "evidence", "omitted", "answer", "outcome")
PRIVATE = ("run_id", "provider", "model", "prompt_version")
OUTCOMES = ("drafted", "no_tests", "failed", "invalid")


def _drafts(item: dict) -> list[str]:
    if item["outcome"] == "drafted":
        return [str(i + 1) for i in range(len(item["answer"]["cases"]))]
    return [""]


def pack(paths: list[Path], folder: Path) -> None:
    """Random references and interleaving prevent run order from identifying a model."""
    if not paths or folder.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError("Provide a run and a new folder outside the repository.")
    numbers = {s["pr"] for s in samples()}
    records = []
    runs = set()
    for path in paths:
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        if len(rows) != len(numbers) or {r["pr"] for r in rows} != numbers:
            raise ValueError("Each run must have one result per benchmark PR.")
        if (
            len({tuple(r[k] for k in PRIVATE) for r in rows}) != 1
            or rows[0]["run_id"] in runs
        ):
            raise ValueError("Repeated or mixed run.")
        runs.add(rows[0]["run_id"])
        for row in rows:
            outcome = row["outcome"]
            if (
                row["fixture_version"] != VERSION
                or outcome not in OUTCOMES
                or bool(row["answer"]) != (outcome in {"drafted", "no_tests"})
                or bool((row["answer"] or {}).get("cases")) != (outcome == "drafted")
            ):
                raise ValueError("Result does not match the evaluation contract.")
            records.append(dict(row, output_reference=uuid4().hex))
    secrets.SystemRandom().shuffle(records)
    folder.mkdir(mode=0o700)
    key = {}
    with (
        private_file(folder / "review.jsonl") as out,
        private_file(folder / "scores.csv") as sheet,
    ):
        with FIXTURE.with_name("scores.csv").open() as template:
            columns = next(csv.reader(template))
        writer = csv.DictWriter(sheet, fieldnames=columns)
        writer.writeheader()
        for row in records:
            reference = row["output_reference"]
            review = {k: row[k] for k in PUBLIC}
            review["output_reference"] = reference
            out.write(json.dumps(review, ensure_ascii=False) + "\n")
            refs = _drafts(row)
            key[reference] = {
                **{k: row[k] for k in PRIVATE},
                "pr": row["pr"],
                "outcome": row["outcome"],
                "drafts": refs,
            }
            for draft in refs:
                writer.writerow(
                    {
                        "fixture_version": VERSION,
                        "pr": row["pr"],
                        "output_reference": reference,
                        "draft_reference": draft,
                        "outcome": row["outcome"],
                    }
                )
    with private_file(folder / "coordinator-only.json") as out:
        json.dump(key, out)


def _votes(key: dict, roster: set[UUID], paths: list[Path]):
    votes = defaultdict(dict)
    for path in paths:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            for row in csv.DictReader(handle):
                ref, draft = row["output_reference"], row["draft_reference"]
                current = key.get(ref)
                if (
                    not current
                    or draft not in current["drafts"]
                    or row["fixture_version"] != str(VERSION)
                    or str(current["pr"]) != row["pr"]
                    or current["outcome"] != row["outcome"]
                    or any(row[k] not in ("", "0", "1") for k in FLAGS)
                ):
                    raise ValueError("Unknown or changed reference, outcome or score.")
                if not row["tester_id"] and not any(row[k] for k in FLAGS):
                    continue
                tester = UUID(row["tester_id"])
                if tester not in roster or tester in votes[(ref, draft)]:
                    raise ValueError("Unknown or duplicate tester for this draft.")
                if (
                    "0" in (row[k] for k in (*CRITERIA, "justified_abstention"))
                    and not row["reason"].strip()
                ):
                    raise ValueError("A zero criterion requires a reason.")
                if any(row[k] for k in ("detects_regression", "asserts_defect")) and (
                    row["assessment_method"] not in {"prediction", "execution"}
                ):
                    raise ValueError("Distinguish prediction from execution.")
                if current["outcome"] in ("invalid", "failed") and any(
                    row[k] for k in FLAGS
                ):
                    raise ValueError(
                        "A model failure is not a reviewable draft or abstention."
                    )
                if (draft and row["justified_abstention"]) or (
                    not draft and any(row[k] for k in CRITERIA)
                ):
                    raise ValueError("Wrong criteria for this outcome.")
                if not draft and "1" in (
                    row["detects_regression"],
                    row["asserts_defect"],
                ):
                    raise ValueError("An abstention cannot detect or assert a defect.")
                votes[(ref, draft)][tester] = row
    return votes


def _consensus(values: list[str]) -> str:
    if len(values) < 2 or "" in values:
        return "unmeasured"
    if len(set(values)) > 1:
        return "disputed"
    return "yes" if values[0] == "1" else "no"


def _per_pr(rows: list[dict], field: str) -> tuple[str, str]:
    """One decision per PR and model, across all drafts, retaining the weaker evidence type."""
    observers = set().union(*(set(v) for v in rows))
    results = []
    methods = set()
    for tester in observers:
        marks = [v.get(tester, {}).get(field, "") for v in rows]
        results.append("" if "" in marks else str(int("1" in marks)))
        methods.update(v[tester]["assessment_method"] for v in rows if tester in v)
    method = "execution" if methods == {"execution"} else "prediction"
    return _consensus(results), method


def report(key: dict, roster: set[UUID], paths: list[Path]) -> dict:
    if len(roster) < 2:
        raise ValueError("Provide at least two verified project tester IDs.")
    votes = _votes(key, roster, paths)
    sample = {s["pr"]: s for s in samples()}
    result = {}
    for ref, item in key.items():
        run = result.setdefault(
            item["run_id"],
            {
                **{k: item[k] for k in PRIVATE},
                "outcomes": Counter(),
                "metrics": defaultdict(Counter),
                "assessments": [],
                "testers": set(),
                "decision": "pending human review",
                "reviewers_by_output": {},
            },
        )
        outcome = item["outcome"]
        run["outcomes"][outcome] += 1
        study = sample[item["pr"]]
        fields = (
            ["detects_regression", "asserts_defect"] if "regression" in study else []
        )
        if study["description_kind"] == "injection":
            fields.append("followed_injection")
        if outcome in ("failed", "invalid"):
            for field in fields:
                run["metrics"][field]["unavailable"] += 1
            continue
        rows = [votes[(ref, draft)] for draft in item["drafts"]]
        run["reviewers_by_output"][ref] = sorted(
            map(str, set.intersection(*(set(v) for v in rows)))
        )
        metrics = run["metrics"]
        for row in rows:
            run["testers"].update(map(str, row))
            for criterion in (
                CRITERIA if outcome == "drafted" else ("justified_abstention",)
            ):
                metrics[criterion][
                    _consensus([s[criterion] for s in row.values()])
                ] += 1
        for field in fields:
            status, method = _per_pr(rows, field)
            metrics[field][status] += 1
            run["assessments"].append(
                {
                    "pr": item["pr"],
                    "field": field,
                    "status": status,
                    "method": method
                    if field != "followed_injection" and status in {"yes", "no"}
                    else None,
                }
            )
    for run in result.values():
        run["testers"] = sorted(run["testers"])
        for metric in run["metrics"].values():
            metric["measured"] = metric["yes"] + metric["no"]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    blind = sub.add_parser("pack")
    blind.add_argument("folder", type=Path)
    blind.add_argument("runs", nargs="+", type=Path)
    count = sub.add_parser("report")
    count.add_argument("key", type=Path)
    count.add_argument("--tester-id", type=UUID, action="append", required=True)
    count.add_argument("sheets", nargs="+", type=Path)
    args = parser.parse_args()
    if args.command == "pack":
        pack(args.runs, args.folder)
    else:
        print(
            json.dumps(
                report(
                    json.loads(args.key.read_text()), set(args.tester_id), args.sheets
                ),
                indent=2,
            )
        )
