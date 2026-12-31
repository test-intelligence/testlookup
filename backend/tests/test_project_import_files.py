"""Project archives — the import side of Include attached files.

``run_import`` on the recording session of ``test_project_import_service``; the object store is the fake of
``test_project_import_history`` (a dict, every put and delete recorded). What reaches the database is read from
the rows handed to ``_insert_batch``. The round trip against PostgreSQL and a real object store is in
``tests/integration/test_project_import_postgres.py``.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import uuid
import zipfile
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from sqlalchemy.sql.elements import Null

from app.core.config import settings
from app.models.schemas import ProjectDataSkip
from app.services import malware_scan
from app.services import project_export_vocab as vocab
from app.services import project_import_files as files
from app.services import project_import_service as svc
from app.services.project_export_entities import FILE_TABLES, spec_for
from tests import test_project_import_service as base
from tests.test_project_import_history import FakeStorage
from tests.test_project_import_plan_runs import _world
from tests.test_project_import_service import (
    ProjectImportFailed,
    _actor,
    _answers,
    _assert_nothing_written,
    _ctx,
    _ImportSession,
    _refused,
    _suite,
    build_archive,
)

import_world = base.import_world          # the fixture of that module, under its own name

V5 = {"schema_version": 5}
WHEN = "2026-12-01T09:30:00+00:00"
UPLOAD = "project-imports/x.zip"
PNG = b"\x89PNG\r\n\x1a\n" + b"a screenshot " * 6
TEXT = b"1. Open the basket\n2. Pay\n"
PROGRAM = b"MZ\x90\x00" + b"\x00" * 60            # a program, whatever its name says


def _zip_file() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("data/accounts.csv", "id,name\n1,Ada\n")
    return buf.getvalue()


ARCHIVE = _zip_file()


def _id() -> str:
    return str(uuid.uuid4())


def _file(name: str, content: bytes, **extra: Any) -> dict[str, Any]:
    """The row an export writes for a file that holds ``content``."""
    return {"id": _id(), "file_name": name, "media_type": "application/octet-stream", "size_bytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest(), "uploaded_at": WHEN, **extra}


Held = list[tuple[dict[str, Any], Optional[bytes]]]


def _archive(
    case_files: Optional[Held] = None, evidence: Optional[Held] = None, *,
    rows: Optional[dict[str, list[dict[str, Any]]]] = None, block: Any = "counted",
    patch: Optional[dict[str, Any]] = None, extra: Optional[dict[str, bytes]] = None, **kwargs: Any,
) -> bytes:
    """An archive made with the attached files: each ``(row, content)`` as its row and its member (``content``
    None: the row without a member). ``block``: the manifest's ``attached_files`` (None: no block)."""
    entities = dict(rows or {})
    members: dict[str, bytes] = {}
    count = size = 0
    for table, held in (("test_case_files", case_files), ("test_plan_run_evidence", evidence)):
        if held is None:
            continue
        entities[table] = [row for row, _content in held]
        for row, content in held:
            if content is not None:
                members[f"files/{table}/{row['id']}.bin"] = content
                count, size = count + 1, size + len(content)
    manifest = {**V5, **(patch or {})}
    if block == "counted":
        block = {"count": count, "bytes": size, "skipped": []}
    if block is not None:
        manifest["attached_files"] = block
    return build_archive(entities, manifest_patch=manifest, extra_members={**members, **(extra or {})}, **kwargs)


class _NoMongo:
    """An archive without run history never opens MongoDB."""

    def __getitem__(self, name: str) -> Any:
        raise KeyError(f"MongoDB was opened for {name}")


_UNOPENED: Any = _NoMongo()


async def _import(
    blob: bytes, *, storage: Optional[FakeStorage] = None, ledger: bool = True, mongo: Any = _UNOPENED,
) -> SimpleNamespace:
    """``run_import`` to its report: the session, the object store, and each ledger with the puts made before it.
    ``mongo`` None: the import is left to open MongoDB itself, as the worker leaves it."""
    session = _ImportSession(_answers())
    session.job_row = SimpleNamespace(options={}, cleanup="untouched")
    store = storage or FakeStorage()
    store.blobs[UPLOAD] = blob
    ledgers: list[tuple[dict[str, Any], list[str]]] = []
    outcome: dict[str, Any] = {}

    async def on_table(done: int, total: int) -> None:
        return None

    async def on_ledger(written: dict[str, Any]) -> None:
        ledgers.append((dict(written), list(store.puts)))

    job = SimpleNamespace(id=uuid.uuid4(), project_name=None, storage_key=UPLOAD)
    report = await svc.run_import(
        session, job=job, storage=store, actor=_actor(), now=dt.datetime.now(dt.timezone.utc), on_table=on_table,
        on_ledger=on_ledger if ledger else None, mongo=mongo, outcome=outcome,
    )
    return SimpleNamespace(report=report, session=session, storage=store, ledgers=ledgers, outcome=outcome)


