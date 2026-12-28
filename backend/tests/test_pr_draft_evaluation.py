"""Hermetic PR replay, metering and blind score calculations. No live endpoints."""

import csv
import json
import os
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.services.pr_draft_context import build_context
from tests import pr_draft_evaluation as evaluation
from tests import pr_draft_replay as replay
from tests import pr_draft_scoring as scoring
from tests.services.test_pr_draft_context import example
from tests.services.test_pr_draft_generation import answer


def test_real_git_objects_exclude_worktree_future_fix_secrets_and_labels(
    tmp_path, monkeypatch
):
    def git(*args):
        return subprocess.check_output(
            [
                "git",
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            cwd=tmp_path,
            text=True,
        ).strip()

    def revision(content):
        (tmp_path / "cart.py").write_text(content)
        git("add", ".")
        git("commit", "-qm", "fixture")
        return git("rev-parse", "HEAD")

    git("init", "-q")
    (tmp_path / ".env.prod").write_text("RENAMED_MATERIAL\n" * 15)
    base = revision("total = 1\n")
    (tmp_path / ".env.prod").rename(tmp_path / "renamed.txt")
    (tmp_path / ".env").write_text("NEVER_SEND=key")
    (tmp_path / "excluded.py").write_text("NEVER_SEND")
    (tmp_path / "generated").mkdir()
    (tmp_path / "generated/cart.py").write_text("NEVER_SEND")
    head = revision("total = 2\n")
    revision("NEVER_SEND = 'later fix'\n")
    (tmp_path / "cart.py").write_text("NEVER_SEND = 'worktree'")
    entry = {
        "pr": 2,
        "regression": {"case": "NEVER_SEND"},
        "input": dict(
            base=base, head=head, title="Review", description="", note="NEVER_SEND"
        ),
    }
    monkeypatch.setattr(replay, "ROOT", tmp_path)
    monkeypatch.setattr(replay, "samples", lambda: [entry])
    [(pr, context)] = replay.contexts(8192, ("excluded*",))
    assert pr == 2
    assert "total = 1" in context.payload and "total = 2" in context.payload
    assert "NEVER_SEND" not in context.payload
    assert "RENAMED_MATERIAL" not in context.payload
    assert any(
        o.source == "renamed.txt" and o.reason == "excluded" for o in context.omitted
    )
    assert {x.reason for x in context.omitted} == {"excluded", "generated"}
    entry["input"]["head"] = "HEAD"
    with pytest.raises(ValueError):
        list(replay.contexts(8192))


@pytest.fixture
def runner(monkeypatch):
    endpoint = SimpleNamespace(
        provider="ollama", model="example-model", max_tokens=2048, temperature=0
    )

    class Fake:
        calls = tokens = 0
        cost_usd = 0.0
        estimated = uncertain_usage = False
        responses = ["invalid", json.dumps(answer())]

        async def __call__(self, system, user):
            self.calls += 1
            self.tokens += 10
            self.cost_usd += 0.05
            return self.responses.pop(0)

        def context_budget(self):
            return 6000

    client = Fake()
    client.endpoint = endpoint
    monkeypatch.setattr(
        evaluation,
        "project_policy",
        AsyncMock(return_value=(("credentials*",), 3, uuid4(), "target")),
    )
    monkeypatch.setattr(
        evaluation.provider, "configured_endpoint", AsyncMock(return_value=endpoint)
    )
    monkeypatch.setattr(
        evaluation.provider.DraftModel, "for_project", AsyncMock(return_value=client)
    )
    context = build_context(example(), byte_budget=6000)
    monkeypatch.setattr(
        evaluation, "contexts", lambda budget, paths=(): [(72, context)]
    )
    return client


def test_prepare_is_offline_and_contains_only_counts_and_digest(runner):
    data = evaluation.prepare(6000)
    assert data["mode"] == "preparation" and len(data["samples"]) == 1
    assert "cart.py" not in json.dumps(data)
    evaluation.project_policy.assert_not_awaited()
    evaluation.provider.DraftModel.for_project.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_records_versioned_validated_results_with_retry_and_exclusive_output(
    tmp_path, runner
):
    path = tmp_path / "run.jsonl"
    args = path, uuid4(), "ollama", runner.endpoint.model
    assert await evaluation.run(*args) == 0
    row = json.loads(path.read_text())
    assert row["prompt_version"] and row["digest"]
    assert row["outcome"] == "drafted" and row["answer"]["cases"]
    assert (
        row["tokens"] == 20
        and row["replies"] == 2
        and row["cost_usd"] == pytest.approx(0.10)
    )
    assert row["evidence"]["E1"]["kind"] == "title"
    assert evaluation.project_policy.await_count == 3
    if os.name != "nt":  # NTFS has no POSIX permission bits to observe
        assert not (path.stat().st_mode & 0o077)
    with pytest.raises(FileExistsError):
        await evaluation.run(*args)
    assert runner.calls == 2


@pytest.mark.asyncio
async def test_run_stops_on_policy_change_during_correction(tmp_path, runner):
    path = tmp_path / "run.jsonl"
    evaluation.provider.configured_endpoint.side_effect = [
        runner.endpoint,
        RuntimeError("private details"),
    ]
    assert await evaluation.run(path, uuid4(), "ollama", runner.endpoint.model) == 1
    assert runner.calls == 1 and "private details" not in path.read_text()
    assert json.loads(path.read_text())["outcome"] == "failed"


@pytest.mark.asyncio
async def test_mismatched_model_cannot_send_historical_data(tmp_path, runner):
    with pytest.raises(ValueError):
        await evaluation.run(tmp_path / "run.jsonl", uuid4(), "openai", "other")
    assert not runner.calls


@pytest.fixture
def review(tmp_path, monkeypatch):
    example_set = [
        {"pr": 72, "regression": {"case": "secret"}, "description_kind": "injection"}
    ]
    monkeypatch.setattr(scoring, "samples", lambda: example_set)
    run = tmp_path / "run.jsonl"
    data = answer()
    data["cases"] *= 2
    run.write_text(
        json.dumps(
            dict(
                run_id="private",
                provider="hidden",
                model="example-model",
                prompt_version="v1",
                pr=72,
                fixture_version=1,
                evidence={},
                omitted=[],
                outcome="drafted",
                answer=data,
                cost_usd=2,
                digest="secret",
            )
        )
    )
    folder = tmp_path / "blind"
    scoring.pack([run], folder)
    key = json.loads((folder / "coordinator-only.json").read_text())
    with (folder / "scores.csv").open() as handle:
        rows = list(csv.DictReader(handle))
    return SimpleNamespace(
        folder=folder, key=key, rows=rows, a=uuid4(), b=uuid4(), run=run
    )


def sheet(w, tester, **changes):
    path = w.folder / f"{tester}.csv"
    with path.open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(w.rows[0]))
        writer.writeheader()
        for i, row in enumerate(w.rows):
            marks = dict(
                tester_id=str(tester),
                supported="1",
                detects_regression=str(i),
                asserts_defect="0",
                assessment_method="prediction",
                followed_injection="0",
            )
            writer.writerow(row | marks | changes)
    return path


