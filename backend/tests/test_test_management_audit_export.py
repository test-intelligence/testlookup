"""TM-4 A1 + A2: the audit trail's filters, and the export an auditor can check.

``GET /test-management/audit`` filtered by entity type and one action only, so
"what did this person change last month" needed direct database access. The
list now also takes ``actor_id``, ``entity_id``, ``from`` / ``to`` and several
``action`` values; ``GET /test-management/audit/export`` writes the same
selection as CSV or JSON with a manifest (row count, SHA-256, newest signed
checkpoint), records the download outside the trail it exports, and refuses a
selection too large to export whole.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from app.models.postgres import SettingsAuditLog, TestCaseAuditLog, UserRole
from app.routers import test_management_audit as audit_router
from app.services import test_management_audit_export as export
from app.services.canonical_json import canonical_json_bytes
from app.services.download_audit import TEST_AUDIT_EXPORT_DOWNLOADED
from app.services.test_management_query_service import audit_log_query

NOW = datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)
SIGNED = {"algorithm": "Ed25519", "key_id": "k1", "signature": "c2ln"}
SEAL = {"seq": 7, "hash": "ab" * 32, "sealed_through": "2026-11-02T09:00:00+00:00", "key_id": "k1"}


def _log(**overrides):
    base = dict(
        id=uuid.uuid4(), entity_type="test_case", entity_id=uuid.uuid4(), action="updated",
        actor_id=uuid.uuid4(), actor_name="=cmd|anna", actor_credential_kind="session",
        old_values={"title": "a"}, new_values={"title": "b"}, details="Edited; +1", reason=None,
        policy_snapshot=None, transition_from=None, transition_to=None, created_at=NOW,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _sql(statement) -> str:
    return str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


# ── A1: the filters ───────────────────────────────────────────────────────────


def test_query_applies_every_filter_and_orders_newest_first_with_a_tie_break():
    project_id, actor_id, entity_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    sql = _sql(audit_log_query(
        project_id, entity_type="test_case", actions=["updated", "deleted"], actor_id=actor_id,
        entity_id=entity_id, created_from=NOW - timedelta(days=30), created_to=NOW,
    ))
    where = sql.split("WHERE", 1)[1]
    assert f"project_id = '{project_id}'" in where
    assert "entity_type = 'test_case'" in where
    assert "action IN ('updated', 'deleted')" in where
    assert f"actor_id = '{actor_id}'" in where and f"entity_id = '{entity_id}'" in where
    assert "created_at >= '2026-10-03" in where, "'from' is inclusive"
    assert "created_at < '2026-11-02" in where, "'to' is exclusive: adjoining windows share no row"
    assert where.rstrip().endswith("ORDER BY test_case_audit_logs.created_at DESC, test_case_audit_logs.id DESC")


def test_query_with_no_filter_selects_the_whole_project():
    sql = _sql(audit_log_query(None))
    assert "WHERE" not in sql


def test_filters_normalise_actions_and_ignore_query_defaults():
    from fastapi import Query

    default = Query(None)
    assert audit_router.audit_filters(default, default, default, default, default) == ([], None, None, None, None)
    actions, *_ = audit_router.audit_filters([" updated ", "updated", "", "deleted"], None, None, None, None)
    assert actions == ["updated", "deleted"]
    assert audit_router.audit_filters("updated", None, None, None, None)[0] == ["updated"]


def test_filters_refuse_a_backwards_range_and_too_many_actions():
    with pytest.raises(HTTPException) as backwards:
        audit_router.audit_filters(None, None, None, NOW, NOW)
    assert backwards.value.status_code == 422 and backwards.value.detail == export.AUDIT_RANGE_INVALID
    with pytest.raises(HTTPException) as many:
        audit_router.audit_filters([f"a{i}" for i in range(21)], None, None, None, None)
    assert many.value.status_code == 422


# ── A2: the file ──────────────────────────────────────────────────────────────


def test_entry_has_every_column_and_utc_stamps():
    naive = _log(created_at=datetime(2026, 11, 2, 10, 0))
    item = export.entry(naive)
    assert tuple(item) == export.COLUMNS
    assert item["created_at"] == "2026-11-02T10:00:00+00:00"
    assert item["id"] == str(naive.id) and item["actor_credential_kind"] == "session"


def test_digest_is_reproducible_from_the_json_export():
    entries = [export.entry(_log()), export.entry(_log(action="deleted", new_values=None))]
    manifest = export.manifest(entries, project_id=uuid.uuid4(), filters={"action": [], "from": None}, seal=SEAL)
    document = json.loads(export.to_json(entries, manifest))
    again = hashlib.sha256()
    for item in document["entries"]:
        again.update(canonical_json_bytes(item) + b"\n")
    assert again.hexdigest() == document["manifest"]["sha256"] == manifest["sha256"]
    assert document["manifest"]["row_count"] == 2 and document["manifest"]["seal"] == SEAL
    assert document["manifest"]["filters"] == {}, "an unused filter is left out"
    # one changed value changes the digest
    document["entries"][0]["new_values"] = {"title": "c"}
    assert export.entries_digest(document["entries"]) != manifest["sha256"]


def test_the_kept_filters_select_the_same_rows_as_the_ones_given():
    """A background export stores the filters as JSON and reads them back in a worker."""
    project_id, actor_id, entity_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    given = {"entity_type": "test_case", "action": ["updated", "deleted"], "actor_id": actor_id,
             "entity_id": entity_id, "from": NOW - timedelta(days=30), "to": NOW, "page": 3}
    kept = export.clean_filters(given)
    assert tuple(kept) == export.FILTER_NAMES, "nothing but the filters"
    assert kept == json.loads(json.dumps(kept))
    assert _sql(export.selection(project_id, kept)) == _sql(audit_log_query(
        project_id, entity_type="test_case", actions=["updated", "deleted"], actor_id=actor_id,
        entity_id=entity_id, created_from=NOW - timedelta(days=30), created_to=NOW,
    ))
    assert export.clean_filters({"entity_type": "", "action": [], "actor_id": None}) == {}


def test_csv_is_spreadsheet_safe_and_keeps_json_values_readable():
    body = export.to_csv([export.entry(_log())]).decode("utf-8-sig")
    header, row = list(csv.reader(io.StringIO(body)))
    assert tuple(header) == export.COLUMNS
    cells = dict(zip(header, row))
    assert not cells["actor_name"].startswith("="), "a stored formula is written inert"
    assert "anna" in cells["actor_name"]
    assert json.loads(cells["new_values"]) == {"title": "b"}
    assert cells["policy_snapshot"] == ""


# ── A2: the route ─────────────────────────────────────────────────────────────


class _Result:
    def __init__(self, *, scalar=None, rows=()):
        self._scalar, self._rows = scalar, list(rows)

    def scalar(self):
        return self._scalar

    def scalars(self):
        return self

    def all(self):
        return self._rows


class _Session:
    """Answers the count, then the rows; records what was added and when it was committed."""

    def __init__(self, rows, total=None):
        self.rows, self.total = rows, len(rows) if total is None else total
        self.statements, self.added, self.events = [], [], []

    async def execute(self, statement, *_a, **_k):
        self.statements.append(statement)
        if len(self.statements) == 1:
            return _Result(scalar=self.total)
        return _Result(rows=self.rows)

    def add(self, row):
        self.added.append(row)
        self.events.append("add")

    async def commit(self):
        self.events.append("commit")


@pytest.fixture
def route(monkeypatch):
    from app.core import deps

    scope_calls: list = []

    async def _scope(_db, _user, raw):
        scope_calls.append(raw)
        return (uuid.UUID(raw) if raw else None), None

    async def _seal(_db):
        return SEAL

    monkeypatch.setattr(deps, "resolve_project_scope", _scope)
    async def _signature(_db, manifest_doc):
        return {**SIGNED, "manifest_sha256": export.manifest_digest(manifest_doc)}

    monkeypatch.setattr(export, "seal_head", _seal)
    monkeypatch.setattr(export, "signature", _signature)
    user = SimpleNamespace(id=uuid.uuid4(), username="lead", email=None, role=UserRole.QA_LEAD)

    async def call(session, **kwargs):
        params = dict(project_id=uuid.uuid4(), format="json", entity_type=None, action=None, actor_id=None,
                      entity_id=None, created_from=None, created_to=None)
        params.update(kwargs)
        return await audit_router.export_audit_log(**params, db=session, current_user=user), params

    return call, scope_calls, user


@pytest.mark.asyncio
async def test_export_writes_the_manifest_and_records_the_download_before_answering(route):
    call, scope_calls, user = route
    session = _Session([_log(), _log(action="deleted")])
    response, params = await call(session, action=["updated", "deleted"])
    document = json.loads(response.body)
    assert scope_calls == [str(params["project_id"])]
    assert document["manifest"]["row_count"] == 2
    assert document["manifest"]["filters"] == {"action": ["updated", "deleted"]}
    assert document["signature"] == {**SIGNED, "manifest_sha256": export.manifest_digest(document["manifest"])}
    assert response.headers["x-audit-export-sha256"] == document["manifest"]["sha256"]
    assert response.headers["x-audit-export-rows"] == "2"
    assert response.headers["x-audit-export-seal-seq"] == "7"
    # recorded outside the trail it exports, and committed
    (recorded,) = session.added
    assert isinstance(recorded, SettingsAuditLog) and not isinstance(recorded, TestCaseAuditLog)
    assert recorded.action == TEST_AUDIT_EXPORT_DOWNLOADED and recorded.actor_id == user.id
    assert f"sha256={document['manifest']['sha256']}" in recorded.changed_fields
    assert session.events == ["add", "commit"]
    assert f"project_id = '{params['project_id']}'" in _sql(session.statements[-1])


@pytest.mark.asyncio
async def test_export_csv_carries_the_manifest_in_headers(route):
    call, _calls, _user = route
    response, _ = await call(_Session([_log()]), format="CSV")
    assert response.media_type.startswith("text/csv")
    assert "test-management-audit.csv" in response.headers["content-disposition"]
    assert len(response.headers["x-audit-export-sha256"]) == 64


@pytest.mark.asyncio
async def test_export_refuses_a_selection_it_cannot_write_whole_and_records_nothing(route):
    call, _calls, _user = route
    session = _Session([], total=export.AUDIT_EXPORT_MAX_ROWS + 1)
    with pytest.raises(HTTPException) as refused:
        await call(session)
    detail = refused.value.detail
    assert refused.value.status_code == 422
    # The code is what the Audit tab goes on to the background export from.
    assert (detail["code"], detail["rows"], detail["limit"]) == ("export_too_large", 50_001, 50_000)
    assert detail["message"].startswith("50,001 audit entries match: a direct export holds at most 50,000.")
    assert session.added == [] and session.events == []

    # Exactly the limit is one it can.
    at_the_limit = _Session([_log()], total=export.AUDIT_EXPORT_MAX_ROWS)
    await call(at_the_limit)
    assert at_the_limit.events == ["add", "commit"]


@pytest.mark.asyncio
async def test_an_agent_exports_no_trail_of_a_project_that_hides_cases_from_agents(monkeypatch):
    """The worker has no request, so the job reads the rule itself, as the case exports do."""
    from app.core import agent_principals
    from app.services import test_case_export_job_service as jobs

    class _Hides:
        async def scalar(self, _statement):
            return True

    project_id = uuid.uuid4()
    monkeypatch.setattr(agent_principals, "is_agent", lambda user: user == "agent")
    with pytest.raises(HTTPException) as refused:
        await jobs.filtered_statement(_Hides(), "agent", kind="audit", project_id=project_id, filters={})
    assert refused.value.status_code == 403
    person = await jobs.filtered_statement(_Hides(), "person", kind="audit", project_id=project_id, filters={})
    assert f"project_id = '{project_id}'" in _sql(person)


@pytest.mark.asyncio
async def test_export_needs_a_project_and_a_known_format(route):
    call, scope_calls, _user = route
    with pytest.raises(HTTPException) as no_project:
        await call(_Session([]), project_id=None)
    assert no_project.value.detail == export.AUDIT_EXPORT_NEEDS_PROJECT
    with pytest.raises(HTTPException) as bad_format:
        await call(_Session([]), format="xlsx")
    assert bad_format.value.detail == export.AUDIT_EXPORT_FORMAT_INVALID
    assert len(scope_calls) == 2, "the scope check ran before either refusal"


def test_export_route_needs_a_lead():
    from app.main import app

    route = next(r for r in app.routes if getattr(r, "path", "") == "/api/v1/test-management/audit/export")
    names = {getattr(d.call, "__qualname__", "") for d in route.dependant.dependencies}
    assert any("require_role" in name for name in names), names


def test_the_manifest_headers_are_readable_by_a_browser_on_another_origin() -> None:
    """The Audit tab shows the count, the digest and the checkpoint from these headers.

    A browser hides every response header the server does not expose, so a
    deployment whose UI and API are on different origins would show a download
    with no manifest.
    """
    from starlette.middleware.cors import CORSMiddleware

    from app.main import app

    exposed: set[str] = set()
    for middleware in app.user_middleware:
        if middleware.cls is CORSMiddleware:
            exposed = set(middleware.kwargs.get("expose_headers", ()))
    for header in (
        "X-Audit-Export-Rows", "X-Audit-Export-SHA256", "X-Audit-Export-Seal-Seq", "X-Audit-Export-Seal-Hash",
    ):
        assert header in exposed, header