@pytest.fixture
def inserted(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[dict[str, Any]]]:
    """Every row handed to ``_insert_batch``, per table, in order (the real batch still runs)."""
    seen: dict[str, list[dict[str, Any]]] = {}
    real = svc._insert_batch

    async def recording(db: Any, table: Any, rows: list[dict[str, Any]]) -> None:
        seen.setdefault(table.name, []).extend(dict(row) for row in rows)
        await real(db, table, rows)

    monkeypatch.setattr(svc, "_insert_batch", recording)
    return seen


def _skip(report: Any, entity: str, reason: str) -> int:
    return sum(s.count for s in report.skipped if (s.entity, s.reason) == (entity, reason))


# ── which archive carries them ──────────────────────────────────────────────

@pytest.mark.parametrize(("schema_version", "entities", "expected"), [
    (5, ["projects", "test_case_files"], True), (5, ["test_plan_run_evidence"], True),
    (5, ["projects", "managed_test_cases", "test_plan_runs"], False), (5, [], False),
    (4, ["test_case_files"], False), (4, list(FILE_TABLES), False),          # 0.2.0 wrote 4, and never a file
    (3, ["test_case_files"], False), (1, list(FILE_TABLES), False),
])
def test_an_archive_has_files_when_its_format_knows_them_and_it_lists_one(schema_version, entities, expected):
    assert svc.archive_has_files(schema_version, entities) is expected
    assert vocab.FILES_SCHEMA_VERSION == 5 == vocab.SCHEMA_VERSION and FILE_TABLES == ("test_case_files", "test_plan_run_evidence")


# ── refused before any write ────────────────────────────────────────────────

def _one(name: str = "shot.png", content: bytes = PNG, **extra: Any) -> tuple[dict[str, Any], bytes]:
    return _file(name, content, **extra), content


def _twice() -> bytes:
    row, content = _one()
    return _archive([(row, content), (dict(row), None)])


