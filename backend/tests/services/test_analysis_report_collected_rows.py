"""The rows behind the downloadable analysis report (``collect_analysis_report_data``).

The report is mailed to people who cannot open the product, so a row of another project or another week in it is
a leak or a wrong number nobody can check. The window is seven days: from ``START`` (included) to ``NOW``
(not included).
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update

from app.models.postgres import FailureCluster, FlakyQuarantineRequest, ReleaseDecision
from app.models.postgres import TestCase as CaseRow
from app.services import analysis_report_service as report
from tests.integration_world_fakes import T0, add_project, add_run, open_world

START = T0
NOW = T0 + timedelta(days=7)
WEEK = 7 * 24 * 60  # minutes


@pytest.fixture
async def world(monkeypatch):
    """Two projects. The three numbers PostgreSQL computes elsewhere are given; the rest is read from the rows."""
    top = AsyncMock(return_value={"items": []})
    monkeypatch.setattr("app.services.analytics_service.top_failing_tests", top)
    monkeypatch.setattr("app.services.analytics_service.failure_categories",
                        AsyncMock(return_value={"by_kind": [{"kind": "product", "count": 2}]}))
    monkeypatch.setattr("app.services.digest_content_service.compute_digest_deltas",
                        AsyncMock(return_value={"new_failures": 1, "newly_flaky": 4, "quarantine_debt": None}))
    monkeypatch.setattr("app.services.metrics_service._count_flaky_tests", AsyncMock(return_value=6))
    gate = AsyncMock(side_effect=lambda _db, verdict, **_about: {**verdict, "gated": True})
    monkeypatch.setattr("app.services.report_distribution_policy.gate_release_verdict", gate)
    async with open_world() as maker:
        ours, theirs = await add_project(maker, "Ours"), await add_project(maker, "Theirs")
        yield SimpleNamespace(maker=maker, ours=ours, theirs=theirs, top=top, gate=gate)


async def collect(world, **caps) -> dict:
    async with world.maker() as db:
        return await report.collect_analysis_report_data(
            db, world.ours, "7d", now=NOW, caps={**report.DEFAULT_CAPS, **caps})


async def section(world, name, **caps) -> dict:
    found = (await collect(world, **caps))["sections"][name]
    assert found["ok"], found["reason"]
    return found["data"]


async def set_cases(world, run, **by_test) -> None:
    async with world.maker() as db:
        for fingerprint, values in by_test.items():
            await db.execute(update(CaseRow).where(
                CaseRow.test_run_id == run, CaseRow.test_fingerprint == fingerprint).values(**values))
        await db.commit()


async def add(world, *rows) -> None:
    async with world.maker() as db:
        db.add_all(rows)
        await db.commit()


async def test_the_runs_table_holds_this_projects_runs_of_the_week_newest_first(world):
    first = await add_run(world.maker, world.ours, {"a": ("PASSED", None)}, minutes=0, branch="main")
    last = await add_run(world.maker, world.ours, {"a": ("FAILED", "x")}, minutes=WEEK - 1)
    for project, minutes in ((world.ours, -1), (world.ours, WEEK), (world.theirs, 5)):
        await add_run(world.maker, project, {"a": ("PASSED", None)}, minutes=minutes)

    runs = await section(world, "runs")

    assert ([row["id"] for row in runs["items"]], runs["total"]) == ([str(last), str(first)], 2)
    assert (runs["items"][1]["branch"], runs["items"][1]["pass_rate"]) == ("main", 100.0)
    shortened = await section(world, "runs", runs=1)
    assert ([row["id"] for row in shortened["items"]], shortened["total"]) == ([str(last)], 2)


@pytest.mark.parametrize(("ms", "shown"), [(999, "999ms"), (1_000, "1.0s"), (59_900, "59.9s"), (60_000, "1.0m"), pytest.param(
    None, "\u2014", marks=pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
        "product bug: _fmt_duration (analysis_report_service.py:1088) turns an unknown duration into 0ms, so a run that is still "
        "going reads as one that took no time; branch, pull request and pass rate show a dash")))])
async def test_the_runs_table_shows_how_long_each_run_took(world, ms, shown):
    await add_run(world.maker, world.ours, {"a": ("PASSED", None)}, minutes=5, duration_ms=ms)
    page = report.render_analysis_report_html(await collect(world))
    assert f"<td>{shown}</td></tr>" in page


async def test_each_top_failure_shows_the_first_line_of_its_own_error(world):
    world.top.return_value = {"items": [{"test_fingerprint": fp, "test_name": fp} for fp in "abcd"]}
    run = await add_run(world.maker, world.ours, {
        "a": ("FAILED", "\n  Expected 3, got 2\n  at Cart.java:7"), "b": ("BROKEN", "Timed out"),
        "c": ("FAILED", "  \n "), "d": ("PASSED", "a warning"),
    }, minutes=5)
    await add_run(world.maker, world.ours, {"d": ("FAILED", "last month")}, minutes=-5)
    await add_run(world.maker, world.ours, {"d": ("FAILED", "next week")}, minutes=WEEK)
    await add_run(world.maker, world.theirs, {"d": ("FAILED", "another project's data")}, minutes=6)
    await add(world, FailureCluster(test_run_id=run, cluster_id="c1", label="Cart totals", size=3))

    data = await collect(world)

    rows = data["sections"]["failures"]["data"]["top_failing"]
    assert [row["error_first_line"] for row in rows] == ["Expected 3, got 2", "Timed out", None, None]
    page = report.render_analysis_report_html(data)
    assert "Expected 3, got 2" in page and "Cart.java" not in page
    assert "Cart totals" in page


async def test_the_failure_clusters_are_the_current_ones_of_the_week_biggest_first(world):
    run = await add_run(world.maker, world.ours, {"a": ("FAILED", "x")}, minutes=5)
    old = await add_run(world.maker, world.ours, {"a": ("FAILED", "x")}, minutes=-5)
    foreign = await add_run(world.maker, world.theirs, {"a": ("FAILED", "x")}, minutes=5)
    earlier, latest = uuid.uuid4(), uuid.uuid4()

    def cluster(where, label, size, pipeline=latest, minutes=1, kind=None):
        return FailureCluster(test_run_id=where, cluster_id=label, label=label, size=size, pipeline_run_id=pipeline,
                              regression_classification=kind, created_at=T0 + timedelta(minutes=minutes))

    await add(world, cluster(run, "small", 2, kind="regression"), cluster(run, "big", 9), cluster(run, "tiny", 1),
              cluster(run, "from an earlier analysis", 50, earlier, 0), cluster(old, "last week", 60),
              cluster(foreign, "theirs", 70))

    assert (await section(world, "failures"))["clusters"] == [
        {"label": "big", "size": 9, "classification": "unclassified"},
        {"label": "small", "size": 2, "classification": "regression"},
        {"label": "tiny", "size": 1, "classification": "unclassified"},
    ]
    page = report.render_analysis_report_html(await collect(world, clusters=1))
    assert "+1 more" in page, "a cut list must say it was cut"
    assert "tiny" not in page


async def test_the_slowest_tests_are_the_weeks_and_a_test_without_a_time_is_left_out(world):
    run = await add_run(world.maker, world.ours, {n: ("PASSED", None) for n in ("quick", "slow", "untimed")}, minutes=5)
    await set_cases(world, run, quick={"duration_ms": 10}, slow={"duration_ms": 9000, "suite_name": "checkout"})
    for project, minutes in ((world.ours, -5), (world.ours, WEEK), (world.theirs, 5)):
        other = await add_run(world.maker, project, {"other": ("PASSED", None)}, minutes=minutes)
        await set_cases(world, other, other={"duration_ms": 99_000})

    assert (await section(world, "slowest"))["items"] == [
        {"test_name": "test_slow", "suite_name": "checkout", "duration_ms": 9000, "status": "PASSED"},
        {"test_name": "test_quick", "suite_name": None, "duration_ms": 10, "status": "PASSED"},
    ]
    assert [row["test_name"] for row in (await section(world, "slowest", slowest=1))["items"]] == ["test_slow"]


async def test_the_flakiest_tests_are_this_projects_and_only_those_measured(world):
    await add(world, *(
        FlakyQuarantineRequest(project_id=project, test_fingerprint=name, test_name=name, flip_rate=rate, status="PROPOSED")
        for project, name, rate in (
            (world.ours, "often", 0.8), (world.ours, "seldom", 0.1), (world.ours, "sometimes", 0.4),
            (world.ours, "unmeasured", None), (world.theirs, "theirs", 0.9),
        )
    ))

    flaky = await section(world, "flaky", flip_rate=2)

    assert [(row["test_name"], row["flip_rate"]) for row in flaky["top_flip_rate"]] == [("often", 0.8), ("sometimes", 0.4)]
    everyone = await section(world, "flaky", flip_rate=9)
    assert [row["test_name"] for row in everyone["top_flip_rate"]] == ["often", "sometimes", "seldom"]
    assert (flaky["known_flaky"], flaky["newly_flaky"]) == (6, 4)
    assert flaky["quarantine_debt"] == {"active": 0, "stale": 0, "ready_to_promote": 0}


async def test_the_release_verdict_is_the_weeks_latest_and_passes_the_review_gate(world):
    decided = {}
    for name, project, minutes in (
        ("older", world.ours, 10), ("latest", world.ours, 20), ("outside", world.ours, WEEK), ("theirs", world.theirs, 30),
    ):
        run = await add_run(world.maker, project, {"a": ("FAILED", "x")}, minutes=minutes)
        decided[name] = run
        await add(world, ReleaseDecision(
            test_run_id=run, recommendation="NO_GO", risk_score=minutes % 101, blocking_issues=[name],
            human_override="we ship" if name == "latest" else None,
            policy_evaluation={"kind_counterfactual": {"without_flaky": "GO"}} if name == "latest" else ["not a dict"],
            created_at=T0 + timedelta(minutes=minutes)))

    verdict = (await section(world, "gate"))["decision"]

    assert (verdict["recommendation"], verdict["risk_score"], verdict["blocking_issues"]) == ("NO_GO", 20, ["latest"])
    assert verdict["kind_counterfactual"] == {"without_flaky": "GO"}
    assert verdict["gated"] is True, "an unreviewed AI verdict would leave the product"
    assert verdict["project_id"] == str(world.ours)
    about = world.gate.await_args.kwargs
    assert (about["test_run_id"], about["human_override"]) == (decided["latest"], "we ship")


async def test_the_blocking_issues_of_the_verdict_are_in_the_report(world):
    run = await add_run(world.maker, world.ours, {"a": ("FAILED", "x")}, minutes=5)
    await add(world, ReleaseDecision(test_run_id=run, recommendation="NO_GO", risk_score=80, created_at=T0 + timedelta(minutes=5),
                                     blocking_issues=["Checkout <b>fails</b>"]))
    async with world.maker() as db:
        page = await report.build_analysis_report_html(db, world.ours, "7d", now=NOW)
    assert "Blocking issues" in page and "<li>Checkout &lt;b&gt;fails&lt;/b&gt;</li>" in page


@pytest.mark.parametrize(("jira", "linked"), [
    ({"domain": "acme.example"}, True), ({"domain": "other.example"}, False), (ConnectionError("no database"), False),
], ids=["its own Jira", "another host", "Jira settings unreadable"])
async def test_a_ticket_is_a_link_only_when_it_is_known_to_be_in_our_jira(world, monkeypatch, jira, linked):
    ticket = {"jira_ticket_id": "QA-7", "jira_ticket_url": "https://acme.example/browse/QA-7", "test_name": "pays"}
    monkeypatch.setattr("app.services.analytics_service.list_defects", AsyncMock(return_value={"items": [ticket], "total": 1}))
    monkeypatch.setattr("app.services.defect_jira_service.resolve_jira_config", AsyncMock(side_effect=[jira]))

    page = report.render_analysis_report_html(await collect(world))

    assert "QA-7" in page and ('href="https://acme.example/browse/QA-7"' in page) is linked


async def test_a_week_with_nothing_in_it_is_an_empty_report_not_an_error(world):
    await add_run(world.maker, world.theirs, {"a": ("FAILED", "x")}, minutes=5)

    sections = (await collect(world))["sections"]

    assert sections["runs"]["data"] == {"items": [], "total": 0}
    assert (sections["failures"]["data"]["top_failing"], sections["failures"]["data"]["clusters"]) == ([], [])
    assert (sections["slowest"]["data"], sections["gate"]["data"]) == ({"items": []}, {"decision": None})
    async with world.maker() as db:
        assert (await db.execute(select(FailureCluster))).first() is None
