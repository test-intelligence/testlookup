"""Project archives — the export side of Include attached files.

The fake session of ``test_project_export_service`` serves rows per table; the archive is the real
``build_archive`` output, read back. The source files are in the fake object store, as an upload left them.
The round trip against PostgreSQL and a real object store is in
``tests/integration/test_project_import_postgres.py``.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import uuid
import zipfile
from datetime import datetime, timezone
from typing import Any, Optional

import pytest
from sqlalchemy.dialects import postgresql

from app.core.config import Settings
from app.models.schemas import ProjectDataOptions, ProjectExportRequest
from app.services import project_export_files as fx
from app.services import project_export_service as svc
from app.services import project_export_vocab as vocab
from app.services.project_export_entities import (
    CATALOG_TABLES,
    FILE_TABLES,
    FILES_UNTICKED_REASONS,
    exported_columns,
    left_out_tables,
    plan,
    spec_for,
)
from app.services.project_export_scrub import TEXT_PASS_EXEMPT
from tests import test_project_export_service as base
from tests.test_project_export_plan_runs import _with_runs
from tests.test_project_export_service import FakeStorage, RecordingSession, _CountingSession, _run, _seed

signing = base.signing                    # the fixture of that module, under its own name

WHEN = datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc)
PNG = b"\x89PNG\r\n\x1a\n" + b"a screenshot " * 6
TEXT = b"1. Open the basket\n2. Pay\n"
FILES = ProjectDataOptions(include_files=True)
RUNS_AND_FILES = ProjectDataOptions(include_plan_runs=True, include_files=True)


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


def _of_the_project(stmt: Any, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``rows`` as the statement's own ``project_id = …`` would leave them (all of them when it names none)."""
    asked = {str(value) for name, value in stmt.compile().params.items() if name.startswith("project_id")}
    return [row for row in rows if not asked or str(row.get("project_id")) in asked]


class _Session(_CountingSession):
    """The counting session, which also answers what the export asks about files before its first member."""

    def __init__(self, rows: dict[str, list[dict[str, Any]]], users: list[tuple] = (), **kwargs: Any) -> None:
        super().__init__(rows, users, counts=kwargs.pop("counts", {}))
        self.asked: list[str] = []

    async def scalars(self, stmt: Any) -> _Rows:
        table = self._table(stmt)
        self.asked.append(f"named:{table}")
        return _Rows([row["file_ids"] for row in self.rows.get(table, []) if row.get("file_ids") is not None])

    async def execute(self, stmt: Any, *args: Any, **kwargs: Any) -> Any:
        table, text = self._table(stmt), str(stmt)
        if table == "test_case_files" and "count(" not in text:
            self.asked.append("sizes:test_case_files")
            return _Rows([(row["id"], row["size_bytes"]) for row in _of_the_project(stmt, self.rows.get(table, []))])
        if table == "test_plan_run_evidence" and "sum(" in text:
            self.asked.append("sizes:test_plan_run_evidence")
            rows = _of_the_project(stmt, self.rows.get(table, []))
            return _Rows([(len(rows), sum(row["size_bytes"] for row in rows))])
        return await super().execute(stmt, *args, **kwargs)


class _Store(FakeStorage):
    """The archive lands in ``objects``; the attached files are read from ``held`` (key → bytes, or an error)."""

    def __init__(self, held: Optional[dict[str, Any]] = None) -> None:
        super().__init__()
        self.held = dict(held or {})
        self.read: list[str] = []

    async def stream_object(self, key: str, bucket: Optional[str] = None) -> Any:
        if key not in self.held:
            async for piece in super().stream_object(key, bucket):
                yield piece
            return
        self.read.append(key)
        data = self.held[key]
        if isinstance(data, Exception):
            raise data
        for start in range(0, len(data), 11):
            yield data[start:start + 11]


def _file(project_id: uuid.UUID, name: str, content: bytes, *, prefix: str = "test-case-files", **extra: Any) -> dict[str, Any]:
    file_id = uuid.uuid4()
    return {"id": file_id, "project_id": project_id, "file_name": name, "media_type": "image/png",
            "size_bytes": len(content), "sha256": hashlib.sha256(content).hexdigest(),
            "storage_key": f"{prefix}/{project_id}/{file_id}", "scan_status": "clean", "uploaded_at": WHEN, **extra}


