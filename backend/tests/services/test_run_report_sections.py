"""The data a run-report email carries, gathered from a real (SQLite) database.

``notification/run_report.py`` builds the report a run email carries: the
failing tests and their (redacted) errors, the failure categories, the AI root
causes and run summary the review gate allows, and what the run does to its
release. The rendering is unit-tested in ``tests/test_run_email_report.py``;
the gathering was only exercised by ``tests/integration`` against PostgreSQL,
which the unit suite skips -- so ``_failures``, ``_categories``,
``_attach_root_causes``, ``_ai_summary``, ``_add_ai_content`` and
``_release_impact`` never ran in it.

These run the module's real SQL on in-memory SQLite (which supports the
``FILTER``, window and ``NULLS LAST`` constructs it uses). Three seams are
replaced, each at its narrowest point:

* ``report_distribution_policy.decide_run_distribution`` -- the review gate
  (its own tests own it); the decision object it returns is a plain stand-in;
* ``app.db.mongo.get_mongo_db`` -- the stored AI summary lives in Mongo;
* ``release_gate_service.evaluate_release`` / ``current_gate`` -- the release
  gate engine (its own tests own it). Everything this module does with the gate
  result -- ordering this run's blockers first, naming tests, capping, the
  live/stored switch -- runs for real.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.schema import CreateTable

from app.models.postgres import AIAnalysis, Project, Release, User

# Aliased: pytest would try to collect a class named `Test*`.
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.services import release_gate_service, report_distribution_policy
from app.services.notification import run_report as rr

BASE = "https://tl.example.com"
T0 = datetime(2026, 12, 1, 9, 0)


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "JSON"


# ── Database ─────────────────────────────────────────────────────────────────


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        # Tables only: several indexes on these models are Postgres-only.
        for model in (Project, User, RunRow, CaseRow, AIAnalysis, Release):
            await conn.execute(CreateTable(model.__table__))
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def _project(db: AsyncSession, name: str = "Checkout Web") -> uuid.UUID:
    pid = uuid.uuid4()
    db.add(Project(id=pid, name=name, slug=f"p-{pid.hex[:10]}", is_active=True))
    await db.flush()
    return pid


async def _user(db: AsyncSession, username: str) -> uuid.UUID:
    uid = uuid.uuid4()
    db.add(
        User(
            id=uid,
            email=f"{username}@example.com",
            username=username,
            hashed_password="not-a-real-hash",
        )
    )
    await db.flush()
    return uid


async def _run(
    db: AsyncSession,
    pid: uuid.UUID,
    build: str,
    *,
    at: datetime = T0,
    branch: str | None = "main",
    release_id: uuid.UUID | None = None,
    counts: tuple[int, int, int, int, int] = (0, 0, 0, 0, 0),
) -> uuid.UUID:
    total, passed, failed, broken, skipped = counts
    rid = uuid.uuid4()
    db.add(
        RunRow(
            id=rid,
            project_id=pid,
            build_number=build,
            branch=branch,
            status="FAILED",
            primary_release_id=release_id,
            total_tests=total,
            passed_tests=passed,
            failed_tests=failed,
            broken_tests=broken,
            skipped_tests=skipped,
            created_at=at,
            start_time=at,
        )
    )
    await db.flush()
    return rid


async def _case(
    db: AsyncSession,
    run_id: uuid.UUID,
    name: str,
    status: str,
    *,
    suite: str | None = "Checkout",
    fingerprint: str | None = None,
    error: str | None = None,
    category: str | None = None,
    source: str | None = None,
    tags: Any = None,
    assignee: uuid.UUID | None = None,
    duration_ms: int | None = None,
) -> uuid.UUID:
    cid = uuid.uuid4()
    db.add(
        CaseRow(
            id=cid,
            test_run_id=run_id,
            test_fingerprint=fingerprint or f"fp-{name}",
            test_name=name,
            class_name="CheckoutTest",
            suite_name=suite,
            status=status,
            error_message=error,
            failure_category=category,
            failure_category_source=source,
            tags=tags,
            assigned_to_user_id=assignee,
            duration_ms=duration_ms,
        )
    )
    await db.flush()
    return cid


async def _analysis(
    db: AsyncSession,
    case_id: uuid.UUID,
    cause: str | None,
    *,
    confidence: int | None = 80,
    category: str | None = None,
) -> None:
    db.add(
        AIAnalysis(
            test_case_id=case_id,
            root_cause_summary=cause,
            confidence_score=confidence,
            failure_category=category,
        )
    )
    await db.flush()


def _by_name(failures: list[dict]) -> dict[str, dict]:
    return {f["name"]: f for f in failures}


# ── _failures ────────────────────────────────────────────────────────────────


class TestFailures:
    async def test_only_failed_and_broken_tests_are_listed_failed_first(self, db):
        pid = await _project(db)
        run = await _run(db, pid, "142")
        await _case(db, run, "test_b_broken", "BROKEN", suite="Alpha")
        await _case(db, run, "test_z_failed", "FAILED", suite="Zulu")
        await _case(db, run, "test_a_failed", "FAILED", suite="Zulu")
        await _case(db, run, "test_ok", "PASSED")
        await _case(db, run, "test_skip", "SKIPPED")

        failures, total, new = await rr._failures(db, run, BASE, None)

        # Status descending (FAILED before BROKEN), then suite, then name.
        assert [f["name"] for f in failures] == [
            "test_a_failed",
            "test_z_failed",
            "test_b_broken",
        ]
        assert total == 3
        assert {f["status"] for f in failures} == {"FAILED", "BROKEN"}

    async def test_without_a_previous_build_nothing_is_called_new(self, db):
        pid = await _project(db)
        run = await _run(db, pid, "1")
        await _case(db, run, "test_a", "FAILED")

        failures, total, new = await rr._failures(db, run, BASE, None)

        assert total == 1 and new == 0
        assert failures[0]["is_new"] is None

    async def test_new_means_not_failing_in_the_previous_build(self, db):
        pid = await _project(db)
        prev = await _run(db, pid, "141", at=T0 - timedelta(hours=1))
        run = await _run(db, pid, "142")
        await _case(db, prev, "test_still", "FAILED")
        await _case(db, prev, "test_was_broken", "BROKEN")
        await _case(db, prev, "test_fresh", "PASSED")
        await _case(db, run, "test_still", "FAILED")
        await _case(db, run, "test_was_broken", "FAILED")
        await _case(db, run, "test_fresh", "FAILED")
        await _case(db, run, "test_never_ran", "BROKEN")

        failures, total, new = await rr._failures(db, run, BASE, prev)

        by = _by_name(failures)
        assert by["test_still"]["is_new"] is False
        assert by["test_was_broken"]["is_new"] is False  # BROKEN counts as failing too
        assert by["test_fresh"]["is_new"] is True
        assert by["test_never_ran"]["is_new"] is True
        assert (total, new) == (4, 2)

    async def test_the_counts_cover_rows_beyond_the_display_cap(self, db, monkeypatch):
        monkeypatch.setattr(rr, "MAX_FAILURES", 2)
        pid = await _project(db)
        prev = await _run(db, pid, "141", at=T0 - timedelta(hours=1))
        run = await _run(db, pid, "142")
        for i in range(5):
            await _case(db, run, f"test_{i}", "FAILED")

        failures, total, new = await rr._failures(db, run, BASE, prev)

        assert len(failures) == 2
        assert (total, new) == (5, 5)

    async def test_error_text_is_redacted_whitespace_collapsed_and_clipped(self, db):
        pid = await _project(db)
        run = await _run(db, pid, "142")
        await _case(
            db,
            run,
            "test_login",
            "FAILED",
            error="AssertionError:\n  login as bob@example.com\twith password=hunter2 failed after 1234567890 bytes",
        )
        await _case(db, run, "test_long", "FAILED", error="x" * 1000)
        await _case(db, run, "test_blank", "FAILED", error="")

        by = _by_name((await rr._failures(db, run, BASE, None))[0])

        login = by["test_login"]["error"]
        assert "bob@example.com" not in login and "hunter2" not in login
        assert "[REDACTED_EMAIL]" in login and "password=[REDACTED]" in login
        assert "1234567890 bytes" in login  # an ordinary number survives
        assert "\n" not in login and "\t" not in login and "  " not in login
        long = by["test_long"]["error"]
        assert len(long) == rr.ERROR_CHARS and long.endswith("…")
        assert by["test_blank"]["error"] is None

    async def test_category_origin_tags_assignee_and_link(self, db):
        pid = await _project(db)
        sara = await _user(db, "sara")
        run = await _run(db, pid, "142")
        human = await _case(
            db,
            run,
            "test_human",
            "FAILED",
            category="product_bug",
            source="human",
            tags=["quarantined", "smoke"],
            assignee=sara,
            duration_ms=1200,
        )
        await _case(
            db,
            run,
            "test_ai",
            "FAILED",
            category="FLAKY",
            source="analysis",
            tags=["flaky"],
        )
        await _case(db, run, "test_unlabelled", "BROKEN", tags={"quarantined": True})

        by = _by_name((await rr._failures(db, run, BASE, None))[0])

        assert by["test_human"]["category"] == "PRODUCT_BUG"
        assert by["test_human"]["ai_category"] is False
        assert (
            by["test_human"]["quarantined"] is True
            and by["test_human"]["flaky"] is False
        )
        assert by["test_human"]["assignee"] == "sara"
        assert by["test_human"]["duration_ms"] == 1200
        assert by["test_human"]["class_name"] == "CheckoutTest"
        assert by["test_human"]["link"] == f"{BASE}/runs/{run}/tests/{human}"
        assert by["test_ai"]["ai_category"] is True and by["test_ai"]["flaky"] is True
        # No category: neither a label nor an AI flag. Non-list tags are ignored.
        assert by["test_unlabelled"]["category"] is None
        assert by["test_unlabelled"]["ai_category"] is False
        assert by["test_unlabelled"]["quarantined"] is False
        assert by["test_unlabelled"]["assignee"] is None

    async def test_another_runs_failures_are_not_listed(self, db):
        pid = await _project(db)
        run = await _run(db, pid, "142")
        other = await _run(db, pid, "143", at=T0 + timedelta(hours=1))
        await _case(db, other, "test_elsewhere", "FAILED")

        assert await rr._failures(db, run, BASE, None) == ([], 0, 0)


# ── _categories ──────────────────────────────────────────────────────────────


class TestCategories:
    async def test_counts_per_category_and_a_human_only_view(self, db):
        pid = await _project(db)
        run = await _run(db, pid, "142")
        await _case(db, run, "a", "FAILED", category="PRODUCT_BUG", source="human")
        await _case(db, run, "b", "FAILED", category="product_bug", source="human")
        await _case(db, run, "c", "BROKEN", category="FLAKY", source="analysis")
        await _case(db, run, "d", "FAILED", category="PRODUCT_BUG", source=None)
        await _case(db, run, "e", "FAILED")
        await _case(db, run, "f", "PASSED", category="PRODUCT_BUG", source="human")

        everything, human = await rr._categories(db, run)

        assert everything == {"PRODUCT_BUG": 3, "FLAKY": 1, "UNKNOWN": 1}
        # The AI-labelled and unlabelled failures collapse into UNKNOWN, so a
        # reader of a gated report cannot tell what the model concluded.
        assert human == {"PRODUCT_BUG": 2, "UNKNOWN": 3}
        assert sum(everything.values()) == sum(human.values()) == 5

    async def test_a_run_without_failures_has_no_categories(self, db):
        pid = await _project(db)
        run = await _run(db, pid, "142")
        await _case(db, run, "ok", "PASSED")
        assert await rr._categories(db, run) == ({}, {})


# ── _attach_root_causes ──────────────────────────────────────────────────────


class TestAttachRootCauses:
    async def test_a_usable_cause_is_attached_clipped_with_its_confidence(self, db):
        pid = await _project(db)
        run = await _run(db, pid, "142")
        a = await _case(db, run, "a", "FAILED")
        b = await _case(db, run, "b", "FAILED")
        await _analysis(db, a, "  Tax is\napplied twice  ", confidence=82)
        await _analysis(db, b, "y" * 900, confidence=None)
        failures = [{"id": str(a)}, {"id": str(b)}]

        await rr._attach_root_causes(db, failures)

        assert failures[0]["ai_root_cause"] == "Tax is applied twice"
        assert failures[0]["ai_confidence"] == 82
        assert len(failures[1]["ai_root_cause"]) == rr.ROOT_CAUSE_CHARS
        assert failures[1]["ai_root_cause"].endswith("…")
        assert failures[1]["ai_confidence"] is None

    @pytest.mark.parametrize(
        "cause",
        [
            None,
            "",
            "   ",
            "AI analysis could not complete. The model timed out.",
        ],
    )
    async def test_a_failed_or_empty_explanation_is_not_a_root_cause(self, db, cause):
        pid = await _project(db)
        run = await _run(db, pid, "142")
        a = await _case(db, run, "a", "FAILED")
        await _analysis(db, a, cause)
        failures = [{"id": str(a), "category": None}]

        await rr._attach_root_causes(db, failures)

        assert "ai_root_cause" not in failures[0]
        assert "ai_confidence" not in failures[0]

    async def test_the_analysis_category_fills_a_gap_but_never_overrides(self, db):
        pid = await _project(db)
        run = await _run(db, pid, "142")
        gap = await _case(db, run, "gap", "FAILED")
        labelled = await _case(db, run, "labelled", "FAILED")
        await _analysis(db, gap, "slow page", category="infrastructure")
        await _analysis(db, labelled, "slow page", category="INFRASTRUCTURE")
        failures = [
            {"id": str(gap), "category": None, "ai_category": False},
            {"id": str(labelled), "category": "PRODUCT_BUG", "ai_category": False},
        ]

        await rr._attach_root_causes(db, failures)

        assert failures[0]["category"] == "INFRASTRUCTURE"
        assert failures[0]["ai_category"] is True
        assert failures[1]["category"] == "PRODUCT_BUG"
        assert failures[1]["ai_category"] is False

    async def test_a_failure_without_an_analysis_is_left_alone(self, db):
        pid = await _project(db)
        run = await _run(db, pid, "142")
        a = await _case(db, run, "a", "FAILED")
        failures = [{"id": str(a), "category": "PRODUCT_BUG"}]

        await rr._attach_root_causes(db, failures)

        assert failures == [{"id": str(a), "category": "PRODUCT_BUG"}]

    async def test_no_failures_reads_nothing(self):
        db = SimpleNamespace(
            execute=AsyncMock(side_effect=AssertionError("unexpected query"))
        )
        await rr._attach_root_causes(db, [])
        db.execute.assert_not_awaited()


# ── _ai_summary ──────────────────────────────────────────────────────────────


class _Summaries:
    def __init__(self, doc: dict | None = None, error: Exception | None = None) -> None:
        self.doc, self.error = doc, error
        self.queries: list[dict] = []

    async def find_one(self, query: dict) -> dict | None:
        self.queries.append(query)
        if self.error:
            raise self.error
        return self.doc


@pytest.fixture
def mongo(monkeypatch):
    from app.db import mongo as mongo_module

    holder: dict[str, _Summaries] = {"collection": _Summaries()}

    def get_mongo_db() -> dict:
        return {mongo_module.Collections.RUN_SUMMARIES: holder["collection"]}

    monkeypatch.setattr(mongo_module, "get_mongo_db", get_mongo_db)

    def set_doc(doc: dict | None = None, error: Exception | None = None) -> _Summaries:
        holder["collection"] = _Summaries(doc, error)
        return holder["collection"]

    return set_doc


class TestAiSummary:
    async def test_the_stored_panel_becomes_the_emailed_summary(self, mongo):
        run_id = uuid.uuid4()
        generated = datetime(2026, 12, 16, 8, 30, tzinfo=timezone.utc)
        collection = mongo(
            {
                "executive_summary": "Two checkout tests fail on totals.",
                "generated_at": generated,
                "executive_panel": {
                    "headline": "Checkout totals regressed",
                    "key_takeaways": [
                        {"text": "Tax doubled"},
                        "Payments fine",
                        "",
                        None,
                    ],
                    "next_actions": [{"text": f"action {i}"} for i in range(9)],
                    "status_signal": "RED",
                    "risk_score": 71,
                    "dominant_failure": {"summary": "Totals mismatch", "label": "tax"},
                },
            }
        )

        out = await rr._ai_summary(run_id)

        assert collection.queries == [{"test_run_id": str(run_id)}]
        assert out == {
            "headline": "Checkout totals regressed",
            "summary": "Two checkout tests fail on totals.",
            "takeaways": ["Tax doubled", "Payments fine"],
            "actions": [f"action {i}" for i in range(6)],  # at most six
            "signal": "RED",
            "risk_score": 71,
            "dominant_failure": "Totals mismatch",
            "generated_at": generated.isoformat(),
        }

    async def test_a_layered_summary_without_a_panel_is_still_sent(self, mongo):
        mongo(
            {"layer1_executive_summary": "Layer one text", "generated_at": "2026-12-16"}
        )

        out = await rr._ai_summary(uuid.uuid4())

        assert out["summary"] == "Layer one text"
        assert out["headline"] is None and out["dominant_failure"] is None
        assert out["takeaways"] == [] and out["actions"] == []
        assert out["generated_at"] == "2026-12-16"

    async def test_long_fields_are_clipped(self, mongo):
        mongo(
            {
                "executive_summary": "s" * 5000,
                "executive_panel": {
                    "headline": "h" * 900,
                    "dominant_failure": "d" * 900,
                    "key_takeaways": ["t" * 900],
                },
            }
        )

        out = await rr._ai_summary(uuid.uuid4())

        assert len(out["summary"]) == 2000
        assert len(out["headline"]) == len(out["dominant_failure"]) == 300
        assert len(out["takeaways"][0]) == 300

    async def test_a_dominant_failure_label_is_used_when_it_has_no_summary(self, mongo):
        mongo({"executive_panel": {"dominant_failure": {"label": "Timeouts"}}})
        assert (await rr._ai_summary(uuid.uuid4()))["dominant_failure"] == "Timeouts"

    @pytest.mark.parametrize(
        "doc",
        [
            None,
            {},
            {"executive_summary": "", "executive_panel": {}},
            {"executive_panel": "not a dict"},
        ],
    )
    async def test_nothing_to_say_sends_no_summary(self, mongo, doc):
        mongo(doc)
        assert await rr._ai_summary(uuid.uuid4()) is None

    async def test_an_unreachable_mongo_sends_no_summary(self, mongo):
        mongo(error=ConnectionError("mongo down"))
        assert await rr._ai_summary(uuid.uuid4()) is None


# ── _add_ai_content: the review gate decides ─────────────────────────────────


def _decision(
    *, allowed: bool, state: str = "accepted", watermark: str | None = None
) -> Any:
    envelope = SimpleNamespace(ai_generated=True, state=state)
    return SimpleNamespace(
        allowed=allowed, watermark=watermark, envelope=envelope, audit_action=None
    )


@pytest.fixture
def gate(monkeypatch):
    def set_gate(decision: Any = None, error: Exception | None = None) -> AsyncMock:
        mock = AsyncMock(return_value=decision, side_effect=error)
        monkeypatch.setattr(report_distribution_policy, "decide_run_distribution", mock)
        return mock

    return set_gate


@pytest.fixture
def stored_summary(monkeypatch):
    summary = {"headline": "Checkout totals regressed"}
    mock = AsyncMock(return_value=summary)
    monkeypatch.setattr(rr, "_ai_summary", mock)
    return mock


async def _failing_run_with_analysis(db: AsyncSession) -> tuple[Any, dict]:
    pid = await _project(db)
    run_id = await _run(db, pid, "142")
    case = await _case(db, run_id, "test_pay", "FAILED")
    await _analysis(db, case, "Tax applied twice", confidence=82)
    run = await db.get(RunRow, run_id)
    report = {"failures": [{"id": str(case), "category": None}]}
    return run, report


class TestAddAiContent:
    async def test_a_reviewed_report_carries_root_causes_summary_and_provenance(
        self, db, gate, stored_summary
    ):
        run, report = await _failing_run_with_analysis(db)
        decision = _decision(allowed=True, state="accepted")
        gate_mock = gate(decision)

        returned = await rr._add_ai_content(db, run, report, "email_run_report")

        assert returned is decision
        gate_mock.assert_awaited_once_with(
            db, run_id=run.id, project_id=run.project_id, channel="email_run_report"
        )
        assert report["ai_allowed"] is True
        assert report["ai_notice"] == report_distribution_policy.AI_NOTICE_REVIEWED
        assert report["ai_watermark"] is None
        assert report["failures"][0]["ai_root_cause"] == "Tax applied twice"
        assert report["ai_summary"] == {"headline": "Checkout totals regressed"}
        stored_summary.assert_awaited_once_with(run.id)
        assert "ai_withheld" not in report

    async def test_an_allowed_draft_carries_its_watermark_instead_of_a_notice(
        self, db, gate, stored_summary
    ):
        run, report = await _failing_run_with_analysis(db)
        gate(
            _decision(
                allowed=True, state="pending_review", watermark="DRAFT — not reviewed"
            )
        )

        await rr._add_ai_content(db, run, report, "email_run_report")

        assert report["ai_allowed"] is True
        assert report["ai_watermark"] == "DRAFT — not reviewed"
        assert report["ai_notice"] == ""  # the draft banner already says so
        assert report["failures"][0]["ai_root_cause"] == "Tax applied twice"

    async def test_an_unreviewed_report_withholds_every_ai_conclusion(
        self, db, gate, stored_summary
    ):
        run, report = await _failing_run_with_analysis(db)
        gate(_decision(allowed=False, state="pending_review"))

        await rr._add_ai_content(db, run, report, "email_run_report")

        assert report["ai_allowed"] is False
        assert report["ai_withheld"] == rr.AI_WITHHELD_NOTICE
        assert "ai_root_cause" not in report["failures"][0]
        assert "ai_summary" not in report and "ai_notice" not in report
        stored_summary.assert_not_awaited()  # Mongo is not even read

    @pytest.mark.parametrize("state", ["rejected", "superseded"])
    async def test_a_rejected_or_superseded_report_says_why(
        self, db, gate, stored_summary, state
    ):
        run, report = await _failing_run_with_analysis(db)
        gate(_decision(allowed=False, state=state))

        await rr._add_ai_content(db, run, report, "email_run_report")

        assert report["ai_withheld"] == (
            f"The run report was {state}. Its AI conclusions were withheld."
        )
        assert "ai_root_cause" not in report["failures"][0]

    async def test_an_unavailable_gate_fails_closed(self, db, gate, stored_summary):
        run, report = await _failing_run_with_analysis(db)
        gate(error=RuntimeError("review table locked"))

        decision = await rr._add_ai_content(db, run, report, "email_run_report")

        assert decision is None
        assert report["ai_allowed"] is False
        assert report["ai_withheld"] == (
            "The review status could not be verified. AI conclusions were withheld."
        )
        assert "ai_root_cause" not in report["failures"][0]
        stored_summary.assert_not_awaited()

    async def test_a_report_without_failures_still_gets_the_summary(
        self, db, gate, stored_summary
    ):
        pid = await _project(db)
        run = await db.get(RunRow, await _run(db, pid, "142"))
        report: dict = {}
        gate(_decision(allowed=True))

        await rr._add_ai_content(db, run, report, "email_run_report")

        assert report["ai_summary"] == {"headline": "Checkout totals regressed"}


# ── _release_impact ──────────────────────────────────────────────────────────


@pytest.fixture
def release_gate(monkeypatch):
    calls: dict[str, list] = {"evaluate": [], "current": []}

    def set_gate(gate_result: dict | None) -> dict[str, list]:
        async def evaluate_release(db, release_id, record=True):
            calls["evaluate"].append((release_id, record))
            return gate_result

        async def current_gate(db, release_id):
            calls["current"].append(release_id)
            return gate_result

        monkeypatch.setattr(release_gate_service, "evaluate_release", evaluate_release)
        monkeypatch.setattr(release_gate_service, "current_gate", current_gate)
        return calls

    return set_gate


async def _release(
    db: AsyncSession, pid: uuid.UUID, name: str = "R-2026.12"
) -> uuid.UUID:
    rel = uuid.uuid4()
    db.add(Release(id=rel, project_id=pid, name=name, status="in_progress"))
    await db.flush()
    return rel


class TestReleaseImpact:
    async def test_a_release_of_another_project_is_not_shown(self, db, release_gate):
        calls = release_gate({"verdict": "GO"})
        mine, theirs = await _project(db), await _project(db, "Other")
        rel = await _release(db, theirs)
        run = await _run(db, mine, "142")

        out = await rr._release_impact(
            db, rel, BASE, project_id=mine, run_id=run, show_blockers=True
        )

        assert out is None
        assert calls == {
            "evaluate": [],
            "current": [],
        }  # the other tenant's gate is not read

    async def test_a_missing_release_is_not_shown(self, db, release_gate):
        release_gate({"verdict": "GO"})
        pid = await _project(db)
        run = await _run(db, pid, "142")
        assert (
            await rr._release_impact(
                db, uuid.uuid4(), BASE, project_id=pid, run_id=run, show_blockers=True
            )
            is None
        )

    async def test_an_unevaluated_gate_names_the_release_only(self, db, release_gate):
        release_gate(None)
        pid = await _project(db)
        rel = await _release(db, pid)
        run = await _run(db, pid, "142", release_id=rel)

        out = await rr._release_impact(
            db, rel, BASE, project_id=pid, run_id=run, show_blockers=True
        )

        assert out == {
            "name": "R-2026.12",
            "version": None,
            "status": "in_progress",
            "link": f"{BASE}/releases/{rel}",
        }

    async def test_a_small_release_gets_a_live_preview_that_is_not_recorded(
        self, db, release_gate
    ):
        calls = release_gate({"verdict": "GO", "scorecard": {}})
        pid = await _project(db)
        rel = await _release(db, pid)
        run = await _run(db, pid, "142", release_id=rel)

        out = await rr._release_impact(
            db, rel, BASE, project_id=pid, run_id=run, show_blockers=True
        )

        assert calls == {"evaluate": [(rel, False)], "current": []}
        assert out["live"] is True and out["verdict"] == "GO"

    async def test_a_large_release_uses_the_stored_verdict(
        self, db, release_gate, monkeypatch
    ):
        monkeypatch.setattr(rr, "GATE_PREVIEW_MAX_RUNS", 1)
        calls = release_gate(
            {"verdict": "NO_GO", "decided_at": "2026-12-15T10:00:00+00:00"}
        )
        pid = await _project(db)
        rel = await _release(db, pid)
        await _run(db, pid, "141", release_id=rel, at=T0 - timedelta(hours=1))
        run = await _run(db, pid, "142", release_id=rel)

        out = await rr._release_impact(
            db, rel, BASE, project_id=pid, run_id=run, show_blockers=True
        )

        assert calls == {"evaluate": [], "current": [rel]}
        assert out["live"] is False
        assert out["decided_at"] == "2026-12-15T10:00:00+00:00"

    async def test_the_gate_scorecard_and_defects_are_carried(self, db, release_gate):
        release_gate(
            {
                "verdict": "NO_GO",
                "scorecard": {
                    "pass_rate": 91.5,
                    "denominator": 120,
                    "evidence_count": 118,
                    "run_count": 7,
                    "measured": False,
                    "quarantined_failures": ["fp-a", "fp-b"],
                    "insufficient_reason": "Only 3 of 5 required runs.",
                },
                "defects": {"open_total": 3, "blocking_count": 1},
                "blocking_reasons": ["HIGH defect open: Totals"],
            }
        )
        pid = await _project(db)
        rel = await _release(db, pid)
        run = await _run(db, pid, "142", release_id=rel)

        out = await rr._release_impact(
            db, rel, BASE, project_id=pid, run_id=run, show_blockers=True
        )

        assert out["pass_rate"] == 91.5 and out["distinct_tests"] == 120
        assert out["evidence_count"] == 118 and out["run_count"] == 7
        assert out["measured"] is False
        assert out["insufficient_reason"] == "Only 3 of 5 required runs."
        assert out["quarantined_failures"] == 2
        assert out["open_defects"] == 3 and out["blocking_defects"] == 1
        assert out["blocking_count"] == 1 and out["blocking_from_this_run"] == 0
        assert out["blocking_reasons"] == ["P1 defect open: Totals"]  # display words

    async def test_this_runs_blockers_come_first_and_are_named(self, db, release_gate):
        pid = await _project(db)
        rel = await _release(db, pid)
        other_run = await _run(
            db, pid, "141", release_id=rel, at=T0 - timedelta(hours=1)
        )
        run = await _run(db, pid, "142", release_id=rel)
        await _case(
            db,
            other_run,
            "test_search",
            "FAILED",
            suite="Search",
            fingerprint="fp0search",
        )
        await _case(
            db, run, "test_search", "PASSED", suite="Search", fingerprint="fp0search"
        )
        await _case(
            db, run, "test_pay", "FAILED", suite="Checkout", fingerprint="fp1pay"
        )
        await _case(
            db, run, "test_cart", "BROKEN", suite="Checkout", fingerprint="fp2cart"
        )
        release_gate(
            {
                "verdict": "NO_GO",
                # The gate lists them in its own order; this run's go first.
                "blocking_reasons": [
                    "Search::fp0search is FAILED",
                    "CRITICAL defect open: Totals",
                    "Checkout::fp1pay is FAILED",
                    "Checkout::fp2cart is BROKEN",
                ],
            }
        )

        out = await rr._release_impact(
            db, rel, BASE, project_id=pid, run_id=run, show_blockers=True
        )

        assert out["blocking_count"] == 4
        assert out["blocking_from_this_run"] == 2
        assert out["blocking_reasons"] == [
            "test_pay (Checkout) is FAILED",
            "test_cart (Checkout) is BROKEN",
            "test_search (Search) is FAILED",
            "P0 defect open: Totals",
        ]

    async def test_blockers_are_capped_this_run_first(
        self, db, release_gate, monkeypatch
    ):
        monkeypatch.setattr(rr, "MAX_BLOCKING_REASONS", 3)
        pid = await _project(db)
        rel = await _release(db, pid)
        run = await _run(db, pid, "142", release_id=rel)
        reasons = [f"Other::fpother{i} is FAILED" for i in range(4)]
        for i in range(2):
            await _case(
                db,
                run,
                f"test_mine_{i}",
                "FAILED",
                suite="Mine",
                fingerprint=f"fpmine{i}",
            )
            reasons.append(f"Mine::fpmine{i} is FAILED")
        release_gate({"verdict": "NO_GO", "blocking_reasons": reasons})

        out = await rr._release_impact(
            db, rel, BASE, project_id=pid, run_id=run, show_blockers=True
        )

        assert out["blocking_count"] == 6 and out["blocking_from_this_run"] == 2
        assert out["blocking_reasons"] == [
            "test_mine_0 (Mine) is FAILED",
            "test_mine_1 (Mine) is FAILED",
            "Other::fpother0 is FAILED",  # unknown fingerprint: passes through unchanged
        ]

    async def test_a_long_reason_is_clipped(self, db, release_gate):
        release_gate({"verdict": "NO_GO", "blocking_reasons": ["z" * 500]})
        pid = await _project(db)
        rel = await _release(db, pid)
        run = await _run(db, pid, "142", release_id=rel)

        out = await rr._release_impact(
            db, rel, BASE, project_id=pid, run_id=run, show_blockers=True
        )

        assert len(out["blocking_reasons"][0]) == 200

    async def test_hidden_blockers_still_count(self, db, release_gate):
        pid = await _project(db)
        rel = await _release(db, pid)
        run = await _run(db, pid, "142", release_id=rel)
        await _case(db, run, "test_pay", "FAILED", fingerprint="fp1pay")
        release_gate(
            {"verdict": "NO_GO", "blocking_reasons": ["Checkout::fp1pay is FAILED"]}
        )

        out = await rr._release_impact(
            db, rel, BASE, project_id=pid, run_id=run, show_blockers=False
        )

        assert out["blocking_reasons"] == []
        assert out["blocking_count"] == 1 and out["blocking_from_this_run"] == 1


# ── build_run_report end to end ──────────────────────────────────────────────


class TestBuildRunReport:
    @pytest.fixture
    async def seeded(self, db, release_gate):
        pid = await _project(db)
        rel = await _release(db, pid)
        older = await _run(
            db,
            pid,
            "140",
            at=T0 - timedelta(hours=3),
            counts=(2, 2, 0, 0, 0),
            release_id=rel,
        )
        prev = await _run(
            db,
            pid,
            "141",
            at=T0 - timedelta(hours=2),
            counts=(2, 1, 1, 0, 0),
            release_id=rel,
        )
        # Newer than `prev` but on another branch: not this run's baseline.
        await _run(
            db,
            pid,
            "feat-1",
            at=T0 - timedelta(hours=1),
            branch="feature/x",
            counts=(1, 0, 1, 0, 0),
        )
        run = await _run(db, pid, "142", counts=(6, 3, 2, 1, 0), release_id=rel)
        await _case(db, prev, "test_a", "FAILED", fingerprint="fpa")
        await _case(db, prev, "test_b", "PASSED", fingerprint="fpb")
        await _case(
            db,
            run,
            "test_a",
            "FAILED",
            fingerprint="fpa",
            error="AssertionError: still broken",
            category="PRODUCT_BUG",
            source="human",
        )
        b = await _case(
            db, run, "test_b", "FAILED", fingerprint="fpb", error="TimeoutError"
        )
        await _case(db, run, "test_c", "PASSED", suite="Payments")
        await _case(db, run, "test_e", "PASSED", suite="Payments")
        await _case(db, run, "test_f", "PASSED", suite=None)
        await _case(
            db,
            run,
            "test_d",
            "BROKEN",
            suite="Payments",
            fingerprint="fpd",
            category="FLAKY",
            source="analysis",
        )
        await _analysis(
            db, b, "Checkout page renders slowly", category="INFRASTRUCTURE"
        )
        await db.commit()
        release_gate(
            {
                "verdict": "NO_GO",
                "blocking_reasons": ["Checkout::fpb is FAILED"],
                "scorecard": {},
            }
        )
        return SimpleNamespace(pid=pid, rel=rel, run=run, prev=prev, older=older)

    async def test_the_whole_report_is_gathered(self, db, seeded, gate, stored_summary):
        gate(_decision(allowed=True))

        report, decision = await rr.build_run_report(
            db, str(seeded.run), base_url=BASE + "/"
        )

        assert decision.allowed is True
        assert report["run"]["build_number"] == "142"
        assert report["counts"] == {
            "total": 6,
            "passed": 3,
            "failed": 2,
            "broken": 1,
            "skipped": 0,
            "pass_rate": 50.0,
        }
        assert (
            report["links"]["run"] == f"{BASE}/runs/{seeded.run}"
        )  # trailing slash dropped
        assert report["previous"] == {
            "build_number": "141",
            "pass_rate": 50.0,
            "failed": 1,
            "link": f"{BASE}/runs/{seeded.prev}",
        }
        suites = {
            s["name"]: (s["total"], s["failed"], s["broken"]) for s in report["suites"]
        }
        assert suites == {
            "Checkout": (2, 2, 0),
            "Payments": (3, 0, 1),
            "(no suite)": (1, 0, 0),
        }
        assert [s["name"] for s in report["suites"]][-1] == "(no suite)"
        assert report["suite_total"] == 3
        assert report["failing_total"] == 3 and report["new_failures"] == 2
        by = _by_name(report["failures"])
        assert by["test_a"]["is_new"] is False and by["test_b"]["is_new"] is True
        assert by["test_b"]["ai_root_cause"] == "Checkout page renders slowly"
        assert report["categories"] == {"PRODUCT_BUG": 1, "FLAKY": 1, "UNKNOWN": 1}
        assert report["ai_summary"] == {"headline": "Checkout totals regressed"}
        assert report["release"]["verdict"] == "NO_GO"
        assert report["release"]["blocking_reasons"] == ["test_b (Checkout) is FAILED"]

    async def test_a_withheld_review_strips_ai_labels_from_failures_and_categories(
        self, db, seeded, gate, stored_summary
    ):
        gate(_decision(allowed=False, state="pending_review"))

        report, _ = await rr.build_run_report(db, seeded.run, base_url=BASE)

        assert report["ai_allowed"] is False
        assert report["categories"] == {"PRODUCT_BUG": 1, "UNKNOWN": 2}
        by = _by_name(report["failures"])
        assert "ai_root_cause" not in by["test_b"]
        assert "category" not in by["test_d"]  # an AI-assigned label is dropped
        assert by["test_a"]["category"] == "PRODUCT_BUG"  # a person's label stays

    async def test_without_the_ai_section_the_ai_labels_are_still_stripped(
        self, db, seeded, gate
    ):
        gate_mock = gate(_decision(allowed=True))

        report, decision = await rr.build_run_report(
            db, seeded.run, base_url=BASE, sections={"failures"}
        )

        gate_mock.assert_not_awaited()
        assert decision is None
        assert report["categories"] == {"PRODUCT_BUG": 1, "UNKNOWN": 2}
        assert (
            "previous" not in report
            and "suites" not in report
            and "release" not in report
        )
        assert report["project"] == {
            "id": str(seeded.pid)
        }  # project section not selected
        # No previous build was read, so nothing can be called new.
        assert report["new_failures"] == 0
        assert {f["is_new"] for f in report["failures"]} == {None}

    async def test_the_previous_build_falls_back_to_any_branch(self, db, gate):
        pid = await _project(db)
        other = await _run(
            db, pid, "feat-1", at=T0 - timedelta(hours=1), branch="feature/x"
        )
        run = await _run(db, pid, "142", branch="main")
        await db.commit()

        report, _ = await rr.build_run_report(
            db, run, base_url=BASE, sections={"trends"}
        )

        assert report["previous"]["link"] == f"{BASE}/runs/{other}"

    async def test_a_first_run_has_no_previous_build(self, db):
        pid = await _project(db)
        await _run(db, pid, "later", at=T0 + timedelta(hours=1))
        run = await _run(db, pid, "142")
        await db.commit()

        report, _ = await rr.build_run_report(
            db, run, base_url=BASE, sections={"trends"}
        )

        assert "previous" not in report

    @pytest.mark.parametrize("run_id", ["not-a-uuid", None, uuid.uuid4()])
    async def test_an_unknown_run_builds_no_report(self, db, run_id):
        assert await rr.build_run_report(db, run_id, base_url=BASE) == (None, None)


# ── Rendering branches the existing tests do not reach ───────────────────────


class TestFindingsWording:
    def test_incomplete_ingestion_is_flagged(self):
        report = {"run": {"ingestion_complete": False, "rejected_results": 0}}
        assert (
            "Ingestion is incomplete. The reported results may change."
            in rr._findings(report)
        )

    def test_a_live_go_and_a_missing_verdict_are_described(self):
        live_go = rr._findings(
            {"release": {"verdict": "GO", "live": True, "name": "R1"}}
        )
        assert live_go == [
            "The live gate for R1 found the release gate criteria were met."
        ]
        stored_go = rr._findings({"release": {"verdict": "GO", "live": False}})
        assert stored_go == [
            "The last gate evaluation for this release found the release gate criteria were met."
        ]
        assert rr._findings(
            {"release": {"verdict": "NOT_EVALUATED", "name": "R1"}}
        ) == ["R1 has no release verdict yet."]

    def test_an_unmeasured_release_says_why(self):
        lines = rr._release_lines(
            {
                "verdict": "NO_GO",
                "name": "R1",
                "measured": False,
                "insufficient_reason": "Too few runs.",
            }
        )
        assert lines[-1] == "Too few runs."
        measured = rr._release_lines(
            {
                "verdict": "NO_GO",
                "name": "R1",
                "measured": True,
                "insufficient_reason": "stale",
            }
        )
        assert "stale" not in measured

    @pytest.mark.parametrize(
        "decided_at,expected",
        [
            ("2026-12-15T10:00:00+02:00", "last evaluated 2026-12-15 08:00 UTC"),
            ("2026-12-15T10:00:00", "last evaluated 2026-12-15 10:00 UTC"),
            ("yesterday", "last evaluated yesterday"),  # unparseable: shown as stored
        ],
    )
    def test_a_stored_verdict_says_when_it_was_decided(self, decided_at, expected):
        (line,) = rr._release_lines(
            {"verdict": "NO_GO", "name": "R1", "live": False, "decided_at": decided_at}
        )
        assert line == f"Release R1 gate: NO GO ({expected})"

    @pytest.mark.parametrize(
        "render", [rr.render_run_report_text, rr.render_run_report_html]
    )
    def test_a_truncated_suite_list_says_so(self, render):
        report = {
            "suites": [
                {
                    "name": "Checkout",
                    "total": 2,
                    "passed": 0,
                    "failed": 2,
                    "broken": 0,
                    "skipped": 0,
                }
            ],
            "suite_total": 4,
        }
        assert "Showing 1 of 4 suites, ordered by failing tests." in render(report)
        report["suite_total"] = 1
        assert "Showing" not in render(report)
