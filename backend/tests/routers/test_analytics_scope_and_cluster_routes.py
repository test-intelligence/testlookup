"""``/api/v1/analytics``: whose runs each read counts, what it says about its answer, clusters and relabelling.

The statements behind the charts need PostgreSQL (tests/integration runs them). Here each service is replaced at
its signature by one that answers with the scope it was asked for, so what is under test is the route: the guard,
the filters it hands on and the ``meta`` a reader uses to judge the numbers.
"""
from __future__ import annotations

import inspect
import time
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.models.postgres import (
    AIAnalysis,
    Defect,
    Release,
    SystemicFlakeCluster,
    SystemicFlakeClusterMember,
    TestCase as CaseRow,
    TestRun as RunRow,
    UserRole,
)
from app.services import (
    analytics_meta,
    analytics_service,
    chart_data_service,
    chart_rows_service,
    coverage_map_service,
    failure_groups_service,
    heatmap_service,
    test_scatter_service as scatter_service,
)
from app.services.systemic_cluster_service import membership_key
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

ANALYTICS = "/api/v1/analytics"
DAY = {"metric": "executions", "group_by": "day"}

#: path -> (service module, function, the parameters the route cannot do without)
OVER_ANY_PROJECT = {
    "flaky-tests": (analytics_service, "flaky_tests", {}),
    "failure-categories": (analytics_service, "failure_categories", {}),
    "top-failing": (analytics_service, "top_failing_tests", {}),
    "time-to-fix": (analytics_service, "time_to_fix", {}),
    "coverage": (analytics_service, "coverage_stats", {}),
    "suite-detail": (analytics_service, "suite_detail", {}),
    "defects": (analytics_service, "list_defects", {}),
    "defects/trend": (analytics_service, "defect_trend", {}),
    "defects/escape-rate": (analytics_service, "defect_escape_rate", {}),
    "ai-summary": (analytics_service, "ai_analysis_summary", {}),
    "chart-data": (chart_data_service, "build_chart_data", DAY),
    "chart-data/rows": (chart_rows_service, "build_rows", {**DAY, "bucket_day": "2026-10-05"}),
    "heatmap": (heatmap_service, "build_heatmap", {"kind": "suite_day"}),
    "failure-groups": (failure_groups_service, "build_failure_groups", {}),
}
OF_ONE_PROJECT = {
    "test-scatter": (scatter_service, "build_test_scatter", {}),
    "coverage-map": (coverage_map_service, "build_coverage_map", {}),
}
EVERY_READ = {**OVER_ANY_PROJECT, **OF_ONE_PROJECT}

#: What the chart services return beside their figures; each route lifts its own into ``meta``.
NOTHING_CUT = {
    "definitions": {"basis": "executions"}, "truncated": False, "truncated_total": None, "truncated_axes": None,
    "outside_window": 0, "measured": True, "reason": None,
}


@pytest.fixture
async def sessions():
    async with database(
        Release, RunRow, CaseRow, Defect, AIAnalysis, SystemicFlakeCluster, SystemicFlakeClusterMember,
    ) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async def _counted(*_a, **_k):  # a PostgreSQL statement (LEAST); the counts are not what these tests read
        return {"total_runs": 9, "total_executions": 90, "matched_runs": 4, "matched_executions": 40, "in_progress": 0}

    monkeypatch.setattr(analytics_meta, "_totals", _counted)
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def shop(sessions):
    """A member's project with two releases, and a project they are not in with one."""
    mine, theirs = await make_project(sessions, name="Shop"), await make_project(sessions, name="Bank")
    releases = [Release(id=uuid.uuid4(), project_id=p.id, name=n, status="in_progress")
                for p, n in ((mine, "1.0"), (mine, "2.0"), (theirs, "9.9"))]
    await save(sessions, *releases)
    return {
        "mine": mine, "theirs": theirs, "releases": [str(r.id) for r in releases],
        "member": await make_user(sessions, UserRole.QA_ENGINEER, mine),
        "viewer": await make_user(sessions, UserRole.VIEWER, mine),
        "admin": await make_user(sessions, UserRole.ADMIN),
    }


def _values(value) -> list:
    return [] if value is None else [value] if isinstance(value, str) else list(value)


