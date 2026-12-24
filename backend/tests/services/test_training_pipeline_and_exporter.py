"""The fine-tuning loop end to end: what is exported, what is evaluated, what may be promoted.

A model nobody approved must never become active, a project that opted out must
never reach a training file, and a job that ended must not be waited for.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.postgres import AIAnalysis, AIFeedback, Defect, ModelVersion, Project, TestCase, TestRun
from app.services.training import evaluator, exporter
from app.services.training.evaluator import ModelEvaluator
from app.services.training.exporter import TrainingDataExporter
from app.services.training.finetuner import FineTuningPipeline
from app.worker import training_tasks
from tests.worker_task_fakes import TaskDb


@pytest.fixture
def db(monkeypatch):
    database = TaskDb(["projects", "test_runs", "test_cases", "ai_analysis", "ai_feedback", "defects",
                       "model_versions"], monkeypatch)
    monkeypatch.setattr(exporter, "AsyncSessionLocal", database.session)
    yield database
    database.close()


class Storage:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    async def put_object(self, *, key: str, content: bytes, **_kw: Any) -> None:
        self.files[key] = content

    async def get_object_content(self, key: str, bucket: str | None = None) -> bytes:
        if key not in self.files:
            raise FileNotFoundError(key)
        return self.files[key]

    def rows(self, track: str) -> list[dict[str, Any]]:
        return [json.loads(line) for key, body in self.files.items() if key.startswith(f"{track}/")
                for line in body.decode().splitlines() if line]


@pytest.fixture
def storage(monkeypatch):
    fake = Storage()
    monkeypatch.setattr("app.db.storage.get_storage_provider", lambda: fake)
    return fake


# ── export ───────────────────────────────────────────────────────────────────


def _case(db: TaskDb, name: str, category: str, *, project: uuid.UUID, resolved: bool = True,
          confidence: int = 90, feedback: dict[str, Any] | None = None) -> uuid.UUID:
    run_id, case_id, analysis_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    rows: list[Any] = [
        TestRun(id=run_id, project_id=project, build_number=name),
        TestCase(id=case_id, test_run_id=run_id, test_fingerprint=name, test_name=name, status="FAILED",
                 error_message=f"error of {name}"),
        AIAnalysis(id=analysis_id, test_case_id=case_id, failure_category=category, confidence_score=confidence,
                   root_cause_summary=f"cause of {name}"),
    ]
    if resolved:
        rows.append(Defect(test_case_id=case_id, project_id=project, resolution_status="RESOLVED"))
    if feedback:
        rows.append(AIFeedback(analysis_id=analysis_id, test_case_id=case_id, **feedback))
    db.add(*rows)
    return case_id


def _labels(rows: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """(test name, category) of every exported example: one test with two labels shows twice."""
    return sorted((row["messages"][1]["content"].split("\n")[0].removeprefix("Test: "),
                   json.loads(row["messages"][-1]["content"])["category"]) for row in rows)


def test_the_classifier_file_holds_verified_labels_only_and_no_opted_out_project(db, storage):
    pid, private = db.project("a"), uuid.uuid4()
    db.add(Project(id=private, name="Private", slug="private", is_active=True, exclude_from_model_training=True))
    _case(db, "resolved", "PRODUCT_BUG", project=pid)
    _case(db, "boundary", "PRODUCT_BUG", project=pid, confidence=70)
    _case(db, "unsure", "PRODUCT_BUG", project=pid, confidence=69)
    _case(db, "unknown", "UNKNOWN", project=pid)
    _case(db, "confirmed", "FLAKY", project=pid, resolved=False, feedback={"rating": "correct"})
    _case(db, "corrected", "PRODUCT_BUG", project=pid, resolved=False,
          feedback={"rating": "incorrect", "corrected_category": "TEST_DATA"})
    _case(db, "unverified", "PRODUCT_BUG", project=pid, resolved=False)
    _case(db, "private", "PRODUCT_BUG", project=private, feedback={"rating": "correct"})

    trained = asyncio.run(TrainingDataExporter()._export_classifier())
    rows = storage.rows("classifier")
    assert _labels(rows) == [("boundary", "PRODUCT_BUG"), ("confirmed", "FLAKY"),
                             ("corrected", "TEST_DATA"), ("resolved", "PRODUCT_BUG")]
    assert trained == len(rows) - 1, "one example is held out and is not counted as trained on"
    assert all(row.exported for row in db.all(AIFeedback))


def test_a_failed_upload_leaves_the_feedback_unexported(db, storage, monkeypatch):
    _case(db, "confirmed", "FLAKY", project=db.project("a"), feedback={"rating": "correct"})

    async def refuse(**_kw: Any) -> None:
        raise ConnectionError("object store down")

    monkeypatch.setattr(storage, "put_object", refuse)
    with pytest.raises(ConnectionError):
        asyncio.run(TrainingDataExporter()._export_classifier())
    assert [row.exported for row in db.all(AIFeedback)] == [False]


class _Mongo:
    def __init__(self, documents: list[dict[str, Any]]) -> None:
        self.documents = documents

    def __getitem__(self, _name: str) -> "_Mongo":
        return self

    def find(self, *_a: Any) -> "_Mongo":
        return self

    def limit(self, _n: int) -> "_Mongo":
        return self

    async def __aiter__(self) -> Any:
        for document in self.documents:
            yield document


@pytest.mark.xfail(strict=True, raises=(AttributeError, TypeError), reason=(
    "BUG: _export_reasoning builds Defect.test_case_id.cast(str); str is not a SQLAlchemy type, so the query raises "
    "and the weekly export fails after the classifier track, on every run"))
def test_verified_reasoning_traces_are_exported(db, storage, monkeypatch):
    pid = db.project("a")
    resolved, open_case = _case(db, "a", "PRODUCT_BUG", project=pid), _case(
        db, "b", "PRODUCT_BUG", project=pid, resolved=False)
    trace = {"prompt": "why", "intermediate_steps": ["looked at the log"],
             "analysis": {"failure_category": "PRODUCT_BUG", "confidence_score": 90}}
    monkeypatch.setattr(exporter, "get_mongo_db", lambda: _Mongo(
        [{**trace, "test_case_id": str(resolved)}, {**trace, "test_case_id": str(open_case)}]))
    asyncio.run(TrainingDataExporter()._export_reasoning())
    assert len(storage.rows("reasoning")) == 1


def test_embedding_pairs_need_two_categories(db, storage):
    pid = db.project("a")
    assert asyncio.run(TrainingDataExporter()._export_embedding()) == 0
    for name in ("bug1", "bug2"):
        _case(db, name, "PRODUCT_BUG", project=pid)
    assert asyncio.run(TrainingDataExporter()._export_embedding()) == 0 and storage.files == {}
    _case(db, "flaky1", "FLAKY", project=pid)
    asyncio.run(TrainingDataExporter()._export_embedding())
    [pair] = storage.rows("embedding")
    assert {pair["anchor"], pair["positive"]} == {"bug1: error of bug1", "bug2: error of bug2"}
    assert (pair["negative"], pair["label"]) == ("flaky1: error of flaky1", "PRODUCT_BUG")


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "BUG: _export_embedding fills negatives for examples[-100:], which still holds the previous category's pairs, "
    "so those pairs get a 'negative' from their own category and teach the model the opposite"))
def test_a_negative_never_comes_from_the_pairs_own_category(db, storage):
    pid = db.project("a")
    for category in ("PRODUCT_BUG", "FLAKY"):
        for number in range(3):
            _case(db, f"{category}-{number}", category, project=pid)
    asyncio.run(TrainingDataExporter()._export_embedding())
    pairs = storage.rows("embedding")
    assert len(pairs) == 4
    assert [p for p in pairs if p["negative"].startswith(p["label"])] == []


# ── evaluation ───────────────────────────────────────────────────────────────


def _example(category: str, *, reasoning: bool = False) -> dict[str, Any]:
    final = {"failure_category": category} if reasoning else {"category": category}
    steps = [{"role": "assistant", "content": "I looked at the log"}] if reasoning else []
    return {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": f"is {category}"},
                         *steps, {"role": "assistant", "content": json.dumps(final)}]}


@pytest.fixture
def models(monkeypatch):
    """``answers[model]`` maps the question to that model's category; an exception is an outage."""
    box = SimpleNamespace(answers={}, asked=[])

    async def get_llm(*, model: str, temperature: float) -> Any:
        async def ainvoke(messages: list[Any]) -> Any:
            box.asked.append(model)
            answer = box.answers[model]
            if isinstance(answer, Exception):
                raise answer
            category = messages[-1].content.removeprefix("is ") if answer is True else answer
            return SimpleNamespace(content=json.dumps({"category": category}))

        return SimpleNamespace(ainvoke=ainvoke)

    monkeypatch.setattr(evaluator, "get_llm", get_llm)
    monkeypatch.setattr(evaluator.settings, "LLM_MODEL", "current")
    monkeypatch.setattr(evaluator.settings, "FINETUNE_MIN_ACCURACY_GAIN", 0.25)
    return box