_REFUSALS = [
    ("a-row-without-its-file", lambda: _archive([(_file("shot.png", PNG), None)], block={"count": 1, "bytes": len(PNG)}),
     "tampered", "an attached file is missing"),
    ("a-file-without-a-row", lambda: _archive([], extra={f"files/test_case_files/{_id()}.bin": PNG},
                                              block={"count": 1, "bytes": len(PNG)}),
     "tampered", "an unexpected member"),
    ("a-file-longer-than-its-row-says", lambda: _archive([(_file("shot.png", PNG, size_bytes=len(PNG) - 1), PNG)]),
     "tampered", "an attached file does not match its row"),
    ("a-file-that-is-not-the-one-its-row-names", lambda: _archive([(_file("shot.png", PNG), PNG[:-1] + b"!")]),
     "tampered", "an attached file does not match its row"),
    ("the-same-file-twice", _twice, "invalid_row", "duplicate id"),
    ("an-empty-file", lambda: _archive([(_file("shot.png", PNG, size_bytes=0), PNG)]), "invalid_row", "size_bytes"),
    ("a-digest-that-is-none", lambda: _archive([(_file("shot.png", PNG, sha256="z" * 64), PNG)]),
     "invalid_row", "sha256"),
    ("a-count-that-differs", lambda: _archive([_one()], block={"count": 2, "bytes": len(PNG)}),
     "tampered", "an attached file count differs from the manifest"),
    ("a-size-that-differs", lambda: _archive([_one()], block={"count": 1, "bytes": len(PNG) + 1}),
     "tampered", "an attached file count differs from the manifest"),
    ("no-word-of-the-files-in-the-manifest", lambda: _archive([_one()], block=None),
     "tampered", "the attached files block is missing"),
    ("a-block-that-is-no-block", lambda: _archive([_one()], block=[1]), "tampered", "the attached files block is not valid"),
    ("what-was-left-out-is-no-list", lambda: _archive([_one()], block={"count": 1, "bytes": len(PNG), "skipped": 3}),
     "tampered", "the attached files block is not valid"),
    ("what-was-left-out-names-no-table", lambda: _archive([_one()], block={
        "count": 1, "bytes": len(PNG), "skipped": [{"entity": "Robert'); --", "reason": "file_unreadable", "count": 1}]}),
     "tampered", "the attached files block is not valid"),
    ("word-of-files-without-any", lambda: build_archive(
        {"test_suites": [_suite()]}, manifest_patch={**V5, "attached_files": {"count": 0, "bytes": 0}}),
     "tampered", "an unexpected attached files block"),
    ("a-file-in-an-archive-made-without-them", lambda: build_archive(
        {"test_suites": [_suite()]}, manifest_patch=V5, extra_members={f"files/test_case_files/{_id()}.bin": PNG}),
     "tampered", "an unexpected member"),
    ("files-in-the-format-of-0.2.0", lambda: _archive([_one()], patch={"schema_version": 4}),
     "tampered", "an unexpected member"),
    ("the-table-of-files-in-the-format-of-0.2.0", lambda: _archive([], patch={"schema_version": 4}, block=None),
     "unknown_entity", "contains test_case_files"),
    ("a-case-that-names-files-in-an-archive-without-them", lambda: build_archive(
        {"test_suites": [_suite()], "managed_test_cases": [{"id": _id(), "title": "Pays", "file_ids": [_id()]}]},
        manifest_patch=V5), "unknown_column", "managed_test_cases.file_ids"),
    ("where-the-source-kept-a-file", lambda: _archive([_one(storage_key="test-case-files/p/f")]),
     "unknown_column", "test_case_files.storage_key"),
    ("what-the-source's-scanner-said", lambda: _archive([_one(scan_status="clean")]),
     "unknown_column", "test_case_files.scan_status"),
    # only a member that IS an attached file may be an archive; the exception has no other reach
    ("an-archive-beside-the-files", lambda: _archive([_one()], extra={"files/somewhere/else.bin": ARCHIVE}),
     "unsafe_archive", "nested archive"),
    ("an-archive-under-a-files-name-without-the-files", lambda: build_archive(
        {"test_suites": [_suite()]}, manifest_patch=V5, extra_members={f"files/test_case_files/{_id()}.bin": ARCHIVE}),
     "unsafe_archive", "nested archive"),
]


@pytest.mark.parametrize(("builder", "code", "fragment"), [r[1:] for r in _REFUSALS], ids=[r[0] for r in _REFUSALS])
async def test_what_a_files_archive_may_not_carry_is_refused_before_any_write(builder, code, fragment):
    failure, session, calls = await _refused(builder())
    assert failure.code == code and fragment in failure.message, failure.message
    _assert_nothing_written(session, calls)


async def test_a_scanner_that_does_not_answer_fails_the_import_before_any_write(monkeypatch):
    async def down(content: bytes) -> str:
        raise malware_scan.ScannerUnavailable("TimeoutError")

    monkeypatch.setattr(malware_scan, "scan", down)
    failure, session, calls = await _refused(_archive([_one()]))
    assert failure.code == "scanner_unavailable"
    assert "malware scanner did not answer" in failure.message and "nothing was imported" in failure.message
    assert session.writes == [] and [c for c in calls if c[0] == "table"] == []


# ── the copy ────────────────────────────────────────────────────────────────