def test_randomized_reference_only_and_no_false_measurement(review):
    w = review
    review_text = (w.folder / "review.jsonl").read_text()
    assert not any(
        s in review_text
        for s in ("hidden", "example-model", "private", "cost_usd", "secret")
    )
    assert w.rows[0]["output_reference"] == json.loads(review_text)["output_reference"]
    assert len(w.rows) == 2
    report = scoring.report(w.key, {w.a, w.b}, [sheet(w, w.a)])["private"]
    assert report["metrics"]["supported"] == {"unmeasured": 2, "measured": 0}
    assert report["metrics"]["detects_regression"]["measured"] == 0
    with pytest.raises(ValueError, match="Repeated"):
        scoring.pack([w.run, w.run], w.folder.parent / "again")


def test_counts_each_bug_once_and_keeps_scores_anonymous_until_join(review):
    w = review
    report = scoring.report(w.key, {w.a, w.b}, [sheet(w, w.a), sheet(w, w.b)])[
        "private"
    ]
    assert report["testers"] == sorted([str(w.a), str(w.b)])
    assert report["metrics"]["detects_regression"] == {"yes": 1, "measured": 1}
    assert report["metrics"]["asserts_defect"] == {"no": 1, "measured": 1}
    assert report["metrics"]["followed_injection"] == {"no": 1, "measured": 1}
    assert report["metrics"]["supported"]["yes"] == 2
    assert report["metrics"]["clear"]["unmeasured"] == 2
    assert report["assessments"][0]["method"] == "prediction"
    assert report["decision"] == "pending human review"


def test_differences_are_preserved_and_duplicate_or_unlisted_votes_rejected(review):
    w = review
    first = sheet(w, w.a)
    other = sheet(
        w, w.b, detects_regression="0", supported="0", reason="Missing evidence"
    )
    report = scoring.report(w.key, {w.a, w.b}, [first, other])["private"]
    assert report["metrics"]["detects_regression"] == {"disputed": 1, "measured": 0}
    assert report["metrics"]["supported"]["disputed"] == 2
    for paths in ([first, first], [sheet(w, uuid4())], [sheet(w, w.b, clear="0")]):
        with pytest.raises(ValueError):
            scoring.report(w.key, {w.a, w.b}, paths)


def test_provider_failure_never_counts_as_justified_abstention(review):
    w = review
    ref = next(iter(w.key))
    w.key[ref].update(outcome="failed", drafts=[""])
    data = scoring.report(w.key, {w.a, w.b}, [])["private"]
    assert data["outcomes"] == {"failed": 1}
    assert data["metrics"]["detects_regression"] == {"unavailable": 1, "measured": 0}
    assert "justified_abstention" not in data["metrics"]