def _archive(storage: _Store) -> zipfile.ZipFile:
    (data,) = storage.objects.values()
    return zipfile.ZipFile(io.BytesIO(data))


def _lines(archive: Any, name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in archive.read(name).decode().splitlines()]


def _with_files() -> tuple[Any, dict[str, list[dict[str, Any]]], list[tuple], dict[str, dict[str, Any]], _Store]:
    """The export seed; its case names a screenshot and a file whose bytes are gone, an old version names a text
    file, and one more file is named by nothing (an upload nobody saved)."""
    project, rows, users = _seed()
    shot = _file(project.id, "shot.png", PNG, uploaded_by_id=users[0][0])
    notes = _file(project.id, "notes.txt", TEXT, uploaded_by_id=project.stranger)
    lost = _file(project.id, "lost.png", PNG)
    orphan = _file(project.id, "orphan.png", PNG)
    case = rows["managed_test_cases"][0]
    case["file_ids"] = [str(shot["id"]), str(lost["id"])]
    rows["test_case_versions"] = [{"id": uuid.uuid4(), "test_case_id": case["id"], "version": 1, "title": "Login works",
                                   "status": "draft", "file_ids": [str(notes["id"])], "created_at": WHEN}]
    rows["test_case_files"] = [shot, notes, lost, orphan]
    store = _Store({shot["storage_key"]: PNG, notes["storage_key"]: TEXT, orphan["storage_key"]: PNG})
    return project, rows, users, {"shot": shot, "notes": notes, "lost": lost, "orphan": orphan}, store


# ── the option ──────────────────────────────────────────────────────────────

def test_the_option_is_off_unless_asked_for() -> None:
    assert ProjectExportRequest().include_files is False and ProjectDataOptions().include_files is False
    assert ProjectExportRequest(include_files=True).include_files is True
    assert svc.is_large_export(FILES) and svc.is_large_export({"include_files": True})
    assert svc.is_large_export({"include_history": True}) and not svc.is_large_export({"include_plan_runs": True})
    assert not svc.is_large_export(None) and not svc.is_large_export({"include_files": False})
    assert svc.is_history_job("export", {"include_files": True}) and not svc.is_history_job("export", {})
    assert svc.max_export_bytes(history=False, files=False) == vocab.EXPORT_MAX_BYTES
    assert svc.max_export_bytes(history=False, files=True) == vocab.HISTORY_EXPORT_MAX_BYTES
    assert [svc.too_large_code(history=h, files=f) for h, f in ((False, False), (False, True), (True, True))] == [
        "export_too_large", "files_too_large", "history_too_large"]


@pytest.mark.parametrize(("history", "files"), [(False, False), (True, False), (False, True), (True, True)])
def test_the_export_packs_for_the_ratio_limit_its_own_import_will_apply(history, files, monkeypatch):
    """A part that would deflate past the import's ratio limit is stored uncompressed. The limit has to be the one
    the import scans THAT archive with: with attached files it is the one of an archive with run history."""
    from app.services import project_import_service as importer

    monkeypatch.setattr(vocab, "IMPORT_MAX_RATIO", 150)
    monkeypatch.setattr(vocab, "IMPORT_HISTORY_MAX_RATIO", 250)
    assert svc.import_max_ratio(history=history, files=files) == importer._scan_caps(history, files)["max_ratio"]
    assert svc.import_max_ratio(history=history, files=files) == (250 if history or files else 150)


def test_no_attached_file_is_larger_than_what_an_archive_takes_for_one() -> None:
    limit = Settings.model_fields["EVIDENCE_MAX_FILE_BYTES"]
    most = next(m.le for m in limit.metadata if getattr(m, "le", None) is not None)
    assert vocab.ATTACHED_FILE_MAX_BYTES == most <= vocab.IMPORT_HISTORY_MAX_ENTRY_UNCOMPRESSED
    assert vocab.ATTACHED_FILE_MAX_BYTES <= vocab.HISTORY_EXPORT_MAX_BYTES