def _answer(monkeypatch, path, **figures) -> list:
    """Replace the service behind ``path``; the list fills with each question it was asked (``given``: in full)."""
    module, name, _needed = EVERY_READ[path]
    signature, asked = inspect.signature(getattr(module, name)), []

    async def _service(*args, **kwargs):
        given = dict(signature.bind(*args, **kwargs).arguments)
        if (scope := given.get("scope")) is not None:
            given |= {"project_id": scope.project, "allowed_project_ids": scope.allowed_project_ids,
                      "release_id": scope.release_arg, "suite_name": scope.suite_arg, "days": scope.days}
        for options in given.keys() & {"spec", "req", "level"}:  # the route read the page's choices into one object
            given |= vars(given[options])
        allowed = given.get("allowed_project_ids")
        question = {
            "project": given["project_id"], "projects_allowed": None if allowed is None else sorted(map(str, allowed)),
            "releases": _values(given.get("release_id")), "suites": _values(given.get("suite_name")),
            "days": given.get("days"),
        }
        asked.append({**question, "given": given})
        return {**NOTHING_CUT, **figures, "asked": question}

    monkeypatch.setattr(module, name, _service)
    return asked


async def _read(client, person, path, **query):
    asked = {k: v for k, v in {**EVERY_READ[path][2], **query}.items() if v is not None}
    return await client.get(f"{ANALYTICS}/{path}", params=asked, headers=auth(person))


# -- whose runs are counted ----------------------------------------------------------------------


@pytest.mark.parametrize("path", EVERY_READ)
async def test_a_read_counts_the_project_releases_suites_and_days_it_was_asked_for(client, shop, monkeypatch, path):
    _answer(monkeypatch, path)
    both = shop["releases"][:2]
    response = await _read(client, shop["member"], path, project_id=str(shop["mine"].id), release_id=both,
                           suite_name=["Checkout", "Cart"], days=14)

    assert response.status_code == 200, response.text
    body = response.json()
    windowless = path == "defects"
    assert body["asked"] == {
        "project": str(shop["mine"].id), "projects_allowed": None, "releases": both, "suites": ["Checkout", "Cart"],
        "days": None if windowless else 14,
    }
    assert [p["name"] for p in body["meta"]["scope"]["projects"]] == ["Shop"]
    assert ("window" in [f["dimension"] for f in body["meta"]["ignored_filters"]]) is windowless


@pytest.mark.parametrize("path", OVER_ANY_PROJECT)
async def test_without_a_project_a_member_reads_their_own_and_only_an_admin_reads_all(client, shop, monkeypatch, path):
    asked = _answer(monkeypatch, path)

    assert (await _read(client, shop["member"], path)).status_code == 200
    assert (await _read(client, shop["admin"], path)).status_code == 200

    assert [(a["project"], a["projects_allowed"]) for a in asked] == [(None, [str(shop["mine"].id)]), (None, None)]


@pytest.mark.parametrize("path", OF_ONE_PROJECT)
async def test_a_chart_of_single_tests_needs_a_project(client, shop, monkeypatch, path):
    asked = _answer(monkeypatch, path)
    response = await _read(client, shop["member"], path)
    assert (response.status_code, response.json()["code"]) == (422, "missing_parameter")
    assert asked == []


@pytest.mark.parametrize("path", EVERY_READ)
async def test_a_project_or_release_the_caller_may_not_read_is_refused_before_counting(client, shop, monkeypatch, path):
    asked = _answer(monkeypatch, path)
    mine, (own, _second, foreign) = str(shop["mine"].id), shop["releases"]

    for query in (
        {"project_id": str(shop["theirs"].id)},
        {"project_id": mine, "release_id": [own, foreign]},
        {"project_id": mine, "release_id": [own, str(uuid.uuid4())]},
    ):
        assert (await _read(client, shop["member"], path, **query)).status_code == 403, query
    assert asked == []


@pytest.mark.parametrize(("path", "chosen", "read_as"), [
    ("flaky-tests", {"limit": 7}, {}),
    ("top-failing", {"limit": 7}, {}),
    ("defects", {"resolution_status": "active", "page": 3, "size": 10, "release_match": "affects"}, {}),
    ("defects/trend", {"release_match": "affects"}, {}),
    ("chart-data", {"metric": "failures", "group_by": ("day", "suite"), "top_n": 5, "facet_dimension": "branch",
                    "facet_value": "main"}, {"facet": chart_data_service.ChartFacet("branch", "main")}),
    ("chart-data/rows", {"group_by": ("suite",), "bucket_suite": "checkout", "bucket_day": None, "page": 2, "size": 10},
     {"selectors": (chart_rows_service.Selector("suite", "checkout"),)}),
    ("heatmap", {"kind": "test_run", "rows": 12, "runs": 9}, {}),
    ("failure-groups", {"include": "edges"}, {"include": {"edges"}}),
    ("test-scatter", {"min_executions": 9, "limit": 40, "order": scatter_service.ORDERS[-1]}, {}),
    ("coverage-map", {"depth": 3, "suite": "checkout", "class_key": "paytest", "other_page": 2}, {}),
])
async def test_a_read_is_answered_from_what_the_page_chose(client, shop, monkeypatch, path, chosen, read_as):
    asked = _answer(monkeypatch, path)
    await _meta(client, shop, path, **chosen)
    expected = {**{k: v for k, v in chosen.items() if not k.startswith(("facet_", "bucket_"))}, **read_as}
    assert {key: asked[0]["given"].get(key) for key in expected} == expected