def _evaluate(storage: Storage, track: str, examples: list[dict[str, Any]]) -> dict[str, Any]:
    storage.files["holdout"] = "\n".join(json.dumps(e) for e in examples).encode()
    return asyncio.run(ModelEvaluator.evaluate(track, "candidate", "holdout"))


@pytest.mark.parametrize("track", ["classifier", "reasoning"])
def test_a_candidate_is_approved_from_exactly_the_required_gain(track, storage, models):
    models.answers = {"candidate": True, "current": "FLAKY"}
    reasoning = track == "reasoning"
    three_of_four = [_example(c, reasoning=reasoning) for c in ("FLAKY", "FLAKY", "FLAKY", "TEST_DATA")]
    result = _evaluate(storage, track, three_of_four)
    assert (result["candidate_accuracy"], result["baseline_accuracy"], result["improvement"]) == (1.0, 0.75, 0.25)
    assert result["approved"] is True

    result = _evaluate(storage, track, [*three_of_four, _example("FLAKY", reasoning=reasoning)])
    assert result["improvement"] == 0.2 and result["approved"] is False


@pytest.mark.parametrize("track", ["classifier", "reasoning"])
def test_a_candidate_that_cannot_answer_scores_zero(track, storage, models):
    models.answers = {"candidate": ConnectionError("no such model"), "current": True}
    result = _evaluate(storage, track, [_example("FLAKY", reasoning=track == "reasoning")] * 2)
    assert (result["candidate_accuracy"], result["baseline_accuracy"], result["approved"]) == (0.0, 1.0, False)