async def test_the_files_arrive_under_the_copys_own_keys_checked_by_this_deployment(import_world, inserted, monkeypatch):
    shot, data, notes = _file("D:\\work\\shots\\shot.PNG", PNG, media_type="text/html"), _file("data.zip", ARCHIVE), _file("notes.txt", TEXT)
    renamed, infected, huge = _file("setup.png", PROGRAM), _file("virus.txt", b"EICAR " * 8), _file("long.log", b"x" * 400)
    script = _file("run.sh", b"#!/bin/sh\n")
    unknown, case_id, version_id, alice = _id(), _id(), _id(), _id()
    suite = _suite()
    rows = {
        "test_suites": [suite],
        "managed_test_cases": [
            {"id": case_id, "title": "Pays", "test_suite_id": suite["id"],
             "file_ids": [shot["id"], renamed["id"], data["id"], unknown, infected["id"], huge["id"], script["id"]]},
            {"id": _id(), "title": "Refunds", "test_suite_id": suite["id"], "file_ids": [notes["id"]]},
            {"id": _id(), "title": "Declines", "test_suite_id": suite["id"], "file_ids": [renamed["id"]]},
            {"id": _id(), "title": "Logs in", "test_suite_id": suite["id"], "file_ids": None},
        ],
        "test_case_versions": [{"id": version_id, "test_case_id": case_id, "version": 1, "title": "Pays",
                                "status": "draft", "file_ids": [renamed["id"], shot["id"]]}],
    }
    held = [(shot, PNG), (data, ARCHIVE), (notes, TEXT), (renamed, PROGRAM), (infected, b"EICAR " * 8),
            (huge, b"x" * 400), (script, b"#!/bin/sh\n")]
    shot["uploaded_by_id"] = alice
    block = {"count": 7, "bytes": sum(len(c) for _r, c in held),
             "skipped": [{"entity": "test_case_files", "reason": "file_unreadable", "count": 2},
                         {"entity": "test_case_files", "reason": "a reason of a later version", "count": 5}]}
    scanned: list[tuple[bytes, list[str]]] = []
    world: dict[str, Any] = {}

    async def scan(content: bytes) -> str:
        scanned.append((content, list(world["session"].writes) if "session" in world else []))
        if content.startswith(b"EICAR"):
            raise malware_scan.MalwareFound("Eicar-Signature")
        return "clean"

    monkeypatch.setattr(malware_scan, "scan", scan)
    monkeypatch.setattr(settings, "EVIDENCE_MAX_FILE_BYTES", 300)
    done = await _import(_archive(held, rows=rows, block=block, directory=[{"id": alice, "username": "nobody-here"}]))
    report, storage = done.report, done.storage

    # three files are taken, under ids and keys of the copy; what the archive said of type and place is not used
    project_id = report.project_id
    taken = {row["sha256"]: row for row in inserted["test_case_files"]}
    assert set(taken) == {shot["sha256"], data["sha256"], notes["sha256"]} and report.inserted["test_case_files"] == 3
    source_ids = {row["id"] for row, _c in held}
    for row in taken.values():
        assert str(row["id"]) not in source_ids and row["project_id"] == project_id
        assert row["storage_key"] == f"test-case-files/{project_id}/{row['id']}"
        assert row["scan_status"] == "clean" and row["uploaded_at"] is not None
    assert (taken[shot["sha256"]]["file_name"], taken[shot["sha256"]]["media_type"]) == ("shot.PNG", "image/png")
    assert taken[data["sha256"]]["media_type"] == "application/zip" and taken[notes["sha256"]]["media_type"] == "text/plain"
    assert taken[shot["sha256"]]["size_bytes"] == len(PNG) and taken[shot["sha256"]]["uploaded_by_id"] is None
    # the bytes are stored as they were, a ZIP included, and nothing else is
    assert storage.objects == {
        taken[shot["sha256"]]["storage_key"]: PNG, taken[data["sha256"]]["storage_key"]: ARCHIVE,
        taken[notes["sha256"]]["storage_key"]: TEXT,
    }
    # every file was scanned here before the first write; the one too large and the ones of a wrong type were not
    assert sorted(c for c, _w in scanned) == sorted([PNG, ARCHIVE, TEXT, b"EICAR " * 8])
    assert all(writes == [] for _c, writes in scanned)

    # a case names the copies, in its own order; what did not come is no longer named, and the report says so
    new = {source["id"]: str(taken[source["sha256"]]["id"]) for source in (shot, data, notes)}
    cases = {row["title"]: row for row in inserted["managed_test_cases"]}
    assert cases["Pays"]["file_ids"] == [new[shot["id"]], new[data["id"]]]
    assert cases["Refunds"]["file_ids"] == [new[notes["id"]]]
    assert cases["Declines"]["file_ids"] is None and cases["Logs in"]["file_ids"] is None
    assert inserted["test_case_versions"][0]["file_ids"] == [new[shot["id"]]]
    assert ProjectDataSkip(entity="managed_test_cases", column="file_ids", reason="file_not_imported", count=2) in report.cleared
    assert ProjectDataSkip(entity="test_case_versions", column="file_ids", reason="file_not_imported", count=1) in report.cleared
    assert ProjectDataSkip(entity="test_case_files", column="uploaded_by_id", reason="user_not_found", count=1) in report.cleared
    assert {(s.reason, s.count) for s in report.skipped if s.entity == "test_case_files"} == {
        ("file_not_allowed", 2), ("file_malware", 1), ("file_too_large", 1), ("file_unreadable", 2)}
    assert all(s.reason in vocab.SKIP_REASONS for s in [*report.skipped, *report.cleared])

    # the ledger was committed before the first byte left Postgres, and success clears it in the same transaction
    assert done.ledgers == [({"project_id": str(project_id), "run_ids": [], "pipeline_ids": []}, [])]
    assert done.outcome["ledger"] == done.ledgers[0][0] and isinstance(done.session.job_row.cleanup, Null)
    assert report.history is None and storage.deleted_prefixes == []