def test_the_plan_of_each_choice() -> None:
    assert FILE_TABLES == ("test_case_files", "test_plan_run_evidence")
    tables = lambda **chosen: [spec.table for spec in plan(**chosen)]          # noqa: E731
    assert tables() == list(CATALOG_TABLES) and not set(tables(include_plan_runs=True)) & set(FILE_TABLES)
    assert tables(include_files=True) == [*CATALOG_TABLES, "test_case_files"]
    with_both = tables(include_plan_runs=True, include_files=True)
    assert with_both[-2:] == ["test_case_files", "test_plan_run_evidence"]
    assert with_both.index("test_plan_run_results") < with_both.index("test_plan_run_evidence")
    # with the run history too, the files come before it, as everything of the catalog does
    everything = tables(include_history=True, include_plan_runs=True, include_files=True)
    assert everything.index("test_plan_run_evidence") < everything.index("test_runs")
    assert set(FILES_UNTICKED_REASONS) == set(FILE_TABLES)
    # which files a case names travels only with the files
    for table in ("managed_test_cases", "test_case_versions"):
        spec = spec_for(table)
        assert spec.files_columns == ("file_ids",) and "file_ids" not in spec.drop
        assert "file_ids" not in exported_columns(spec, schema_version=5)
        assert "file_ids" in exported_columns(spec, schema_version=5, files=True)
    for table in FILE_TABLES:
        columns = exported_columns(spec_for(table), schema_version=5, files=True)
        assert {"id", "file_name", "size_bytes", "sha256"} <= set(columns)
        assert not {"storage_key", "scan_status"} & set(columns)               # the deployment's own, never an archive's
        assert TEXT_PASS_EXEMPT[table] == {"file_name", "media_type", "sha256"}
    assert left_out_tables(plan_runs=True) == ("test_signatures", "test_plan_run_evidence", "test_plan_run_result_defects")
    assert left_out_tables(plan_runs=True, files=True) == ("test_signatures", "test_plan_run_result_defects")
    assert left_out_tables(plan_runs=False, files=True) == ("test_signatures",)


def test_a_file_member_is_named_by_its_table_and_its_source_id() -> None:
    file_id = uuid.uuid4()
    for table in FILE_TABLES:
        name = fx.member_name(table, file_id)
        assert name == f"files/{table}/{file_id}.bin" and fx.member_of(name) == (table, file_id)
    for other in (f"files/test_signatures/{file_id}.bin", f"files/test_case_files/{file_id}.zip",
                  f"files/test_case_files/{file_id}.bin/x", f"files/test_case_files/{str(file_id).upper()}.bin",
                  f"x/files/test_case_files/{file_id}.bin", "files/test_case_files/../a.bin",
                  f"files/test_case_files/{file_id}.bin\n", f"objects/{file_id}/000001.bin"):
        assert fx.member_of(other) is None, other


def test_the_rows_of_files_are_read_with_their_keys_and_written_without_them() -> None:
    project_id = uuid.uuid4()
    for table in FILE_TABLES:
        spec = spec_for(table)
        columns = exported_columns(spec, schema_version=5, files=True)
        statement = svc.file_rows_statement(spec, project_id, columns)
        assert [c.name for c in statement.selected_columns] == [*columns, "storage_key"]
        sql = str(statement.compile(dialect=postgresql.dialect()))
        assert f"{table}.project_id = " in sql and f"ORDER BY {table}.id" in sql
    assert svc.file_rows_statement(spec_for("managed_test_cases"), project_id, ("id",)) is None


# ── without the option ──────────────────────────────────────────────────────

@pytest.mark.parametrize("options", [None, ProjectDataOptions(), {"include_files": False}, {"include_plan_runs": True}])
def test_without_the_option_no_file_travels_and_no_case_says_which_it_has(signing: Any, options: Any) -> None:
    project, rows, users, files, storage = _with_files()
    db = _Session(rows, users)

    _run(db, project, storage, sign_db=RecordingSession({}), options=options)

    archive = _archive(storage)
    manifest = json.loads(archive.read("manifest.json"))
    assert not set(FILE_TABLES) & set(manifest["entities"]) and "attached_files" not in manifest
    assert not [name for name in archive.namelist() if name.startswith(("files/", "entities/test_case_files/"))]
    assert set(FILE_TABLES) <= set(manifest["excluded"]["artefact_or_index"])
    (case,) = _lines(archive, "entities/managed_test_cases/part-0001.jsonl")
    assert "file_ids" not in case and "file_ids" not in manifest["entities"]["managed_test_cases"]["columns"]
    assert storage.read == [] and db.asked == []                     # nothing about files is even asked
    readme = " ".join(archive.read("README.txt").decode().split())
    assert "attachments or other stored files," in readme and "files/test_case_files/" not in readme


# ── with it ─────────────────────────────────────────────────────────────────

