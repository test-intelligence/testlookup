"""W24 ADM-05 — the project import (``project_import_service``), without a database.

* Every refusal happens BEFORE the first write: a recording session sees only
  SELECTs (no INSERT / UPDATE / DELETE, no ``add`` / ``flush``) and the
  progress callbacks never run.
* The name / slug ladder, users by USERNAME only, the I-7 active-release
  cases, ``REVIEW_RESET_STATES`` → draft, the inert values, the FK remap.
* Open point 7 (imported workflow definitions) is pinned at the bottom.

The live round trip is ``tests/integration/test_project_import_postgres.py``.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import io
import json
import uuid
import zipfile
from types import SimpleNamespace
from typing import Any, Callable, Optional

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy.sql.selectable import Select

from app.services import compliance_signing
from app.services import project_export_vocab as vocab
from app.services import project_import_service as svc
from app.services.project_export_entities import spec_for
from app.services.project_import_service import ProjectImportFailed

# ── archive builder ──────────────────────────────────────────────────────────


def _project_row(**overrides: Any) -> dict[str, Any]:
    row = {"description": "Payments catalogue", "tags": ["payments"], "manager_user_id": None,
           "default_qa_lead_user_id": None, "require_case_review": False}
    row.update(overrides)
    return row


def _jsonl(rows: list[dict[str, Any]]) -> bytes:
    return b"".join(
        json.dumps(r, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8") + b"\n" for r in rows
    )


def build_archive(
    entities: Optional[dict[str, list[dict[str, Any]]]] = None,
    *,
    directory: Optional[list[dict[str, Any]]] = None,
    manifest_patch: Optional[dict[str, Any]] = None,
    entity_patch: Optional[dict[str, dict[str, Any]]] = None,
    extra_members: Optional[dict[str, bytes]] = None,
    sign_with: Optional[Ed25519PrivateKey] = None,
    after_sign: Optional[Callable[[dict[str, bytes]], None]] = None,
) -> bytes:
    """A project export shaped like contract §1.3 (members, manifest, optional signature)."""
    entities = {"projects": [_project_row()], **(entities or {})}
    members: dict[str, bytes] = {}
    listed: dict[str, dict[str, Any]] = {}
    for table, rows in entities.items():
        if rows:
            members[f"entities/{table}/part-0001.jsonl"] = _jsonl(rows)
        listed[table] = {"rows": len(rows), "parts": 1 if rows else 0}
    for table, patch in (entity_patch or {}).items():
        listed.setdefault(table, {}).update(patch)
    members["directory/users.jsonl"] = _jsonl(directory or [])
    members["README.txt"] = b"Settings and catalog of one project.\n"
    members.update(extra_members or {})
    manifest: dict[str, Any] = {
        "format_version": 1,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "project_id": str(uuid.uuid4()),
        "files": [
            {"name": n, "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()} for n, b in sorted(members.items())
        ],
        "scope": "project",
        "format": vocab.ARCHIVE_FORMAT,
        "schema_version": vocab.CATALOG_SCHEMA_VERSION,
        "source": {"app_version": "9.9.9", "host": None},
        "project": {"name": "Payment Service", "slug": "payment-service"},
        "entities": listed,
    }
    manifest.update(manifest_patch or {})
    members["manifest.json"] = json.dumps(manifest, sort_keys=True).encode("utf-8")
    if sign_with is not None:
        public = sign_with.public_key()
        key_id = compliance_signing.key_id_for(public)
        digest = hashlib.sha256(members["manifest.json"]).hexdigest()
        pack_id = str(uuid.uuid4())
        statement = compliance_signing.statement_bytes(pack_id=pack_id, manifest_sha256=digest, key_id=key_id)
        members["signature.json"] = json.dumps({
            "format_version": 1, "algorithm": compliance_signing.SIGNING_ALGORITHM,
            "statement": compliance_signing.STATEMENT_LABEL, "pack_id": pack_id, "manifest_sha256": digest,
            "key_id": key_id, "signed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "signature": base64.b64encode(sign_with.sign(statement)).decode("ascii"),
        }).encode("utf-8")
    if after_sign is not None:
        after_sign(members)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _public_keys(key: Ed25519PrivateKey) -> dict[str, str]:
    public = key.public_key()
    return {compliance_signing.key_id_for(public): compliance_signing.public_key_pem(public)}


# ── a recording session, a storage double ────────────────────────────────────


class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)

    def scalars(self) -> "_Result":
        return _Result([r[0] if isinstance(r, tuple) else r for r in self._rows])

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self) -> Any:
        return self.scalars().first()


class RecordingSession:
    """Answers SELECTs from ``answers(sql_text)``; records every statement and every write."""

    def __init__(self, answers: Optional[Callable[[str], list[Any]]] = None) -> None:
        self.answers = answers or (lambda _sql: [])
        self.statements: list[str] = []
        self.writes: list[str] = []

    async def execute(self, statement: Any, params: Any = None) -> _Result:
        sql = str(statement)
        self.statements.append(sql)
        if not isinstance(statement, Select):
            self.writes.append(sql.split()[0].upper())
        return _Result(self.answers(sql))

    def add(self, obj: Any) -> None:
        self.writes.append(f"add {type(obj).__name__}")

    async def flush(self) -> None:
        self.writes.append("flush")

    async def get(self, *_args: Any, **_kwargs: Any) -> Any:
        return None


class FakeStorage:
    def __init__(self, blob: Optional[bytes] = None) -> None:
        self.blob = blob
        self.puts: list[tuple[str, int, Optional[str]]] = []

    async def stream_object(self, key: str, bucket: Optional[str] = None):
        if self.blob is None:
            raise FileNotFoundError(key)
        for start in range(0, len(self.blob), 7000):
            yield self.blob[start:start + 7000]

    async def put_object_stream(self, key: str, fileobj: Any, *, size: int, content_type: str = "", bucket: Optional[str] = None) -> None:
        fileobj.seek(0)
        assert len(fileobj.read()) == size
        self.puts.append((key, size, bucket))


# ── run_import refusals: everything is refused before the first write ────────


def _answers(*, keys: Optional[dict[str, str]] = None, taken: tuple[str, ...] = ()) -> Callable[[str], list[Any]]:
    def answer(sql: str) -> list[Any]:
        if "compliance_signing_keys" in sql:
            return list((keys or {}).items())
        if "FROM projects" in sql and "lower(projects.name)" in sql:
            return [(name.lower(),) for name in taken]
        return []
    return answer


async def _refused(
    blob: Optional[bytes], *, keys: Optional[dict[str, str]] = None, taken: tuple[str, ...] = (),
    project_name: Optional[str] = None,
) -> tuple[ProjectImportFailed, RecordingSession, list[Any]]:
    session = RecordingSession(_answers(keys=keys, taken=taken))
    calls: list[Any] = []

    async def on_table(done: int, total: int) -> None:
        calls.append(("table", done, total))

    async def on_manifest(name: str, total: int) -> None:
        calls.append(("manifest", total))

    job = SimpleNamespace(id=uuid.uuid4(), project_name=project_name, storage_key="project-imports/x.zip")
    actor = SimpleNamespace(id=uuid.uuid4(), role="admin", username="importer")
    with pytest.raises(ProjectImportFailed) as ei:
        await svc.run_import(
            session, job=job, storage=FakeStorage(blob), actor=actor,
            now=dt.datetime.now(dt.timezone.utc), on_table=on_table, on_manifest=on_manifest,
        )
    return ei.value, session, calls


def _assert_nothing_written(session: RecordingSession, calls: list[Any]) -> None:
    assert session.writes == [], f"a write ran before the refusal: {session.writes}"
    assert all(sql.lstrip().upper().startswith("SELECT") for sql in session.statements)
    assert calls == []


def _suite(**overrides: Any) -> dict[str, Any]:
    row = {"id": str(uuid.uuid4()), "name": "Checkout", "description": "Checkout flows"}
    row.update(overrides)
    return row


def _flip_part(members: dict[str, bytes]) -> None:
    members["entities/test_suites/part-0001.jsonl"] = members["entities/test_suites/part-0001.jsonl"].replace(
        b"Checkout flows", b"Checkout flowz"
    )


def _edit_manifest(members: dict[str, bytes]) -> None:
    manifest = json.loads(members["manifest.json"])
    manifest["project"]["name"] = "Someone Else's Service"
    members["manifest.json"] = json.dumps(manifest, sort_keys=True).encode("utf-8")


def _drop_manifest(members: dict[str, bytes]) -> None:
    del members["manifest.json"]


_KEY = Ed25519PrivateKey.generate()

# (id, archive builder, the code, a fragment of the sentence)
_REFUSALS: list[tuple[str, Callable[[], bytes], str, str]] = [
    ("not-a-zip", lambda: b"PK\x03\x04 this is not a zip", "not_a_zip", "not a valid ZIP"),
    ("byte-flipped-part", lambda: build_archive({"test_suites": [_suite()]}, after_sign=_flip_part),
     "tampered", "a member was changed"),
    ("manifest-edited-after-signing",
     lambda: build_archive({"test_suites": [_suite()]}, sign_with=_KEY, after_sign=_edit_manifest),
     "signature_invalid", "signature is not valid"),
    ("zip-slip-member", lambda: build_archive(extra_members={"../evil": b"x"}), "unsafe_archive", "unsafe path"),
    ("ratio-bomb", lambda: build_archive(extra_members={"bomb.bin": b"\x00" * (2 * 1024 * 1024)}),
     "unsafe_archive", "compression ratio"),
    ("schema-newer", lambda: build_archive(manifest_patch={"schema_version": 6}), "schema_newer", "(schema 6)"),
    ("schema-not-an-int", lambda: build_archive(manifest_patch={"schema_version": "1"}), "schema_unknown", "schema"),
    ("retention-archive", lambda: build_archive(manifest_patch={"scope": "runs", "format": None}),
     "not_a_project_export", "not a TestLookup project export"),
    ("no-manifest", lambda: build_archive(after_sign=_drop_manifest), "not_a_project_export", "manifest.json"),
    ("unexpected-member", lambda: build_archive(extra_members={"notes.txt": b"hello"}),
     "tampered", "an unexpected member"),
    ("unknown-entity", lambda: build_archive({"test_runs": [{"id": str(uuid.uuid4())}]}),
     "unknown_entity", "contains test_runs"),
    ("unknown-column-listed", lambda: build_archive(
        {"test_suites": [_suite()]}, entity_patch={"test_suites": {"columns": ["name", "added_later"]}}),
     "unknown_column", "test_suites.added_later"),
    ("unknown-column-in-row", lambda: build_archive({"test_suites": [_suite(added_later=1)]}),
     "unknown_column", "test_suites.added_later"),
    ("duplicate-natural-key", lambda: build_archive({"test_suites": [_suite(), _suite()]}),
     "invalid_row", "test_suites row 2 in entities/test_suites/part-0001.jsonl is not valid (duplicate name)"),
    ("row-count-differs", lambda: build_archive({"test_suites": [_suite()]}, entity_patch={"test_suites": {"rows": 5}}),
     "tampered", "a row count differs"),
    ("listed-part-missing",
     lambda: build_archive({"test_suites": [_suite()]}, entity_patch={"test_suites": {"parts": 2}}),
     "tampered", "a listed part is missing"),
    ("two-project-rows", lambda: build_archive({"projects": [_project_row(), _project_row()]}),
     "invalid_row", "projects row 2"),
    ("directory-carries-an-email", lambda: build_archive(directory=[
        {"id": str(uuid.uuid4()), "username": "ana", "full_name": None, "email": "ana@example.test"}]),
     "invalid_row", "users row 1 in directory/users.jsonl is not valid (email)"),
]


@pytest.mark.parametrize(("builder", "code", "fragment"), [r[1:] for r in _REFUSALS], ids=[r[0] for r in _REFUSALS])
async def test_every_refusal_happens_before_any_write(builder, code, fragment):
    failure, session, calls = await _refused(builder(), keys=_public_keys(_KEY))
    assert failure.code == code
    assert fragment in failure.message
    assert str(failure) == code                      # a logged exception carries the code only
    _assert_nothing_written(session, calls)


async def test_a_wrong_type_names_entity_line_file_and_field_never_the_value():
    sentinel = "SENTINELnotAnIntegerXyzzy"
    blob = build_archive({"managed_test_cases": [
        {"id": str(uuid.uuid4()), "title": "Pays by card"},
        {"id": str(uuid.uuid4()), "title": "Refunds", "version": sentinel},
    ]})
    failure, session, calls = await _refused(blob)
    assert failure.code == "invalid_row"
    assert failure.message == vocab.ERROR_SENTENCES["invalid_row"].format(
        entity="managed_test_cases", line=2, file="entities/managed_test_cases/part-0001.jsonl", field="version",
    )
    assert sentinel not in failure.message and sentinel not in repr(failure.fmt)
    _assert_nothing_written(session, calls)


async def test_schema_newer_names_both_versions():
    failure, _session, _calls = await _refused(build_archive(manifest_patch={"schema_version": 7}))
    assert failure.message == vocab.ERROR_SENTENCES["schema_newer"].format(found=7, supported="1, 2, 3, 4, 5")


async def test_a_supplied_name_already_taken_is_refused_by_selects_only():
    failure, session, calls = await _refused(build_archive(), taken=("Payments Copy",), project_name="payments copy")
    assert failure.code == "name_taken"
    assert failure.message == vocab.ERROR_SENTENCES["name_taken"].format(name="payments copy")
    _assert_nothing_written(session, calls)


async def test_a_missing_upload_object_is_interrupted():
    failure, session, calls = await _refused(None)
    assert failure.code == "interrupted"
    _assert_nothing_written(session, calls)


# ── what I-2 accepts ─────────────────────────────────────────────────────────


def _preflight(blob: bytes, keys: Optional[dict[str, str]] = None) -> Any:
    spool = io.BytesIO(blob)
    return svc._preflight_sync(spool, keys or {})


@pytest.mark.parametrize(
    ("signer", "known", "expected"),
    [(True, True, "valid"), (True, False, "unknown_key"), (False, False, "unsigned")],
    ids=["this-deployment", "another-deployment", "unsigned"],
)
def test_signature_rule_accepts_valid_unknown_key_and_unsigned(signer, known, expected):
    blob = build_archive({"test_suites": [_suite()]}, sign_with=_KEY if signer else None)
    pre = _preflight(blob, _public_keys(_KEY) if known else {})
    assert pre.signature == expected
    assert (pre.source_name, pre.source_slug, pre.rows["test_suites"]) == ("Payment Service", "payment-service", 1)


def test_the_directory_maps_source_ids_to_lower_case_usernames_only():
    ana, bo = uuid.uuid4(), uuid.uuid4()
    pre = _preflight(build_archive(directory=[
        {"id": str(ana), "username": "Ana.Lima", "full_name": "Ana Lima"},
        {"id": str(bo), "username": "bo", "full_name": None},
    ]))
    assert pre.directory == {ana: "ana.lima", bo: "bo"}


async def test_users_map_by_username_to_active_users_only():
    ana, gone = uuid.uuid4(), uuid.uuid4()
    target = uuid.uuid4()
    seen: list[str] = []

    def answer(sql: str) -> list[Any]:
        seen.append(sql)
        return [(target, "ana.lima")]

    mapped = await svc._map_users(RecordingSession(answer), {ana: "ana.lima", gone: "left.the.company"})
    assert mapped == {ana: target}
    assert len(seen) == 1 and "lower(users.username) IN" in seen[0] and "users.is_active IS true" in seen[0]
    assert "email" not in seen[0]


# ── I-4: the name and slug ladders ───────────────────────────────────────────


def test_name_ladder_starts_with_imported_then_numbers():
    candidates = svc.name_candidates("Payment Service")
    assert candidates[:3] == ["Payment Service (imported)", "Payment Service (imported 2)", "Payment Service (imported 3)"]
    assert candidates[-1] == "Payment Service (imported 50)" and len(candidates) == 50
    assert svc.pick_free(candidates, {"payment service (imported)"}) == "Payment Service (imported 2)"
    assert svc.pick_free(candidates, {c.lower() for c in candidates}) is None


def test_a_long_source_name_is_trimmed_to_fit():
    candidates = svc.name_candidates("N" * 255)
    assert all(len(c) <= 255 for c in candidates)
    assert candidates[0].endswith(" (imported)") and candidates[49].endswith(" (imported 50)")


async def test_choose_name_walks_the_ladder_and_refuses_after_fifty():
    taken = ("Payment Service (imported)", "payment service (imported 2)")
    session = RecordingSession(_answers(taken=taken))
    assert await svc.choose_name(session, requested=None, source_name="Payment Service") == "Payment Service (imported 3)"
    everything = tuple(svc.name_candidates("Payment Service"))
    with pytest.raises(ProjectImportFailed) as ei:
        await svc.choose_name(RecordingSession(_answers(taken=everything)), requested=None, source_name="Payment Service")
    assert ei.value.code == "name_taken"
    assert await svc.choose_name(RecordingSession(), requested="My Copy", source_name="Payment Service") == "My Copy"


def test_slug_ladder_and_reslugify():
    assert svc.slug_candidates("payment-service")[:2] == ["payment-service-imported", "payment-service-imported-2"]
    assert svc.slug_candidates("Payment Service!")[0] == "payment-service-imported"
    assert svc.slug_candidates("!!!")[0] == "project-imported"
    long = svc.slug_candidates("a" * 100)
    assert all(len(s) <= 100 and svc._SLUG.match(s) for s in long)


async def test_choose_slug_skips_slugs_any_project_holds():
    session = RecordingSession(lambda sql: [("payment-service-imported",)] if "projects.slug IN" in sql else [])
    assert await svc.choose_slug(session, source_slug="payment-service") == "payment-service-imported-2"


@pytest.mark.parametrize(("raw", "expected"), [(None, None), ("   ", None), ("  My Copy ", "My Copy")])
def test_clean_name(raw, expected):
    assert svc.clean_name(raw) == expected


@pytest.mark.parametrize("raw", ["x", "y" * 256])
def test_clean_name_refuses_out_of_bounds(raw):
    with pytest.raises(ProjectImportFailed) as ei:
        svc.clean_name(raw)
    assert ei.value.code == "name_invalid"


def test_client_token_must_be_a_uuid():
    token = uuid.uuid4()
    assert svc.parse_client_token(str(token)) == token
    with pytest.raises(ProjectImportFailed) as ei:
        svc.parse_client_token("not-a-token")
    assert ei.value.code == "client_token_invalid"


# ── I-5: one row through the remap ───────────────────────────────────────────


def _ctx(**overrides: Any) -> Any:
    fields = {"project_id": uuid.uuid4(), "actor_id": uuid.uuid4(), "now": dt.datetime.now(dt.timezone.utc),
              "user_map": {}, "release_keeper": None}
    fields.update(overrides)
    return svc._Context(**fields)


def test_fks_resolve_through_the_remap_and_unresolved_ones_are_counted():
    ctx = _ctx()
    suite_src, suite_new = uuid.uuid4(), uuid.uuid4()
    ctx.remap["test_suites"] = {suite_src: suite_new}
    case = svc.transform_row(ctx, spec_for("managed_test_cases"), {"id": uuid.uuid4(), "title": "T", "test_suite_id": suite_src})
    assert case["test_suite_id"] == suite_new and case["project_id"] == ctx.project_id
    orphan = svc.transform_row(ctx, spec_for("managed_test_cases"), {"id": uuid.uuid4(), "title": "T", "test_suite_id": uuid.uuid4()})
    assert orphan["test_suite_id"] is None                       # optional fk → NULL
    version_src = uuid.uuid4()
    skipped = svc.transform_row(ctx, spec_for("test_case_versions"), {
        "id": version_src, "test_case_id": uuid.uuid4(), "version": 1, "title": "T", "status": "draft"})
    assert skipped is None and version_src not in ctx.remap.get("test_case_versions", {})   # its children skip too
    assert ctx.cleared[("managed_test_cases", "test_suite_id", "row_unresolved")] == 1
    assert ctx.skipped[("test_case_versions", "test_case_id", "row_unresolved")] == 1


def test_ids_are_fresh_and_remembered_and_project_id_is_the_new_project():
    ctx = _ctx()
    source = uuid.uuid4()
    row = svc.transform_row(ctx, spec_for("test_suites"), {"id": source, "name": "S", "project_id": uuid.uuid4()})
    assert row["id"] != source and ctx.remap["test_suites"][source] == row["id"]
    assert row["project_id"] == ctx.project_id


def test_authorship_maps_by_username_and_assignments_are_cleared():
    author_src, author_new, gone = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    ctx = _ctx(user_map={author_src: author_new})
    row = svc.transform_row(ctx, spec_for("managed_test_cases"), {
        "id": uuid.uuid4(), "title": "T", "author_id": author_src, "approved_by_id": gone,
        "assignee_id": author_src, "reviewer_id": None,
    })
    assert (row["author_id"], row["approved_by_id"], row["assignee_id"], row["reviewer_id"]) == (author_new, None, None, None)
    assert ctx.cleared[("managed_test_cases", "approved_by_id", "user_not_found")] == 1
    assert ctx.cleared[("managed_test_cases", "assignee_id", "assignment")] == 1
    assert ("managed_test_cases", "reviewer_id", "assignment") not in ctx.cleared


def test_a_not_null_author_falls_back_to_the_importer():
    ctx = _ctx()
    row = svc.transform_row(ctx, spec_for("release_gate_policies"), {
        "id": uuid.uuid4(), "version": 1, "name": "P", "rules": {}, "created_by": uuid.uuid4()})
    assert row["created_by"] == ctx.actor_id
    assert ctx.cleared[("release_gate_policies", "created_by", "user_not_found")] == 1


def test_senders_arrive_switched_off_and_cadences_paused():
    from app.services.project_export_entities import WEBHOOK_PAUSED_BY_PERSON

    ctx = _ctx()
    hook = svc.transform_row(ctx, spec_for("webhook_subscriptions"), {
        "id": uuid.uuid4(), "name": "ops", "target_url": "https://hooks.example.test/in", "enabled": True,
        "has_secret": True})
    assert (hook["enabled"], hook["has_secret"], hook["disabled_reason"], hook["disabled_at"]) == (
        False, False, WEBHOOK_PAUSED_BY_PERSON, ctx.now)
    channel = svc.transform_row(ctx, spec_for("team_notification_channels"), {
        "id": uuid.uuid4(), "team_name": "payments", "channel_type": "slack", "target": "[REDACTED]", "is_active": True})
    assert channel["is_active"] is False
    cadence = svc.transform_row(ctx, spec_for("run_cadences"), {
        "id": uuid.uuid4(), "mode": "daily", "timezone": "UTC", "effective_from": ctx.now - dt.timedelta(days=30),
        "checked_through": ctx.now - dt.timedelta(days=1)})
    assert cadence["paused_at"] == ctx.now and cadence["paused_reason"] == vocab.IMPORTED_PAUSE_REASON
    assert cadence["paused_until"] == ctx.now + dt.timedelta(days=vocab.IMPORTED_PAUSE_DAYS)
    assert cadence["paused_by_id"] == ctx.actor_id and cadence["checked_through"] == ctx.now
    for spec, row in (("quarantine_lifecycle_policies", {"auto_create_defect": True}),
                      ("notification_transition_policies", {"transitions_enabled": True, "per_run_events_enabled": True}),
                      ("github_integrations", {"repo_owner": "o", "repo_name": "r", "enabled": True, "has_pat": True}),
                      ("gitlab_integrations", {"enabled": True, "has_pat": True, "commit_status_enabled": True})):
        out = svc.transform_row(ctx, spec_for(spec), {"id": uuid.uuid4(), **row})
        assert all(out[column] is False for column in spec_for(spec).inert), spec
    assert ctx.switched_off == {
        "webhook_subscriptions": 1, "team_notification_channels": 1, "run_cadences": 1,
        "quarantine_lifecycle_policies": 1, "notification_transition_policies": 1,
        "github_integrations": 1, "gitlab_integrations": 1,
    }


@pytest.mark.parametrize("status", vocab.REVIEW_RESET_STATES)
def test_cases_in_review_arrive_as_draft(status):
    ctx = _ctx()
    row = svc.transform_row(ctx, spec_for("managed_test_cases"), {"id": uuid.uuid4(), "title": "T", "status": status})
    assert row["status"] == "draft" and ctx.switched_off["managed_test_cases.review_reset"] == 1


def test_an_approved_case_keeps_its_status_and_version():
    ctx = _ctx()
    row = svc.transform_row(ctx, spec_for("managed_test_cases"), {
        "id": uuid.uuid4(), "title": "T", "status": "approved", "version": 4})
    assert (row["status"], row["version"]) == ("approved", 4) and not ctx.switched_off


def test_dismissed_pairs_are_reordered_on_the_new_ids():
    ctx = _ctx()
    a, b = uuid.uuid4(), uuid.uuid4()
    low, high = sorted([uuid.uuid4(), uuid.uuid4()])
    ctx.remap["managed_test_cases"] = {a: high, b: low}
    row = svc.transform_row(ctx, spec_for("dismissed_duplicate_pairs"), {"id": uuid.uuid4(), "case_a_id": a, "case_b_id": b})
    assert (row["case_a_id"], row["case_b_id"]) == (low, high)


# ── I-6 / I-7: self references and the one active release ────────────────────


def _release(name: str, *, active: bool, activated: Optional[dt.datetime] = None, **extra: Any) -> dict[str, Any]:
    return {"id": str(uuid.uuid4()), "name": name, "is_active": active,
            "activated_at": activated.isoformat() if activated else None, **extra}


def test_the_latest_activated_release_is_the_keeper():
    now = dt.datetime.now(dt.timezone.utc)
    old, new, idle = (_release("R1", active=True, activated=now - dt.timedelta(days=90)),
                      _release("R2", active=True, activated=now - dt.timedelta(days=2)),
                      _release("R3", active=False))
    pre = _preflight(build_archive({"releases": [old, new, idle]}))
    assert pre.release_keeper == uuid.UUID(new["id"])


@pytest.mark.parametrize(
    ("actives", "kept", "deactivated"),
    [(1, True, 0), (3, True, 2), (0, False, 0)],
    ids=["exactly-one", "a-crafted-archive-with-three", "none-so-provisioning-adds-one"],
)
def test_one_active_release_after_the_import(actives, kept, deactivated):
    sources = [uuid.uuid4() for _ in range(max(actives, 1))]
    ctx = _ctx(release_keeper=sources[-1] if actives else None)
    rows = [
        svc.transform_row(ctx, spec_for("releases"), {"id": src, "name": f"R{i}", "is_active": i < actives})
        for i, src in enumerate(sources)
    ]
    assert sum(1 for r in rows if r["is_active"]) == (1 if actives else 0)
    assert ctx.active_release_kept is kept               # False → run_import calls ensure_active_release_for_new_project
    assert ctx.switched_off.get("releases.deactivated", 0) == deactivated


async def test_self_references_are_set_in_a_second_pass():
    ctx = _ctx()
    base_src, child_src = uuid.uuid4(), uuid.uuid4()
    base = svc.transform_row(ctx, spec_for("releases"), {"id": base_src, "name": "R1"})
    child = svc.transform_row(ctx, spec_for("releases"), {"id": child_src, "name": "R2", "baseline_release_id": base_src})
    lost = svc.transform_row(ctx, spec_for("releases"), {"id": uuid.uuid4(), "name": "R3", "baseline_release_id": uuid.uuid4()})
    assert child["baseline_release_id"] is None and lost["baseline_release_id"] is None   # inserted NULL first
    session = RecordingSession()
    await svc._second_pass(session, ctx)
    assert session.writes == ["UPDATE"]
    assert ctx.cleared[("releases", "baseline_release_id", "row_unresolved")] == 1
    assert ctx.self_pending[("releases", "baseline_release_id")][0] == (child["id"], base_src)
    assert ctx.remap["releases"][base_src] == base["id"]


async def test_batches_insert_once_per_column_set_and_json_none_is_sql_null():
    from app.models.postgres import Base

    table = Base.metadata.tables["managed_test_cases"]
    assert svc._bind_type(table.c.steps).none_as_null is True
    session = RecordingSession()
    await svc._insert_batch(session, table, [
        {"id": uuid.uuid4(), "title": "a"}, {"id": uuid.uuid4(), "title": "b"}, {"id": uuid.uuid4(), "title": "c", "steps": None},
    ])
    assert session.writes == ["INSERT", "INSERT"]


def test_every_user_reference_is_nullable_but_the_one_with_a_fallback():
    from app.models.postgres import Base
    from app.services.project_export_entities import plan

    not_null = sorted(
        f"{spec.table}.{column}"
        for spec in plan() for column in (*spec.user_refs, *spec.cleared)
        if not Base.metadata.tables[spec.table].c[column].nullable
    )
    assert not_null == ["release_gate_policies.created_by"]   # transform_row falls back to the importer


# ── open point 7: imported workflow definitions stay published ───────────────


def test_open_point_7_a_published_definition_without_eval_evidence_is_selectable_and_runnable():
    """Evidence (read 2026-10-30): the run path never reads eval evidence.

    * ``agents/workflow.py:3574-3591`` — a run that names no workflow calls
      ``workflow_default_service.resolve_run_workflow`` then
      ``workflow_definition_service.get_published_definition``;
    * ``workflow_definition_service.py:321-356`` — ``get_published_definition``
      filters ``status == 'published'`` only;
    * ``workflow_default_service.py:83-99, 113-147`` — the default resolves when
      the published definition exists, is built on the base and parses;
    * ``routers/agents.py:385-393`` — a NAMED workflow resolves the same way;
    * ``workflow_evaluation_service.py:957-977`` — the publish gate refuses only a
      measured ``fail``; NULL evidence ("insufficient evidence remains visible") passes.

    So the contract's rule stands: ``published`` with the eval columns dropped
    (NULL), and ``project_workflow_defaults`` copied verbatim.
    """
    import inspect

    from app.services import workflow_default_service, workflow_definition_service, workflow_evaluation_service

    for fn in (workflow_definition_service.get_published_definition,
               workflow_default_service.resolve_run_workflow,
               workflow_default_service._unavailable_reason):
        assert "eval_" not in inspect.getsource(fn), f"{fn.__name__} now reads eval evidence: revisit the import"
    workflow_evaluation_service.enforce_publish_gate(
        SimpleNamespace(eval_verdict=None), accept_regression=False, reason=None, accepted_by=None,
    )

    ctx = _ctx()
    published_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=3)
    source_project = str(uuid.uuid4())
    row = svc.transform_row(ctx, spec_for("workflow_definitions"), {
        "id": uuid.uuid4(), "workflow_id": "wf.payments", "version": 2, "name": "Payments", "base": "offline",
        "definition": {"workflow_id": "wf.payments", "project_id": source_project, "steps": []},
        "status": "published", "published_at": published_at,
    })
    assert (row["status"], row["published_at"]) == ("published", published_at)
    assert row["definition"]["project_id"] == str(ctx.project_id)       # no source id survives in the document
    assert not any(column.startswith("eval_") or column == "evaluated_at" for column in row)
    default = svc.transform_row(ctx, spec_for("project_workflow_defaults"), {
        "base": "offline", "workflow_id": "wf.payments", "workflow_version": 2})
    assert (default["workflow_id"], default["project_id"]) == ("wf.payments", ctx.project_id)


# ── I-0: accept_upload (the route's half) ────────────────────────────────────


class FakeUpload:
    def __init__(self, data: bytes, chunk: int = 4096) -> None:
        self.data, self.chunk, self.reads, self.offset = data, chunk, 0, 0

    async def read(self, size: int = -1) -> bytes:
        self.reads += 1
        step = self.chunk if size < 0 else min(size, self.chunk)
        out = self.data[self.offset:self.offset + step]
        self.offset += len(out)
        return out


@pytest.fixture
def created_jobs(monkeypatch):
    calls: list[dict[str, Any]] = []

    async def fake_create_import_job(db, *, actor, client_token, project_name):
        calls.append({"client_token": client_token, "project_name": project_name})
        return SimpleNamespace(id=uuid.uuid4(), storage_key=None, bytes=None), True

    monkeypatch.setattr("app.services.project_data_job_service.create_import_job", fake_create_import_job)
    return calls


def _actor() -> Any:
    return SimpleNamespace(id=uuid.uuid4(), role="admin", username="importer")


@pytest.mark.parametrize(
    ("payload", "code"),
    [(b"PK\x03\x04" + b"z" * 2000, "upload_too_large"), (b"", "upload_empty"), (b"<xml>not a zip</xml>", "not_a_zip")],
    ids=["over-the-cap", "empty", "no-zip-magic"],
)
async def test_an_upload_is_refused_before_a_job_row_exists(monkeypatch, created_jobs, payload, code):
    monkeypatch.setattr(svc.vocab, "IMPORT_UPLOAD_MAX_BYTES", 1000)
    storage, session = FakeStorage(), RecordingSession()
    with pytest.raises(ProjectImportFailed) as ei:
        await svc.accept_upload(session, storage, file=FakeUpload(payload), name=None,
                                client_token=uuid.uuid4(), actor=_actor())
    assert ei.value.code == code and svc.ROUTE_STATUS[code] in (413, 422)
    assert created_jobs == [] and storage.puts == [] and session.writes == []


async def test_the_same_token_returns_its_job_and_reads_nothing(created_jobs):
    existing = SimpleNamespace(id=uuid.uuid4(), status="succeeded")
    session = RecordingSession(lambda sql: [existing] if "FROM project_data_jobs" in sql else [])
    upload, storage = FakeUpload(b"PK\x03\x04data"), FakeStorage()
    job, created = await svc.accept_upload(session, storage, file=upload, name=None,
                                           client_token=uuid.uuid4(), actor=_actor())
    assert (job, created) == (existing, False)
    assert upload.reads == 0 and storage.puts == [] and created_jobs == [] and session.writes == []


async def test_the_same_token_wins_over_the_name_its_own_import_took(created_jobs):
    """The CLI re-sends `--name My Copy` with the same token after the first import created "My Copy":
    the answer is that job ("already imported"), never name_taken (the token is checked FIRST)."""
    existing = SimpleNamespace(id=uuid.uuid4(), status="succeeded")
    names = _answers(taken=("my copy",))
    session = RecordingSession(lambda sql: [existing] if "FROM project_data_jobs" in sql else names(sql))
    upload = FakeUpload(b"PK\x03\x04data")
    job, created = await svc.accept_upload(session, FakeStorage(), file=upload, name="My Copy",
                                           client_token=uuid.uuid4(), actor=_actor())
    assert (job, created) == (existing, False)
    assert upload.reads == 0 and created_jobs == [] and session.writes == []


@pytest.mark.parametrize(("name", "taken", "code"), [("x", (), "name_invalid"), ("Taken", ("taken",), "name_taken")])
async def test_a_bad_or_taken_name_is_refused_before_reading(created_jobs, name, taken, code):
    upload = FakeUpload(b"PK\x03\x04data")
    with pytest.raises(ProjectImportFailed) as ei:
        await svc.accept_upload(RecordingSession(_answers(taken=taken)), FakeStorage(), file=upload, name=name,
                                client_token=uuid.uuid4(), actor=_actor())
    assert ei.value.code == code and upload.reads == 0 and created_jobs == []


async def test_an_accepted_upload_is_stored_under_project_imports(created_jobs):
    blob = build_archive()
    storage, session = FakeStorage(), RecordingSession()
    token = uuid.uuid4()
    job, created = await svc.accept_upload(session, storage, file=FakeUpload(blob), name="  My Copy ",
                                           client_token=token, actor=_actor())
    assert created is True and created_jobs == [{"client_token": token, "project_name": "My Copy"}]
    [(key, size, bucket)] = storage.puts
    assert key.startswith(vocab.STORAGE_PREFIX_IMPORT) and key.endswith(f"/{job.id}.zip")
    assert (size, bucket, job.storage_key, job.bytes) == (len(blob), "compliance-packs", key, len(blob))
    assert session.writes == ["flush"]


# ── W25d HYG-02 / HYG-04: a RETIRED table is skipped with a report line; the I-7b mirror follows the flag ──


class _ImportSession(RecordingSession):
    """A recording session whose ``get`` answers the job row, so ``run_import`` reaches I-8."""

    def __init__(self, answers: Optional[Callable[[str], list[Any]]] = None) -> None:
        super().__init__(answers)
        self.job_row = SimpleNamespace()

    async def get(self, *_args: Any, **_kwargs: Any) -> Any:
        return self.job_row


@pytest.fixture
def import_world(monkeypatch):
    """``run_import`` end to end on a recording session. Faked: provisioning, the initial release and the
    activity row (not this section's subject). Recorded, bound to the REAL signatures: the cutover flag read
    (answering ``world.legacy_on``) and the I-7b mirror, which DELEGATES to the real ``reconcile_project``."""
    import inspect

    from app.services import suite_membership_cutover as cutover
    from app.services import suite_membership_reconcile as rec

    world = SimpleNamespace(legacy_on=True, flag_reads=[], mirrors=[])
    real_flag, real_reconcile = cutover.legacy_model_active, rec.reconcile_project

    async def provision(db, *, project, creator, provision_release=True, activity_context=None):
        return []

    async def ensure_release(db, project):
        return None

    async def record(db, **kwargs):
        return None

    async def legacy_model_active(db, *, fresh=False):
        inspect.signature(real_flag).bind(db, fresh=fresh)
        world.flag_reads.append((db, fresh))
        return world.legacy_on

    async def reconcile_project(db, project_id, *, apply):
        inspect.signature(real_reconcile).bind(db, project_id, apply=apply)
        world.mirrors.append((db, project_id, apply))
        return await real_reconcile(db, project_id, apply=apply)

    monkeypatch.setattr("app.services.project_provisioning.provision_new_project", provision)
    monkeypatch.setattr("app.services.release_lifecycle_service.ensure_active_release_for_new_project", ensure_release)
    monkeypatch.setattr("app.services.activity.service.record", record)
    monkeypatch.setattr(cutover, "legacy_model_active", legacy_model_active)
    monkeypatch.setattr(rec, "reconcile_project", reconcile_project)
    return world


async def _imported(blob: bytes) -> tuple[Any, _ImportSession]:
    session = _ImportSession(_answers())
    job = SimpleNamespace(id=uuid.uuid4(), project_name=None, storage_key="project-imports/x.zip")

    async def on_table(done: int, total: int) -> None:
        return None

    report = await svc.run_import(
        session, job=job, storage=FakeStorage(blob), actor=_actor(),
        now=dt.datetime.now(dt.timezone.utc), on_table=on_table,
    )
    return report, session


def _gate(**overrides: Any) -> dict[str, Any]:
    row = {"id": str(uuid.uuid4()), "project_id": str(uuid.uuid4()), "name": "Pass rate",
           "rules": {"pass_rate": 90}, "is_active": True}
    row.update(overrides)
    return row


def test_quality_gates_is_retired_and_no_longer_exported():
    from app.services.project_export_entities import EXPORTED_TABLES

    assert vocab.RETIRED_ENTITIES == ("quality_gates",)
    assert not set(vocab.RETIRED_ENTITIES) & set(EXPORTED_TABLES)
    assert vocab.SKIP_REASONS["retired_table"] == "the table no longer exists in this version"


async def test_a_retired_table_listed_empty_imports_with_no_skip_line(import_world):
    blob = build_archive({"test_suites": [_suite()], "quality_gates": []})
    assert json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("manifest.json"))["entities"]["quality_gates"] == {
        "rows": 0, "parts": 0}

    report, session = await _imported(blob)

    assert report.skipped == []
    assert report.inserted["test_suites"] == 1 and "quality_gates" not in report.inserted
    assert "quality_gates" not in session.job_row.counts
    assert not any("quality_gates" in sql for sql in session.statements)


async def test_a_retired_table_with_rows_is_skipped_with_one_report_line(import_world):
    from app.models.schemas import ProjectDataSkip

    report, session = await _imported(build_archive({"test_suites": [_suite()], "quality_gates": [_gate()]}))

    assert report.skipped == [ProjectDataSkip(entity="quality_gates", column=None, reason="retired_table", count=1)]
    assert session.job_row.report["skipped"] == [
        {"entity": "quality_gates", "column": None, "reason": "retired_table", "count": 1}]
    assert report.inserted["test_suites"] == 1 and "quality_gates" not in report.inserted
    assert "quality_gates" not in session.job_row.counts and session.job_row.status == "succeeded"
    assert not any("quality_gates" in sql for sql in session.statements), "a retired table is never written"


async def test_a_retired_tables_parts_are_never_read_and_its_count_is_the_manifests(import_world):
    # Bytes no row model would accept (the chain still covers them): read, they would refuse invalid_row.
    blob = build_archive(
        {"test_suites": [_suite()]},
        extra_members={"entities/quality_gates/part-0001.jsonl": b"this is not json\n" * 3},
        entity_patch={"quality_gates": {"rows": 3, "parts": 1, "columns": ["name", "a_column_dropped_with_it"]}},
    )

    report, _session = await _imported(blob)

    assert [(s.entity, s.reason, s.count) for s in report.skipped] == [("quality_gates", "retired_table", 3)]


async def test_a_retired_tables_listed_part_must_still_be_present():
    blob = build_archive({"test_suites": [_suite()]}, entity_patch={"quality_gates": {"rows": 2, "parts": 1}})
    failure, session, calls = await _refused(blob)
    assert failure.code == "tampered" and "a listed part is missing" in failure.message
    _assert_nothing_written(session, calls)


async def test_any_other_unknown_table_is_still_refused_beside_a_retired_one():
    failure, session, calls = await _refused(
        build_archive({"quality_gates": [_gate()], "test_runs": [{"id": str(uuid.uuid4())}]}))
    assert failure.code == "unknown_entity" and "contains test_runs" in failure.message
    _assert_nothing_written(session, calls)


@pytest.mark.parametrize("legacy_on", [True, False], ids=["legacy-writes-on", "cut-over"])
async def test_the_i7b_mirror_runs_only_while_legacy_writes_are_on(import_world, legacy_on):
    import_world.legacy_on = legacy_on

    report, session = await _imported(build_archive({"test_suites": [_suite()]}))

    assert import_world.flag_reads == [(session, False)], "one cached read, on the import's own session"
    if legacy_on:
        assert import_world.mirrors == [(session, report.project_id, True)]
        assert any("suite_memberships" in sql for sql in session.statements)
    else:
        assert import_world.mirrors == []
        assert not any("suite_memberships" in sql for sql in session.statements), (
            "after the cutover the import neither reads nor writes the legacy table")
    assert session.job_row.status == "succeeded" and report.inserted["test_suites"] == 1


# ── W30 ADM-05 phase 2: the §0.12 preflight order, schema 1 AND 2, the retention pause, the history block ──


def _members_zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


async def test_the_entry_count_is_read_from_the_central_directory_before_the_manifest(monkeypatch):
    monkeypatch.setattr(vocab, "IMPORT_HISTORY_MAX_ENTRIES", 3)
    read: list[Any] = []
    real = svc._read_manifest
    monkeypatch.setattr(svc, "_read_manifest", lambda zf: read.append(1) or real(zf))
    blob = _members_zip({f"entities/x/part-{n:04d}.jsonl": b"{}\n" for n in range(1, 5)})   # 4 entries, no manifest
    failure, session, calls = await _refused(blob)
    assert failure.code == "unsafe_archive" and "4 entries; the limit is 3" in failure.message
    assert read == [], "the manifest was never opened"
    _assert_nothing_written(session, calls)


async def test_a_central_directory_past_its_cap_is_refused_before_it_is_read(monkeypatch):
    """The entry count and the directory size come from the end record: zipfile never loads a huge directory."""
    blob = build_archive({"test_suites": [_suite()]})
    monkeypatch.setattr(svc, "_CENTRAL_DIRECTORY_MAX_BYTES", 64)
    loaded: list[Any] = []
    monkeypatch.setattr(svc.zipfile, "ZipFile", lambda *a, **k: loaded.append(1) or (_ for _ in ()).throw(AssertionError))
    failure, session, calls = await _refused(blob)
    assert failure.code == "unsafe_archive" and "the limit is 64." in failure.message
    assert loaded == []
    _assert_nothing_written(session, calls)


async def test_the_schema_version_is_read_before_the_safe_scan():
    """A newer archive carrying a member the scan would refuse still reads schema_newer: (b) before (c)."""
    blob = build_archive(manifest_patch={"schema_version": 6}, extra_members={"bomb.bin": b"\x00" * (2 * 1024 * 1024)})
    failure, session, calls = await _refused(blob)
    assert failure.code == "schema_newer"
    assert failure.message == vocab.ERROR_SENTENCES["schema_newer"].format(found=6, supported="1, 2, 3, 4, 5")
    _assert_nothing_written(session, calls)


def test_each_schema_is_scanned_with_its_own_caps(monkeypatch):
    # W37 D-1: the caps follow "has history" (schema 2, or schema 3 with a history block), not the number
    assert svc._scan_caps(False) == {"max_total": vocab.IMPORT_MAX_TOTAL_UNCOMPRESSED, "max_entries": vocab.IMPORT_MAX_ENTRIES,
                                     "max_entry": vocab.IMPORT_MAX_ENTRY_UNCOMPRESSED, "max_ratio": vocab.IMPORT_MAX_RATIO}
    assert svc._scan_caps(True) == {
        "max_total": vocab.IMPORT_HISTORY_MAX_TOTAL_UNCOMPRESSED, "max_entries": vocab.IMPORT_HISTORY_MAX_ENTRIES,
        "max_entry": vocab.IMPORT_HISTORY_MAX_ENTRY_UNCOMPRESSED, "max_ratio": vocab.IMPORT_HISTORY_MAX_RATIO}
    monkeypatch.setattr(vocab, "IMPORT_MAX_ENTRIES", 2)                 # schema 1's cap only
    blob = build_archive({"test_suites": [_suite()]})
    with pytest.raises(ProjectImportFailed) as ei:
        _preflight(blob)
    assert ei.value.code == "unsafe_archive" and "the limit is 2" in ei.value.message


# ── the safe scan and a run's attached files ─────────────────────────────────
#
# ``objects/<run uuid>/<NNNNNN>.bin`` is a file a test run attached. The import copies it as the bytes it is
# and never unpacks or parses it, so it may be an archive (a browser trace) and may pack very well (a log of
# one line). No other member may, and the size limits hold for it as for any member.

_A_RUN = "5d0c8a52-1f0e-4a3b-9a57-2f1f6f0f7c11"
_ATTACHED = f"objects/{_A_RUN}/000002.bin"
_TRACE = _members_zip({"trace/0-trace.trace": b'{"type": "before"}\n', "resources/page.html": b"<html></html>"})
_LOG_LINE = b"2026-12-31T00:00:00Z INFO poll: still waiting for the device\n"
_REPEATED_LOG = _LOG_LINE * (4 * 1024 * 1024 // len(_LOG_LINE))
_NESTED, _RATIO = "is a nested archive", "has a compression ratio of"


def _packed(members: dict[str, tuple[bytes, int]]) -> bytes:
    """An archive whose members are each packed the way given (``zipfile.ZIP_STORED`` / ``ZIP_DEFLATED``)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, (data, method) in members.items():
            zf.writestr(zipfile.ZipInfo(name), data, compress_type=method)
    return buf.getvalue()


def _core_dump() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("core.dump", b"\0" * (1024 * 1024))
    return buf.getvalue()


# (what a run attached, how the archive packs it, what the scan says of it when it is not an attached file)
_ATTACHED_FILES: dict[str, tuple[bytes, int, str]] = {
    "a ZIP, stored as the export stores a .zip": (_TRACE, zipfile.ZIP_STORED, _NESTED),
    "a ZIP under another name, deflated": (_TRACE, zipfile.ZIP_DEFLATED, _NESTED),
    "a log of one repeated line": (_REPEATED_LOG, zipfile.ZIP_DEFLATED, _RATIO),
    "a ZIP that packs very well": (_core_dump(), zipfile.ZIP_DEFLATED, _NESTED),
}
_attached_files = pytest.mark.parametrize(
    ("payload", "method", "plain_refusal"), list(_ATTACHED_FILES.values()), ids=list(_ATTACHED_FILES))


def _scan_refused(raw: bytes, has_history: bool = True) -> ProjectImportFailed:
    with pytest.raises(ProjectImportFailed) as ei:
        svc._scan(io.BytesIO(raw), has_history)
    return ei.value


@_attached_files
def test_a_runs_attached_file_may_be_an_archive_and_may_pack_very_well(payload, method, plain_refusal):
    from app.services.safe_archive import UnsafeZipError, scan_zip

    raw = _packed({"manifest.json": (b"{}", zipfile.ZIP_DEFLATED), _ATTACHED: (payload, method)})
    with pytest.raises(UnsafeZipError) as plain:           # the control: what the scan says when nothing is named
        scan_zip(io.BytesIO(raw), **svc._scan_caps(True))
    assert plain.value.message.startswith("Entry 2 ") and plain_refusal in plain.value.message

    assert svc._scan(io.BytesIO(raw), True) == 2


@_attached_files
def test_an_archive_without_history_has_no_attached_files(payload, method, plain_refusal):
    """A catalog archive holds no ``objects/``: a member of that shape is read by nobody, and is not excused."""
    raw = _packed({"manifest.json": (b"{}", zipfile.ZIP_DEFLATED), _ATTACHED: (payload, method)})
    for failure in (_scan_refused(raw, False), _scan_refused(raw, has_history=False)):
        assert failure.code == "unsafe_archive" and "Entry 2 " in failure.message and plain_refusal in failure.message
    with pytest.raises(ProjectImportFailed):
        svc._scan(io.BytesIO(raw))                          # and "no history" is what an unsaid argument means


_NOT_AN_ATTACHED_FILE = [
    "README.txt",
    "manifest.json",
    "manifest.sig",
    "directory/users.jsonl",
    "entities/test_runs/part-0001.jsonl",
    "documents/run_summaries/part-0001.jsonl",
    "objects/index/part-0001.jsonl",
    f"objects/{_A_RUN}/000001.bin.bak",
    f"objects/{_A_RUN}/000001.bin/inner",
    f"objects/{_A_RUN}/000001.json",
    f"objects/{_A_RUN}/000001.BIN",
    f"objects/{_A_RUN}/1.bin",
    f"objects/{_A_RUN}/0000001.bin",
    f"objects/{_A_RUN}/trace.bin",
    f"objects/{_A_RUN.upper()}/000001.bin",
    f"objects/{_A_RUN[:-1]}/000001.bin",
    f"objects/{_A_RUN}/more/000001.bin",
    "objects/000001.bin",
    f"Objects/{_A_RUN}/000001.bin",
    f"copy/objects/{_A_RUN}/000001.bin",
    f" objects/{_A_RUN}/000001.bin",
    f"objects/{_A_RUN}/000001.bin ",
    f"objects/{_A_RUN}/000001.bin\n",
]


@pytest.mark.parametrize("name", _NOT_AN_ATTACHED_FILE, ids=[repr(n).strip("'") for n in _NOT_AN_ATTACHED_FILE])
@pytest.mark.parametrize(("payload", "refusal"), [(_TRACE, _NESTED), (_REPEATED_LOG, _RATIO)], ids=["an archive", "packs very well"])
def test_no_other_member_of_an_archive_with_history_is_excused(name, payload, refusal):
    """Beside an attached file that IS excused, so that the refusal is of the second member alone."""
    assert not svc._copied_as_bytes(name)
    raw = _packed({_ATTACHED: (payload, zipfile.ZIP_DEFLATED), name: (payload, zipfile.ZIP_DEFLATED)})
    failure = _scan_refused(raw)
    assert failure.code == "unsafe_archive" and f"Entry 2 {refusal}" in failure.message


@pytest.mark.parametrize("name", [f"objects/{_A_RUN}/000001.zip", f"objects/{_A_RUN}/000001.bin.zip", "attachments.zip"])
def test_a_member_named_as_an_archive_is_refused_whatever_it_holds(name):
    raw = _packed({_ATTACHED: (_TRACE, zipfile.ZIP_STORED), name: (b"plain text", zipfile.ZIP_DEFLATED)})
    failure = _scan_refused(raw)
    assert failure.code == "unsafe_archive" and f"Entry 2 {_NESTED}" in failure.message


def test_an_attached_file_is_named_as_the_history_import_names_it():
    """One pattern, the one ``project_import_history`` copies objects by; here the WHOLE name has to fit it."""
    from app.services import project_import_history as history

    assert svc._copied_as_bytes(_ATTACHED) and history.OBJECT_MEMBER.match(_ATTACHED)
    assert svc._copied_as_bytes(f"objects/{_A_RUN}/999999.bin")
    for name in _NOT_AN_ATTACHED_FILE:
        if not name.endswith("\n"):
            assert not history.OBJECT_MEMBER.match(name), name


@_attached_files
def test_the_size_limits_hold_for_an_attached_file(payload, method, plain_refusal, monkeypatch):
    one = _packed({_ATTACHED: (payload, method)})
    two = _packed({_ATTACHED: (payload, method), f"objects/{_A_RUN}/000003.bin": (payload, method)})
    size = len(payload)

    monkeypatch.setattr(vocab, "IMPORT_HISTORY_MAX_ENTRY_UNCOMPRESSED", size)
    assert svc._scan(io.BytesIO(one), True) == 1
    monkeypatch.setattr(vocab, "IMPORT_HISTORY_MAX_ENTRY_UNCOMPRESSED", size - 1)
    failure = _scan_refused(one)
    assert failure.code == "unsafe_archive" and f"Entry 1 exceeds {size - 1} bytes uncompressed." in failure.message

    monkeypatch.setattr(vocab, "IMPORT_HISTORY_MAX_ENTRY_UNCOMPRESSED", size)
    monkeypatch.setattr(vocab, "IMPORT_HISTORY_MAX_TOTAL_UNCOMPRESSED", 2 * size)
    assert svc._scan(io.BytesIO(two), True) == 2
    monkeypatch.setattr(vocab, "IMPORT_HISTORY_MAX_TOTAL_UNCOMPRESSED", 2 * size - 1)
    failure = _scan_refused(two)
    assert failure.code == "unsafe_archive" and f"Archive exceeds {2 * size - 1} bytes uncompressed." in failure.message


def test_the_limits_an_attached_file_is_held_to_are_the_ones_the_export_writes_within():
    """256 MiB a file and 8 GiB in all: absolute numbers, so that neither limit can go without a test saying so."""
    caps = svc._scan_caps(True)
    assert caps["max_entry"] == 256 * 1024 * 1024 == vocab.OBJECT_MAX_BYTES
    assert caps["max_total"] == 8 * 1024 * 1024 * 1024
    assert caps["max_entries"] == 40_000 and caps["max_ratio"] == 200


def _attached_symlink() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo(_ATTACHED)
        info.external_attr = (0o120777) << 16
        zf.writestr(info, b"/etc/passwd")
    return buf.getvalue()


def _attached_encrypted() -> bytes:
    raw = bytearray(_packed({_ATTACHED: (_TRACE, zipfile.ZIP_STORED)}))
    raw[6] |= 0x1
    raw[raw.index(b"PK\x01\x02") + 8] |= 0x1
    return bytes(raw)


def _attached_holding_more_than_stated() -> bytes:
    from tests.crafted_archives import with_entry

    return with_entry(_packed({"README.txt": (b"x", zipfile.ZIP_DEFLATED)}), _ATTACHED, b"\0" * 200_000, stated=100)


def _attached_packed_with(method: str) -> Callable[[], bytes]:
    from tests.crafted_archives import UNBOUNDED_METHODS, archive_of

    return lambda: archive_of({_ATTACHED: _TRACE}, UNBOUNDED_METHODS[method])


# Owner decision of 2026-12-31 (PR 956): an entry packed with bzip2, LZMA or Zstandard stays refused. An
# attached file is no exception to that, nor to any check but the two above.
_ATTACHED_AND_REFUSED: list[tuple[str, Callable[[], bytes], str, str]] = [
    ("a symlink", _attached_symlink, "unsafe_archive", "is not a regular file"),
    ("encrypted", _attached_encrypted, "not_a_zip", ""),
    ("holds more than it states", _attached_holding_more_than_stated, "not_a_zip", ""),
    ("packed with bzip2", _attached_packed_with("bzip2"), "unsafe_archive", "packed with a method that is not read here"),
    ("packed with LZMA", _attached_packed_with("lzma"), "unsafe_archive", "packed with a method that is not read here"),
]


@pytest.mark.parametrize(("build", "code", "fragment"), [c[1:] for c in _ATTACHED_AND_REFUSED],
                         ids=[c[0] for c in _ATTACHED_AND_REFUSED])
def test_every_other_check_holds_for_an_attached_file(build, code, fragment):
    failure = _scan_refused(build())
    assert failure.code == code and fragment in failure.message


def test_zstandard_in_an_attached_file_is_refused_where_this_python_can_write_it():
    from tests.crafted_archives import UNBOUNDED_METHODS, archive_of

    if "zstandard" not in UNBOUNDED_METHODS:
        pytest.skip("this Python's zipfile writes no Zstandard entry")
    failure = _scan_refused(archive_of({_ATTACHED: _TRACE}, UNBOUNDED_METHODS["zstandard"]))
    assert failure.code == "unsafe_archive" and "packed with a method that is not read here" in failure.message


def _history_blob(**kwargs: Any) -> tuple[Any, bytes]:
    from tests.test_project_import_history import World, build_history_archive

    world = World()
    return world, build_history_archive(world, **kwargs)


@pytest.mark.parametrize("schema_version", [2, 3, 4])
def test_every_schema_from_1_on_is_accepted(schema_version):
    assert not _preflight(build_archive({"test_suites": [_suite()]})).has_history
    world, blob = _history_blob(schema_version=schema_version)     # W30's, W37's and TM-9's
    pre = _preflight(blob)
    assert pre.has_history and pre.schema_version == schema_version and pre.rows["test_runs"] == 1


def _drop_history_block(members: dict[str, bytes]) -> None:
    manifest = json.loads(members["manifest.json"])
    del manifest["history"]
    members["manifest.json"] = json.dumps(manifest, sort_keys=True).encode("utf-8")


_SCHEMA_REFUSALS: list[tuple[str, Callable[[], bytes], str, str]] = [
    ("history-entity-in-schema-1", lambda: build_archive({"test_runs": [{"id": str(uuid.uuid4()), "build_number": "b"}]}),
     "unknown_entity", "contains test_runs"),
    ("history-block-in-schema-1", lambda: build_archive(manifest_patch={"history": {"runs": 0}}),
     "tampered", "an unexpected history block"),
    ("history-member-in-schema-1", lambda: build_archive(extra_members={"documents/run_summaries/part-0001.jsonl": b"{}\n"}),
     "tampered", "an unexpected member"),
    ("canonical-run-pointer-in-schema-1", lambda: build_archive({"canonical_test_cases": [{
        "id": str(uuid.uuid4()), "test_suite_id": str(uuid.uuid4()), "test_fingerprint": "fp-1",
        "test_name": "pays", "first_seen_run_id": str(uuid.uuid4())}]}),
     "unknown_column", "canonical_test_cases.first_seen_run_id"),
    ("schema-2-without-history-block", lambda: build_archive(manifest_patch={"schema_version": 2}),
     "tampered", "the history block is missing"),
    # W37 D-1: a schema-3 archive WITHOUT a history block (members / reviews only) has no history, as schema 1
    ("history-entity-in-schema-3-without-history", lambda: build_archive(
        {"test_runs": [{"id": str(uuid.uuid4()), "build_number": "b"}]}, manifest_patch={"schema_version": 3}),
     "unknown_entity", "contains test_runs"),
    ("history-member-in-schema-3-without-history", lambda: build_archive(
        manifest_patch={"schema_version": 3}, extra_members={"documents/run_summaries/part-0001.jsonl": b"{}\n"}),
     "tampered", "an unexpected member"),
    ("canonical-run-pointer-in-schema-3-without-history", lambda: build_archive({"canonical_test_cases": [{
        "id": str(uuid.uuid4()), "test_suite_id": str(uuid.uuid4()), "test_fingerprint": "fp-1",
        "test_name": "pays", "first_seen_run_id": str(uuid.uuid4())}]}, manifest_patch={"schema_version": 3}),
     "unknown_column", "canonical_test_cases.first_seen_run_id"),
    # W37 F-W30-3: the plan execution result is a schema-3 column — a schema-1 / 2 archive never carries it
    ("plan-execution-in-schema-1", lambda: build_archive({"test_plan_items": [_executed_item()]}),
     "unknown_column", "test_plan_items.execut"),
    ("plan-execution-in-schema-2", lambda: build_archive(
        {"test_plan_items": [_executed_item()]}, manifest_patch={"schema_version": 2, "history": {"runs": 0}}),
     "unknown_column", "test_plan_items.execut"),
    # W37 D-3 (decided, G-B): plan execution results travel ONLY with history — a members / reviews-only schema-3
    # archive (no history block) never carries them
    ("plan-execution-in-schema-3-without-history", lambda: build_archive(
        {"test_plan_items": [_executed_item()]}, manifest_patch={"schema_version": 3}),
     "unknown_column", "test_plan_items.execut"),
]


def _executed_item(**overrides: Any) -> dict[str, Any]:
    """A plan item with a person's manual execution result (``record_test_plan_execution``'s columns)."""
    row = {"id": str(uuid.uuid4()), "plan_id": str(uuid.uuid4()), "test_case_id": str(uuid.uuid4()),
           "execution_status": "passed", "executed_at": "2026-11-01T10:00:00+00:00",
           "executed_by_id": str(uuid.uuid4()), "execution_notes": "ok", "executed_case_version": 2}
    row.update(overrides)
    return row


@pytest.mark.parametrize(("builder", "code", "fragment"), [r[1:] for r in _SCHEMA_REFUSALS],
                         ids=[r[0] for r in _SCHEMA_REFUSALS])
async def test_schema_rules_refuse_before_any_write(builder, code, fragment):
    failure, session, calls = await _refused(builder())
    assert failure.code == code and fragment in failure.message, failure.message
    _assert_nothing_written(session, calls)


def test_a_schema_3_archive_without_a_history_block_is_a_catalog_without_plan_results():
    """W37 D-1: no history block → no history (W24's caps, no history entity). W37 D-3 (decided by the
    orchestrator, G-B): plan execution results travel ONLY with history, so such an archive's plan items carry
    none — one that does is refused ``unknown_column`` (``_SCHEMA_REFUSALS``)."""
    plain = {"id": str(uuid.uuid4()), "plan_id": str(uuid.uuid4()), "test_case_id": str(uuid.uuid4())}
    pre = _preflight(build_archive({"test_plan_items": [plain]}, manifest_patch={"schema_version": 3}))
    assert pre.schema_version == 3 and not pre.has_history and not pre.history_block
    assert pre.rows["test_plan_items"] == 1 and "test_runs" not in pre.rows
    assert not pre.people and not pre.has_reviews and pre.members == [] and pre.emails == {}


def _plan_world(item: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    suite, case, plan = _suite(), str(uuid.uuid4()), str(uuid.uuid4())
    return {"test_suites": [suite], "managed_test_cases": [{"id": case, "title": "Pays", "test_suite_id": suite["id"]}],
            "test_plans": [{"id": plan, "name": "Release plan", "total_cases": 9}],
            "test_plan_items": [{**item, "plan_id": plan, "test_case_id": case}]}


async def test_a_schema_3_archive_recomputes_the_plan_counters_and_a_schema_1_archive_keeps_them(history_world):
    """W37 F-W30-3: with the items' statuses (schema 3 WITH history — W37 D-3: plan results travel only with
    history) the copy's counters are recomputed in ONE UPDATE after the items are inserted; a schema-1 archive's
    items arrive ``not_run`` and the counters stay as today."""
    from tests.test_project_import_history import World, build_history_archive

    item = _executed_item()

    class PlanWorld(World):
        def rows(self) -> dict[str, list[dict[str, Any]]]:
            return {**super().rows(), **_plan_world(item)}

    _report, session, _storage = await _imported_history(history_world, build_history_archive(PlanWorld()))
    updates = [s for s in session.statements if s.startswith("UPDATE test_plans")]
    assert len(updates) == 1 and "total_cases=(SELECT count(*)" in updates[0]
    order =[i for i, s in enumerate(session.statements) if s.startswith(("INSERT INTO test_plan_items", "UPDATE test_plans"))]
    assert [session.statements[i].split()[0] for i in order] == ["INSERT", "UPDATE"], "after the items, never before"
    inserted = next(s for s in session.statements if s.startswith("INSERT INTO test_plan_items"))
    assert "executed_at" in inserted and "executed_by_id" in inserted and "test_case_result_id" not in inserted

    _report, session = await _imported(build_archive(_plan_world({"id": str(uuid.uuid4())})))
    assert not any(s.startswith("UPDATE test_plans") for s in session.statements)
    inserted = next(s for s in session.statements if s.startswith("INSERT INTO test_plan_items"))
    assert "executed_at" not in inserted and "executed_by_id" not in inserted   # status = the column default


def test_the_plan_counters_are_the_recompute_formula_scoped_to_the_copy():
    from sqlalchemy.dialects import postgresql

    project = uuid.uuid4()
    compiled = svc.plan_counts_statement(project).compile(dialect=postgresql.dialect())
    sql, params = str(compiled), compiled.params
    assert sql.startswith("UPDATE test_plans SET total_cases=(SELECT count(*)")
    assert sql.endswith("WHERE test_plans.project_id = %(project_id_1)s::UUID") and params["project_id_1"] == project
    assert sql.count("WHERE test_plan_items.plan_id = test_plans.id") == 6       # every count is per plan
    assert "executed_cases=((SELECT count(*)" in sql and ") - (SELECT count(*)" in sql   # total − not_run
    assert sorted(v for k, v in params.items() if k.startswith("execution_status")) == [
        "blocked", "failed", "not_run", "passed"]
    assert "updated_at=test_plans.updated_at" in sql                               # the imported stamp stays


def test_a_plan_items_execution_maps_its_author_and_waits_for_its_case_only_with_history():
    from app.services import project_import_history as hist

    author_src, author_new, plan, case, result = (uuid.uuid4() for _ in range(5))
    source = {"id": uuid.uuid4(), "plan_id": plan, "test_case_id": case, "execution_status": "passed",
              "executed_by_id": author_src, "execution_notes": "ok", "test_case_result_id": result}
    ctx = _ctx(user_map={author_src: author_new}, schema_version=3,
               history_remap=hist.HistoryRemap(uuid.uuid4(), {"test_runs": frozenset()}))
    ctx.remap.update({"test_plans": {plan: uuid.uuid4()}, "managed_test_cases": {case: uuid.uuid4()}})
    row = svc.transform_row(ctx, spec_for("test_plan_items"), dict(source))
    assert row["executed_by_id"] == author_new and row["execution_status"] == "passed"
    assert "test_case_result_id" not in row                              # inserted NULL, set in the second pass
    assert ctx.history_pending == {("test_plan_items", "test_case_result_id"): [(row["id"], result)]}
    # schema 3 WITHOUT history: an unknown author → NULL (counted), no pointer into history waits
    bare = _ctx(schema_version=3)
    bare.remap.update(ctx.remap)
    row = svc.transform_row(bare, spec_for("test_plan_items"), {**source, "executed_by_id": uuid.uuid4()})
    assert row["executed_by_id"] is None and bare.cleared[("test_plan_items", "executed_by_id", "user_not_found")] == 1
    assert bare.history_pending == {}


class _ParamSession(RecordingSession):
    """Records each statement's params too (the second pass's UPDATE batches)."""

    def __init__(self, answers: Callable[[str], list[Any]]) -> None:
        super().__init__(answers)
        self.params: list[Any] = []

    async def execute(self, statement: Any, params: Any = None) -> _Result:
        self.params.append(params)
        return await super().execute(statement, params)


async def test_a_plan_items_case_pointer_is_set_only_to_a_case_this_import_inserted():
    """W37 F-W30-3: ``test_cases`` is UNBOUNDED in the remap (uuid5 resolves any id), so the second pass keeps only
    the cases this import inserted (ONE SELECT per batch); a pointer past that → NULL, counted — never an FK error."""
    from app.services import project_import_history as hist

    job, kept_src, gone_src, item_a, item_b = (uuid.uuid4() for _ in range(5))
    kept = hist.history_id(job, kept_src)
    session = _ParamSession(lambda sql: [(kept,)] if "FROM test_cases" in sql else [])
    ctx = _ctx(schema_version=3, history_remap=hist.HistoryRemap(job, {"test_runs": frozenset()}))
    ctx.history_pending[("test_plan_items", "test_case_result_id")] = [(item_a, kept_src), (item_b, gone_src)]
    await svc._second_pass(session, ctx)
    selects = [s for s in session.statements if s.startswith("SELECT test_cases.id")]
    assert len(selects) == 1 and "test_cases.id IN" in selects[0]
    update_at = next(i for i, s in enumerate(session.statements) if s.startswith("UPDATE test_plan_items"))
    assert session.params[update_at] == [{"p_id": item_a, "p_value": kept}]
    assert ctx.cleared[("test_plan_items", "test_case_result_id", "row_unresolved")] == 1


@pytest.fixture
def history_world(import_world, monkeypatch):
    """``import_world`` + a recording Mongo / storage + the effective policy answered (runs window 1 day, on)."""
    from app.services import retention_service
    from tests.test_project_import_history import FakeMongo, FakeStorage

    async def effective(db, project_id, *, now=None):
        import_world.policy_reads.append(project_id)
        return retention_service.EffectiveRetentionPolicy(enabled=import_world.retention_on, runs_days=1)

    monkeypatch.setattr(retention_service, "get_effective_policy", effective)
    import_world.policy_reads = []
    import_world.retention_on = True
    import_world.mongo, import_world.storage_cls = FakeMongo(), FakeStorage
    import_world.order = []
    return import_world


async def _imported_history(world: Any, blob: bytes, *, ledger: bool = True) -> tuple[Any, Any, Any]:
    session = _ImportSession(_answers())
    session.job_row = SimpleNamespace(options={})
    storage = world.storage_cls({"project-imports/x.zip": blob})
    job = SimpleNamespace(id=uuid.uuid4(), project_name=None, storage_key="project-imports/x.zip")
    real_insert = type(world.mongo["x"]).insert_many

    async def on_table(done: int, total: int) -> None:
        return None

    async def on_ledger(entry: dict[str, Any]) -> None:
        world.order.append(("ledger", entry, len(world.mongo.writes), len(storage.puts)))

    report = await svc.run_import(
        session, job=job, storage=storage, actor=_actor(), now=dt.datetime.now(dt.timezone.utc),
        on_table=on_table, mongo=world.mongo, on_ledger=on_ledger if ledger else None,
    )
    assert real_insert is type(world.mongo["x"]).insert_many
    return report, session, storage


async def test_a_history_import_reports_its_history_and_pauses_retention(history_world):
    from tests.test_project_import_history import World, build_history_archive

    source = World()
    report, session, storage = await _imported_history(history_world, build_history_archive(source))
    history = report.history
    assert history is not None and (history.runs, history.test_cases) == (1, 1)
    assert history.oldest_run_at == history.newest_run_at == source.created
    assert history.objects == 1 and history.object_bytes == len(source.object)
    assert history.documents["raw_allure_json"] == 1 and history.documents["decision_reports"] == 0
    assert [(s.entity, s.reason) for s in history.skipped] == [("ai_analysis_payloads", "run_not_exported")]
    now = dt.datetime.now(dt.timezone.utc)
    assert abs((history.retention_paused_until - now) - dt.timedelta(days=vocab.IMPORTED_PURGE_PAUSE_DAYS)) < dt.timedelta(minutes=5)
    assert history.runs_past_retention == 1 and history.recent_runs == 1 and history.search_reindex == "queued"
    assert history.retention_days == 1             # the copy's effective runs window, for the card's retention_note
    # the archive had no policy row → a NEW all-inherit row carries the pause, in the import's transaction
    assert any(s.startswith("INSERT INTO project_retention_policies") for s in session.statements)
    assert history_world.policy_reads == [report.project_id]
    # the ledger was handed over BEFORE the first document / object, naming only NEW ids
    [(_, ledger, docs_before, puts_before)] = history_world.order
    assert (docs_before, puts_before) == (0, 0)
    assert ledger["project_id"] == str(report.project_id) and str(source.run) not in ledger["run_ids"]
    row = session.job_row
    from sqlalchemy.sql.elements import Null

    # the ledger is cleared with SQL NULL (``null()``), never Python None (a JSON ``null`` in the JSONB column)
    assert row.status == "succeeded" and isinstance(row.cleanup, Null) and row.options["schema_version"] == vocab.SCHEMA_VERSION
    assert row.counts["objects"] == 1 and row.counts["documents.run_summaries"] == 1 and row.counts["test_runs"] == 1
    assert row.report["history"]["runs"] == 1
    assert all(key.startswith(f"{report.project_id}/") for key in storage.puts)


async def test_an_imported_policy_row_carries_the_pause_itself(history_world):
    from tests.test_project_import_history import World, build_history_archive

    class WithPolicy(World):
        def rows(self) -> dict[str, list[dict[str, Any]]]:
            return {**super().rows(), "project_retention_policies": [{"id": str(uuid.uuid4()), "enabled": True}]}

    report, session, _storage = await _imported_history(history_world, build_history_archive(WithPolicy()))
    inserts = [s for s in session.statements if s.startswith("INSERT INTO project_retention_policies")]
    assert len(inserts) == 1 and "purge_paused_until" in inserts[0]      # the imported row, not a second one
    assert report.history.retention_paused_until is not None


async def test_retention_off_reports_no_window(history_world):
    """The card reads ``retention_days``: a number → ``retention_note`` (when runs are past it), None → the
    copy's retention is off (``retention_off_note``). Never a window for a disabled policy."""
    from tests.test_project_import_history import World, build_history_archive

    history_world.retention_on = False
    report, _session, _storage = await _imported_history(history_world, build_history_archive(World()))
    assert report.history.retention_days is None
    assert report.history.retention_paused_until is not None              # the pause is set either way


async def test_a_catalog_import_has_no_history_block_and_no_pause(history_world):
    report, session = await _imported(build_archive({"test_suites": [_suite()]}))
    assert report.history is None
    assert not any("project_retention_policies" in s for s in session.statements)
    assert history_world.policy_reads == [] and history_world.mongo.writes == []


async def test_a_history_import_without_a_ledger_writes_nothing_outside_postgres(history_world):
    from tests.test_project_import_history import World, build_history_archive

    with pytest.raises(ProjectImportFailed) as ei:
        await _imported_history(history_world, build_history_archive(World()), ledger=False)
    assert ei.value.code == "import_failed" and "(LedgerUnavailable)" in ei.value.message
    assert history_world.mongo.writes == []


async def test_a_failure_after_the_ledger_cleans_every_store_by_it(history_world):
    from tests.test_project_import_history import World, build_history_archive

    def fail(name: str, n: int) -> None:
        if name == "run_summaries":
            raise RuntimeError("lost the primary")

    history_world.mongo.fail_insert = fail
    with pytest.raises(ProjectImportFailed) as ei:
        await _imported_history(history_world, build_history_archive(World()))
    assert ei.value.code == "documents_unwritable" and "(RuntimeError)" in ei.value.message
    [(_, ledger, _d, _p)] = history_world.order
    deletes = [
        (write[1], json.loads(write[2]))
        for write in history_world.mongo.writes
        if write[0] == "delete_many"
    ]
    named = set(ledger["run_ids"]) | set(ledger["pipeline_ids"])
    assert deletes
    for _, selector in deletes:
        [id_filter] = [value for value in selector.values() if isinstance(value, dict)]
        assert set(id_filter["$in"]) <= named
    assert [selector for collection, selector in deletes if collection == "live_execution_events"] == [
        {
            "project_id": ledger["project_id"],
            "retention_scope": "project_session",
            "session_id": {"$in": ledger["run_ids"]},
        },
        {
            "project_id": ledger["project_id"],
            "retention_scope": "legacy_unscoped",
            "run_id": {"$in": ledger["run_ids"]},
        },
    ]
    assert history_world.mongo.docs.get("raw_allure_json") == []          # the batch already written is gone


async def test_what_the_export_left_out_is_in_the_import_report(history_world):
    """The manifest's ``history.skipped`` (G-B) reaches the report beside the import's own skips — every reason a
    ``SKIP_REASONS`` key with a sentence (``pipeline_scratch`` included); a reason with no sentence here (a newer
    exporter) is left out rather than rendered as a code."""
    from tests.test_project_import_history import World, build_history_archive

    skipped = [{"entity": "evidence_artifacts", "reason": "pipeline_scratch", "count": 1},
               {"entity": "agent_pipeline_runs", "reason": "pipeline_not_terminal", "count": 2},
               {"entity": "objects", "reason": "too_large", "count": 1},
               {"entity": "objects", "reason": "a_reason_from_the_future", "count": 3}]
    report, _session, _storage = await _imported_history(
        history_world, build_history_archive(World(), history_patch={"skipped": skipped}))
    assert sorted((s.entity, s.reason, s.count) for s in report.history.skipped) == [
        ("agent_pipeline_runs", "pipeline_not_terminal", 2), ("ai_analysis_payloads", "run_not_exported", 1),
        ("evidence_artifacts", "pipeline_scratch", 1), ("objects", "too_large", 1)]
    assert all(s.reason in vocab.SKIP_REASONS for s in report.history.skipped)
    assert vocab.SKIP_REASONS["pipeline_scratch"] == "it pointed at a pipeline scratch file, which is not exported"


@pytest.mark.parametrize("entry", [{"entity": "objects", "reason": "too_large", "count": "two"},
                                   {"entity": "../objects", "reason": "too_large", "count": 1}, "not-an-object"])
async def test_a_malformed_skipped_block_is_refused_before_any_write(entry):
    from tests.test_project_import_history import World, build_history_archive

    failure, session, calls = await _refused(build_history_archive(World(), history_patch={"skipped": [entry]}))
    assert failure.code == "tampered" and "history" in failure.message
    _assert_nothing_written(session, calls)


# ── Project archives: saved versions, baselines, what stays behind ───────────


def _plan_version(plan: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    row = {"id": uuid.uuid4(), "plan_id": plan, "version": 2, "name": "Regression", "change_type": "items_removed",
           "items": [], "item_count": 0}
    row.update(overrides)
    return row


def _item(case: uuid.UUID, **extra: Any) -> dict[str, Any]:
    return {"test_case_id": str(case), "pinned_case_version": 1, **extra}


def test_a_saved_plan_version_names_the_copys_cases_before_it_is_written():
    """A saved version is never updated, so its case ids are the copy's in the row that is inserted. A case that
    is in no archive (deleted in the source) is one id of the copy's own, never the source's."""
    ctx = _ctx()
    plan_src, plan_new, kept_src, kept_new, gone_src = (uuid.uuid4() for _ in range(5))
    ctx.remap.update({"test_plans": {plan_src: plan_new}, "managed_test_cases": {kept_src: kept_new}})

    row = svc.transform_row(ctx, spec_for("test_plan_versions"), _plan_version(
        plan_src, assigned_to_id=uuid.uuid4(),
        items=[_item(kept_src, order_index=0, priority_override=None)], item_count=1,
        item_changes={
            "added": {"count": 0, "items": []},
            "removed": {"count": 1, "items": [_item(gone_src)]},
            "repinned": {"count": 1, "items": [{"test_case_id": str(kept_src), "from_version": 1, "to_version": 2}]},
            "reordered": 1,
        },
    ))

    assert row["plan_id"] == plan_new and row["assigned_to_id"] is None and row["id"] not in (plan_src, plan_new)
    assert row["items"] == [_item(kept_new, order_index=0, priority_override=None)]
    ghost = row["item_changes"]["removed"]["items"][0]["test_case_id"]
    assert uuid.UUID(ghost) not in {gone_src, kept_src, kept_new}
    assert row["item_changes"] == {
        "added": {"count": 0, "items": []},
        "removed": {"count": 1, "items": [_item(uuid.UUID(ghost))]},
        "repinned": {"count": 1, "items": [{"test_case_id": str(kept_new), "from_version": 1, "to_version": 2}]},
        "reordered": 1,
    }
    stored = json.dumps([row["items"], row["item_changes"]])
    assert str(kept_src) not in stored and str(gone_src) not in stored      # no archive id reaches the database
    assert ("test_plan_versions", "items", "row_unresolved") not in ctx.cleared
    assert ctx.cleared[("test_plan_versions", "assigned_to_id", "assignment")] == 1


def test_a_case_that_is_gone_is_the_same_id_wherever_the_copy_names_it():
    ctx = _ctx()
    plan_src, baseline_src, gone_src = (uuid.uuid4() for _ in range(3))
    ctx.remap.update({"test_plans": {plan_src: uuid.uuid4()}, "test_baselines": {baseline_src: uuid.uuid4()}})
    first = svc.transform_row(ctx, spec_for("test_plan_versions"), _plan_version(plan_src, version=1, items=[_item(gone_src)]))
    second = svc.transform_row(ctx, spec_for("test_plan_versions"), _plan_version(
        plan_src, item_changes={"removed": {"count": 1, "items": [_item(gone_src)]}}))
    frozen = svc.transform_row(ctx, spec_for("test_baseline_items"), {
        "id": uuid.uuid4(), "baseline_id": baseline_src, "test_case_id": gone_src, "case_version": 1, "case_title": "T"})
    ghost = first["items"][0]["test_case_id"]
    assert second["item_changes"]["removed"]["items"][0]["test_case_id"] == ghost == str(frozen["test_case_id"])
    assert ctx.gone_cases == {gone_src: uuid.UUID(ghost)} and uuid.UUID(ghost) != gone_src


@pytest.mark.parametrize(("items", "changes", "kept_items", "kept_changes", "removed"), [
    # an entry that names no case is nothing the product writes: it goes, and is counted
    (["not an item", {"pinned_case_version": 1}, {"test_case_id": "not-a-uuid"}, {"test_case_id": 7}], None, [], None, 4),
    ({"test_case_id": "x"}, None, [], None, 1),                                   # the list itself is not a list
    ([], "added three", [], None, 1),                                             # the changes are not an object
    ([], {"added": ["x"], "reordered": 2}, [], {"reordered": 2}, 1),              # a list of changes without its count
    ([], {"removed": {"count": 2, "items": "x"}}, [], {"removed": {"count": 2, "items": []}}, 1),
    ([], {"added": {"count": 300}}, [], {"added": {"count": 300, "items": []}}, 0),   # a count without its list
    # the history page reads a count and a number: anything else there is put right or removed
    ([], {"added": {"count": "many", "items": [], "note": "x"}, "reordered": "all"}, [], {"added": {"count": 0, "items": []}}, 1),
    ([], {"reordered": True, "moved": 4}, [], None, 1),
])
def test_what_a_saved_plan_version_cannot_vouch_for_is_removed_and_counted(items, changes, kept_items, kept_changes, removed):
    ctx = _ctx()
    plan_src = uuid.uuid4()
    ctx.remap["test_plans"] = {plan_src: uuid.uuid4()}
    row = svc.transform_row(ctx, spec_for("test_plan_versions"), _plan_version(plan_src, items=items, item_changes=changes))
    assert (row["items"], row["item_changes"]) == (kept_items, kept_changes)
    assert ctx.cleared.get(("test_plan_versions", "items", "row_unresolved"), 0) == removed


def test_a_saved_version_of_a_plan_that_did_not_arrive_is_skipped():
    ctx = _ctx()
    assert svc.transform_row(ctx, spec_for("test_plan_versions"), _plan_version(uuid.uuid4())) is None
    assert svc.transform_row(ctx, spec_for("test_strategy_versions"), {
        "id": uuid.uuid4(), "strategy_id": uuid.uuid4(), "version": 1, "name": "S", "change_type": "created"}) is None
    assert ctx.skipped == {("test_plan_versions", "plan_id", "row_unresolved"): 1,
                           ("test_strategy_versions", "strategy_id", "row_unresolved"): 1}


def test_an_archive_cannot_say_what_a_baselines_source_digest_was():
    """``source_content_digest`` is the import's own statement: the archive's ``content_digest``, kept beside."""
    from app.services.project_import_rows import column_names, row_model_for

    assert "source_content_digest" not in column_names(row_model_for(spec_for("test_baselines")))
    assert "content_digest" in column_names(row_model_for(spec_for("test_baselines")))


class _BaselineSession(RecordingSession):
    """Answers "the items of baseline X" from ``items`` and keeps each UPDATE's values."""

    def __init__(self, items: dict[uuid.UUID, list[tuple[uuid.UUID, int]]]) -> None:
        super().__init__()
        self.items, self.updates = items, []

    async def execute(self, statement: Any, params: Any = None) -> _Result:
        await super().execute(statement, params)
        bound = statement.compile().params
        if isinstance(statement, Select):
            [baseline_id] = bound.values()
            return _Result(list(self.items[baseline_id]))
        self.updates.append(bound)
        return _Result([])


def _baseline(name: str, pairs: list[tuple[uuid.UUID, int]]) -> dict[str, Any]:
    from app.services.test_baseline_vocab import content_digest

    return {"id": uuid.uuid4(), "name": name, "source_kind": "suite", "item_count": len(pairs),
            "content_digest": content_digest(pairs)}


async def test_a_baselines_digest_is_checked_on_the_sources_ids_and_written_for_the_copys():
    """The digest is over ``case id:version`` lines and the ids are new ones. One that matched its cases in the
    source is written anew for the copy's ids; one that did not keeps the source's, so it does not match here
    either, and is counted. Never the other way round: an import must not make a changed baseline look right."""
    from app.services.test_baseline_vocab import content_digest

    ctx = _ctx()
    case_src, case_new, gone_src = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    ctx.remap["managed_test_cases"] = {case_src: case_new}
    good_row, bad_row = _baseline("Good", [(case_src, 1), (gone_src, 3)]), _baseline("Changed", [(case_src, 2)])
    good = svc.transform_row(ctx, spec_for("test_baselines"), dict(good_row))
    bad = svc.transform_row(ctx, spec_for("test_baselines"), dict(bad_row))
    assert good["source_content_digest"] == good["content_digest"] == good_row["content_digest"]

    def frozen(baseline: dict[str, Any], case: uuid.UUID, version: int) -> tuple[uuid.UUID, int]:
        item = svc.transform_row(ctx, spec_for("test_baseline_items"), {
            "id": uuid.uuid4(), "baseline_id": baseline["id"], "test_case_id": case, "case_version": version,
            "case_title": "T"})
        return item["test_case_id"], item["case_version"]

    good_pairs = [frozen(good_row, case_src, 1), frozen(good_row, gone_src, 3)]
    bad_pairs = [frozen(bad_row, case_src, 1)]                  # the digest says version 2
    assert good_pairs[0][0] == case_new and good_pairs[1][0] not in (gone_src, case_new)
    session = _BaselineSession({good["id"]: good_pairs, bad["id"]: bad_pairs})

    await svc._settle_baseline_digests(session, ctx)

    assert session.writes == ["UPDATE"]
    [update] = session.updates
    assert set(update.values()) == {good["id"], content_digest(good_pairs)}
    assert content_digest(good_pairs) != good_row["content_digest"]
    assert ctx.switched_off == {"test_baselines.digest_differs": 1}


async def test_an_archive_without_baselines_settles_nothing():
    session = RecordingSession()
    await svc._settle_baseline_digests(session, _ctx())
    assert session.statements == []


def test_baselines_are_not_a_one_per_project_setting():
    """Their unique index is ``project_id, lower(name)``; read as "unique on the project" it refused the second
    baseline of every archive."""
    single = svc._single_row_tables()
    assert "test_baselines" not in single and "project_retention_policies" in single


@pytest.mark.parametrize(("block", "expected"), [
    ({"test_signatures": 3}, {"test_signatures": 3}),
    ({"test_signatures": 0}, {}), ({"test_signatures": -1}, {}), ({"test_signatures": True}, {}),
    ({"test_signatures": "3"}, {}), ({"test_signatures": 2**31}, {}), ({"defects": 4}, {}), ([3], {}), (None, {}),
])
def test_only_a_count_of_what_no_archive_carries_is_read_from_the_manifest(block, expected):
    assert svc._left_out({"left_out": block}) == expected
    assert svc._left_out({}) == {}


async def test_the_signatures_that_stayed_behind_are_in_the_import_report(import_world):
    from app.models.schemas import ProjectDataSkip

    report, session = await _imported(build_archive(
        {"test_suites": [_suite()]}, manifest_patch={"left_out": {"test_signatures": 3, "defects": 9}}))

    assert report.skipped == [ProjectDataSkip(entity="test_signatures", column=None, reason="signature", count=3)]
    assert vocab.SKIP_REASONS["signature"] == "a signature stays with the project it was made in"
    assert not any("test_signatures" in sql for sql in session.statements), "a signature is never written"