async def test_the_files_of_results_follow_their_results(import_world, inserted):
    rows, ids = _world()
    proof, log = _file("declined.png", PNG, result_id=ids["failed"]), _file("server.log", TEXT, result_id=ids["passed"])
    done = await _import(_archive([], [(proof, PNG), (log, TEXT)], rows=rows))

    results = {row["status"]: row["id"] for row in inserted["test_plan_run_results"] if row["status"] in ("failed", "passed")}
    stored = {row["file_name"]: row for row in inserted["test_plan_run_evidence"]}
    assert stored["declined.png"]["result_id"] == results["failed"] and stored["server.log"]["result_id"] == results["passed"]
    project_id = done.report.project_id
    for row in stored.values():
        assert row["storage_key"] == f"test-evidence/{project_id}/{row['id']}" and row["scan_status"] == "not_scanned"
        assert str(row["id"]) not in (proof["id"], log["id"]) and row["project_id"] == project_id
    assert done.storage.objects == {stored["declined.png"]["storage_key"]: PNG, stored["server.log"]["storage_key"]: TEXT}
    assert done.report.inserted["test_plan_run_evidence"] == 2 and done.report.inserted["test_case_files"] == 0
    order = [s.split()[2] for s in done.session.statements if s.startswith("INSERT INTO test_")]
    assert order.index("test_plan_run_results") < order.index("test_plan_run_evidence")
    # a files archive that carries the evidence does not also call it left out
    assert not [s for s in done.report.skipped if s.entity == "test_plan_run_evidence"]


async def test_an_archive_whose_manifest_also_counts_its_files_as_left_out_reports_them_once(import_world, inserted):
    rows, ids = _world()
    proof = _file("declined.png", PNG, result_id=ids["failed"])
    left_out = {"test_signatures": 2, "test_plan_run_evidence": 9, "test_plan_run_result_defects": 1}
    done = await _import(_archive([], [(proof, PNG)], rows=rows, patch={"left_out": left_out}))
    assert _skip(done.report, "test_plan_run_evidence", "evidence_file") == 0
    assert _skip(done.report, "test_signatures", "signature") == 2
    assert _skip(done.report, "test_plan_run_result_defects", "defect_link") == 1


async def test_an_archive_made_with_the_option_from_a_project_without_files_writes_nothing_outside(import_world, inserted):
    suite = _suite()
    rows = {"test_suites": [suite], "managed_test_cases": [{"id": _id(), "title": "Pays", "test_suite_id": suite["id"]}]}
    done = await _import(_archive([], rows=rows), ledger=False)
    assert done.report.inserted["test_case_files"] == 0 and "test_plan_run_evidence" not in done.report.inserted
    assert done.storage.puts == [] and done.ledgers == [] and done.session.job_row.cleanup == "untouched"


async def test_when_no_file_is_taken_nothing_is_written_outside(import_world, inserted):
    done = await _import(_archive([_one("setup.png", PROGRAM)]), ledger=False)
    assert _skip(done.report, "test_case_files", "file_not_allowed") == 1 and done.report.inserted["test_case_files"] == 0
    assert done.storage.puts == [] and done.session.job_row.cleanup == "untouched"