def test_the_option_writes_each_named_file_once_checked_against_its_row(signing: Any) -> None:
    project, rows, users, files, storage = _with_files()
    shot, notes, lost, orphan = (files[name] for name in ("shot", "notes", "lost", "orphan"))
    db = _Session(rows, users)

    _run(db, project, storage, sign_db=RecordingSession({}), options=FILES)

    archive = _archive(storage)
    manifest = json.loads(archive.read("manifest.json"))
    members = {f"files/test_case_files/{shot['id']}.bin": PNG, f"files/test_case_files/{notes['id']}.bin": TEXT}
    assert {name: archive.read(name) for name in archive.namelist() if name.startswith("files/")} == members
    for name, content in members.items():
        info = archive.getinfo(name)
        assert info.compress_type == zipfile.ZIP_STORED and info.file_size == len(content)
        listed = next(f for f in manifest["files"] if f["name"] == name)       # hashed in the signed manifest
        assert (listed["bytes"], listed["sha256"]) == (len(content), hashlib.sha256(content).hexdigest())
    assert manifest["attached_files"] == {
        "count": 2, "bytes": len(PNG) + len(TEXT),
        "skipped": [{"entity": "test_case_files", "reason": "file_unreadable", "count": 1}],
    }
    # a row for each file that travels, in the order of the members, and none for the lost or the unnamed one
    written = _lines(archive, "entities/test_case_files/part-0001.jsonl")
    assert [row["id"] for row in written] == [str(shot["id"]), str(notes["id"])]
    assert manifest["entities"]["test_case_files"]["rows"] == 2
    assert set(written[0]) == {"id", "project_id", "file_name", "media_type", "size_bytes", "sha256", "uploaded_by_id",
                               "uploaded_at"}
    assert written[0]["uploaded_by_id"] == str(users[0][0]) and (written[0]["size_bytes"], written[0]["sha256"]) == (
        len(PNG), hashlib.sha256(PNG).hexdigest())
    whole = b"".join(archive.read(name) for name in archive.namelist() if not name.startswith("files/"))
    assert b"test-case-files/" not in whole and b"scan_status" not in whole and str(orphan["id"]).encode() not in whole
    # the case still names both of its files; an import leaves out the one that did not come
    (case,) = _lines(archive, "entities/managed_test_cases/part-0001.jsonl")
    assert case["file_ids"] == [str(shot["id"]), str(lost["id"])]
    assert _lines(archive, "entities/test_case_versions/part-0001.jsonl")[0]["file_ids"] == [str(notes["id"])]
    assert "test_plan_run_evidence" not in manifest["entities"]                # the results are not there either
    assert "test_plan_run_evidence" in manifest["excluded"]["artefact_or_index"]
    assert sorted(storage.read) == sorted([shot["storage_key"], notes["storage_key"]])   # the unnamed one is not read
    assert db.asked[:3] == ["named:managed_test_cases", "named:test_case_versions", "sizes:test_case_files"]
    names = archive.namelist()
    assert names.index(f"files/test_case_files/{shot['id']}.bin") < names.index("entities/test_case_files/part-0001.jsonl")
    readme = " ".join(archive.read("README.txt").decode().split())
    assert "files/test_case_files/" in readme and "attached_files" in readme
    # … and it no longer says that no stored file travels: only the attachments of automated runs stay behind
    assert "attachments or other stored files," not in readme and "the attachments of automated runs," in readme


def test_with_the_plan_runs_the_files_of_results_travel_too(signing: Any) -> None:
    project, rows, users, ids = _with_runs()
    proof = _file(project.id, "declined.png", PNG, prefix="test-evidence", result_id=ids["result"], uploaded_by_id=users[1][0])
    gone = _file(project.id, "gone.log", TEXT, prefix="test-evidence", result_id=ids["result"])
    rows["test_plan_run_evidence"] = [proof, gone]
    storage = _Store({proof["storage_key"]: PNG})
    db = _Session(rows, users, counts={"test_signatures": 2, "test_plan_run_result_defects": 1})

    _run(db, project, storage, sign_db=RecordingSession({}), options=RUNS_AND_FILES)

    archive = _archive(storage)
    manifest = json.loads(archive.read("manifest.json"))
    assert archive.read(f"files/test_plan_run_evidence/{proof['id']}.bin") == PNG
    (row,) = _lines(archive, "entities/test_plan_run_evidence/part-0001.jsonl")
    assert (row["id"], row["result_id"], row["uploaded_by_id"]) == (str(proof["id"]), str(ids["result"]), str(users[1][0]))
    assert "storage_key" not in row and "scan_status" not in row
    assert manifest["attached_files"] == {
        "count": 1, "bytes": len(PNG),
        "skipped": [{"entity": "test_plan_run_evidence", "reason": "file_unreadable", "count": 1}],
    }
    assert manifest["entities"]["test_case_files"]["rows"] == 0
    # what still stays behind is counted; the files of results are no longer among it
    assert manifest["left_out"] == {"test_signatures": 2, "test_plan_run_result_defects": 1}
    assert not set(FILE_TABLES) & {t for tables in manifest["excluded"].values() for t in tables}
    assert "sizes:test_plan_run_evidence" in db.asked