@pytest.mark.parametrize(("path", "other"), [
    ("test-scatter", {"order": "volume"}), ("test-scatter", {"limit": 40}), ("test-scatter", {"min_executions": 9}),
    ("heatmap", {"rows": 12}), ("chart-data", {"metric": "failures"}), ("failure-groups", {"include": "edges"}),
    ("coverage-map", {"depth": 2, "suite": "checkout"}), ("chart-data/rows", {"page": 2}),
])
async def test_a_stored_answer_is_given_again_for_the_same_question_only(client, shop, monkeypatch, path, other):
    asked = _answer(monkeypatch, path)
    for query, computed in (({}, 1), ({}, 1), (other, 2)):
        await _meta(client, shop, path, **query)
        assert len(asked) == computed, query


# -- what the answer says about itself --------------------------------------------------------------


async def _meta(client, shop, path, **query) -> tuple[dict, dict]:
    response = await _read(client, shop["member"], path, project_id=str(shop["mine"].id), **query)
    assert response.status_code == 200, response.text
    return response.json(), response.json()["meta"]


@pytest.mark.parametrize("path", ["chart-data", "heatmap", "failure-groups", "test-scatter", "coverage-map"])
async def test_a_chart_that_dropped_marks_says_how_many_there_were(client, shop, monkeypatch, path):
    _answer(monkeypatch, path, truncated=True, truncated_total=612, truncated_axes=["series"], outside_window=3)

    body, meta = await _meta(client, shop, path)

    assert (meta["truncated"], meta["truncated_total"], meta["definitions"]) == (True, 612, {"basis": "executions"})
    assert "definitions" not in body and "truncated_total" not in body  # said once, in the envelope
    has_axes, counts_strays = path in ("chart-data", "heatmap"), path in ("chart-data", "heatmap", "failure-groups")
    assert meta.get("truncated_axes") == (["series"] if has_axes else None)
    assert meta.get("outside_window") == (3 if counts_strays else None)


@pytest.mark.parametrize("path", ["chart-data", "heatmap", "failure-groups"])
async def test_a_complete_chart_does_not_mention_what_was_not_dropped(client, shop, monkeypatch, path):
    _answer(monkeypatch, path)
    _body, meta = await _meta(client, shop, path)
    assert (meta["truncated"], meta["truncated_total"]) == (False, None)
    assert not {"truncated_axes", "outside_window", "comparability"} & set(meta)


async def test_a_release_comparison_is_reported_only_when_one_was_made(client, shop, monkeypatch):
    _answer(monkeypatch, "chart-data", comparability={"comparable": False})
    body, meta = await _meta(client, shop, "chart-data")
    assert meta["comparability"] == {"comparable": False} and "comparability" not in body


async def test_only_a_matrix_of_rates_claims_a_pass_rate_basis(client, shop, monkeypatch):
    _answer(monkeypatch, "heatmap")
    _body, rates = await _meta(client, shop, "heatmap", kind="suite_day")
    _body, statuses = await _meta(client, shop, "heatmap", kind="test_run")
    assert rates["pass_rate_basis"] and statuses["pass_rate_basis"] is None


async def test_the_runs_of_several_projects_are_not_drawn_as_one_sequence(client, shop, monkeypatch):
    asked = _answer(monkeypatch, "heatmap")
    response = await _read(client, shop["member"], "heatmap", kind="test_run")
    assert (response.status_code, response.json()["code"]) == (422, "project_required")
    assert asked == []


async def test_the_rows_behind_a_mark_are_measured_even_when_there_are_none(client, shop, monkeypatch):
    async def _no_runs(*_a, **_k):
        return dict.fromkeys(("total_runs", "total_executions", "matched_runs", "matched_executions", "in_progress"), 0)

    monkeypatch.setattr(analytics_meta, "_totals", _no_runs)
    _answer(monkeypatch, "chart-data/rows", rows=[])
    body, meta = await _meta(client, shop, "chart-data/rows")
    assert meta["measured"] is True and meta["reason"] is None
    assert meta["definitions"] == {"basis": "executions"} and "definitions" not in body


@pytest.mark.parametrize("suite_count,cut", [(51, True), (50, False)])
async def test_a_capped_suite_table_says_how_many_suites_there_are(client, shop, monkeypatch, suite_count, cut):
    _answer(monkeypatch, "coverage", summary={"suite_count": suite_count}, suites=[{"suite_name": "s"}] * 50)
    _body, meta = await _meta(client, shop, "coverage")
    assert (meta["truncated"], meta["truncated_total"]) == (cut, 51 if cut else None)