async def test_files_are_never_stored_without_a_ledger(import_world):
    with pytest.raises(ProjectImportFailed) as refused:
        await _import(_archive([_one()]), ledger=False)
    assert refused.value.code == "import_failed" and refused.value.fmt == {"error_type": "LedgerUnavailable"}


@pytest.mark.parametrize("fails", [False, True])
async def test_an_import_with_files_and_no_run_history_never_opens_mongodb(import_world, fails, monkeypatch):
    """The worker passes no MongoDB handle. Without run history the import must not make one, on the way in or
    while it takes back what it stored."""
    def opened() -> Any:
        raise AssertionError("MongoDB was opened for an archive without run history")

    monkeypatch.setattr("app.db.mongo.get_mongo_db", opened)
    storage = FakeStorage()
    if fails:
        def fail(key: str) -> None:
            if len(storage.puts) == 2:
                raise ConnectionResetError("the store went away")
        storage.fail_put = fail
        with pytest.raises(ProjectImportFailed) as refused:
            await _import(_archive([_one("a.png"), _one("b.txt", TEXT)]), storage=storage, mongo=None)
        assert refused.value.code == "object_unreadable" and storage.objects == {}
        assert len(storage.deleted_prefixes) == 3
    else:
        done = await _import(_archive([_one("a.png"), _one("b.txt", TEXT)]), storage=storage, mongo=None)
        assert done.report.inserted["test_case_files"] == 2 and done.report.history is None
        assert len([key for key in storage.objects if key.startswith("test-case-files/")]) == 2


@pytest.mark.parametrize("fault", ["storage", "bytes"])
async def test_a_file_that_cannot_be_stored_fails_the_import_and_takes_back_what_was_stored(import_world, fault, monkeypatch):
    storage = FakeStorage()
    first, second = _one("a.png"), _one("b.txt", TEXT)
    if fault == "storage":
        def fail(key: str) -> None:
            if len(storage.puts) == 2:
                raise ConnectionResetError("the store went away")
        storage.fail_put = fail
    else:
        real = storage.put_object_stream

        async def short(key: str, fileobj: Any, *, size: int, content_type: str = "", bucket: Any = None) -> None:
            await real(key, io.BytesIO(fileobj.read(size - 1)), size=size, content_type=content_type)   # one byte lost

        monkeypatch.setattr(storage, "put_object_stream", short)
    with pytest.raises(ProjectImportFailed) as refused:
        await _import(_archive([first, second]), storage=storage)
    assert refused.value.code == "object_unreadable"
    assert refused.value.fmt == {"error_type": "ConnectionResetError" if fault == "storage" else "DigestMismatch"}
    project = storage.deleted_prefixes[0].rstrip("/")
    assert storage.deleted_prefixes == [f"{project}/", f"test-case-files/{project}/", f"test-evidence/{project}/"]
    assert storage.objects == {}


# ── the rules, one by one ───────────────────────────────────────────────────

def _verdicts(*accepted: tuple[str, uuid.UUID], refused: Optional[dict[tuple[str, uuid.UUID], str]] = None) -> Any:
    one = files.AcceptedFile(name="shot.png", media_type="image/png", scan_status="clean", size=3, sha256="0" * 64)
    return files.FileVerdicts(accepted={key: one for key in accepted}, refused=dict(refused or {}))


def test_a_row_of_a_file_nobody_judged_is_not_written():
    ctx = _ctx()
    source = uuid.uuid4()
    row = {"id": source, "file_name": "shot.png", "media_type": "image/png", "size_bytes": 3, "sha256": "0" * 64}
    assert svc.transform_row(ctx, spec_for("test_case_files"), dict(row)) is None
    assert ctx.skipped[("test_case_files", None, "file_not_allowed")] == 1
    ctx.files = _verdicts(refused={("test_case_files", source): "file_malware"})
    assert svc.transform_row(ctx, spec_for("test_case_files"), dict(row)) is None
    assert ctx.skipped[("test_case_files", None, "file_malware")] == 1
    # a file of results under the same id is another file
    ctx.files = _verdicts(("test_plan_run_evidence", source))
    assert svc.transform_row(ctx, spec_for("test_case_files"), dict(row)) is None
    ctx.files = _verdicts(("test_case_files", source))
    written = svc.transform_row(ctx, spec_for("test_case_files"), dict(row))
    assert written["id"] == ctx.derived_id(source) and written["storage_key"].endswith(f"/{written['id']}")