@pytest.mark.parametrize(("stored", "why"), [
    (PNG + b"!", "longer than its row says"), (PNG[:-1], "shorter"), (PNG[:-1] + b"!", "other bytes of the same length"),
    (FileNotFoundError("gone"), "not in the store"), (TimeoutError("slow"), "a store that does not answer"),
])
def test_a_file_that_is_not_what_its_row_says_is_left_out_and_counted(signing: Any, stored: Any, why: str) -> None:
    project, rows, users = _seed()
    shot = _file(project.id, "shot.png", PNG)
    rows["managed_test_cases"][0]["file_ids"] = [str(shot["id"])]
    rows["test_case_files"] = [shot]
    storage = _Store({shot["storage_key"]: stored})

    _run(_Session(rows, users), project, storage, sign_db=RecordingSession({}), options=FILES)

    archive = _archive(storage)
    manifest = json.loads(archive.read("manifest.json"))
    assert not [name for name in archive.namelist() if name.startswith("files/")], why
    assert manifest["entities"]["test_case_files"] == {**manifest["entities"]["test_case_files"], "rows": 0, "parts": 0}
    assert manifest["attached_files"] == {
        "count": 0, "bytes": 0, "skipped": [{"entity": "test_case_files", "reason": "file_unreadable", "count": 1}]}


@pytest.mark.parametrize(("row", "read"), [
    ({"size_bytes": 0}, False), ({"size_bytes": vocab.ATTACHED_FILE_MAX_BYTES + 1}, False),
    ({"storage_key": None}, False), ({"storage_key": ""}, False), ({"sha256": "0" * 64}, True),
])
def test_a_row_that_cannot_describe_a_file_is_left_out_without_reading_more_than_it_may(row: dict[str, Any], read: bool) -> None:
    held = _file(uuid.uuid4(), "shot.png", PNG)
    storage = _Store({held["storage_key"]: PNG})
    stats: dict[str, Any] = {}
    of_row = fx.companion(storage, "test_case_files", named=None, stats=stats)
    raw = {**held, **row}
    assert asyncio.run(of_row(raw)) is None and "storage_key" not in raw
    assert bool(storage.read) is read
    assert fx.files_block(stats) == {
        "count": 0, "bytes": 0, "skipped": [{"entity": "test_case_files", "reason": "file_unreadable", "count": 1}]}
    with pytest.raises(ValueError):
        fx.companion(storage, "test_signatures", named=None, stats={})


def test_reading_stops_once_a_file_holds_more_than_its_row_says() -> None:
    held = _file(uuid.uuid4(), "shot.png", b"0123456789")
    pieces: list[int] = []

    class Endless(_Store):
        async def stream_object(self, key: str, bucket: Optional[str] = None) -> Any:
            for n in range(1000):
                pieces.append(n)
                yield b"0123456789"

    of_row = fx.companion(Endless(), "test_case_files", named=None, stats={})
    assert asyncio.run(of_row(dict(held))) is None and len(pieces) == 2


# ── the limits, checked before the first member ─────────────────────────────

def _planned(count: int, size: int) -> fx.FilePlan:
    return fx.FilePlan(count=count, bytes=size, named=frozenset())