def test_the_reasoning_evaluation_is_capped_and_unreadable_rows_never_count_as_correct(storage, models):
    models.answers = {"candidate": True, "current": True}
    result = _evaluate(storage, "reasoning", [_example("FLAKY", reasoning=True)] * 60)
    assert result["n_examples"] == 50 and len(models.asked) == 100
    broken = {"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "not json"}]}
    silent = {"messages": [{"role": "user", "content": "q"}]}
    result = _evaluate(storage, "reasoning", [_example("FLAKY", reasoning=True), broken, silent])
    assert result["candidate_accuracy"] == 0.3333


@pytest.mark.parametrize("body", [None, b"", b"{broken"])
def test_without_a_readable_holdout_nothing_is_approved(body, storage):
    if body is not None:
        storage.files["holdout"] = body
    result = asyncio.run(ModelEvaluator.evaluate("embedding", "candidate", "holdout"))
    assert result == {"approved": False, "reason": "empty_holdout"}


@pytest.mark.parametrize("count, approved", [(99, False), (100, True)])
def test_the_embedding_track_needs_a_hundred_pairs(count, approved, storage):
    assert _evaluate(storage, "embedding", [{"anchor": "a"}] * count)["approved"] is approved


# ── the local (Ollama) job ───────────────────────────────────────────────────


@pytest.fixture
def ollama(storage, monkeypatch):
    box = SimpleNamespace(code=0, error=None, command=None, modelfile="")

    async def spawn(*command: str, **_kw: Any) -> Any:
        if box.error:
            raise box.error
        box.command = command
        with open(command[-1], encoding="utf-8") as handle:
            box.modelfile = handle.read()

        async def communicate() -> tuple[bytes, bytes]:
            return b"", b"bad adapter"

        return SimpleNamespace(communicate=communicate, returncode=box.code)

    monkeypatch.setattr("app.services.training.finetuner.asyncio.create_subprocess_exec", spawn)
    storage.files["classifier/2026-11-01.gguf"] = b"weights"
    return box


def _create() -> dict[str, Any]:
    return asyncio.run(FineTuningPipeline._submit_ollama("classifier", "classifier/2026-11-01.jsonl", "base"))


def test_a_local_model_is_created_from_the_uploaded_adapter(ollama):
    result = _create()
    assert result["status"] == "succeeded" and result["model_name"].startswith("base-testlookup-classifier-")
    assert ollama.command[:3] == ("ollama", "create", result["model_name"]) and "model.gguf" in ollama.modelfile


def test_a_missing_adapter_is_skipped_and_a_failed_create_is_an_error(ollama, storage):
    ollama.code = 1
    with pytest.raises(RuntimeError, match="bad adapter"):
        _create()
    storage.files.clear()
    assert _create() == {"provider_job_id": None, "model_name": "base", "status": "skipped"}


@pytest.mark.xfail(strict=True, reason=(
    "BUG: _submit_ollama wraps the process start in the same FileNotFoundError handler as the adapter download, so a "
    "missing 'ollama' program is reported as 'adapter not found' and the job is quietly skipped"))
def test_a_missing_ollama_program_is_an_error_not_a_missing_adapter(ollama):
    ollama.error = FileNotFoundError("ollama")
    with pytest.raises(Exception, match="ollama"):
        _create()


# ── the pipeline task ────────────────────────────────────────────────────────


@pytest.fixture
def job(db, monkeypatch):
    box = SimpleNamespace(
        submitted={"provider_job_id": "job-1", "provider": "openai", "model_name": "pending:job-1",
                   "status": "running"},
        polls=[], waits=[], promoted=[], evaluated=[], denied=False,
        verdict={"approved": True, "candidate_accuracy": 0.9, "baseline_accuracy": 0.7, "improvement": 0.2},
    )

    async def submit(**kwargs: Any) -> dict[str, Any]:
        box.path = kwargs["training_path"]
        return box.submitted

    async def poll(_job_id: str, _provider: str) -> dict[str, Any]:
        return box.polls.pop(0) if len(box.polls) > 1 else box.polls[0]

    async def authorize(_provider: str) -> None:
        if box.denied:
            raise RuntimeError("consent withdrawn")

    async def evaluate(**kwargs: Any) -> dict[str, Any]:
        box.evaluated.append((kwargs["candidate_model"], kwargs["holdout_path"]))
        return box.verdict

    async def promote(**kwargs: Any) -> None:
        box.promoted.append((kwargs["track"], kwargs["model_name"]))

    async def sleep(seconds: float) -> None:
        box.waits.append(seconds)

    monkeypatch.setattr(FineTuningPipeline, "submit", submit)
    monkeypatch.setattr(FineTuningPipeline, "poll_status", poll)
    monkeypatch.setattr(FineTuningPipeline, "authorize_job_continuation", authorize)
    monkeypatch.setattr(ModelEvaluator, "evaluate", evaluate)
    monkeypatch.setattr("app.services.model_registry.ModelRegistry.promote", promote)
    monkeypatch.setattr(asyncio, "sleep", sleep)
    return box


DONE = {"status": "succeeded", "fine_tuned_model": "ft:new"}
RUNNING = {"status": "running", "fine_tuned_model": None}


def _pipeline(db: TaskDb) -> dict[str, Any]:
    return db.run(training_tasks._run_pipeline("classifier"))


def _versions(db: TaskDb) -> dict[str, tuple[str, str]]:
    return {v.model_name: (v.track, v.status) for v in db.all(ModelVersion)}


def test_an_approved_model_replaces_the_active_one_of_its_own_track(db, job):
    db.add(ModelVersion(track="classifier", model_name="ft:old", provider="openai", status="active",
                        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc)),
           ModelVersion(track="reasoning", model_name="ft:other", provider="openai", status="active",
                        created_at=datetime(2026, 2, 1, tzinfo=timezone.utc)))
    job.polls = [RUNNING, DONE]
    result = _pipeline(db)
    assert (result["promoted"], result["candidate_model"], job.waits) == (True, "ft:new", [60, 60])
    assert _versions(db) == {"ft:new": ("classifier", "active"), "ft:old": ("classifier", "retired"),
                             "ft:other": ("reasoning", "active")}
    assert job.promoted == [("classifier", "ft:new")]
    [(model, holdout)] = job.evaluated
    assert model == "ft:new" and holdout == job.path.replace("classifier/", "classifier/holdout-")