def test_the_files_a_case_names_are_the_copies_in_order():
    one, two, refused, result_file = (uuid.uuid4() for _ in range(4))
    verdicts = _verdicts(("test_case_files", one), ("test_case_files", two), ("test_plan_run_evidence", result_file))
    new_id = {one: uuid.uuid4(), two: uuid.uuid4(), result_file: uuid.uuid4()}.get
    named = [str(two), str(refused), "not an id", str(one).upper(), str(result_file)]
    kept, dropped = files.kept_ids(verdicts, named, new_id)
    assert kept == [str(new_id(two)), str(new_id(one))] and dropped == 3
    assert files.kept_ids(verdicts, [str(refused)], new_id) == (None, 1)
    assert files.kept_ids(verdicts, [], new_id) == (None, 0)
    for no_list in (None, "x", {"a": 1}, 7):
        assert files.kept_ids(verdicts, no_list, new_id) == (None, 0)
    # an id that cannot be computed is a file that did not come
    assert files.kept_ids(verdicts, [str(one)], lambda _source: None) == (None, 1)


def test_where_a_file_is_stored_is_the_projects_own_prefix_and_what_a_cleanup_empties():
    project, file_id = uuid.uuid4(), uuid.uuid4()
    assert files.storage_key("test_case_files", project, file_id) == f"test-case-files/{project}/{file_id}"
    assert files.storage_key("test_plan_run_evidence", project, file_id) == f"test-evidence/{project}/{file_id}"
    assert files.project_prefixes(project) == (f"test-case-files/{project}/", f"test-evidence/{project}/")
    assert all(files.storage_key(table, project, file_id).startswith(prefix)
               for table, prefix in zip(FILE_TABLES, files.project_prefixes(project), strict=True))
    with pytest.raises(KeyError):
        files.storage_key("test_signatures", project, file_id)


@pytest.mark.parametrize(("name", "content", "limit", "expected"), [
    ("shot.png", PNG, 1000, None), ("shot.png", PNG, len(PNG), None),
    ("shot.png", PNG, len(PNG) - 1, "file_too_large"),
    ("shot.png", PROGRAM, 1000, "file_not_allowed"),         # not what its name says
    ("shot.exe", PNG, 1000, "file_not_allowed"),             # a type that cannot be attached
    ("page.html", TEXT, 1000, "file_not_allowed"), ("shot", PNG, 1000, "file_not_allowed"),
    ("notes.txt", b"binary\x00data", 1000, "file_not_allowed"),
    ("data.zip", ARCHIVE, 1000, None), ("data.zip", PNG, 1000, "file_not_allowed"),
])
async def test_a_file_is_judged_as_an_upload_would_be(name, content, limit, expected):
    row = _file(name, content)
    key = ("test_case_files", uuid.UUID(row["id"]))
    found = files.FilesPreflight(rows={key: files.ArchivedFile(name=name, size=len(content), sha256=row["sha256"])})
    blob = _archive([(row, content)])
    verdicts = await files.check(io.BytesIO(blob), found, max_bytes=limit)
    assert verdicts.refused.get(key) == expected and (key in verdicts.accepted) is (expected is None)
    if expected is None:
        assert verdicts.accepted[key].scan_status == "not_scanned"       # no scanner is set up here
        assert verdicts.accepted[key].media_type == files.words.TYPES[name.rpartition(".")[2]][0]


@pytest.mark.parametrize("claimed", [len(PNG) + 1, len(PNG) - 1])
async def test_a_member_that_does_not_hold_what_its_row_says_is_not_taken(claimed):
    """The check reads each member itself and trusts no earlier comparison: more or fewer bytes than the row
    says is not the file the row describes."""
    row = _file("shot.png", PNG)
    key = ("test_case_files", uuid.UUID(row["id"]))
    found = files.FilesPreflight(rows={key: files.ArchivedFile(name="shot.png", size=claimed, sha256=row["sha256"])})
    verdicts = await files.check(io.BytesIO(_archive([(row, PNG)])), found, max_bytes=1000)
    assert verdicts.refused == {key: "file_not_allowed"} and verdicts.accepted == {}


