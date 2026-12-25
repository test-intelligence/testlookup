"""The columns of the heatmap: which there are, their names and their order (``heatmap_service.build_heatmap``).

The statement is PostgreSQL-only; its numbers are checked on real rows in ``tests/integration/test_heatmap_postgres.py``.
Here its rows are given, and what the service makes of them is checked.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.core.release_filter import UNATTRIBUTED
from app.services import heatmap_service as svc
from app.services.analytics_scope import AnalyticsScope

NOW = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)
PROJECT = uuid.UUID("5f0c2a51-0000-4000-8000-000000000031")
OLD, NEW, HIDDEN = (str(uuid.UUID(int=n)) for n in (301, 302, 303))


class Answers:
    """The session: the matrix rows first, then the release names. ``asked`` keeps each statement's SQL and values."""

    def __init__(self, parts=(), releases=()) -> None:
        self.replies, self.asked = [list(parts), list(releases)], []

    async def execute(self, statement, params):
        self.asked.append((str(statement), params))
        rows = self.replies[len(self.asked) - 1]
        return SimpleNamespace(fetchall=lambda: rows)


def part(kind: str, key: str, rank: int = 1, *, total: int = 1, label=None, x_key=None, **counts):
    return SimpleNamespace(**{
        "part": kind, "key": key, "label": label, "x_key": x_key, "rank": rank, "total": total, "status": None,
        **dict.fromkeys(("passed", "failed", "broken", "skipped", "unknown", "n"), 0), **counts})


def release(key: str, name: str, sort_key: str | None):
    return SimpleNamespace(id=key, name=name, sort_key=sort_key, created_at=NOW)


async def draw(db, kind: str, **scope) -> dict:
    asked = AnalyticsScope(**{"project_id": PROJECT, "allowed_project_ids": None, "release_ids": (), "suite_names": (),
                              "days": 3, **scope})
    return await svc.build_heatmap(db, asked, svc.parse_heatmap_spec(kind, None, None, scope=asked), now=NOW)


def columns(matrix: dict) -> list[tuple[str, str]]:
    return list(zip(matrix["x_keys"], matrix["x_labels"]))


async def test_release_columns_read_by_version_with_the_runs_of_no_release_last():
    db = Answers(
        [part("row", "cart"), part("col", UNATTRIBUTED, 1, total=9), part("col", NEW, 2, total=9), part("col", HIDDEN, 3, total=9),
         part("col", OLD, 4, total=9), part("cell", "cart", x_key=NEW, passed=3, failed=1, n=4)],
        [release(NEW, "2.10", "0002.0010"), release(OLD, "2.9", "0002.0009")],
    )

    matrix = await draw(db, "suite_release")

    assert columns(matrix) == [(HIDDEN, HIDDEN), (OLD, "2.9"), (NEW, "2.10"), (UNATTRIBUTED, "(unattributed)")]
    assert [(cell["value"], cell["n"]) for cell in matrix["cells"]] == [(None, 0), (None, 0), (75.0, 4), (None, 0)]
    assert matrix["truncated_axes"] == {"x": {"dimension": "release", "kept": 4, "total": 9}}
    sql, values = db.asked[1]
    assert "FROM releases r" in sql and sorted(map(str, values["heatmap_release_ids"])) == [OLD, NEW, HIDDEN]
    assert "r.project_id = " in sql and str(PROJECT) in map(str, values.values()), "names were read without the project"


async def test_each_release_the_caller_named_has_a_column_even_without_a_run():
    db = Answers([part("row", "cart"), part("col", NEW, total=9), part("cell", "cart", x_key=NEW, passed=1, n=1)],
                 [release(OLD, "2.9", "0002.0009"), release(NEW, "2.10", "0002.0010")])

    matrix = await draw(db, "suite_release", release_ids=(NEW, OLD))

    assert columns(matrix) == [(OLD, "2.9"), (NEW, "2.10")]
    assert [cell["value"] for cell in matrix["cells"]] == [None, 100.0]
    assert matrix["truncated"] is False, "the caller's own choice of releases was reported as a cut"


async def test_only_the_runs_of_no_release_need_no_name_lookup():
    db = Answers([part("row", "cart"), part("col", UNATTRIBUTED)])
    assert columns(await draw(db, "suite_release")) == [(UNATTRIBUTED, "(unattributed)")]
    assert len(db.asked) == 1


async def test_runs_read_left_to_right_in_time():
    """SQL ranks the newest run first, because it is the one that must survive the cut."""
    db = Answers([part("row", "t"), part("col", "r3", 1, label="#3", total=7), part("col", "r2", 2, label="#2", total=7),
                  part("cell", "t", x_key="r2", status="failed", n=1)])

    matrix = await draw(db, "test_run")

    assert columns(matrix) == [("r2", "#2"), ("r3", "#3")]
    assert [cell["value"] for cell in matrix["cells"]] == ["failed", None]
    assert matrix["truncated_axes"]["x"] == {"dimension": "run", "kept": 2, "total": 7}


async def test_environments_keep_the_order_of_their_rank():
    db = Answers([part("row", "cart"), part("col", "staging", 2), part("col", "prod", 1), part("col", "dev", 3)])
    assert [key for key, _label in columns(await draw(db, "suite_environment"))] == ["prod", "staging", "dev"]


async def test_every_day_of_the_window_is_a_column_and_a_run_from_the_future_is_counted_beside_it():
    days = [(NOW - timedelta(days=back)).date().isoformat() for back in (2, 1, 0)]
    ahead = (NOW + timedelta(days=1)).date().isoformat()
    db = Answers([part("row", "cart"), part("cell", "cart", x_key=days[1], passed=1, failed=1, n=2),
                  part("cell", "cart", x_key=ahead, passed=5, n=5)])

    matrix = await draw(db, "suite_day")

    assert columns(matrix) == [(day, day) for day in days]
    assert [cell["value"] for cell in matrix["cells"]] == [None, 50.0, None]
    assert matrix["outside_window"] == {"buckets": 1, "executions": 5, "first": ahead, "last": ahead}


async def test_a_scope_the_caller_may_not_read_is_empty_without_a_query():
    db = Answers()
    matrix = await draw(db, "suite_day", denied=True)
    assert (matrix["y_labels"], matrix["cells"], db.asked) == ([], [], [])