@pytest.mark.parametrize("path", ["time-to-fix", "defects/escape-rate"])
async def test_a_figure_from_too_few_samples_is_marked_unmeasured_with_the_reason(client, shop, monkeypatch, path):
    _answer(monkeypatch, path, measured=False, reason="Only 2 fixes in this window.")
    _body, meta = await _meta(client, shop, path)
    assert (meta["measured"], meta["reason"]) == (False, "Only 2 fixes in this window.")


async def test_the_escape_rate_says_it_did_not_apply_a_suite_filter(client, shop, monkeypatch):
    _answer(monkeypatch, "defects/escape-rate")
    _body, filtered = await _meta(client, shop, "defects/escape-rate", suite_name="Checkout")
    _body, plain = await _meta(client, shop, "defects/escape-rate")
    assert [f["dimension"] for f in filtered["ignored_filters"]] == ["suite"] and filtered["scope"]["suites"] == []
    assert plain["ignored_filters"] == []


async def test_the_defect_trend_starts_on_its_first_whole_day(client, shop, monkeypatch):
    _answer(monkeypatch, "defects/trend")
    _body, meta = await _meta(client, shop, "defects/trend", days=7)
    window = meta["scope"]["window"]
    assert date.fromisoformat(window["to"]) - date.fromisoformat(window["from"]) == timedelta(days=6)  # 7 dates


async def test_suite_detail_without_a_suite_matches_no_suite(client, shop, monkeypatch):
    asked = _answer(monkeypatch, "suite-detail")
    await _meta(client, shop, "suite-detail")
    assert asked[0]["suites"] == [""]  # not None, which would be every suite


async def test_time_to_fix_reads_at_most_ninety_days(client, shop, monkeypatch):
    asked = _answer(monkeypatch, "time-to-fix")
    assert (await _read(client, shop["member"], "time-to-fix", days=91)).status_code == 422
    assert asked == []


# -- the defect list ----------------------------------------------------------------------------------


@pytest.mark.parametrize("query", [{"resolution_status": "WONTFIX"}, {"release_match": "nearby"}, {"size": 101}])
async def test_an_unknown_defect_filter_is_refused_rather_than_answered_with_an_empty_page(
    client, shop, monkeypatch, query,
):
    asked = _answer(monkeypatch, "defects")
    assert (await _read(client, shop["member"], "defects", **query)).status_code == 422
    assert asked == []


async def test_a_defect_cannot_be_filed_in_another_teams_project(client, sessions, shop):
    response = await client.post(f"{ANALYTICS}/defects", headers=auth(shop["member"]), json={
        "project_id": str(shop["theirs"].id), "title": "Payment fails", "severity": "P1"})
    assert response.status_code == 403
    async with sessions() as db:
        assert (await db.execute(select(Defect.id))).all() == []


# -- flake load -------------------------------------------------------------------------------------------


def _run(project, **values) -> RunRow:
    return RunRow(**{
        "id": uuid.uuid4(), "project_id": project.id, "build_number": "1", "status": "PASSED",
        "created_at": datetime.now(timezone.utc) - timedelta(days=1), **values,
    })


def _case(run, name="test_pay", **values) -> CaseRow:
    return CaseRow(**{
        "id": uuid.uuid4(), "test_run_id": run.id, "test_name": name, "test_fingerprint": f"fp-{name}",
        "status": "FAILED", "created_at": run.created_at, **values,
    })


async def test_flake_load_is_the_share_of_one_projects_runs_that_needed_a_retry(client, sessions, shop):
    runs = [_run(shop["mine"]) for _ in range(10)]
    noise = [_run(shop["theirs"]) for _ in range(5)]
    await save(sessions, *runs, *noise, _case(runs[0], retry_count=1, status="PASSED"),
               _case(runs[1], is_flaky_run=True), _case(runs[2]), *[_case(r, retry_count=2) for r in noise])
    url = f"{ANALYTICS}/flake-load"

    body = (await client.get(url, params={"project_id": str(shop["mine"].id)}, headers=auth(shop["member"]))).json()

    assert (body["total_runs"], body["flake_load"]) == (10, 0.2)
    for query, expected in (({"project_id": str(shop["theirs"].id)}, 403), ({}, 422),
                            ({"project_id": str(shop["mine"].id), "days": 6}, 422)):
        assert (await client.get(url, params=query, headers=auth(shop["member"]))).status_code == expected, query


# -- systemic clusters --------------------------------------------------------------------------------------