def test_files_that_would_not_fit_an_archive_are_refused_before_one_is_read() -> None:
    from types import SimpleNamespace

    most_members = vocab.HISTORY_MAX_MEMBERS - 64
    fx.precheck(_planned(most_members, vocab.HISTORY_EXPORT_MAX_BYTES))
    for too_much in (_planned(most_members + 1, 1), _planned(1, vocab.HISTORY_EXPORT_MAX_BYTES + 1)):
        with pytest.raises(svc.ProjectExportFailed) as refused:
            fx.precheck(too_much)
        assert refused.value.code == "files_too_large"
    # with the run history, its stored objects count toward the same limits
    objects = SimpleNamespace(count=most_members - 10, bytes=vocab.HISTORY_EXPORT_MAX_BYTES - 100)
    fx.precheck(_planned(10, 100), objects=objects)
    for too_much in (_planned(11, 100), _planned(10, 101)):
        with pytest.raises(svc.ProjectExportFailed):
            fx.precheck(too_much, objects=objects)
    assert "2 GB" in vocab.ERROR_SENTENCES["files_too_large"] and "{" not in vocab.ERROR_SENTENCES["files_too_large"]


def test_too_many_files_fail_the_export_with_nothing_read_or_written(signing: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The limit here is far above what the archive itself would hold (a few KB), so only the check made on
    the rows, before the first member, can refuse: the build's own limit never comes into it."""
    project, rows, users, files, storage = _with_files()
    limit = 4 * 1024 ** 2
    monkeypatch.setattr(vocab, "HISTORY_EXPORT_MAX_BYTES", limit)
    files["lost"]["size_bytes"] = limit - len(PNG) - len(TEXT) + 1          # its bytes are gone; its row still counts
    with pytest.raises(svc.ProjectExportFailed) as refused:
        _run(_Session(rows, users), project, storage, sign_db=RecordingSession({}), options=FILES)
    assert refused.value.code == "files_too_large" and storage.read == [] and storage.objects == {}
    files["lost"]["size_bytes"] -= 1                                        # one byte less: the rows fit, the export is made
    _run(_Session(rows, users), project, storage, sign_db=RecordingSession({}), options=FILES)
    assert sorted(storage.read) == sorted([files["shot"]["storage_key"], files["notes"]["storage_key"]])
    assert len(storage.objects) == 1 and len(next(iter(storage.objects.values()))) < limit // 100


def test_the_stored_objects_of_the_run_history_count_toward_the_same_limits() -> None:
    from types import SimpleNamespace

    project, rows, users, _files, storage = _with_files()
    rows["test_plan_run_evidence"] = [_file(project.id, "a.png", PNG, prefix="test-evidence", result_id=uuid.uuid4())]
    planned = 2 * len(PNG) + len(TEXT)

    def plan(history: Any, options: Any = FILES) -> Any:
        return asyncio.run(svc._plan_files(
            _Session(rows, users), project_id=project.id, options=options, storage=storage, history=history,
        ))

    def with_objects(size: int) -> Any:
        return SimpleNamespace(objects=SimpleNamespace(count=5, bytes=size))

    alone = plan(None)
    assert alone.plan.count == 3 and alone.plan.bytes == planned and alone.storage is storage
    assert plan(None, RUNS_AND_FILES).plan.count == 4            # the file of a result counts only with the runs
    assert plan(with_objects(vocab.HISTORY_EXPORT_MAX_BYTES - planned)).plan.count == 3      # together they just fit
    with pytest.raises(svc.ProjectExportFailed) as refused:
        plan(with_objects(vocab.HISTORY_EXPORT_MAX_BYTES - planned + 1))
    assert refused.value.code == "files_too_large"


def test_what_the_plan_counts_is_what_would_travel() -> None:
    project, rows, users, files, _storage = _with_files()
    elsewhere = uuid.uuid4()                                                     # another project of the same server
    rows["test_plan_run_evidence"] = [
        _file(project.id, "a.png", PNG, prefix="test-evidence", result_id=uuid.uuid4()),
        _file(elsewhere, "b.png", PNG + PNG, prefix="test-evidence", result_id=uuid.uuid4()),
    ]
    theirs = _file(elsewhere, "theirs.png", PNG + TEXT)
    rows["test_case_files"].append(theirs)
    rows["managed_test_cases"][0]["file_ids"].append(str(theirs["id"]))         # named here, held by the other project
    found = asyncio.run(fx.plan_files(_Session(rows, users), project.id, plan_runs=False))
    # named ones only (the orphan is not), this project's only, and no file of a result without the runs
    assert (found.count, found.bytes) == (3, 2 * len(PNG) + len(TEXT))
    assert found.named == {str(files[name]["id"]) for name in ("shot", "notes", "lost")} | {str(theirs["id"])}
    with_runs = asyncio.run(fx.plan_files(_Session(rows, users), project.id, plan_runs=True))
    assert (with_runs.count, with_runs.bytes) == (4, 3 * len(PNG) + len(TEXT))   # + this project's one result file


# ── with the run history ────────────────────────────────────────────────────

def test_the_rows_of_an_entity_come_from_one_place_for_both_kinds_of_export() -> None:
    """``entity_statement`` is the one choice between the rows of a file table and any other rows. The catalog
    build and the history build both ask it, so neither can pick with ``or`` (a SELECT has no truth value)."""
    import inspect

    project_id, files, cases = uuid.uuid4(), spec_for("test_case_files"), spec_for("managed_test_cases")
    columns = exported_columns(files, schema_version=vocab.SCHEMA_VERSION, files=True)
    other = object()

    def never() -> Any:
        raise AssertionError("a table of files has rows of its own")

    chosen = svc.entity_statement(files, project_id, columns, with_files=True, otherwise=never)
    assert [c.name for c in chosen.selected_columns] == [*columns, fx.KEY_COLUMN]
    assert svc.entity_statement(files, project_id, columns, with_files=False, otherwise=lambda: other) is other
    assert svc.entity_statement(cases, project_id, ("id",), with_files=True, otherwise=lambda: other) is other
    for build in (svc.iter_members, svc.iter_history_members):
        source = inspect.getsource(build)
        assert "entity_statement(" in source and "file_rows_statement(" not in source, build.__name__


def test_an_export_with_the_run_history_carries_the_attached_files_too(
    monkeypatch: pytest.MonkeyPatch, signing: Any,
) -> None:
    from tests import test_project_export_history as history

    world = history._history_world(monkeypatch)
    project_id = world["project"].id
    shot = _file(project_id, "shot.png", PNG, uploaded_by_id=world["users"][0][0])
    world["rows"]["managed_test_cases"] = [{"id": uuid.uuid4(), "project_id": project_id, "title": "Pay by card",
                                            "file_ids": [str(shot["id"])]}]
    world["rows"]["test_case_files"] = [shot]
    world["store"].objects[shot["storage_key"]] = PNG

    class Session(history.RecordingSession):
        async def scalars(self, stmt: Any) -> _Rows:
            self._check(stmt)
            rows = self.rows.get(self._table(stmt), [])
            return _Rows([row["file_ids"] for row in rows if row.get("file_ids") is not None])

        async def execute(self, stmt: Any, *args: Any, **kwargs: Any) -> Any:
            names = [getattr(column, "name", None) for column in stmt.selected_columns]
            if self._table(stmt) == "test_case_files" and names == ["id", "size_bytes"]:
                self._check(stmt)
                return _Rows([(row["id"], row["size_bytes"]) for row in self.rows["test_case_files"]])
            return await super().execute(stmt, *args, **kwargs)

    async def no_sleep(_seconds: float) -> None:
        return None

    db = Session(world["rows"], users=world["users"], counts=(1, 1))
    outcome = asyncio.run(svc.run_project_export(
        db, job_id=uuid.uuid4(), project=world["project"], storage=world["store"], now=WHEN, sleep=no_sleep,
        mongo=world["mongo"], sign_db=history.RecordingSession({}),
        options={"include_history": True, "history_days": 90, "max_runs": 2000, "include_files": True},
    ))

    (data,) = world["store"].archives.values()
    archive = zipfile.ZipFile(io.BytesIO(data))
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["attached_files"] == {"count": 1, "bytes": len(PNG), "skipped": []}
    assert manifest["history"]["objects"]["count"] == 1
    assert archive.read(fx.member_name("test_case_files", shot["id"])) == PNG
    assert f"objects/{world['run_id']}/000001.bin" in archive.namelist()
    [row] = _lines(archive, "entities/test_case_files/part-0001.jsonl")
    assert row["file_name"] == "shot.png" and "storage_key" not in row and "scan_status" not in row
    [case] = _lines(archive, "entities/managed_test_cases/part-0001.jsonl")
    assert case["file_ids"] == [str(shot["id"])]                # the case still says which file is its own
    assert "file_ids" in manifest["entities"]["managed_test_cases"]["columns"]
    assert outcome.counts["test_case_files"] == 1 and outcome.counts["objects"] == 1
