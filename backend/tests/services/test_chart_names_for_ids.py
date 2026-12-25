"""Names on a chart, and what it says about the part it leaves out (``chart_data_service``).

The chart's own statement groups by id, and the names are looked up afterwards. The lookup carries the reader's scope
itself, so an id from anywhere else cannot be turned into another project's name.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import bindparam, text

from app.core.analytics_errors import AnalyticsQueryError
from app.models.postgres import Project, Release
from app.services import chart_data_service as svc
from app.services.analytics_scope import AnalyticsScope
from tests.integration_world_fakes import add_project, open_world

NOW = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)


def scope(**fields) -> AnalyticsScope:
    return AnalyticsScope(**{"project_id": None, "allowed_project_ids": None, "release_ids": (), "suite_names": (),
                             "days": 7, **fields})


class PostgresIds:
    """The lookup's own SQL on SQLite, which keeps ids as text without dashes: only the ids are translated."""

    def __init__(self, db) -> None:
        self.db, self.asked = db, 0

    async def execute(self, statement, params):
        self.asked += 1
        plain = {name: [i.hex for i in value] if isinstance(value, list) else value.hex for name, value in params.items()}
        lists = [bindparam(name, expanding=True) for name, value in plain.items() if isinstance(value, list)]
        rows = (await self.db.execute(text(statement.text.replace("::text", "")).bindparams(*lists), plain)).fetchall()
        return SimpleNamespace(fetchall=lambda: [SimpleNamespace(id=str(uuid.UUID(row.id)), name=row.name) for row in rows])


@pytest.fixture
async def world():
    """Two active projects and an archived one, each with a release named after it."""
    async with open_world() as maker:
        shop, pay = await add_project(maker, "Shop"), await add_project(maker, "Pay")
        old = uuid.uuid4()
        async with maker() as db:
            db.add(Project(id=old, name="Old", slug="old", is_active=False))
            releases = {project: Release(id=uuid.uuid4(), project_id=project, name=f"{name} 1.0")
                        for project, name in ((shop, "Shop"), (pay, "Pay"), (old, "Old"))}
            db.add_all(releases.values())
            await db.commit()
        async with maker() as db:
            yield SimpleNamespace(db=PostgresIds(db), shop=shop, pay=pay, old=old,
                                  release={project: str(row.id) for project, row in releases.items()})


@pytest.mark.parametrize("dimension", ["project", "release"])
@pytest.mark.parametrize("reader", ["one project", "some projects", "every project", "no project"])
async def test_only_names_the_reader_may_see_come_back(world, dimension, reader):
    keys = {project: str(project) if dimension == "project" else world.release[project] for project in (world.shop, world.pay, world.old)}
    fields, seen = {
        "one project": ({"project_id": world.shop, "allowed_project_ids": frozenset({world.shop, world.pay})}, ["Shop"]),
        "some projects": ({"allowed_project_ids": frozenset({world.pay, world.old})}, ["Pay"]),
        "every project": ({}, ["Shop", "Pay"]),
        "no project": ({"allowed_project_ids": frozenset()}, []),
    }[reader]

    names = await svc._entity_labels(world.db, dimension, keys.values(), scope(**fields))

    suffix = "" if dimension == "project" else " 1.0"
    assert names == {keys[world.shop if name == "Shop" else world.pay]: f"{name}{suffix}" for name in seen}


async def test_a_key_that_is_no_id_is_left_out_and_nothing_is_asked_without_one(world):
    for keys in (["__other__", "(none)"], [], [None]):
        assert await svc._entity_labels(world.db, "release", keys, scope()) == {}
    assert world.db.asked == 0
    names = await svc._entity_labels(world.db, "release", ["__other__", world.release[world.pay]], scope())
    assert names == {world.release[world.pay]: "Pay 1.0"}


# -- On the chart -----------------------------------------------------------------


class Answers:
    """The chart's rows first, then the names. ``asked`` keeps the values of each statement."""

    def __init__(self, rows, names) -> None:
        self.replies, self.asked = [rows, names], []

    async def execute(self, _statement, params):
        self.asked.append(params)
        rows = self.replies[len(self.asked) - 1]
        return SimpleNamespace(fetchall=lambda: rows)