@pytest.fixture
async def clusters(sessions, shop):
    """``pay`` and ``cart`` fail together; ``login`` and ``logout`` do. Only ``pay`` (suite Checkout) ran in 1.0."""
    first, second, _foreign = shop["releases"]
    ran = _run(shop["mine"], primary_release_id=uuid.UUID(first))
    later = _run(shop["mine"], primary_release_id=uuid.UUID(second))
    big, small, other = [
        SystemicFlakeCluster(id=uuid.uuid4(), project_id=project.id, cluster_key=key, label=label, size=size,
                             cohesion=0.9, co_failure_runs=6, window_days=60, membership_key=stored,
                             computed_at=datetime.now(timezone.utc))
        for project, key, label, size, stored in (
            (shop["mine"], "sfc_001", "payment gateway", 14, None),
            (shop["mine"], "sfc_002", "sign-in", 2, "stored-by-the-sweep"),
            (shop["theirs"], "sfc_001", "bank only", 30, None),
        )]
    members = [(small, "login"), (small, "logout"), (big, "pay"), (big, "cart"), (other, "ledger")]
    await save(
        sessions, ran, later, small, big, other,
        _case(ran, "pay", suite_name="Checkout"), _case(later, "cart", suite_name="Cart"),
        _case(later, "login", suite_name="Auth"),
        *[SystemicFlakeClusterMember(id=uuid.uuid4(), cluster_id=c.id, test_fingerprint=f"fp-{n}", test_name=n,
                                     failure_runs=5) for c, n in members],
    )


async def _clusters(client, shop, person="member", project="mine", **query):
    return await client.get(f"{ANALYTICS}/systemic-clusters", headers=auth(shop[person]),
                            params={"project_id": str(shop[project].id), **query})


def _names(cluster) -> set[str]:
    return {m["test_name"] for m in cluster["members"]}


async def test_clusters_are_listed_largest_first_with_every_member_and_a_stable_identity(client, shop, clusters):
    body = (await _clusters(client, shop)).json()

    assert body["total"] == 2 and "scope" not in body
    assert [(c["cluster_key"], c["label"], c["size"], _names(c)) for c in body["items"]] == [
        ("sfc_001", "payment gateway", 14, {"pay", "cart"}), ("sfc_002", "sign-in", 2, {"login", "logout"})]
    assert [c["membership_key"] for c in body["items"]] == [
        membership_key(["fp-cart", "fp-pay"]), "stored-by-the-sweep"]
    assert body["meta"]["measured"] is True


async def test_a_release_or_suite_keeps_the_members_that_ran_there_but_not_the_statistics(client, shop, clusters):
    first, second, _foreign = shop["releases"]

    by_release = (await _clusters(client, shop, release_id=first)).json()
    by_suite = (await _clusters(client, shop, suite_name="checkout")).json()
    by_both = (await _clusters(client, shop, release_id=second, suite_name="Checkout")).json()

    for body, membership in ((by_release, "release"), (by_suite, "suite")):
        (cluster,) = body["items"]
        assert _names(cluster) == {"pay"} and cluster["size"] == 14
        assert cluster["membership_key"] == membership_key(["fp-cart", "fp-pay"])  # of the whole cluster
        assert (body["scope"]["membership"], body["scope"]["cluster_stats"]) == (membership, "project")
        assert "NOT recomputed" in body["scope"]["note"]
    assert (by_both["items"], by_both["total"], by_both["scope"]["membership"]) == ([], 0, "release+suite")


async def test_a_project_without_clusters_answers_an_empty_list_that_says_it_is_normal(client, sessions, shop):
    body = (await _clusters(client, shop)).json()
    assert (body["items"], body["total"]) == ([], 0)
    assert body["meta"]["measured"] is True and "no systemic clusters" in body["empty_is_normal"]


async def test_another_projects_clusters_are_refused(client, shop, clusters):
    assert (await _clusters(client, shop, project="theirs")).status_code == 403
    assert (await client.get(f"{ANALYTICS}/systemic-clusters", headers=auth(shop["member"]))).status_code == 422


# -- labelling what the classifier left -----------------------------------------------------------------------


async def _classify(client, person, project, **body):
    return await client.post(f"{ANALYTICS}/classify-uncategorized", headers=auth(person), json={
        "project_id": str(project.id), "category": "INFRASTRUCTURE", **body})


async def _labels(sessions) -> dict:
    async with sessions() as db:
        rows = await db.execute(select(CaseRow.test_name, CaseRow.failure_category, CaseRow.failure_category_source))
        return {name: (getattr(category, "value", category), source) for name, category, source in rows}