def test_a_model_that_did_not_improve_is_recorded_but_changes_nothing(db, job):
    db.add(ModelVersion(track="classifier", model_name="ft:old", provider="openai", status="active"))
    job.polls, job.verdict = [DONE], {"approved": False, "reason": "empty_holdout"}
    assert _pipeline(db)["promoted"] is False
    assert _versions(db) == {"ft:new": ("classifier", "failed"), "ft:old": ("classifier", "active")}
    assert job.promoted == []


def test_consent_withdrawn_during_the_job_stops_before_anything_is_stored(db, job):
    job.polls, job.denied = [DONE], True
    with pytest.raises(RuntimeError, match="consent withdrawn"):
        _pipeline(db)
    assert db.all(ModelVersion) == [] and job.evaluated == [] and job.promoted == []


def test_a_failed_job_and_an_endless_job_are_errors(db, job):
    job.polls = [{"status": "failed", "fine_tuned_model": None}]
    with pytest.raises(RuntimeError, match="job-1 failed"):
        _pipeline(db)
    job.waits.clear()
    job.polls = [RUNNING]
    with pytest.raises(TimeoutError):
        _pipeline(db)
    assert sum(job.waits) == 90 * 60 and db.all(ModelVersion) == []


@pytest.mark.xfail(strict=True, raises=TimeoutError, reason=(
    "BUG: _run_pipeline only knows 'succeeded' and 'failed'; a job cancelled at OpenAI is polled for 90 more minutes, "
    "holding a worker slot, and then reported as a timeout"))
