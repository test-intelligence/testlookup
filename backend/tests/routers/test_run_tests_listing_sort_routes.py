"""Issue 982: a run's test listing is sorted on the server, across the whole run.

The run Tests tab reads 25 tests to a page and used to sort the page it held in
the browser. On a 60-test run, "sort by Duration" then put the slowest test of
the PAGE first, and the slowest test of the run stayed on page 3. ``?sort=`` and
``?order=`` order the list before it is paged.
"""
from __future__ import annotations

import uuid

import pytest

from app.db.postgres import Base
from app.models import postgres as models
from app.models.postgres import TestCase, TestRun, UserRole
from app.services import runs_service
from tests.routers.router_app import CORE, auth, database, make_project, make_user, running_app, save

RUNS = "/api/v1/runs"
SIZE = 25


@pytest.fixture
async def sessions():
    everything = [m.class_ for m in Base.registry.mappers
                  if m.class_ not in CORE and m.class_.__module__ == models.__name__]
    async with database(*everything) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def sixty(sessions):
    """A finished run of 60 tests. Test ``t57`` is the slowest, and it is PASSED,
    so the default order (status, then name) puts it on page 3."""
    project = await make_project(sessions)
    run = await save(sessions, TestRun(id=uuid.uuid4(), project_id=project.id, build_number="1", status="FAILED"))
    cases = []
    for n in range(60):
        name = f"t{n:02d}"
        status = "FAILED" if n % 10 == 0 else ("SKIPPED" if n % 10 == 9 else "PASSED")
        cases.append(TestCase(
            id=uuid.uuid4(), test_run_id=run.id, test_fingerprint=uuid.uuid4().hex, test_name=name, status=status,
            suite_name="Cart" if n % 2 else "Checkout",
            # t57 took 90 s; one test has no duration at all; the rest climb with their number.
            duration_ms=90_000 if n == 57 else (None if n == 33 else 100 + n),
            failure_category="PRODUCT_BUG" if n == 20 else ("FLAKY" if n == 40 else None),
            steps_present=False,
        ))
    await save(sessions, *cases)
    viewer = auth(await make_user(sessions, UserRole.VIEWER, project))
    return run, viewer


async def _page(client, run, viewer, **params):
    response = await client.get(f"{RUNS}/{run.id}/tests", headers=viewer, params={"size": SIZE, **params})
    assert response.status_code == 200, response.text
    return response.json()


async def _all_pages(client, run, viewer, **params) -> list[dict]:
    first = await _page(client, run, viewer, page=1, **params)
    items = list(first["items"])
    for page in range(2, first["pages"] + 1):
        items += (await _page(client, run, viewer, page=page, **params))["items"]
    return items


async def test_sorted_by_duration_the_slowest_test_of_the_run_is_first_on_page_one(client, sixty):
    run, viewer = sixty

    unsorted_first = await _page(client, run, viewer, page=1)
    slowest_first = await _page(client, run, viewer, page=1, sort="duration_ms", order="desc")

    # The control: in the default order the slowest test is not on page 1 at all,
    # which is why sorting that page in the browser could not find it.
    assert "t57" not in [item["test_name"] for item in unsorted_first["items"]]
    assert slowest_first["items"][0]["test_name"] == "t57"
    assert slowest_first["items"][0]["duration_ms"] == 90_000
    assert (slowest_first["total"], slowest_first["pages"], len(slowest_first["items"])) == (60, 3, SIZE)


async def test_each_direction_orders_the_whole_run_and_a_test_with_no_duration_is_last_in_both(client, sixty):
    run, viewer = sixty

    slowest = await _all_pages(client, run, viewer, sort="duration_ms", order="desc")
    fastest = await _all_pages(client, run, viewer, sort="duration_ms", order="asc")

    for listing in (slowest, fastest):
        assert len({item["id"] for item in listing}) == 60  # every test once across the pages
        assert listing[-1]["test_name"] == "t33" and listing[-1]["duration_ms"] is None
    measured = [item["duration_ms"] for item in slowest[:-1]]
    assert measured == sorted(measured, reverse=True)
    assert [item["duration_ms"] for item in fastest[:-1]] == sorted(measured)


@pytest.mark.parametrize("column", runs_service.TEST_LISTING_SORTS)
async def test_every_sortable_column_pages_without_repeating_or_dropping_a_test(client, sixty, column):
    run, viewer = sixty

    up = await _all_pages(client, run, viewer, sort=column, order="asc")
    down = await _all_pages(client, run, viewer, sort=column, order="desc")

    assert len({item["id"] for item in up}) == len({item["id"] for item in down}) == 60
    values = [item[column] for item in up if item[column] is not None]
    assert values == sorted(values)
    assert [item[column] for item in down if item[column] is not None] == sorted(values, reverse=True)
    # Tests with no value are at the end in both directions.
    for listing in (up, down):
        blanks = [item[column] is None for item in listing]
        assert blanks == sorted(blanks)


async def test_sort_by_status_keeps_the_filter_and_names_break_ties(client, sixty):
    run, viewer = sixty

    listing = await _all_pages(client, run, viewer, sort="status", order="desc", suite="Checkout")

    # The suite filter still applies: 30 of the 60 tests are in Checkout.
    assert len(listing) == 30 and {item["suite_name"] for item in listing} == {"Checkout"}
    statuses = [item["status"] for item in listing]
    assert statuses == sorted(statuses, reverse=True)
    # Within one status the names ascend, so tied rows have one order on every page.
    for status in set(statuses):
        names = [item["test_name"] for item in listing if item["status"] == status]
        assert names == sorted(names)


async def test_an_unknown_sort_column_or_direction_is_refused(client, sixty):
    run, viewer = sixty

    by_column = await client.get(f"{RUNS}/{run.id}/tests", headers=viewer, params={"sort": "error_message"})
    by_direction = await client.get(f"{RUNS}/{run.id}/tests", headers=viewer, params={"sort": "status", "order": "up"})

    assert (by_column.status_code, by_direction.status_code) == (422, 422)


def test_without_a_sort_the_order_is_the_listings_own():
    default = [str(column) for column in runs_service.test_listing_order()]

    assert default == ["TestCase.status", "TestCase.test_name", "TestCase.id"]
    with pytest.raises(ValueError):
        runs_service.test_listing_order("error_message")