@pytest.fixture
async def unlabelled(sessions, shop):
    recent, old = _run(shop["mine"]), _run(shop["mine"], created_at=datetime.now(timezone.utc) - timedelta(days=40))
    foreign = _run(shop["theirs"])
    analysed = _case(recent, "unknown", failure_category="UNKNOWN", status="BROKEN", suite_name="Cart")
    await save(
        sessions, recent, old, foreign, analysed, _case(recent, "blank", suite_name="Checkout"),
        _case(recent, "named", failure_category="PRODUCT_BUG", failure_category_source="ai"),
        _case(recent, "passed", status="PASSED"), _case(old, "old"), _case(foreign, "foreign"),
        AIAnalysis(id=uuid.uuid4(), test_case_id=analysed.id, failure_category="UNKNOWN"),
    )


async def test_a_person_labels_every_unlabelled_failure_in_the_window_and_nothing_else(
    client, sessions, shop, unlabelled,
):
    body = (await _classify(client, shop["member"], shop["mine"])).json()

    assert (body["updated"], body["category"]) == (2, "INFRASTRUCTURE")
    labels = await _labels(sessions)
    assert labels["blank"] == labels["unknown"] == ("INFRASTRUCTURE", "human")
    assert labels["named"] == ("PRODUCT_BUG", "ai")
    assert {labels[name][0] for name in ("passed", "old", "foreign")} == {None}
    async with sessions() as db:
        assert (await db.execute(select(AIAnalysis.failure_category))).scalars().all() == ["INFRASTRUCTURE"]


async def test_the_label_can_be_kept_to_one_suite_and_a_second_pass_finds_nothing(client, sessions, shop, unlabelled):
    first = (await _classify(client, shop["member"], shop["mine"], suite_name="Checkout")).json()
    again = (await _classify(client, shop["member"], shop["mine"], suite_name="Checkout")).json()

    assert (first["updated"], again["updated"]) == (1, 0)
    assert (again["suite_name"], again["category"]) == ("Checkout", "INFRASTRUCTURE")
    assert (await _labels(sessions))["unknown"][0] == "UNKNOWN"


async def test_a_viewer_or_another_teams_member_labels_nothing(client, sessions, shop, unlabelled):
    before = await _labels(sessions)
    assert (await _classify(client, shop["viewer"], shop["mine"])).status_code == 403
    assert (await _classify(client, shop["member"], shop["theirs"])).status_code == 403
    assert await _labels(sessions) == before


async def _preview(client, person, project, **body):
    return await client.post(f"{ANALYTICS}/classify-uncategorized/preview", headers=auth(person), json={
        "project_id": str(project.id), "category": "INFRASTRUCTURE", **body})


async def test_the_preview_counts_what_the_write_would_label_and_writes_nothing(client, sessions, shop, unlabelled):
    """Issue 981: the Failures page asks this first, so its confirmation names the number of failures."""
    before = await _labels(sessions)

    everything = (await _preview(client, shop["member"], shop["mine"])).json()
    one_suite = (await _preview(client, shop["member"], shop["mine"], suite_name="Checkout")).json()

    assert (everything["would_update"], everything["category"]) == (2, "INFRASTRUCTURE")
    assert (one_suite["would_update"], one_suite["suite_name"]) == (1, "Checkout")
    assert await _labels(sessions) == before
    async with sessions() as db:
        assert (await db.execute(select(AIAnalysis.failure_category))).scalars().all() == ["UNKNOWN"]
    # The write then changes exactly the number the preview named.
    assert (await _classify(client, shop["member"], shop["mine"])).json()["updated"] == everything["would_update"]


async def test_the_preview_is_refused_for_whoever_the_write_is_refused_for(client, shop, unlabelled):
    assert (await _preview(client, shop["viewer"], shop["mine"])).status_code == 403
    assert (await _preview(client, shop["member"], shop["theirs"])).status_code == 403


# -- taking one bulk label back (issue 981) ---------------------------------------------------------------------


async def _undo(client, person, project, token):
    return await client.post(f"{ANALYTICS}/classify-uncategorized/undo", headers=auth(person), json={
        "project_id": str(project.id), "undo_token": token})


async def _analysed(sessions) -> dict:
    """test name -> the category of the analysis behind it."""
    async with sessions() as db:
        rows = await db.execute(
            select(CaseRow.test_name, AIAnalysis.failure_category).join(AIAnalysis, AIAnalysis.test_case_id == CaseRow.id))
        return {name: getattr(category, "value", category) for name, category in rows}


async def _relabel(sessions, name, **values) -> None:
    async with sessions() as db:
        await db.execute(update(CaseRow).where(CaseRow.test_name == name).values(**values))
        await db.commit()


@pytest.fixture
async def withheld(sessions, shop, unlabelled):
    """A failure whose analysis named a category that was withheld from the test case."""
    async with sessions() as db:
        run_id = (await db.execute(select(CaseRow.test_run_id).where(CaseRow.test_name == "blank"))).scalar_one()
    case = CaseRow(
        id=uuid.uuid4(), test_run_id=run_id, test_name="withheld", test_fingerprint="fp-withheld", status="FAILED",
        created_at=datetime.now(timezone.utc) - timedelta(days=1),
        failure_category="UNKNOWN", failure_category_source="analysis", suite_name="Cart",
    )
    await save(sessions, case, AIAnalysis(id=uuid.uuid4(), test_case_id=case.id, failure_category="PRODUCT_BUG"))