def test_a_cancelled_job_is_not_waited_for(db, job):
    job.polls = [{"status": "cancelled", "fine_tuned_model": None}]
    with pytest.raises(RuntimeError):
        _pipeline(db)


@pytest.mark.parametrize("status", ["skipped", "manual_required"])
def test_a_job_that_was_never_started_is_returned_as_it_is(status, db, job):
    job.submitted = {"status": status, "provider": "gemini"}
    assert _pipeline(db) == job.submitted and job.evaluated == [] and db.all(ModelVersion) == []


# ── the tasks and their triggers ─────────────────────────────────────────────


@pytest.fixture
def switch(monkeypatch):
    box = SimpleNamespace(on=True, tuned=[], exports=[])

    async def enabled() -> bool:
        return box.on

    monkeypatch.setattr(training_tasks, "_finetune_enabled", enabled)
    monkeypatch.setattr(training_tasks.run_finetune_pipeline, "apply_async",
                        lambda *, kwargs, queue: box.tuned.append(kwargs["track"]))
    monkeypatch.setattr(training_tasks.export_training_data, "apply_async", lambda **kw: box.exports.append(kw))
    return box


def test_the_export_queues_only_the_tracks_that_reached_their_minimum(switch, monkeypatch):
    from app.core.config import settings

    counts = {"classifier": settings.FINETUNE_CLASSIFIER_MIN_EXAMPLES,
              "reasoning": settings.FINETUNE_REASONING_MIN_EXAMPLES - 1, "unheard_of": 50}

    async def run(_self: Any) -> dict[str, int]:
        return counts

    monkeypatch.setattr(TrainingDataExporter, "run", run)
    assert training_tasks.export_training_data.run() == counts and switch.tuned == ["classifier"]
    switch.on = False
    training_tasks.export_training_data.run()
    assert switch.tuned == ["classifier"], "collecting examples never starts training while the switch is off"


def test_a_failed_export_or_pipeline_is_retried_and_then_reported(switch, monkeypatch):
    calls: list[str] = []

    async def export(_self: Any) -> None:
        calls.append("export")
        raise ConnectionError("object store down")

    async def pipeline(track: str) -> None:
        calls.append(track)
        raise RuntimeError("job failed")

    monkeypatch.setattr(TrainingDataExporter, "run", export)
    monkeypatch.setattr(training_tasks, "_run_pipeline", pipeline)
    assert isinstance(_eager(training_tasks.export_training_data).result, ConnectionError)
    assert isinstance(_eager(training_tasks.run_finetune_pipeline, track="classifier").result, RuntimeError)
    assert calls == ["export"] * 3 + ["classifier"] * 2


def _eager(task: Any, **kwargs: Any) -> Any:
    return task.apply(kwargs=kwargs)


def test_the_pipeline_does_not_run_while_the_switch_is_off(switch):
    switch.on = False
    assert training_tasks.run_finetune_pipeline.run("classifier") == {"skipped": True, "reason": "finetune_disabled"}


def test_the_daily_check_counts_feedback_that_was_not_exported_yet(db, switch, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "FINETUNE_INCREMENTAL_TRIGGER", 2)
    pid = db.project("a")
    _case(db, "one", "FLAKY", project=pid, feedback={"rating": "correct"})
    _case(db, "old", "FLAKY", project=pid, feedback={"rating": "correct", "exported": True})
    training_tasks.check_finetune_trigger.run()
    assert switch.exports == []
    _case(db, "two", "FLAKY", project=pid, feedback={"rating": "correct"})
    training_tasks.check_finetune_trigger.run()
    assert len(switch.exports) == 1
    switch.on = False
    training_tasks.check_finetune_trigger.run()
    assert len(switch.exports) == 1