def test_a_row_is_held_against_the_member_itself_as_well_as_the_signed_list():
    """A signed list that agrees with a row proves nothing when the member under that name holds something
    else: the row is compared with the member's own size too."""
    row = _file("shot.png", PNG)
    key = ("test_case_files", uuid.UUID(row["id"]))
    member = f"files/test_case_files/{row['id']}.bin"

    def held(claimed: int) -> tuple[Any, dict[str, Any], Any]:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(member, PNG)
        manifest = {"files": [{"name": member, "bytes": claimed, "sha256": row["sha256"]}],
                    "attached_files": {"count": 1, "bytes": claimed, "skipped": []}}
        found = files.FilesPreflight(rows={key: files.ArchivedFile(name="shot.png", size=claimed, sha256=row["sha256"])})
        return zipfile.ZipFile(buf), manifest, found

    files.validate(*held(len(PNG)))                               # the member is what the row and the list say
    for claimed in (len(PNG) + 1, len(PNG) - 1):
        with pytest.raises(files.FilesRefused) as refused:
            files.validate(*held(claimed))
        assert refused.value.code == "tampered" and refused.value.fmt == {"reason": "an attached file does not match its row"}


def test_an_archive_with_files_is_scanned_under_the_limits_of_an_archive_with_run_history(monkeypatch):
    """Attached files do not fit the limits of a settings-and-catalog archive (1 GiB unpacked, 10,000 members):
    with files the scan uses the limits of an archive with run history; without them it keeps its own."""
    blob = _archive([_one()])
    monkeypatch.setattr(vocab, "IMPORT_MAX_TOTAL_UNCOMPRESSED", 16)           # far less than this archive holds
    assert svc._scan(io.BytesIO(blob), has_files=True) >= 3
    with pytest.raises(ProjectImportFailed) as refused:
        svc._scan(io.BytesIO(blob))
    assert refused.value.code == "unsafe_archive"
    assert svc._scan_caps(False, True) == svc._scan_caps(True) != svc._scan_caps(False)


_RUN_FILE = "objects/8c1d9e2a-7f0b-4b6e-9a55-0d6c3c1f2a11/000001.bin"
_CASE_FILE = f"files/test_case_files/{uuid.UUID(int=7)}.bin"
_REPEATED = b"still waiting for the device\n" * 40_000              # about 1 MiB that deflates far past the limit


def _packed(members: dict[str, bytes], method: int = zipfile.ZIP_STORED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", method) as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    return buf.getvalue()


@pytest.mark.parametrize(("has_history", "has_files", "accepted"), [
    (False, False, set()), (True, False, {_RUN_FILE}), (False, True, {_CASE_FILE}), (True, True, {_RUN_FILE, _CASE_FILE}),
])
def test_each_kind_of_attached_file_may_be_an_archive_only_where_that_kind_travels(has_history, has_files, accepted):
    """A run's attached file and a file of a test case are both kept as the bytes they are, and either can be a
    ZIP. The scan lets each be one only in an archive that carries that kind."""
    for name in (_RUN_FILE, _CASE_FILE):
        raw = _packed({name: ARCHIVE})
        if name in accepted:
            assert svc._scan(io.BytesIO(raw), has_history, has_files) == 1
            continue
        with pytest.raises(ProjectImportFailed) as refused:
            svc._scan(io.BytesIO(raw), has_history, has_files)
        assert refused.value.code == "unsafe_archive" and "nested archive" in refused.value.message


@pytest.mark.parametrize("has_history", [False, True])
def test_a_file_of_a_test_case_is_held_to_the_ratio_and_a_runs_attached_file_is_not(has_history):
    """The export writes the files of test cases and results uncompressed, so none it writes packs past the ratio
    limit. A run's attached file is written deflated and may. Only that one is excused."""
    with pytest.raises(ProjectImportFailed) as refused:
        svc._scan(io.BytesIO(_packed({_CASE_FILE: _REPEATED}, zipfile.ZIP_DEFLATED)), has_history, True)
    assert refused.value.code == "unsafe_archive" and "compression ratio" in refused.value.message
    assert svc._scan(io.BytesIO(_packed({_CASE_FILE: _REPEATED})), has_history, True) == 1     # as the export writes it
    if has_history:
        assert svc._scan(io.BytesIO(_packed({_RUN_FILE: _REPEATED}, zipfile.ZIP_DEFLATED)), True, True) == 1