async def test_undo_puts_back_exactly_what_one_classification_replaced_and_works_once(
    client, sessions, shop, withheld, monkeypatch,
):
    bumped = []

    async def _bump(project_id):
        bumped.append(project_id)

    monkeypatch.setattr("app.services.cache_service.bump_analytics_epoch", _bump)
    before, analysed_before = await _labels(sessions), await _analysed(sessions)
    assert before["withheld"] == ("UNKNOWN", "analysis") and before["blank"] == (None, None)
    assert analysed_before == {"unknown": "UNKNOWN", "withheld": "PRODUCT_BUG"}

    tagged = (await _classify(client, shop["member"], shop["mine"])).json()

    assert tagged["updated"] == 3 and tagged["undo_token"] and tagged["undo_expires_in_seconds"] == 3600
    assert (await _labels(sessions))["withheld"] == ("INFRASTRUCTURE", "human")
    assert await _analysed(sessions) == {"unknown": "INFRASTRUCTURE", "withheld": "INFRASTRUCTURE"}

    undone = await _undo(client, shop["member"], shop["mine"], tagged["undo_token"])

    assert undone.status_code == 200
    assert undone.json() == {
        "reverted": 3, "left_unchanged": 0, "category": "INFRASTRUCTURE", "project_id": str(shop["mine"].id)}
    # Every column the write changed is as it was: the category, who set it, the analysis's category.
    assert await _labels(sessions) == before
    assert await _analysed(sessions) == analysed_before

    again = await _undo(client, shop["member"], shop["mine"], tagged["undo_token"])
    assert again.status_code == 404 and again.json()["detail"] == "This classification can no longer be undone."
    assert await _labels(sessions) == before
    # The cached category figures are dropped by the write and by the undo, not by the refused second undo.
    assert bumped == [shop["mine"].id, shop["mine"].id]


async def test_undo_leaves_what_was_changed_again_and_what_another_action_tagged(client, sessions, shop, withheld):
    tagged = (await _classify(client, shop["member"], shop["mine"])).json()
    # Since the click: a person corrected one failure, a later analysis concluded something else about another,
    # a third keeps the category but it is no longer a person's, and a person gave the same category by hand to
    # a failure the click never tagged.
    await _relabel(sessions, "blank", failure_category="PRODUCT_BUG")
    async with sessions() as db:
        unknown = (await db.execute(select(CaseRow.id).where(CaseRow.test_name == "unknown"))).scalar_one()
        await db.execute(update(AIAnalysis).where(AIAnalysis.test_case_id == unknown).values(failure_category="FLAKY"))
        await db.commit()
    await _relabel(sessions, "withheld", failure_category_source="corroborated")
    await _relabel(sessions, "named", failure_category="INFRASTRUCTURE", failure_category_source="human")

    undone = (await _undo(client, shop["member"], shop["mine"], tagged["undo_token"])).json()

    assert (undone["reverted"], undone["left_unchanged"]) == (1, 2)
    labels = await _labels(sessions)
    assert labels["blank"] == ("PRODUCT_BUG", "human")
    assert labels["withheld"] == ("INFRASTRUCTURE", "corroborated")
    assert labels["named"] == ("INFRASTRUCTURE", "human")
    assert labels["unknown"] == ("UNKNOWN", None)
    # The later analysis stays; the analysis of a failure that was not put back is not touched either.
    assert await _analysed(sessions) == {"unknown": "FLAKY", "withheld": "INFRASTRUCTURE"}


async def test_undo_leaves_failures_whose_run_is_no_longer_in_that_project(client, sessions, shop, withheld):
    tagged = (await _classify(client, shop["member"], shop["mine"])).json()
    labelled = await _labels(sessions)
    async with sessions() as db:  # the run now belongs to a project the token was not issued for
        run_id = (await db.execute(select(CaseRow.test_run_id).where(CaseRow.test_name == "blank"))).scalar_one()
        await db.execute(update(RunRow).where(RunRow.id == run_id).values(project_id=shop["theirs"].id))
        await db.commit()

    undone = (await _undo(client, shop["member"], shop["mine"], tagged["undo_token"])).json()

    assert (undone["reverted"], undone["left_unchanged"]) == (0, 3)
    assert await _labels(sessions) == labelled


