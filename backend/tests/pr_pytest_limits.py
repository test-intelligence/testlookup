"""Count eligible faults on pinned Python diffs, without executing project code."""

from collections import Counter
import json

from app.services.pr_draft_context import changed_pieces
from app.services.pytest_quality import faults, MAX_FAULTS
from app.services.pytest_sandbox import SandboxInput
from tests.pr_draft_benchmark import samples, inputs
from tests.pr_draft_replay import historical_input


def report():
    counts = Counter()
    for row in samples():
        data = inputs(row)
        fetched = historical_input(row["pr"], data, ())
        files = {
            item.path: item.content
            for item in fetched.files
            if not item.omitted and item.content and item.path.endswith(".py")
        }
        lines = tuple(
            (item.path, number, line)
            for item in fetched.files
            if item.path in files
            for piece in changed_pieces(item)
            if piece.kind == "added"
            for number, line in enumerate(piece.text.split("\n"), piece.first)
        )
        task = SandboxInput(files, "tests/test_sample.py", "", changed=lines)
        counts[len(list(faults(task)))] += 1
    return {
        "samples": sum(counts.values()),
        "limit": MAX_FAULTS,
        "capped_fault_histogram": dict(sorted(counts.items())),
        "faults": sum(k * v for k, v in counts.items()),
    }


if __name__ == "__main__":
    print(json.dumps(report()))