def row(bucket: str, series: str | None = None, passed: int = 1, **fields) -> SimpleNamespace:
    counts = dict.fromkeys(("failed", "broken", "skipped", "unknown"), 0)
    empty = dict.fromkeys(("bucket_label", "bucket_key_total", "series_label", "series_key_total"))
    return SimpleNamespace(**{"bucket_key": bucket, "series_key": series or svc.SINGLE_SERIES_KEY, "passed": passed, "executions": passed,
                              "metric_value": passed, "metric_sample": passed, "merged": 1, **counts, **empty, **fields})


async def draw(db, group_by: list[str], metric: str = "executions", top_n: int | None = None) -> dict:
    asked = scope(project_id=uuid.UUID(int=1))
    return await svc.build_chart_data(db, asked, svc.parse_chart_spec(metric, group_by, top_n, scope=asked), now=NOW)


async def test_releases_on_the_axis_carry_their_names_and_an_unknown_one_keeps_its_id():
    named, unnamed = str(uuid.UUID(int=7)), str(uuid.UUID(int=8))
    db = Answers([row(named), row(unnamed)], [SimpleNamespace(id=named, name="2.0")])

    chart = await draw(db, ["release"])

    assert {point["x"]: point["y"] for point in chart["series"][0]["points"]} == {named: 1, unnamed: 1}
    assert (chart["x_labels"][named], chart["x_labels"].get(unnamed, unnamed)) == ("2.0", unnamed)
    assert sorted(map(str, db.asked[1]["label_ids"])) == [named, unnamed]


async def test_a_line_per_release_is_named_after_it():
    named = str(uuid.UUID(int=7))
    chart = await draw(Answers([row("2026-11-02", named)], [SimpleNamespace(id=named, name="2.0")]), ["day", "release"])
    assert [(line["key"], line["label"]) for line in chart["series"]] == [(named, "2.0")]


async def test_a_suite_is_shown_as_it_is_written_and_found_by_its_lower_case_key():
    chart = await draw(Answers([row("checkout", bucket_label="Checkout"), row("pay", bucket_label="pay")], []), ["suite"])
    assert chart["x_labels"] == {"checkout": "Checkout"}


@pytest.mark.parametrize(("group_by", "rows", "axis"), [
    (["suite"], [row("checkout", bucket_key_total=400), row("pay", bucket_key_total=400)], "x"),
    (["day", "suite"], [row("2026-11-02", "checkout", series_key_total=400), row("2026-11-02", "pay", series_key_total=400)], "series"),
], ids=["bars", "lines"])
async def test_a_chart_that_was_cut_says_how_many_there_are(group_by, rows, axis):
    chart = await draw(Answers(rows, []), group_by)
    assert (chart["truncated"], chart["truncated_total"]) == (True, 400)
    assert chart["truncated_axes"] == {axis: {"dimension": "suite", "kept": 2, "total": 400}}


@pytest.mark.parametrize(("metric", "rest"), [("executions", 5), ("duration_p50", None)])
async def test_the_suites_beyond_the_number_asked_for_are_one_bar(metric, rest):
    """Two sums have a sum. Two medians have no median, and a number there would be made up."""
    chart = await draw(Answers([row(f"suite-{n}", passed=n) for n in (3, 9, 2)], []), ["suite"], metric, top_n=1)
    kept, other = chart["series"][0]["points"]
    assert (kept["x"], kept["y"]) == ("suite-9", 9)
    assert (other["x"], other["y"], other["n"], other["measured"]) == ("__other__", rest, 5, rest is not None)
    assert bool(other["reason"]) is (rest is None)


@pytest.mark.parametrize(("group_by", "suites", "facet"), [
    (["suite"], (), None), (["day", "suite"], (), None), (["day"], ("checkout",), None),
    (["day"], (), svc.ChartFacet("status", "failed"))])
def test_a_runs_wall_clock_is_refused_wherever_the_answer_would_count_tests(group_by, suites, facet):
    asked = dict(scope=scope(project_id=uuid.UUID(int=1), suite_names=suites), facet=facet)
    assert svc.parse_chart_spec("pass_rate", group_by, None, **asked).metric == "pass_rate"
    with pytest.raises(AnalyticsQueryError) as refused:
        svc.parse_chart_spec("wall_clock_p50", group_by, None, **asked)
    assert refused.value.code == "run_only_metric"
    assert refused.value.allowed["suite_filter"] is False