async def test_undo_takes_back_one_classification_and_not_the_one_beside_it(client, sessions, shop, withheld):
    checkout = (await _classify(client, shop["member"], shop["mine"], suite_name="Checkout")).json()
    cart = (await _classify(client, shop["member"], shop["mine"], suite_name="Cart")).json()
    assert (checkout["updated"], cart["updated"]) == (1, 2) and checkout["undo_token"] != cart["undo_token"]

    undone = (await _undo(client, shop["member"], shop["mine"], checkout["undo_token"])).json()

    assert (undone["reverted"], undone["left_unchanged"]) == (1, 0)
    labels = await _labels(sessions)
    assert labels["blank"] == (None, None)
    assert labels["unknown"] == labels["withheld"] == ("INFRASTRUCTURE", "human")


async def test_undo_is_refused_for_whoever_the_write_is_refused_for_and_for_a_token_that_is_not_theirs(
    client, sessions, shop, withheld,
):
    token = (await _classify(client, shop["member"], shop["mine"])).json()["undo_token"]
    tagged = await _labels(sessions)

    assert (await _undo(client, shop["viewer"], shop["mine"], token)).status_code == 403
    assert (await _undo(client, shop["member"], shop["theirs"], token)).status_code == 403
    # An administrator can write both projects, but the token is neither theirs nor the other project's.
    assert (await _undo(client, shop["admin"], shop["mine"], token)).status_code == 404
    assert (await _undo(client, shop["admin"], shop["theirs"], token)).status_code == 404
    assert (await _undo(client, shop["member"], shop["mine"], "never-issued-by-this-server")).status_code == 404
    assert (await _undo(client, shop["member"], shop["mine"], "short")).status_code == 422
    assert (await _undo(client, shop["member"], shop["mine"], "classify_undo:*/../etc")).status_code == 422
    assert await _labels(sessions) == tagged

    # None of the refusals used the token up: the person who tagged can still undo.
    assert (await _undo(client, shop["member"], shop["mine"], token)).json()["reverted"] == 3

    # A person's own token, named with another project they can write: the access check ran on the project in
    # the body, so the batch must be that project's.
    own = (await _classify(client, shop["admin"], shop["mine"])).json()["undo_token"]
    tagged = await _labels(sessions)
    assert (await _undo(client, shop["admin"], shop["theirs"], own)).status_code == 404
    assert await _labels(sessions) == tagged
    assert (await _undo(client, shop["admin"], shop["mine"], own)).json()["reverted"] == 3


async def test_a_classification_that_tagged_nothing_or_could_not_be_recorded_offers_no_undo(
    client, sessions, shop, unlabelled, fake_redis, monkeypatch,
):
    nothing = (await _classify(client, shop["member"], shop["mine"], suite_name="No such suite")).json()
    assert (nothing["updated"], nothing["undo_token"], nothing["undo_expires_in_seconds"]) == (0, None, None)

    async def _down(*_a, **_k):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(fake_redis, "set", _down)
    unrecorded = (await _classify(client, shop["member"], shop["mine"])).json()
    # The classification stands; it is the undo that is not offered.
    assert (unrecorded["updated"], unrecorded["undo_token"]) == (2, None)
    assert (await _labels(sessions))["blank"] == ("INFRASTRUCTURE", "human")


async def test_undo_says_try_again_when_the_record_cannot_be_read_and_changes_nothing(
    client, sessions, shop, unlabelled, fake_redis, monkeypatch,
):
    token = (await _classify(client, shop["member"], shop["mine"])).json()["undo_token"]
    tagged = await _labels(sessions)
    working = fake_redis.get

    async def _down(key, *_a, **_k):  # sign-in reads Redis too: only the undo record is out of reach
        if key.startswith("classify_undo:"):
            raise ConnectionError("redis is down")
        return await working(key)

    monkeypatch.setattr(fake_redis, "get", _down)
    refused = await _undo(client, shop["member"], shop["mine"], token)
    assert refused.status_code == 503 and "Try again" in refused.json()["detail"]
    assert await _labels(sessions) == tagged

    monkeypatch.setattr(fake_redis, "get", working)
    assert (await _undo(client, shop["member"], shop["mine"], token)).json()["reverted"] == 2


async def test_the_undo_record_expires(client, sessions, shop, unlabelled, fake_redis):
    from app.services import classify_undo_service

    token = (await _classify(client, shop["member"], shop["mine"])).json()["undo_token"]
    key = f"classify_undo:{token}"
    assert key in fake_redis._data
    # The server keeps it for an hour, not for good.
    remaining = fake_redis._expiry[key] - time.monotonic()
    assert 0 < remaining <= classify_undo_service.UNDO_TTL_SECONDS == 3600

    fake_redis._expiry[key] = time.monotonic() - 1
    assert (await _undo(client, shop["member"], shop["mine"], token)).status_code == 404
    assert (await _labels(sessions))["blank"] == ("INFRASTRUCTURE", "human")
