"""What a refused analytics request tells the reader about the values the route does accept.

The real app: its routes, its sign-in and its error handlers. A value of the wrong TYPE is refused by the framework before
the route's own check sees it, so the range has to be looked up; the answer must be the one that a number outside the range
gets from the route itself.
"""
from __future__ import annotations

import pytest

from app.models.postgres import UserRole
from tests.routers.router_app import auth, database, make_project, make_user, running_app


@pytest.fixture
async def read(monkeypatch, fake_redis):
    """``await read(path, **query)``: the refusal a signed-in member of one project gets."""
    async with database() as sessions:
        project = await make_project(sessions)
        member = await make_user(sessions, UserRole.QA_ENGINEER, project)
        async with running_app(sessions, monkeypatch, fake_redis) as client:
            async def ask(path: str, method: str = "GET", **query):
                answer = await client.request(
                    method, f"/api/v1/{path}", params={"project_id": str(project.id), **query}, headers=auth(member))
                assert answer.status_code == 422, answer.text
                return answer.json()

            yield ask


@pytest.mark.parametrize(("path", "most"), [
    ("metrics/summary", 90), ("metrics/trends", 90), ("analytics/time-to-fix", 90), ("analytics/trend-summary", 90),
    ("analytics/coverage/untagged-tests", 90), ("reports/trends/pdf", 90), ("analytics/flaky-tests", 365),
    ("analytics/coverage", 365), ("analytics/heatmap", 365), ("analytics/failure-groups", 365), ("analytics/test-scatter", 365),
    ("analytics/execution-metrics.csv", 365), ("test-management/suites/Smoke/trend", 365), ("value-metrics/by-team", 365),
    ("reports/summary", 365), ("reports/summary/xlsx", 365),
])
@pytest.mark.parametrize("days", ["seven", "7.5", ""])
async def test_a_window_that_is_no_whole_number_gets_the_range_of_its_route(path, most, days, read):
    outside, no_number = await read(path, days=most + 1), await read(path, days=days)
    for body in (outside, no_number):
        assert (body["code"], body["param"], body["allowed"]) == ("window_days_range", "days", {"min": 1, "max": most})
    assert no_number["detail"] == no_number["message"] and no_number["message"].startswith("days: ")


@pytest.mark.parametrize(("path", "method", "query", "choices"), [
    ("reports/summary", "GET", {"mode": "yesterday"}, ["window", "latest"]),
    ("reports/summary/exports", "POST", {"format": "docx"}, ["pdf", "xlsx"]),
], ids=["report mode", "export format"])
async def test_a_choice_the_route_does_not_know_is_answered_with_the_ones_it_does(path, method, query, choices, read):
    body = await read(path, method, **query)
    [name] = query
    assert (body["code"], body["param"]) == ("invalid_parameter", name)
    assert [choice for choice in choices if f"'{choice}'" in body["allowed"]] == choices


async def test_a_route_outside_the_contract_keeps_the_list_other_clients_read(read):
    body = await read("runs", page="first")
    assert [(problem["loc"], problem["type"]) for problem in body["detail"]] == [(["query", "page"], "int_parsing")]
