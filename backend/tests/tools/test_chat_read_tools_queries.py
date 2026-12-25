"""The Ask-AI chat's read tools, run against a real (SQLite) database.

``tests/test_chat_copilot.py`` pins these readers over a fake session that
records statements: it proves the caller's project id is *bound*, not that the
query *returns* only that project's rows. Here every ``_fetch_*`` reader runs
its real SQL over the real ORM tables, with two projects holding look-alike
data (same build numbers, same test names, same fingerprints), and each test
asserts what the copilot would be told.

The property that matters most: a chat bound to project A never reads a row of
project B -- not in the text, not in the source chips (``state.refs``), not in
the suggested quarantine / Jira handoffs.

Services the readers delegate to and that are pinned elsewhere
(``run_compare_service.compare_runs``, ``analytics_service.flaky_tests``,
``memory_recall.recall_failure_history``) are replaced by recorders, so these
tests can assert which runs / project / fingerprint the reader handed them.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

pytest.importorskip("aiosqlite")
pytest.importorskip("langchain_core")

from sqlalchemy.dialects.postgresql import JSONB  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402
from sqlalchemy.schema import CreateTable  # noqa: E402

from app.models import postgres as m  # noqa: E402
from app.models.postgres import TestStatus as Status  # noqa: E402
from app.tools import chat_read_tools as crt  # noqa: E402


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type, _compiler, **_kw):  # noqa: ANN001, ANN202
    return "JSON"


NOW = datetime.now(timezone.utc).replace(microsecond=0)


def _days_ago(days: float) -> datetime:
    return NOW - timedelta(days=days)


# ── World: two projects, real tables ─────────────────────────────────────────


class World:
    """Seeding helpers over one in-memory database."""

    def __init__(self, maker):
        self.maker = maker
        self.a = uuid.uuid4()
        self.b = uuid.uuid4()

    def state(self, project=None) -> crt.ChatToolState:
        return crt.ChatToolState(
            project_id=str(project or self.a),
            token_budget_remaining=100_000,
            per_call_token_cap=50_000,
        )

    async def add(self, *rows):
        async with self.maker() as db:
            db.add_all(rows)
            await db.commit()
        return rows[0] if len(rows) == 1 else rows

    async def run(
        self,
        project,
        build,
        *,
        days_ago,
        branch="main",
        status="FAILED",
        suite=None,
        **kw,
    ):
        run = m.TestRun(
            id=uuid.uuid4(),
            project_id=project,
            build_number=build,
            branch=branch,
            status=status,
            start_time=_days_ago(days_ago) if days_ago is not None else None,
            primary_suite_name=suite,
            **kw,
        )
        await self.add(run)
        return run

    async def case(
        self, run, name, status, *, fp=None, suite="suite", error=None, days_ago=None
    ):
        case = m.TestCase(
            id=uuid.uuid4(),
            test_run_id=run.id,
            test_name=name,
            test_fingerprint=fp or f"fp-{name}",
            suite_name=suite,
            status=status,
            error_message=error,
            created_at=_days_ago(days_ago) if days_ago is not None else run.start_time,
        )
        await self.add(case)
        return case


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        for model in (
            m.Project,
            m.TestRun,
            m.TestCase,
            m.TestCaseHistory,
            m.AIAnalysis,
            m.FailureCluster,
            m.ReleaseDecision,
            m.FlakyQuarantineRequest,
        ):
            # Without the indexes: partial unique indexes lose their WHERE on
            # SQLite, and two runs with the same build number are legitimate.
            await conn.execute(CreateTable(model.__table__))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    # Every reader imports AsyncSessionLocal from app.db.postgres at call time.
    monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", maker)
    w = World(maker)
    await w.add(
        m.Project(id=w.a, name="Alpha", slug=f"alpha-{w.a.hex[:6]}"),
        m.Project(id=w.b, name="Beta", slug=f"beta-{w.b.hex[:6]}"),
    )
    yield w
    await engine.dispose()


def _ref_ids(state, kind):
    return {r["id"] for r in state.refs.values() if r["type"] == kind}


# ── list_recent_runs ─────────────────────────────────────────────────────────


async def test_recent_runs_list_only_the_callers_project(world):
    a_old = await world.run(
        world.a,
        "101",
        days_ago=3,
        branch="main-a",
        total_tests=10,
        failed_tests=1,
        pass_rate=90.0,
    )
    a_new = await world.run(
        world.a,
        "102",
        days_ago=2,
        branch="main-a",
        total_tests=12,
        failed_tests=2,
        pass_rate=83.333,
    )
    # Project B: the same build numbers, and a NEWER run than anything in A.
    await world.run(world.b, "101", days_ago=3, branch="main-b", pass_rate=10.0)
    await world.run(world.b, "103", days_ago=1, branch="main-b", pass_rate=20.0)

    state = world.state()
    text, summary = await crt._fetch_recent_runs(state, "")

    assert "main-b" not in text and "| 103 |" not in text
    body = [line for line in text.splitlines()[2:]]
    assert len(body) == 2
    # Newest first, pass rate to one decimal.
    assert body[0].startswith("| 102 | main-a | FAILED | 12 | 2 | 83.3% | ")
    assert body[1].startswith("| 101 | main-a | FAILED | 10 | 1 | 90.0% | ")
    assert summary == "listed last 2 runs — latest build 102 at 83.3% pass rate"
    assert _ref_ids(state, "test_run") == {str(a_old.id), str(a_new.id)}


async def test_recent_runs_cap_at_ten_and_show_unknowns(world):
    for i in range(12):
        await world.run(world.a, f"b{i:02d}", days_ago=20 - i)
    await world.run(world.a, "no-date", days_ago=None, branch=None, pass_rate=None)

    state = world.state()
    text, summary = await crt._fetch_recent_runs(state, "")

    rows = text.splitlines()[2:]
    assert len(rows) == 10
    # b11 is the newest dated run; b00/b01 fall off the end.
    assert rows[0].startswith("| b11 |")
    assert "| b01 |" not in text and "| b00 |" not in text
    assert summary.startswith("listed last 10 runs")
    assert len(_ref_ids(state, "test_run")) == 10


async def test_recent_runs_say_when_the_project_has_none(world):
    await world.run(world.b, "101", days_ago=1)
    state = world.state()
    text, summary = await crt._fetch_recent_runs(state, "")
    assert text == "No test runs recorded for this project yet."
    assert summary == "listed recent runs — none found"
    assert state.refs == {}


# ── list_run_failures ────────────────────────────────────────────────────────


async def test_run_failures_default_to_the_callers_latest_run(world):
    a_run = await world.run(world.a, "102", days_ago=2)
    zeta = await world.case(a_run, "test_zeta", "FAILED", error="line one\nline two")
    alpha = await world.case(a_run, "test_alpha", "BROKEN", suite=None, error="x" * 300)
    await world.case(a_run, "test_passes", "PASSED")
    await world.case(a_run, "test_skipped", "SKIPPED")
    # B has a newer run with the same build number and its own failure.
    b_run = await world.run(world.b, "102", days_ago=1)
    await world.case(b_run, "test_from_beta", "FAILED", error="beta secret")

    state = world.state()
    text, summary = await crt._fetch_run_failures(state, "")

    assert "test_from_beta" not in text and "beta secret" not in text
    lines = text.splitlines()
    assert lines[0] == "Failing tests in build 102:"
    # Name order; only FAILED and BROKEN; newlines folded; error capped at 160.
    assert lines[1] == f"- **test_alpha** (suite: ?, BROKEN) — {'x' * 160}"
    assert lines[2] == "- **test_zeta** (suite: suite, FAILED) — line one line two"
    assert len(lines) == 3
    assert summary == "listed 2 failing tests in build 102"
    assert _ref_ids(state, "test_run") == {str(a_run.id)}
    assert _ref_ids(state, "test_case") == {str(alpha.id), str(zeta.id)}


async def test_run_failures_for_a_named_build_stay_in_the_project(world):
    a_101 = await world.run(world.a, "101", days_ago=5)
    await world.case(a_101, "test_alpha_101", "FAILED")
    await world.run(world.a, "102", days_ago=4)
    b_101 = await world.run(world.b, "101", days_ago=1)
    await world.case(b_101, "test_beta_101", "FAILED")

    state = world.state()
    text, _ = await crt._fetch_run_failures(state, "101")
    assert "test_alpha_101" in text and "test_beta_101" not in text
    assert _ref_ids(state, "test_run") == {str(a_101.id)}


async def test_run_failures_do_not_find_another_projects_build(world):
    await world.run(world.a, "101", days_ago=2)
    b_run = await world.run(world.b, "777", days_ago=1)
    await world.case(b_run, "test_beta", "FAILED")

    text, summary = await crt._fetch_run_failures(world.state(), "777")
    assert text == "No run found for build '777' in this project."
    assert summary == "looked up run failures — run not found"


async def test_run_failures_of_a_green_run(world):
    run = await world.run(world.a, "build-2029", days_ago=1)
    await world.case(run, "test_ok", "PASSED")
    state = world.state()
    text, summary = await crt._fetch_run_failures(state, "")
    assert text == "Build-2029: no failed or broken tests."
    assert summary == "checked failures in build-2029 — none"
    assert state.refs == {}


async def test_run_failures_without_any_run(world):
    text, _ = await crt._fetch_run_failures(world.state(), "")
    assert text == "No run found in this project."


# ── get_failure_clusters ─────────────────────────────────────────────────────


async def _cluster(
    world, run, cluster_id, label, size, members, *, pipeline=None, created=None, **kw
):
    return await world.add(
        m.FailureCluster(
            id=uuid.uuid4(),
            test_run_id=run.id,
            cluster_id=cluster_id,
            label=label,
            size=size,
            member_test_ids=[str(x) for x in members],
            pipeline_run_id=pipeline,
            created_at=created or NOW,
            **kw,
        )
    )


async def test_clusters_of_the_callers_latest_run_name_only_its_own_tests(world):
    a_run = await world.run(world.a, "105", days_ago=2)
    login = await world.case(a_run, "test_login", "FAILED")
    cart = await world.case(a_run, "test_cart", "FAILED")
    b_run = await world.run(world.b, "105", days_ago=1)
    b_case = await world.case(b_run, "test_beta_member", "FAILED")
    await _cluster(world, b_run, "cl_b", "Beta cluster", 9, [b_case.id])

    pipeline = uuid.uuid4()
    await _cluster(
        world,
        a_run,
        "cl_001",
        "Gateway timeout",
        3,
        # A's own two cases, plus one id that belongs to B's run.
        [login.id, cart.id, b_case.id],
        pipeline=pipeline,
        representative_error="Timeout\nafter 30s",
        regression_classification="NEW_REGRESSION",
    )
    await _cluster(
        world,
        a_run,
        "cl_002",
        "Only foreign",
        5,
        [b_case.id, "not-a-uuid"],
        pipeline=pipeline,
    )

    state = world.state()
    text, summary = await crt._fetch_failure_clusters(state, "")

    assert "Beta cluster" not in text and "test_beta_member" not in text
    lines = text.splitlines()
    assert lines[0] == "Failure clusters in build 105:"
    # Biggest first.
    assert lines[1] == "- cl_002 **Only foreign** (5 tests)"
    assert lines[2] == "  members: 2 recorded, none found among this run's test cases"
    assert (
        lines[3]
        == "- cl_001 **Gateway timeout** (3 tests) [NEW_REGRESSION]: Timeout after 30s"
    )
    assert lines[4] == "  members: test_login, test_cart (+1 more)"
    assert summary == "found 2 failure clusters in build 105"
    assert _ref_ids(state, "test_case") == {str(login.id), str(cart.id)}


async def test_clusters_read_only_the_newest_snapshot(world):
    run = await world.run(world.a, "105", days_ago=1)
    await _cluster(
        world,
        run,
        "cl_old",
        "Stale snapshot",
        4,
        [],
        pipeline=uuid.uuid4(),
        created=_days_ago(1),
    )
    await _cluster(
        world,
        run,
        "cl_new",
        "Current snapshot",
        2,
        [],
        pipeline=uuid.uuid4(),
        created=NOW,
    )

    text, summary = await crt._fetch_failure_clusters(world.state(), "105")
    assert "Current snapshot" in text
    assert "Stale snapshot" not in text
    assert summary == "found 1 failure clusters in build 105"


async def test_clusters_none_and_not_found(world):
    await world.run(world.a, "105", days_ago=1)
    b_run = await world.run(world.b, "999", days_ago=1)
    await _cluster(world, b_run, "cl_b", "Beta", 1, [])

    text, summary = await crt._fetch_failure_clusters(world.state(), "105")
    assert text == "Build 105: no failure clusters recorded."
    assert summary == "checked clusters in build 105 — none"

    text, summary = await crt._fetch_failure_clusters(world.state(), "999")
    assert text == "No run found to fetch clusters for."
    assert summary == "looked up clusters — run not found"


# ── check_quarantine_status ──────────────────────────────────────────────────


def _qr(project, name, status, *, fp=None, flip=None, fails=None, updated=None):
    return m.FlakyQuarantineRequest(
        id=uuid.uuid4(),
        project_id=project,
        test_fingerprint=fp or f"fp-{name}",
        test_name=name,
        suite_name="Pay",
        status=status,
        flip_rate=flip,
        fail_count=fails,
        updated_at=updated or NOW,
    )


async def _flag_flaky(world, case, *, is_flaky=True, category=None, days_ago=0):
    return await world.add(
        m.AIAnalysis(
            id=uuid.uuid4(),
            test_case_id=case.id,
            is_flaky=is_flaky,
            failure_category=category,
            created_at=_days_ago(days_ago),
        )
    )


async def test_quarantine_status_reads_only_the_callers_records(world):
    await world.add(
        _qr(world.a, "test_payment", "QUARANTINED", flip=0.4),
        _qr(world.b, "test_payment", "DETECTED", flip=0.9, fails=7),
        _qr(world.b, "test_payment_refund", "QUARANTINED"),
    )
    state = world.state()
    text, summary = await crt._fetch_quarantine_status(state, "payment")

    assert text == "- **test_payment**: quarantine state QUARANTINED, failure rate 40%"
    assert (
        summary
        == "checked flaky/quarantine status for 'payment' — 1 record(s), 1 actively quarantined"
    )
    # B's DETECTED row is not a handoff for A.
    assert state.quarantine_candidates == {}


async def test_an_ai_flaky_flag_without_quarantine_becomes_a_handoff(world):
    a_run = await world.run(world.a, "101", days_ago=1)
    a_case = await world.case(
        a_run, "test_search", "FAILED", fp="fp-search", suite="Search"
    )
    await _flag_flaky(world, a_case)
    # B: same test name, flagged flaky too, different fingerprint.
    b_run = await world.run(world.b, "101", days_ago=1)
    b_case = await world.case(b_run, "test_search", "FAILED", fp="fp-search-beta")
    await _flag_flaky(world, b_case)
    # A DETECTED (proposed, not active) record is a handoff with its fail count.
    await world.add(_qr(world.a, "test_search_slow", "DETECTED", fp="fp-slow", fails=4))

    state = world.state()
    text, summary = await crt._fetch_quarantine_status(state, "test_search")

    assert "- **test_search_slow**: quarantine state DETECTED" in text
    assert "- **test_search**: flagged flaky by AI analysis, NOT quarantined" in text
    assert text.count("flagged flaky") == 1
    assert summary.endswith("2 record(s), 0 actively quarantined")
    assert state.quarantine_candidates == {
        "fp-search": {
            "test_fingerprint": "fp-search",
            "test_name": "test_search",
            "suite_name": "Search",
        },
        "fp-slow": {
            "test_fingerprint": "fp-slow",
            "test_name": "test_search_slow",
            "suite_name": "Pay",
            "fail_count": 4,
        },
    }
    actions = crt.build_suggested_actions(state)
    assert [a["prefill"]["test_fingerprint"] for a in actions] == [
        "fp-search",
        "fp-slow",
    ]
    assert all(a["prefill"]["project_id"] == str(world.a) for a in actions)


async def test_an_actively_quarantined_test_is_not_proposed_again(world):
    run = await world.run(world.a, "101", days_ago=1)
    case = await world.case(run, "test_upload", "FAILED", fp="fp-upload")
    await _flag_flaky(world, case)
    await world.add(_qr(world.a, "test_upload", "RECHECK_SCHEDULED", fp="fp-upload"))

    state = world.state()
    text, summary = await crt._fetch_quarantine_status(state, "upload")
    assert "NOT quarantined" not in text
    assert summary.endswith("1 actively quarantined")
    assert state.quarantine_candidates == {}


async def test_quarantine_status_needs_a_test_name(world):
    text, summary = await crt._fetch_quarantine_status(world.state(), "")
    assert text == "Provide a test name to check flaky/quarantine status."
    assert summary == "checked quarantine status — no test named"


# ── get_release_gate_verdict ─────────────────────────────────────────────────


def _decision(
    run, recommendation, *, risk=50, blockers=None, reasoning=None, created=None
):
    return m.ReleaseDecision(
        id=uuid.uuid4(),
        test_run_id=run.id,
        recommendation=recommendation,
        risk_score=risk,
        blocking_issues=blockers,
        reasoning=reasoning,
        created_at=created or NOW,
    )


async def test_release_gate_reads_the_callers_newest_verdict_and_flags_a_newer_run(
    world,
):
    a_old = await world.run(world.a, "101", days_ago=5)
    a_mid = await world.run(world.a, "102", days_ago=4)
    await world.run(world.a, "103", days_ago=3)  # latest A run, no verdict
    b_new = await world.run(world.b, "104", days_ago=1)
    await world.add(
        # Written later, but for an OLDER run: the run order decides.
        _decision(a_old, "NO_GO", created=NOW),
        _decision(
            a_mid,
            "CONDITIONAL_GO",
            risk=48,
            blockers=[f"blocker {i}" for i in range(7)],
            reasoning="r" * 500,
            created=_days_ago(4),
        ),
        _decision(b_new, "GO", risk=1, reasoning="beta reasoning"),
    )
    state = world.state()
    text, summary = await crt._fetch_release_gate(state, "")

    lines = text.splitlines()
    assert lines[0] == (
        "The latest run (build 103) has NO release-gate verdict. The newest verdict is for an older run, build 102:"
    )
    assert (
        lines[1]
        == "Release-gate verdict for build 102: **CONDITIONAL_GO** (risk score 48/100)"
    )
    assert lines[2] == "Reasoning: " + "r" * 400
    assert lines[3:] == [f"- Blocker: blocker {i}" for i in range(5)]
    assert "beta" not in text
    assert summary == "checked release gate — CONDITIONAL_GO on build 102"
    assert _ref_ids(state, "test_run") == {str(a_mid.id)}


async def test_release_gate_on_the_latest_run_has_no_caveat(world):
    run = await world.run(world.a, "103", days_ago=1)
    await world.add(_decision(run, "GO", risk=5))
    text, _ = await crt._fetch_release_gate(world.state(), "")
    assert text == "Release-gate verdict for build 103: **GO** (risk score 5/100)"


async def test_release_gate_without_a_verdict_in_the_project(world):
    await world.run(world.a, "103", days_ago=1)
    b_run = await world.run(world.b, "103", days_ago=1)
    await world.add(_decision(b_run, "NO_GO"))
    state = world.state()
    text, summary = await crt._fetch_release_gate(state, "")
    assert text.startswith("No release-gate decision recorded for this project yet.")
    assert summary == "checked release gate — no decision yet"
    assert state.refs == {}


# ── recall_failure_history ───────────────────────────────────────────────────


@pytest.fixture
def recall(monkeypatch):
    calls = []
    answer = {"value": {"has_history": False}}

    async def fake_recall(db, project_id, *, test_fingerprint, error_text, test_name):
        calls.append(
            {
                "project_id": project_id,
                "fingerprint": test_fingerprint,
                "test_name": test_name,
            }
        )
        return {"test_name": test_name, **answer["value"]}

    monkeypatch.setattr(
        "app.services.memory_recall.recall_failure_history", fake_recall
    )
    return SimpleNamespace(calls=calls, answer=answer)


async def test_failure_history_matches_the_callers_failing_test(world, recall):
    a_run = await world.run(world.a, "101", days_ago=3)
    await world.case(
        a_run,
        "test_checkout_total",
        "FAILED",
        fp="fp-alpha",
        suite="Checkout",
        days_ago=3,
    )
    # Newer, same name, failing, in B.
    b_run = await world.run(world.b, "101", days_ago=1)
    await world.case(b_run, "test_checkout_total", "FAILED", fp="fp-beta", days_ago=1)
    recall.answer["value"] = {
        "has_history": True,
        "corrections": [{"c": 1}],
        "prior_analyses": [{"a": 1}],
    }

    state = world.state()
    text, summary = await crt._fetch_failure_history(state, "checkout")

    assert recall.calls == [
        {
            "project_id": world.a,
            "fingerprint": "fp-alpha",
            "test_name": "test_checkout_total",
        }
    ]
    assert text.startswith("=== Memory recall: test_checkout_total ===")
    assert (
        summary
        == "checked failure history for 'test_checkout_total' — 1 prior correction(s), 1 prior analysis(es)"
    )
    assert state.jira_candidates == {
        "fp-alpha": {
            "fingerprint": "fp-alpha",
            "test_name": "test_checkout_total",
            "suite_name": "Checkout",
        },
    }


async def test_failure_history_with_thin_history_is_not_a_jira_handoff(world, recall):
    run = await world.run(world.a, "101", days_ago=1)
    await world.case(run, "test_one", "BROKEN", fp="fp-one")
    recall.answer["value"] = {
        "has_history": True,
        "corrections": [],
        "prior_analyses": [{"a": 1}],
    }
    state = world.state()
    _, summary = await crt._fetch_failure_history(state, "test_one")
    assert summary.endswith("0 prior correction(s), 1 prior analysis(es)")
    assert state.jira_candidates == {}

    recall.answer["value"] = {"has_history": False}
    _, summary = await crt._fetch_failure_history(state, "test_one")
    assert summary == "checked failure history for 'test_one' — no prior history"


async def test_failure_history_ignores_passing_tests_and_other_projects(world, recall):
    a_run = await world.run(world.a, "101", days_ago=1)
    await world.case(a_run, "test_green", "PASSED")
    b_run = await world.run(world.b, "101", days_ago=1)
    await world.case(b_run, "test_green", "FAILED")

    text, summary = await crt._fetch_failure_history(world.state(), "test_green")
    assert text == "No failing test matching 'test_green' found in this project."
    assert summary == "recalled history for 'test_green' — no match"
    assert recall.calls == []

    text, _ = await crt._fetch_failure_history(world.state(), "")
    assert text == "Provide a test name to recall its failure history."


# ── count_failure_kinds ──────────────────────────────────────────────────────


async def test_failure_kinds_count_the_callers_last_seven_days(world):
    a_run = await world.run(world.a, "101", days_ago=1)
    for i, (category, status, age) in enumerate(
        [
            ("PRODUCT_BUG", "FAILED", 1),
            ("PRODUCT_BUG", "FAILED", 2),
            ("INFRASTRUCTURE", "BROKEN", 3),
            (
                None,
                "BROKEN",
                1,
            ),  # unknown category on a BROKEN test reads as infrastructure
            ("PRODUCT_BUG", "FAILED", 10),  # outside the window
        ]
    ):
        case = await world.case(a_run, f"t{i}", status)
        await _flag_flaky(world, case, is_flaky=False, category=category, days_ago=age)
    b_run = await world.run(world.b, "101", days_ago=1)
    for i in range(5):
        case = await world.case(b_run, f"b{i}", "FAILED")
        await _flag_flaky(
            world, case, is_flaky=False, category="AUTOMATION_DEFECT", days_ago=1
        )

    text, summary = await crt._fetch_failure_kind_counts(world.state(), "")
    assert text.splitlines() == [
        "Failure-kind counts, last 7 days:",
        "- product: 2",
        "- infrastructure: 2",
    ]
    assert summary == "counted failure kinds (7d) — 4 total, mostly product"


async def test_failure_kinds_when_nothing_was_analyzed(world):
    b_run = await world.run(world.b, "101", days_ago=1)
    case = await world.case(b_run, "b", "FAILED")
    await _flag_flaky(world, case, is_flaky=False, category="PRODUCT_BUG")
    text, summary = await crt._fetch_failure_kind_counts(world.state(), "")
    assert text == "No analyzed failures in the last 7 days."
    assert summary == "counted failure kinds (7d) — none"


# ── get_test_history / _resolve_test ─────────────────────────────────────────


async def _history(
    world,
    project,
    name,
    statuses,
    *,
    fp,
    first_build=100,
    start_day=30,
    step=1.0,
    error="Boom|x\ny",
):
    """One run per status, oldest first; also writes test_case_history rows."""
    runs = []
    for i, status in enumerate(statuses):
        run = await world.run(
            project, str(first_build + i), days_ago=start_day - i * step
        )
        case = await world.case(
            run,
            name,
            status,
            fp=fp,
            error=error if status in ("FAILED", "BROKEN") else None,
        )
        await world.add(
            m.TestCaseHistory(
                id=uuid.uuid4(),
                test_case_id=case.id,
                test_run_id=run.id,
                test_fingerprint=fp,
                status=status,
                created_at=run.start_time,
            )
        )
        runs.append(run)
    return runs


async def test_test_history_reads_only_the_callers_runs(world):
    # A: 3 passes then 2 failures (a regression). B: same name AND fingerprint,
    # interleaved in time, always passing -- merged in, the streak would break.
    a_runs = await _history(
        world,
        world.a,
        "test_refund",
        ["PASSED"] * 3 + ["FAILED"] * 2,
        fp="fp-refund",
        start_day=10,
    )
    await _history(
        world,
        world.b,
        "test_refund",
        ["PASSED"] * 6,
        fp="fp-refund",
        first_build=500,
        start_day=10.5,
    )

    state = world.state()
    text, summary = await crt._fetch_test_history(state, "test_refund")

    assert "| 5" not in text  # no B build (500..505)
    assert "History of **test_refund** (suite: suite) in the 5 most recent runs" in text
    assert "| 104 |" in text and "| FAILED | Boom/x y |" in text
    assert "failing in the last 2 run(s) in a row (103, 104)" in text
    assert (
        "The first failure of this streak was build 103; it last passed in build 102."
        in text
    )
    assert (
        "In these 5 runs: 3 passed, 2 failed or broken, 0 other; 1 change(s) between pass and fail."
        in text
    )
    assert (
        "Pattern: a REGRESSION — it has failed every run since build 103 after passing the 3 runs before it."
        in text
    )
    # The 30-day window counts A's history rows only.
    assert "Last 30 days: 5 runs, 2 failed (40.0%)." in text
    assert (
        summary
        == "checked the history of 'test_refund' — failed, 2 of 5 recent runs failed"
    )
    assert _ref_ids(state, "test_run") == {str(r.id) for r in a_runs}
    assert len(_ref_ids(state, "test_case")) == 1


async def test_test_history_of_a_passing_test_and_an_old_one(world):
    await _history(
        world,
        world.a,
        "test_ok",
        ["FAILED", "PASSED", "PASSED"],
        fp="fp-ok",
        start_day=60,
        step=1,
    )
    text, summary = await crt._fetch_test_history(world.state(), "test_ok")
    assert (
        "Currently PASSED: passing in the last 2 run(s) in a row; it last failed in build 100."
        in text
    )
    assert "Pattern: one failure in these runs; otherwise passing." in text
    assert "No runs of this test in the last 30 days." in text
    assert summary.endswith("passed, 1 of 3 recent runs failed")


async def test_test_history_of_a_test_that_never_passed_or_never_failed(world):
    await _history(world, world.a, "test_red", ["BROKEN", "FAILED"], fp="fp-red")
    text, _ = await crt._fetch_test_history(world.state(), "test_red")
    assert "; it has not passed in any of these runs." in text
    assert (
        "Pattern: failing in every run shown; there is no passing run to compare with."
        in text
    )

    await _history(
        world,
        world.a,
        "test_green",
        ["PASSED", "PASSED"],
        fp="fp-green",
        first_build=200,
    )
    text, _ = await crt._fetch_test_history(world.state(), "test_green")
    assert "; no failure in any of these runs." in text
    assert "Pattern: stable — no failure in these runs." in text

    await _history(
        world,
        world.a,
        "test_skip",
        ["PASSED", "SKIPPED"],
        fp="fp-skip",
        first_build=300,
    )
    text, summary = await crt._fetch_test_history(world.state(), "test_skip")
    assert "Currently SKIPPED." in text
    assert "0 failed or broken, 1 other" in text
    assert "skipped, 0 of 2 recent runs failed" in summary


async def test_an_exact_name_wins_over_partial_matches(world):
    await _history(world, world.a, "test_login", ["PASSED"], fp="fp-login")
    await _history(
        world,
        world.a,
        "test_login_slow",
        ["FAILED"],
        fp="fp-login-slow",
        first_build=200,
    )
    text, _ = await crt._fetch_test_history(world.state(), "test_login")
    assert text.startswith("History of **test_login** (suite: suite)")


async def test_a_unique_partial_name_resolves_and_candidates_stay_in_the_project(world):
    await _history(world, world.a, "test_login_ok", ["PASSED"], fp="fp-ok")
    # B's look-alike must not make A's lookup ambiguous.
    await _history(
        world, world.b, "test_login_bad", ["FAILED"], fp="fp-bad", first_build=500
    )
    text, _ = await crt._fetch_test_history(world.state(), "login")
    assert text.startswith("History of **test_login_ok**")

    await _history(
        world, world.a, "test_login_retry", ["PASSED"], fp="fp-retry", first_build=200
    )
    text, summary = await crt._fetch_test_history(world.state(), "login")
    assert text.startswith("Several tests match 'login': ")
    assert "test_login_ok" in text and "test_login_retry" in text
    assert "test_login_bad" not in text
    assert summary == "looked up history for 'login' — 2 candidates"


async def test_like_wildcards_in_a_test_name_are_literal(world):
    await _history(world, world.a, "price_total", ["PASSED"], fp="fp-a")
    await _history(
        world, world.a, "priceXtotal", ["FAILED"], fp="fp-b", first_build=200
    )
    await _history(
        world, world.a, "discount 100% off", ["FAILED"], fp="fp-c", first_build=300
    )
    # "_" would match the X too if it were a wildcard -> two candidates.
    text, _ = await crt._fetch_test_history(world.state(), "e_t")
    assert text.startswith("History of **price_total**")
    # "%" would match every test.
    text, _ = await crt._fetch_test_history(world.state(), "0% o")
    assert text.startswith("History of **discount 100% off**")


async def test_test_history_with_no_match_no_name_or_no_project(world):
    await _history(world, world.b, "test_beta_only", ["FAILED"], fp="fp-b")
    text, summary = await crt._fetch_test_history(world.state(), "test_beta_only")
    assert text == "No test matching 'test_beta_only' has run in this project."
    assert summary == "looked up history for 'test_beta_only' — no match"

    text, summary = await crt._fetch_test_history(world.state(), "")
    assert text == "Provide a test name to look up its history."

    bad = crt.ChatToolState(
        project_id="not-a-uuid", token_budget_remaining=1000, per_call_token_cap=1000
    )
    text, summary = await crt._fetch_test_history(bad, "x")
    assert "no project context" in text
    assert summary == "looked up test history — no project"


async def test_test_history_shows_at_most_twenty_runs(world):
    await _history(
        world, world.a, "test_many", ["PASSED"] * 25, fp="fp-many", start_day=25
    )
    text, _ = await crt._fetch_test_history(world.state(), "test_many")
    assert "in the 20 most recent runs" in text
    assert "| 124 |" in text and "| 104 |" not in text


# ── compare_builds ───────────────────────────────────────────────────────────


@pytest.fixture
def compare(monkeypatch):
    calls = []
    doc = {
        "value": {
            "left": {
                "pass_rate": 90.0,
                "failed_tests": 1,
                "broken_tests": 0,
                "total_tests": 10,
            },
            "right": {
                "pass_rate": None,
                "failed_tests": 2,
                "broken_tests": 1,
                "total_tests": 10,
            },
            "new_failures": 1,
            "fixed": 0,
            "test_deltas": [],
        }
    }

    async def fake_compare(db, left_id, right_id):
        calls.append((left_id, right_id))
        return doc["value"]

    monkeypatch.setattr("app.services.run_compare_service.compare_runs", fake_compare)
    return SimpleNamespace(calls=calls, doc=doc)


async def test_two_named_builds_resolve_in_the_callers_project_older_first(
    world, compare
):
    a_101 = await world.run(world.a, "101", days_ago=5)
    a_102 = await world.run(world.a, "102", days_ago=4)
    # B has the same two build numbers, newer.
    await world.run(world.b, "101", days_ago=2)
    await world.run(world.b, "102", days_ago=1)

    state = world.state()
    text, summary = await crt._fetch_build_comparison(state, "102 vs 101")

    assert compare.calls == [(a_101.id, a_102.id)]
    assert text.splitlines()[:3] == [
        "Build 101 → build 102:",
        "- Pass rate 90.0% → n/a; failed 1 → 2; broken 0 → 1; tests 10 → 10.",
        "- 1 new failure(s), 0 fixed, 0 still failing, 0 new test(s), 0 removed.",
    ]
    assert summary == "compared build 101 with build 102 — 1 new failure(s), 0 fixed"
    assert _ref_ids(state, "test_run") == {str(a_101.id), str(a_102.id)}


async def test_a_build_only_another_project_has_is_not_found(world, compare):
    await world.run(world.a, "101", days_ago=5)
    await world.run(world.b, "202", days_ago=1)

    text, summary = await crt._fetch_build_comparison(world.state(), "101 vs 202")
    assert text == "No run with build '202' in this project."
    assert summary == "compared builds — build not found"

    text, _ = await crt._fetch_build_comparison(world.state(), "202")
    assert text == "No run with build '202' in this project."
    assert compare.calls == []


async def test_one_build_is_compared_with_its_previous_run_in_the_project_and_suite(
    world, compare
):
    a_prev_same_suite = await world.run(world.a, "101", days_ago=6, suite="api")
    await world.run(world.a, "102", days_ago=5, suite="ui")  # nearer, other suite
    a_target = await world.run(world.a, "103", days_ago=3, suite="api")
    await world.run(
        world.b, "999", days_ago=4, suite="api"
    )  # nearer still, other project

    text, _ = await crt._fetch_build_comparison(world.state(), "103")
    assert compare.calls == [(a_prev_same_suite.id, a_target.id)]
    assert text.startswith("Build 101 → build 103 (suite api):")


async def test_the_previous_run_falls_back_to_any_suite_in_the_project(world, compare):
    a_prev = await world.run(world.a, "102", days_ago=5, suite="ui")
    a_latest = await world.run(world.a, "103", days_ago=3, suite="api")
    await world.run(world.b, "999", days_ago=4, suite="api")

    await crt._fetch_build_comparison(world.state(), "")
    assert compare.calls == [(a_prev.id, a_latest.id)]


async def test_comparison_without_runs_or_an_earlier_run(world, compare):
    text, summary = await crt._fetch_build_comparison(world.state(), "")
    assert text == "No test runs recorded for this project yet."
    assert summary == "compared builds — no runs"

    await world.run(world.b, "100", days_ago=9)
    await world.run(world.a, "build-1", days_ago=1)
    text, summary = await crt._fetch_build_comparison(world.state(), "")
    assert text == "Build-1 has no earlier run in this project to compare with."
    assert summary == "compared builds — nothing before build-1"
    assert compare.calls == []


async def test_comparison_lists_named_deltas_and_caps_them(world, compare):
    await world.run(world.a, "101", days_ago=5)
    await world.run(world.a, "102", days_ago=4)
    deltas = [
        {
            "classification": "new_failure",
            "test_name": f"t{i:02d}",
            "suite_name": "s",
            "left_status": "PASSED",
            "right_status": "FAILED",
        }
        for i in range(17)
    ] + [
        {
            "classification": "fixed",
            "test_name": None,
            "suite_name": None,
            "left_status": None,
            "right_status": "PASSED",
        },
        {
            "classification": "still_failing",
            "test_name": "t_still",
            "suite_name": "s",
            "left_status": "FAILED",
            "right_status": "FAILED",
        },
    ]
    compare.doc["value"] = {
        "left": {},
        "right": {},
        "new_failures": 17,
        "fixed": 1,
        "still_failing": 1,
        "test_deltas": deltas,
    }

    text, _ = await crt._fetch_build_comparison(world.state(), "101 102")
    lines = text.splitlines()
    assert lines[1] == "- Pass rate n/a → n/a; failed ? → ?; broken ? → ?; tests ? → ?."
    assert "New failures (17):" in lines
    assert "- **t14** (suite: s, PASSED → FAILED)" in lines
    assert "- **t15** (suite: s, PASSED → FAILED)" not in lines
    assert "- … and 2 more" in lines
    assert (
        "Fixed (1):" in lines and "- **(unnamed)** (suite: ?, absent → PASSED)" in lines
    )
    assert "Still failing (1):" in lines


# ── list_flaky_tests ─────────────────────────────────────────────────────────


@pytest.fixture
def flaky(monkeypatch):
    calls = []
    data = {"value": {"total": 0, "items": []}}

    async def fake_flaky(db, project_id, days, limit):
        calls.append((project_id, days, limit))
        return data["value"]

    monkeypatch.setattr("app.services.analytics_service.flaky_tests", fake_flaky)
    return SimpleNamespace(calls=calls, data=data)


def _flaky_item(fp, name):
    return {
        "test_fingerprint": fp,
        "test_name": name,
        "suite_name": None,
        "total_runs": 10,
        "fail_count": 3,
        "pass_count": 7,
        "failure_rate_pct": 30.0,
    }


async def test_flaky_list_shows_the_callers_latest_quarantine_state(world, flaky):
    flaky.data["value"] = {
        "total": 4,
        "items": [_flaky_item("fp-1", "test_one"), _flaky_item("fp-2", "test_two")],
    }
    await world.add(
        _qr(world.a, "test_one", "QUARANTINED", fp="fp-1", updated=_days_ago(3)),
        _qr(world.a, "test_one", "RELEASED", fp="fp-1", updated=_days_ago(1)),
        # Only B quarantined fp-2.
        _qr(world.b, "test_two", "QUARANTINED", fp="fp-2"),
    )
    text, summary = await crt._fetch_flaky_tests(world.state(), "")

    assert flaky.calls == [(str(world.a), 30, 15)]
    assert "(2 shown of 4)" in text
    assert "| test_one | ? | 10 | 3 | 7 | 30.0% | auto | RELEASED |" in text
    assert "| test_two | ? | 10 | 3 | 7 | 30.0% | auto | none |" in text
    assert "0 of the tests shown are actively quarantined." in text
    assert summary == "listed flaky tests (30d) — 4 found, 0 quarantined"


async def test_flaky_list_when_there_are_none(world, flaky):
    text, summary = await crt._fetch_flaky_tests(world.state(), "")
    assert text.startswith("No flaky tests in the last 30 days")
    assert summary == "listed flaky tests (30d) — none"


# ── The public tools, through the context and the guard rails ────────────────


async def test_the_tools_answer_for_the_bound_project_and_trace_each_call(
    world, recall, compare, flaky
):
    a_run = await world.run(world.a, "101", days_ago=2, branch="alpha-branch")
    await world.case(a_run, "test_alpha", "FAILED", fp="fp-alpha")
    await world.run(world.b, "101", days_ago=1, branch="beta-branch")

    token = crt.set_chat_tool_context(
        project_id=str(world.a), total_token_budget=100_000
    )
    try:
        out = await crt.list_recent_runs.ainvoke({"query": ""})
        assert "alpha-branch" in out and "beta-branch" not in out
        out = await crt.list_run_failures.ainvoke({"build_number": "101"})
        assert "test_alpha" in out
        for tool_obj, arg in (
            (crt.get_failure_clusters, {"build_number": ""}),
            (crt.check_quarantine_status, {"test_name": "test_alpha"}),
            (crt.get_release_gate_verdict, {"query": ""}),
            (crt.recall_failure_history, {"test_name": "test_alpha"}),
            (crt.count_failure_kinds, {"query": ""}),
            (crt.get_test_history, {"test_name": "test_alpha"}),
            (crt.compare_builds, {"builds": ""}),
            (crt.list_flaky_tests, {"query": ""}),
        ):
            out = await tool_obj.ainvoke(arg)
            assert isinstance(out, str) and "unavailable" not in out, (
                tool_obj.name,
                out,
            )
        state = crt.get_chat_tool_state()
        assert [t["tool"] for t in state.trace] == [
            "list_recent_runs",
            "list_run_failures",
            "get_failure_clusters",
            "check_quarantine_status",
            "get_release_gate_verdict",
            "recall_failure_history",
            "count_failure_kinds",
            "get_test_history",
            "compare_builds",
            "list_flaky_tests",
        ]
        assert (
            state.trace[0]["summary"]
            == "listed last 1 runs — latest build 101 at n/a pass rate"
        )
        assert recall.calls[0]["project_id"] == world.a
        assert flaky.calls == [(str(world.a), 30, 15)]
    finally:
        crt.reset_chat_tool_context(token)
    assert crt.get_chat_tool_state() is None


async def test_an_exhausted_budget_stops_before_the_database(world, monkeypatch):
    token = crt.set_chat_tool_context(project_id=str(world.a), total_token_budget=600)
    try:
        crt.get_chat_tool_state().token_budget_remaining = 0

        def no_db():
            raise AssertionError("the database was read with no budget left")

        monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", no_db)
        out = await crt.list_recent_runs.ainvoke({"query": ""})
        assert "budget exhausted" in out.lower()
        assert crt.get_chat_tool_state().trace == []
    finally:
        crt.reset_chat_tool_context(token)


async def test_a_database_error_is_an_answer_not_an_exception(world, monkeypatch):
    def broken():
        raise RuntimeError("connection refused to db.internal")

    monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", broken)
    token = crt.set_chat_tool_context(project_id=str(world.a))
    try:
        out = await crt.get_release_gate_verdict.ainvoke({"query": ""})
        assert out.startswith("get_release_gate_verdict unavailable: ")
        assert crt.get_chat_tool_state().trace == []
    finally:
        crt.reset_chat_tool_context(token)


def test_the_context_budget_defaults(monkeypatch):
    monkeypatch.setattr(crt.settings, "LLM_MAX_TOKENS", 4000)
    monkeypatch.setattr(crt.settings, "PROMPT_OVERHEAD_TOKENS", 1000)
    assert crt.default_total_token_budget() == 1500
    token = crt.set_chat_tool_context(project_id="p")
    try:
        state = crt.get_chat_tool_state()
        assert (state.token_budget_remaining, state.per_call_token_cap) == (1500, 375)
    finally:
        crt.reset_chat_tool_context(token)
    # Never below the floors.
    monkeypatch.setattr(crt.settings, "LLM_MAX_TOKENS", 1000)
    assert crt.default_total_token_budget() == 512
    token = crt.set_chat_tool_context(project_id="p", total_token_budget=600)
    try:
        assert crt.get_chat_tool_state().per_call_token_cap == 256
    finally:
        crt.reset_chat_tool_context(token)


# ── Pure helpers ─────────────────────────────────────────────────────────────


def _rows(n):
    return [SimpleNamespace(build_number=str(200 - i)) for i in range(n)]


@pytest.mark.parametrize(
    "outcomes, streak, flips, expected",
    [
        (
            ["fail", "fail", "pass", "pass"],
            2,
            1,
            "a REGRESSION — it has failed every run since build 199 after passing the 2 runs before it.",
        ),
        (
            ["fail", "fail", "fail"],
            3,
            0,
            "failing in every run shown; there is no passing run to compare with.",
        ),
        (
            ["fail", "fail", "pass", "fail", "pass", "fail"],
            2,
            4,
            "INTERMITTENT — 4 changes between pass and fail in 6 runs, which is what flakiness looks like.",
        ),
        (
            ["fail", "pass", "pass"],
            1,
            1,
            "failed only in the latest run so far; too early to tell a regression from a one-off.",
        ),
        (
            ["pass", "fail", "pass"],
            1,
            2,
            "one failure in these runs; otherwise passing.",
        ),
        (["pass", "other", "pass"], 1, 0, "stable — no failure in these runs."),
        (
            ["pass", "fail", "fail", "pass"],
            1,
            2,
            "mixed; no clear regression or flakiness pattern in these runs.",
        ),
        # Two failures, then a non-pass before the passes: not a regression.
        (
            ["fail", "fail", "other", "pass"],
            2,
            1,
            "mixed; no clear regression or flakiness pattern in these runs.",
        ),
        ([], 1, 0, "stable — no failure in these runs."),
    ],
)
def test_history_pattern(outcomes, streak, flips, expected):
    assert (
        crt._history_pattern(_rows(len(outcomes)), outcomes, streak, flips) == expected
    )


@pytest.mark.parametrize(
    "text, pattern",
    [
        ("plain", "%plain%"),
        ("100%", "%100\\%%"),
        ("a_b", "%a\\_b%"),
        ("c:\\tmp", "%c:\\\\tmp%"),
    ],
)
def test_like_escapes_wildcards(text, pattern):
    assert crt._like(text) == pattern


def test_status_and_outcome_words():
    assert crt._status_word(Status.BROKEN) == "BROKEN"
    assert crt._status_word("passed") == "PASSED"
    assert crt._status_word(None) == "UNKNOWN"
    assert [
        crt._outcome(s) for s in ("FAILED", "BROKEN", "PASSED", "SKIPPED", "UNKNOWN")
    ] == [
        "fail",
        "fail",
        "pass",
        "other",
        "other",
    ]


def test_build_and_rate_labels():
    assert crt._b(105) == "build 105"
    assert crt._b("build-2029") == "build-2029"
    assert crt._b("Build-7", cap=True) == "Build-7"
    assert crt._b("105", cap=True) == "Build 105"
    assert crt._rate(83.333) == "83.3%"
    assert crt._rate(0) == "0.0%"
    assert crt._rate(None) == "n/a"


@pytest.mark.parametrize(
    "text, tokens",
    [
        ("104, 105", ["104", "105"]),
        ("runs 104; 105", ["104", "105"]),
        ("104 versus 105", ["104", "105"]),
        ("104 -> 105", ["104", "105"]),
        ("from 104 to 105", ["104", "105"]),
        ("between build_7 and build.8", ["build_7", "build.8"]),
        (None, []),
    ],
)
def test_build_tokens_more_shapes(text, tokens):
    assert crt._build_tokens(text) == tokens


@pytest.mark.parametrize(
    "name, args, label",
    [
        (
            "check_quarantine_status",
            {"test_name": "  test_pay  "},
            "Checking quarantine status of test_pay…",
        ),
        (
            "check_quarantine_status",
            {"test_name": "   "},
            "Checking quarantine status…",
        ),
        ("get_test_history", "test_x", "Checking the history of test_x…"),
        (
            "get_test_history",
            {"limit": 5, "test_name": "t"},
            "Checking the history of t…",
        ),
        ("get_test_history", None, "Checking a test's history…"),
        (
            "get_failure_clusters",
            {"build_number": "7"},
            "Grouping the failures in build 7…",
        ),
        (
            "recall_failure_history",
            {"test_name": "y" * 80},
            f"Recalling what is known about {'y' * 60}…",
        ),
        ("list_flaky_tests", {"query": "anything"}, "Listing flaky tests…"),
        ("compare_builds", {"builds": "vs"}, "Comparing builds vs…"),
    ],
)
def test_more_status_labels(name, args, label):
    assert crt.tool_status_label(name, args) == label


def test_suggested_actions_omit_a_missing_fail_count():
    state = crt.ChatToolState(
        project_id="p", token_budget_remaining=1, per_call_token_cap=1
    )
    state.quarantine_candidates["fp"] = {
        "test_fingerprint": "fp",
        "test_name": "t",
        "suite_name": None,
        "fail_count": 0,
    }
    (action,) = crt.build_suggested_actions(state)
    assert "fail_count" not in action["prefill"]


def test_add_ref_keeps_the_first_sighting_and_skips_missing_ids():
    state = crt.ChatToolState(
        project_id="p", token_budget_remaining=1, per_call_token_cap=1
    )
    state.add_ref({"type": "test_run", "id": "r1", "build": "1"})
    state.add_ref({"type": "test_run", "id": "r1", "build": "changed"})
    state.add_ref({"type": "test_case", "id": "r1"})
    state.add_ref({"type": "test_run", "id": None})
    state.add_ref({"type": "test_run"})
    assert state.refs == {
        "test_run:r1": {"type": "test_run", "id": "r1", "build": "1"},
        "test_case:r1": {"type": "test_case", "id": "r1"},
    }
