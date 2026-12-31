"""The project export: settings + catalog as ONE signed, verified ZIP (W24 ADM-05 phase 1, contract §2.2).

* :func:`iter_members` walks ``project_export_entities.plan()`` on the caller's
  session -- ONE streamed ``SELECT`` per table (``yield_per(CURSOR_BATCH_ROWS)``,
  ordered by the primary key, scoped by ``project_id = :source`` or by the
  exported parents through a SUBQUERY, never a Python id list) → the columns
  ``spec.drop`` removes are never selected → ``project_export_scrub.scrub_row``
  (§2.2) → JSONL parts of ≤ ``PART_ROWS_MAX`` rows / ≤ ``PART_BYTES_MAX`` bytes.
  Each part is one ``build_archive`` member, so peak memory is one part. Then
  ``directory/users.jsonl`` (only the users an exported row references: id,
  username, full name -- no e-mail, no role) and ``README.txt``. W37 F-2 / F-7:
  only when the exporter ticks Include members, ``directory/members.jsonl`` +
  ``directory/suite_owners.jsonl`` and the e-mail of the people they name; only
  with Include reviews, the OPTIONAL reviews / comments.
* :func:`run_project_export` -- ``compliance_pack_service.build_archive`` (the ONE
  archive builder, manifest LAST) into a spool → ``_sign_pack`` → the object
  store → ``on_written(key)`` → RE-READ + verify (``verify_stored_archive``).
  The source session only reads: the runner holds it on a READ ONLY
  ``REPEATABLE READ`` transaction; the signing key (created on a deployment's
  first pack) is written on ``sign_db``, never on the snapshot.
* :func:`sweep` -- the janitor's body (expire exports, remove import uploads,
  fail stale running jobs). Stage-only: the runner commits.

Stage-only (``STAGE_ONLY_SERVICES``): no commit here. Logs carry job / project
ids, entity names, counts, byte totals, codes and error TYPE names -- never a
row value, a name, a URL, a storage key or a digest.
"""
from __future__ import annotations

import asyncio
import functools
import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from typing import Any, AsyncGenerator, Awaitable, Callable, Mapping, Optional
from urllib.parse import urlsplit

import structlog
from sqlalchemy import Table, func, select

from app.services import project_export_vocab as vocab
from app.services.project_export_entities import (
    EXCLUDED,
    FILE_TABLES,
    FILES_UNTICKED_REASONS,
    OPTIONAL_UNTICKED_REASONS,
    PLAN_RUNS_UNTICKED_REASONS,
    SCOPE_ROOT,
    EntitySpec,
    exported_columns,
    left_out_tables,
    plan,
    spec_for,
)
from app.services.project_export_scrub import scrub_row

_slog = structlog.get_logger(__name__)

OnTable = Callable[[int, int], Awaitable[None]]
DIRECTORY_MEMBER = "directory/users.jsonl"
MEMBERS_MEMBER = "directory/members.jsonl"            # W37 F-2: only with Include members
SUITE_OWNERS_MEMBER = "directory/suite_owners.jsonl"  # W37 F-2: only with Include members
README_MEMBER = "README.txt"
_USER_CHUNK = 1_000


class ProjectExportFailed(Exception):
    """An export that must end ``failed``: ``code`` is an ``ERROR_SENTENCES`` key, ``message`` its
    formatted sentence (type names and counts only -- never a row value)."""

    def __init__(self, code: str, **fmt: Any) -> None:
        self.code = code
        self.params = fmt
        self.message = vocab.ERROR_SENTENCES[code].format(**fmt)
        super().__init__(self.message)


@dataclass
class ProjectExportOutcome:
    """What a verified export produced. ``key`` is for the job row ONLY (never returned, never logged)."""

    key: str
    bytes: int
    file_count: int
    manifest_sha256: str
    archive_sha256: str
    signature: str                       # "signed" | "unsigned"
    signing_key_id: Optional[str]
    counts: dict[str, int] = field(default_factory=dict)
    verify_attempts: int = 1


# ── rows ─────────────────────────────────────────────────────────────────────

def _table(name: str) -> Table:
    from app.models.postgres import Base

    return Base.metadata.tables[name]


def _jsonable(value: Any) -> Any:
    """The §1.3 row encoding: datetime / date / time → ISO 8601, UUID → text, Decimal → string."""
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (set, frozenset, tuple)):
        return list(value)
    raise TypeError(f"{type(value).__name__} is not exportable")


def encode_row(row: dict[str, Any]) -> bytes:
    """One JSONL line (with its ``\\n``): keys sorted, UTF-8, no NaN."""
    text = json.dumps(row, default=_jsonable, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":"))
    return text.encode("utf-8") + b"\n"


def scope_clause(spec: EntitySpec, project_id: uuid.UUID) -> Any:
    """The WHERE of ``spec``'s rows: the root row, ``project_id = :source``, or ``fk IN (SELECT id FROM
    parent WHERE <the parent's own scope>)`` -- a subquery, never a Python id list."""
    table = _table(spec.table)
    if spec.scope == SCOPE_ROOT:
        return table.c.id == project_id
    parent = spec.parent
    if parent is None:
        return table.c.project_id == project_id
    parent_table, fk_column = parent
    parent_rows = select(_table(parent_table).c.id).where(scope_clause(spec_for(parent_table), project_id))
    return table.c[fk_column].in_(parent_rows)


def rows_statement(spec: EntitySpec, project_id: uuid.UUID, *, columns: Optional[tuple[str, ...]] = None) -> Any:
    """ONE ``SELECT`` of the exported columns of ``spec``'s rows (schema 1's unless ``columns`` names them),
    ordered by the primary key, streamed."""
    table = _table(spec.table)
    selected = [table.c[name] for name in (exported_columns(spec) if columns is None else columns)]
    return (
        select(*selected)
        .where(scope_clause(spec, project_id))
        .order_by(*table.primary_key.columns)
        .execution_options(yield_per=vocab.CURSOR_BATCH_ROWS)
    )


def user_columns(spec: EntitySpec) -> tuple[str, ...]:
    """The ``user_refs`` / ``cleared`` columns of ``spec`` that reference ``users.id`` (the directory's input)."""
    table = _table(spec.table)
    out = []
    for name in (*spec.user_refs, *spec.cleared):
        column = table.c.get(name)
        if column is not None and any(fk.column.table.name == "users" for fk in column.foreign_keys):
            out.append(name)
    return tuple(out)


def _part_name(table: str, number: int) -> str:
    return f"entities/{table}/part-{number:04d}.jsonl"


async def _directory(db: Any, user_ids: set[Any], *, emails_for: Optional[set[Any]] = None) -> list[dict[str, Any]]:
    """``{id, username, full_name}`` of the referenced users, ordered by id (no e-mail, role or hash). W37 F-2:
    with ``emails_for`` (an export that ticked Include members) the users it names — the members and suite
    owners — also carry ``email``; every other line stays exactly as before."""
    users = _table("users")
    ids = sorted(user_ids, key=str)
    columns = [users.c.id, users.c.username, users.c.full_name]
    if emails_for is not None:
        columns.append(users.c.email)
    found: list[dict[str, Any]] = []
    for start in range(0, len(ids), _USER_CHUNK):
        chunk = ids[start:start + _USER_CHUNK]
        result = await db.execute(select(*columns).where(users.c.id.in_(chunk)).order_by(users.c.id))
        for row in result.all():
            entry = {"id": str(row[0]), "username": row[1], "full_name": row[2]}
            if emails_for is not None and row[0] in emails_for:
                entry["email"] = row[3]
            found.append(entry)
    found.sort(key=lambda entry: entry["id"])
    return found


# ── W37 F-2 (contract §1 People, D-5): members + suite owners, only with Include members ──

def _human(users: Table) -> list[Any]:
    """D-5's human member: active, not synthetic, not a service account, not erased."""
    return [users.c.is_active.is_(True), users.c.is_synthetic.is_(False), users.c.is_service_account.is_(False),
            users.c.erased_at.is_(None)]


def members_statement(project_id: uuid.UUID) -> Any:
    """ONE ``SELECT`` of the project's HUMAN members — ``(user_id, project role)`` ordered by user id."""
    members, users = _table("project_members"), _table("users")
    return (
        select(members.c.user_id, members.c.role)
        .join(users, users.c.id == members.c.user_id)
        .where(members.c.project_id == project_id, *_human(users))
        .order_by(members.c.user_id)
    )


def suite_owners_statement(project_id: uuid.UUID) -> Any:
    """ONE ``SELECT`` of the project's suite owners who are HUMAN — ``(suite_name, owner)`` ordered by suite name
    (a synthetic default QA lead never travels: no deployment could match it)."""
    owners, users = _table("test_suite_owners"), _table("users")
    return (
        select(owners.c.suite_name, owners.c.owner_user_id)
        .join(users, users.c.id == owners.c.owner_user_id)
        .where(owners.c.project_id == project_id, *_human(users))
        .order_by(owners.c.suite_name, owners.c.id)
    )


async def people_of(db: Any, project_id: uuid.UUID) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``(members, suite_owners)`` lines of ``directory/members.jsonl`` / ``directory/suite_owners.jsonl``."""
    members = [{"user_id": str(row[0]), "role": str(row[1])} for row in (await db.execute(members_statement(project_id))).all()]
    owners = [
        {"suite_name": row[0], "user_id": str(row[1])}
        for row in (await db.execute(suite_owners_statement(project_id))).all()
    ]
    return members, owners


README_TEXT = "\n".join((
    "TestLookup project export: settings and test catalog",
    "",
    "This ZIP holds ONE project's settings and test catalog (suites, test cases and their versions,",
    "plans and strategies with their saved versions, baselines, releases, test environments, gates,",
    "policies, ownership rules, workflow definitions, cadences), one JSONL file per part under",
    "entities/<table>/, in dependency order.",
    "",
    "It does NOT hold: run history, logs, attachments or other stored files, members, roles, API keys,",
    "or any secret. Secrets kept in the deployment's secret store never travel; a secret typed into a",
    "free-text or JSON field is replaced by [REDACTED]. Pattern fields (ownership, attribution and",
    "classification patterns, test fingerprints) travel byte-exact.",
    "Electronic signatures, the runs of test plans and the files attached to test cases stay with the",
    "project they were made in; manifest.json `left_out` says how many signatures there were. A baseline's",
    "digest is over its case ids, which are new ones in a copy: an import checks it, writes the digest of",
    "the new ids and keeps this one beside it.",
    "",
    "Import it as a NEW project (Admin → Project → Project data → Import as a new project, or",
    "`testlookup projects import <zip>`). Nothing is merged into an existing project; webhooks, team",
    "channels, Git integrations and notification rules arrive switched off, run cadences paused.",
    "",
    "Verification (tamper-evident checksum chain + Ed25519 signature):",
    "1. For each file listed in manifest.json `files`, compute its SHA-256 and compare it with the",
    "   manifest. No other file may be in the ZIP except signature.json.",
    "2. signature.json: its `manifest_sha256` must equal the SHA-256 of manifest.json. Verify",
    "   `signature` (base64 Ed25519) over the UTF-8 statement",
    "   `testlookup-compliance-pack-v1\\n<pack_id>\\n<manifest_sha256>\\n<key_id>\\n` with the exporting",
    "   deployment's public key for `key_id` (GET /api/v1/compliance-packs/signing-keys).",
    "3. `testlookup compliance-pack verify <zip> --public-key <pem>` does all of it offline.",
    "An archive without signature.json is tamper-evident only.",
    "",
))

#: The README of an export WITH run history (W37 D-1): phase 1's text + a "Run history" section.
HISTORY_README_TEXT = README_TEXT.replace(
    "It does NOT hold: run history, logs, attachments or other stored files, members, roles, API keys,",
    "It does NOT hold: members, roles, API keys, or any secret (see Run history below for what of the",
).replace(
    "or any secret. Secrets kept in the deployment's secret store never travel; a secret typed into a",
    "runs travels). Secrets kept in the deployment's secret store never travel; a secret typed into a",
) + "\n".join((
    "Run history:",
    "The runs of the chosen window (newest first, at most 2000; finished runs only) with their test results,",
    "AI analyses and their versions, AI pipeline results (finished pipelines only), clusters, reviews, release",
    "links and gate decisions, under entities/<table>/, and the test plans' execution results; the runs'",
    "stored documents under",
    "documents/<collection>/ (MongoDB relaxed Extended JSON, one document per line); and the runs' attachments",
    "and result files under objects/<run>/, listed in objects/index/. Attachments are copied byte-for-byte and",
    "NOT scanned: a binary cannot be scrubbed, so a token a test wrote into a screenshot or a result file",
    "travels as it is stored. Rows and documents ARE scrubbed. A scrubbed AI version's content_sha256 may no",
    "longer match its content.",
    "Not included: raw report uploads (ingest input), pipeline scratch files, defects, retention holds, AI",
    "feedback, outboxes and live-ingest state. Imported runs keep their original dates; importing runs nothing",
    "(no AI analysis, notification, webhook or gate evaluation).",
    "",
))

#: W37 F-2 / F-7: the README sections of what the exporter chose to add; appended to either text.
MEMBERS_README_TEXT = "\n".join((
    "Members (chosen at export with Include members):",
    "directory/members.jsonl lists the project's members (user id and project role; people only, no service or",
    "synthetic accounts) and directory/suite_owners.jsonl the suite owners; their lines in directory/users.jsonl",
    "carry an e-mail address. An import adds them only when the importing administrator ticks Add members, only",
    "to an existing active account with that e-mail address, and never above that person's own role.",
    "",
))
REVIEWS_README_TEXT = "\n".join((
    "Reviews (chosen at export with Include reviews):",
    "entities/test_case_reviews/ and entities/test_case_comments/ hold the test cases' reviews and comments",
    "(review notes and comment text are scrubbed). An import keeps them only when Keep reviews is ticked.",
    "",
))
#: TM-5: the section of an export with Include test plan runs; the line of README_TEXT that says what stays
#: with the source project, as it reads with the plan runs, with the attached files and with both.
_RUNS_STAY = "Electronic signatures, the runs of test plans and the files attached to test cases stay with the"
_RUNS_TRAVEL = "Electronic signatures and the files attached to test cases and to results stay with the"
_FILES_TRAVEL = "Electronic signatures and the runs of test plans (with the files of their results) stay with the"
_RUNS_AND_FILES_TRAVEL = "Electronic signatures stay with the"
#: The sentences of PLAN_RUNS_README_TEXT about the files of the results, and what they become when those travel.
_EVIDENCE_STAYS = "\n".join((
    "The evidence files of",
    "the results and the links from results to defects stay; manifest.json `left_out` says how many there",
    "were.",
))
_EVIDENCE_TRAVELS = "\n".join((
    "The links from results",
    "to defects stay; manifest.json `left_out` says how many there",
    "were.",
))
PLAN_RUNS_README_TEXT = "\n".join((
    "Test plan runs (chosen at export with Include test plan runs):",
    "entities/test_plan_runs/, test_plan_run_items/, test_plan_run_results/ and test_plan_run_step_results/",
    "hold every run of the test plans with each recorded result and its steps (notes are scrubbed), and the",
    f"plan items show the results of the newest run. A run that is open arrives open. {_EVIDENCE_STAYS}"
    " Importing them records no new result and sends no notification.",
    "",
))
#: The section of an export with Include attached files; the words of README_TEXT's "It does NOT hold" it corrects.
_NO_STORED_FILES = " attachments or other stored files,"
_NO_RUN_ATTACHMENTS = " the attachments of automated runs,"
FILES_README_TEXT = "\n".join((
    "Attached files (chosen at export with Include attached files):",
    "files/test_case_files/ holds the files attached to test cases and to their saved versions and, in an",
    "export that also has the test plan runs, files/test_plan_run_evidence/ the files attached to results:",
    "one member per file, with its row under entities/<table>/. Files are copied byte-for-byte and NOT",
    "scrubbed: a token inside a screenshot or a log travels as it is stored. A file that could not be read,",
    "or was not the file its row describes, is left out; manifest.json `attached_files` says how many. An",
    "import checks every file again (type, size, malware scan) and leaves out what it would not accept as an",
    "upload.",
    "",
))


def readme_text(
    *, history: bool, members: bool = False, reviews: bool = False, plan_runs: bool = False, files: bool = False,
) -> str:
    """The README of an export: phase 1's (catalog only), the history one, + the sections the exporter chose."""
    text = HISTORY_README_TEXT if history else README_TEXT
    if members:
        # the "It does NOT hold" line of either text names members and roles: this archive holds both
        text = text.replace(" members, roles, API keys,", " API keys,", 1) + MEMBERS_README_TEXT
    if reviews:
        text += REVIEWS_README_TEXT
    if plan_runs:
        text += PLAN_RUNS_README_TEXT
    if plan_runs and files:
        text = text.replace(_RUNS_STAY, _RUNS_AND_FILES_TRAVEL, 1).replace(_EVIDENCE_STAYS, _EVIDENCE_TRAVELS, 1)
    elif plan_runs or files:
        text = text.replace(_RUNS_STAY, _RUNS_TRAVEL if plan_runs else _FILES_TRAVEL, 1)
    if files:
        text = text.replace(_NO_STORED_FILES, _NO_RUN_ATTACHMENTS, 1) + FILES_README_TEXT
    return text


async def iter_members(
    db: Any, *, project_id: uuid.UUID, stats: dict[str, Any], on_table: Optional[OnTable] = None,
    include_members: bool = False, include_reviews: bool = False, include_plan_runs: bool = False,
    files: Optional["AttachedFiles"] = None,
) -> AsyncGenerator[tuple[str, Any], None]:
    """Every member of the archive but the manifest, in plan order: the JSONL parts, the directory, the
    README. Fills ``stats["entities"]`` ({table: {rows, parts, columns}}) table by table and
    ``stats["directory"]`` ({users}); calls ``on_table(done, total)`` after each table.

    W37 (no history): ``include_reviews`` adds the OPTIONAL reviews / comments after the catalog,
    ``include_members`` the members / suite owners (+ their e-mails) after the directory. Plan execution
    results travel with history (D-3) or with ``include_plan_runs`` (TM-5), which adds the runs of the test
    plans after the reviews. ``files`` (Include attached files) adds the files of the test cases, and with the
    plan runs those of their results: each file as a stored member right before the part that holds its row.

    A row whose encoding exceeds ``ROW_BYTES_MAX`` is counted and NOT written; the table then fails the
    export with ``row_too_large`` (the entity and the count, never the row)."""
    with_files = files is not None
    specs = plan(
        include_history=False, include_reviews=include_reviews, include_plan_runs=include_plan_runs,
        include_files=with_files,
    )
    total = len(specs)
    entities: dict[str, dict[str, Any]] = stats.setdefault("entities", {})
    referenced: set[Any] = set()
    for done, spec in enumerate(specs, start=1):
        columns = exported_columns(
            spec, schema_version=vocab.SCHEMA_VERSION, history=False, plan_runs=include_plan_runs, files=with_files,
        )
        statement = entity_statement(
            spec, project_id, columns, with_files=with_files,
            otherwise=functools.partial(rows_statement, spec, project_id, columns=columns),
        )
        async for member in entity_parts(
            db, spec, statement, columns, entities=entities, referenced=referenced,
            companion=file_companion(files, spec, stats),
        ):
            yield member
        if on_table is not None:
            await on_table(done, total)
    stats["left_out"] = await left_out_counts(db, project_id, plan_runs=include_plan_runs, files=with_files)
    async for member in directory_and_readme(
        db, referenced, stats, project_id=project_id if include_members else None,
        readme=readme_text(
            history=False, members=include_members, reviews=include_reviews, plan_runs=include_plan_runs,
            files=with_files,
        ),
    ):
        yield member


def file_rows_statement(spec: EntitySpec, project_id: uuid.UUID, columns: tuple[str, ...]) -> Any:
    """The ``SELECT`` of a table of attached files: its exported columns and where each file is stored, which
    its companion reads and takes out again. None for any other table."""
    from app.services.project_export_files import KEY_COLUMN

    if spec.table not in FILE_TABLES:
        return None
    return rows_statement(spec, project_id, columns=(*columns, KEY_COLUMN))


def entity_statement(
    spec: EntitySpec, project_id: uuid.UUID, columns: tuple[str, ...], *, with_files: bool,
    otherwise: Callable[[], Any],
) -> Any:
    """The rows of one entity, for either kind of export: the rows of a table of attached files when the files
    travel (each with where its bytes are), else ``otherwise()``. One place for both builders. The choice is
    made with ``is None``: a SELECT has no truth value, so ``a or b`` on one raises."""
    statement = file_rows_statement(spec, project_id, columns) if with_files else None
    return otherwise() if statement is None else statement


def file_companion(files: Optional["AttachedFiles"], spec: EntitySpec, stats: dict[str, Any]) -> Any:
    """What reads the file of each row of ``spec``; None for a table that holds no files."""
    from app.services import project_export_files as fx

    if files is None or spec.table not in FILE_TABLES:
        return None
    named = files.plan.named if spec.table == fx.CASE_FILES else None
    return fx.companion(files.storage, spec.table, named=named, stats=stats)


async def entity_parts(
    db: Any, spec: EntitySpec, statement: Any, columns: tuple[str, ...], *,
    entities: dict[str, dict[str, Any]], referenced: set[Any],
    observe: Optional[Callable[[dict[str, Any]], None]] = None,
    companion: Optional[Callable[[dict[str, Any]], Awaitable[Optional[tuple[str, Any]]]]] = None,
) -> AsyncGenerator[tuple[str, Any], None]:
    """ONE streamed ``SELECT`` (``statement``) → ``scrub_row`` → JSONL parts of ≤ ``PART_ROWS_MAX`` rows / ≤
    ``PART_BYTES_MAX`` bytes; ``entities[table] = {rows, parts, columns}`` when the table is done; the referenced
    user ids are added to ``referenced``; ``observe(raw)`` sees every source row before the scrub (W30: it counts,
    and may narrow a JSON id list to the archive's runs IN the row dict — it never writes anywhere).

    ``companion(raw)`` (a table of attached files) answers the member that goes with a row, written before the
    part that holds the row, or None: the row is then left out and not counted.

    A row whose encoding exceeds ``ROW_BYTES_MAX`` is counted and NOT written; the table then fails the
    export with ``row_too_large`` (the entity and the count, never the row)."""
    refs = user_columns(spec)
    rows = parts = oversized = 0
    buffer: list[bytes] = []
    buffered = 0
    result = await db.stream(statement)
    try:
        async for mapping in result.mappings():
            raw = dict(mapping)
            if observe is not None:
                observe(raw)
            beside = None
            if companion is not None:
                beside = await companion(raw)
                if beside is None:
                    continue
            line = encode_row(scrub_row(spec, raw))
            if len(line) - 1 > vocab.ROW_BYTES_MAX:
                oversized += 1
                continue
            if beside is not None:
                yield beside
            for column in refs:
                if raw.get(column) is not None:
                    referenced.add(raw[column])
            if buffer and buffered + len(line) > vocab.PART_BYTES_MAX:
                parts += 1
                yield _part_name(spec.table, parts), b"".join(buffer)
                buffer, buffered = [], 0
            buffer.append(line)
            buffered += len(line)
            rows += 1
            if len(buffer) >= vocab.PART_ROWS_MAX:
                parts += 1
                yield _part_name(spec.table, parts), b"".join(buffer)
                buffer, buffered = [], 0
    finally:
        await result.close()
    if oversized:
        raise ProjectExportFailed("row_too_large", entity=spec.table, count=oversized)
    if buffer:
        parts += 1
        yield _part_name(spec.table, parts), b"".join(buffer)
    entities[spec.table] = {"rows": rows, "parts": parts, "columns": list(columns)}


async def directory_and_readme(
    db: Any, referenced: set[Any], stats: dict[str, Any], *, readme: str,
    project_id: Optional[uuid.UUID] = None,
) -> AsyncGenerator[tuple[str, bytes], None]:
    """``directory/users.jsonl`` (the referenced users: id, username, full name) then ``README.txt``.

    W37 F-2: with ``project_id`` (the export ticked Include members) the project's human members and suite owners
    are read FIRST (two SELECTs), every user they name joins the directory with an ``email``, and
    ``directory/members.jsonl`` + ``directory/suite_owners.jsonl`` follow it (written even when empty — the file
    says the export carried members); ``stats["directory"]`` gains ``members`` / ``suite_owners``."""
    if project_id is None:
        directory = await _directory(db, referenced)
        stats["directory"] = {"users": len(directory)}
        yield DIRECTORY_MEMBER, b"".join(encode_row(entry) for entry in directory)
        yield README_MEMBER, readme.encode("utf-8")
        return
    members, owners = await people_of(db, project_id)
    named = {uuid.UUID(line["user_id"]) for line in (*members, *owners)}
    directory = await _directory(db, set(referenced) | named, emails_for=named)
    stats["directory"] = {"users": len(directory), "members": len(members), "suite_owners": len(owners)}
    yield DIRECTORY_MEMBER, b"".join(encode_row(entry) for entry in directory)
    yield MEMBERS_MEMBER, b"".join(encode_row(line) for line in members)
    yield SUITE_OWNERS_MEMBER, b"".join(encode_row(line) for line in owners)
    yield README_MEMBER, readme.encode("utf-8")


#: A counted table without a ``project_id`` → the exported table it hangs off, and by which column.
_LEFT_OUT_PARENTS: Mapping[str, tuple[str, str]] = {
    "test_plan_run_result_defects": ("test_plan_run_results", "result_id"),
}


def _left_out_clause(name: str, project_id: uuid.UUID) -> Any:
    """This project's rows of a counted table: by its ``project_id``, or through the exported table it hangs off."""
    table = _table(name)
    if "project_id" in table.c:
        return table.c.project_id == project_id
    parent, column = _LEFT_OUT_PARENTS[name]
    return table.c[column].in_(select(_table(parent).c.id).where(scope_clause(spec_for(parent), project_id)))


async def left_out_counts(
    db: Any, project_id: uuid.UUID, *, plan_runs: bool = False, files: bool = False,
) -> dict[str, int]:
    """``{table: rows}`` of the ``LEFT_OUT_COUNTED`` tables for this project, without the ones that have none:
    what stays behind and a reader of the copy would look for (its signatures; with the plan runs, the defect
    links of their results, and their evidence files unless the export carries the attached files). The manifest
    carries the counts (``left_out``), so the import can say how many there were. One ``COUNT`` per table; no
    row is read."""
    out: dict[str, int] = {}
    for name in left_out_tables(plan_runs=plan_runs, files=files):
        counted = (await db.execute(
            select(func.count()).select_from(_table(name)).where(_left_out_clause(name, project_id))
        )).all()
        rows = int(counted[0][0] or 0) if counted else 0
        if rows:
            out[name] = rows
    return out


def counts_of(stats: dict[str, Any]) -> dict[str, int]:
    """Rows written per entity (the job's ``counts``)."""
    return {table: int(entry.get("rows", 0)) for table, entry in (stats.get("entities") or {}).items()}


def _public_host() -> Optional[str]:
    from app.core.config import settings

    base = getattr(settings, "PUBLIC_BASE_URL", None)
    if not base:
        return None
    try:
        return urlsplit(str(base)).hostname or None
    except ValueError:
        return None


def excluded_by_reason(
    *, include_reviews: bool = False, include_plan_runs: bool = False, include_files: bool = False,
) -> dict[str, list[str]]:
    """``{reason: [tables]}`` -- what this archive deliberately leaves out, and why. W37 F-7: without Include
    reviews the OPTIONAL entities are left out under their W24 reason (a catalog manifest stays phase 1's);
    TM-5: without Include test plan runs, so are the runs of the test plans. A table of attached files is left
    out unless the archive's plan has it: the files of results need the plan runs as well."""
    out: dict[str, list[str]] = {}
    planned = {spec.table for spec in plan(include_plan_runs=include_plan_runs, include_files=include_files)}
    left_out = {
        **EXCLUDED,
        **({} if include_reviews else OPTIONAL_UNTICKED_REASONS),
        **({} if include_plan_runs else PLAN_RUNS_UNTICKED_REASONS),
        **{table: reason for table, reason in FILES_UNTICKED_REASONS.items() if table not in planned},
    }
    for table, reason in left_out.items():
        out.setdefault(reason, []).append(table)
    return {reason: sorted(tables) for reason, tables in sorted(out.items())}


def manifest_extra(
    *, project_name: str, project_slug: str, stats: dict[str, Any],
    history: Optional[dict[str, Any]] = None, include_reviews: bool = False, include_plan_runs: bool = False,
    include_files: bool = False,
) -> dict[str, Any]:
    """The project branch's manifest keys (§1.3), from what the member iterator recorded. A history
    export also has the ``history`` block (W30 §1.3), one with the attached files ``attached_files``."""
    from app.core.config import settings

    extra = {
        "format": vocab.ARCHIVE_FORMAT,
        "schema_version": vocab.SCHEMA_VERSION,
        "source": {"app_version": getattr(settings, "APP_VERSION", None), "host": _public_host()},
        "project": {"name": project_name, "slug": project_slug},
        "entities": dict(stats.get("entities") or {}),
        "directory": dict(stats.get("directory") or {"users": 0}),
        "excluded": excluded_by_reason(
            include_reviews=include_reviews, include_plan_runs=include_plan_runs, include_files=include_files,
        ),
        "left_out": dict(stats.get("left_out") or {}),
    }
    if history is not None:
        extra["history"] = history
    if include_files:
        from app.services.project_export_files import MANIFEST_KEY, files_block

        extra[MANIFEST_KEY] = files_block(stats)
    return extra


# ── build → sign → write → re-read + verify ─────────────────────────────────

@dataclass
class HistoryPlan:
    """What a history export decided BEFORE its first member (W30 E-H1 / E-H2), on the same snapshot."""

    window: Any                          # project_export_history.RunWindow
    objects: Any                         # project_export_history.ObjectPlan (prechecked)
    skipped: list[dict[str, Any]]        # non-terminal pipelines / their stage results, counted
    mongo: Any
    storage: Any


@dataclass
class AttachedFiles:
    """What an export with the attached files decided BEFORE its first member, on the same snapshot."""

    plan: Any                            # project_export_files.FilePlan (prechecked)
    storage: Any


OnProgress = Callable[[dict[str, Any]], Awaitable[None]]


def _option(options: Any, name: str) -> bool:
    """A boolean export option of a dict / ``ProjectDataOptions`` (False when absent or no options)."""
    if options is None:
        return False
    value = options.get(name) if isinstance(options, dict) else getattr(options, name, False)
    return bool(value)


def _include_history(options: Any) -> bool:
    return _option(options, "include_history")


async def iter_history_members(
    db: Any, *, project_id: uuid.UUID, history: HistoryPlan, stats: dict[str, Any],
    on_progress: Optional[OnProgress] = None, include_members: bool = False, include_reviews: bool = False,
    include_plan_runs: bool = False, files: Optional[AttachedFiles] = None,
) -> AsyncGenerator[tuple[str, Any], None]:
    """Every member of an archive with history but the manifest, in order, on ONE snapshot: the catalog (with its
    run pointers and execution results) → the history entities → documents → objects (+ index) → directory →
    README. Progress
    ``{done, total, phase, phase_done, phase_total}`` after each table / document batch / object batch.
    W37: ``include_reviews`` / ``include_members`` add the reviews / comments (after the catalog, phase "catalog")
    and the members / suite owners (after the directory), ``include_plan_runs`` the runs of the test plans
    (after the reviews, phase "catalog"), ``files`` the attached files (after those, phase "catalog"), as in
    :func:`iter_members`."""
    from app.services import project_export_history as hx

    with_files = files is not None
    specs = plan(
        include_history=True, include_reviews=include_reviews, include_plan_runs=include_plan_runs,
        include_files=with_files,
    )
    total = len(specs)
    catalog_total = sum(1 for spec in specs if not spec.history)
    entities: dict[str, dict[str, Any]] = stats.setdefault("entities", {})
    row_skips: dict[tuple[str, str], int] = stats.setdefault("history", {}).setdefault("row_skips", {})
    referenced: set[Any] = set()

    async def report(done: int, phase: str, phase_done: int, phase_total: int) -> None:
        if on_progress is not None:
            await on_progress({"done": done, "total": total, "phase": phase,
                               "phase_done": phase_done, "phase_total": phase_total})

    async def phase_progress(phase: str, done: int, of: int) -> None:
        await report(total, phase, done, of)

    for done, spec in enumerate(specs, start=1):
        columns = hx.columns_of(spec, files=with_files)
        statement = entity_statement(
            spec, project_id, columns, with_files=with_files,
            otherwise=functools.partial(hx.rows_statement, spec, history.window, files=with_files),
        )
        async for member in entity_parts(
            db, spec, statement, columns, entities=entities, referenced=referenced,
            observe=hx.row_hook(spec, history.window, row_skips), companion=file_companion(files, spec, stats),
        ):
            yield member
        if spec.history:
            await report(done, "runs", done - catalog_total, total - catalog_total)
        else:
            await report(done, "catalog", done, catalog_total)
    async for member in hx.iter_documents(
        db, history.mongo, window=history.window, stats=stats, on_progress=phase_progress,
    ):
        yield member
    async for member in hx.iter_objects(
        db, history.storage, project_id=project_id, window=history.window, stats=stats,
        on_progress=phase_progress, plan=history.objects,
    ):
        yield member
    stats["left_out"] = await left_out_counts(db, project_id, plan_runs=include_plan_runs, files=with_files)
    async for member in directory_and_readme(
        db, referenced, stats, project_id=project_id if include_members else None,
        readme=readme_text(
            history=True, members=include_members, reviews=include_reviews, plan_runs=include_plan_runs,
            files=with_files,
        ),
    ):
        yield member


async def _one_chunk(data: bytes) -> AsyncGenerator[bytes, None]:
    yield data


def as_the_import_accepts(value: Any, *, max_ratio: int) -> Any:
    """A member as the import's safe scan accepts it (``safe_archive.scan_zip``, the ratio check).

    The scan refuses a member that deflated to less than one ``max_ratio``-th of its size. A part can: rows or
    stored documents that are almost nothing but one repeated line or character deflate 200 times and far more.
    Such a member is written uncompressed (ratio 1), which every reader of the format reads like any other. A
    member that arrives as a stream (a run's attached file) is passed on: the import does not hold those to the
    ratio (``project_import_service._scan``).
    """
    from app.services.compliance_pack_service import StreamedMember
    from app.services.safe_archive import deflates_past

    if isinstance(value, bytes) and deflates_past(value, max_ratio):
        return StreamedMember(chunks=_one_chunk(value), stored=True)
    return value


async def _build(
    db: Any, *, project_id: uuid.UUID, project_name: str, project_slug: str, sink: Any, now: datetime,
    stats: dict[str, Any], on_table: Optional[OnTable], history: Optional[HistoryPlan] = None,
    on_progress: Optional[OnProgress] = None, include_members: bool = False, include_reviews: bool = False,
    include_plan_runs: bool = False, files: Optional[AttachedFiles] = None,
) -> Any:
    from app.services import compliance_pack_service as packs

    extra: dict[str, Any] = {}
    scope = packs.ExportScope.for_project(project_id=project_id, manifest_extra=extra)
    chosen: dict[str, Any] = {"include_members": include_members, "include_reviews": include_reviews,
                              "include_plan_runs": include_plan_runs, "files": files}
    include_files = files is not None

    if history is None:
        inner: AsyncGenerator[tuple[str, Any], None] = iter_members(
            db, project_id=project_id, stats=stats, on_table=on_table, **chosen,
        )
    else:
        inner = iter_history_members(
            db, project_id=project_id, history=history, stats=stats, on_progress=on_progress, **chosen,
        )
    max_bytes = max_export_bytes(history=history is not None, files=include_files)

    max_ratio = import_max_ratio(history=history is not None, files=include_files)

    async def members() -> AsyncGenerator[tuple[str, Any], None]:
        async for name, value in inner:
            yield name, as_the_import_accepts(value, max_ratio=max_ratio)
        # build_archive writes the manifest AFTER the last member: fill the scope's keys now.
        if history is None:
            extra.update(manifest_extra(
                project_name=project_name, project_slug=project_slug, stats=stats,
                include_reviews=include_reviews, include_plan_runs=include_plan_runs, include_files=include_files,
            ))
        else:
            from app.services import project_export_history as hx

            extra.update(manifest_extra(
                project_name=project_name, project_slug=project_slug, stats=stats,
                history=hx.history_block(history.window, stats, skipped=history.skipped, plan=history.objects),
                include_reviews=include_reviews, include_plan_runs=include_plan_runs, include_files=include_files,
            ))

    outer = members()
    try:
        archive = await packs.build_archive(
            scope, members=outer, sink=sink, generated_at=now, max_bytes=max_bytes,
        )
    finally:
        # A refusal mid-table (the byte cap) leaves both iterators suspended: close them now, so the
        # server-side cursor of the table being read is released before the caller records the failure.
        await outer.aclose()
        await inner.aclose()
    return scope, archive


async def _plan_history(
    db: Any, *, project_id: uuid.UUID, options: Any, storage: Any, mongo: Any, now: datetime,
) -> HistoryPlan:
    """E-H1 + E-H2 on the snapshot, BEFORE any member: the run window, the skipped counts, the object plan
    (ONE listing) and its precheck (``history_too_large``)."""
    from app.services import project_export_history as hx

    window = await hx.run_window(db, project_id=project_id, options=options, now=now)
    objects = await hx.plan_objects(db, storage, project_id=project_id, window=window)
    hx.precheck(objects)
    skipped = await hx.count_skipped(db, window)
    if mongo is None:
        from app.db.mongo import get_mongo_db

        mongo = get_mongo_db()
    _slog.info(
        "project_export_history_planned", project_id=str(project_id), runs=len(window.run_ids),
        runs_in_progress=window.in_progress, runs_over_cap=window.over_cap, objects=objects.count,
        object_bytes=objects.bytes,
    )
    return HistoryPlan(window=window, objects=objects, skipped=skipped, mongo=mongo, storage=storage)


async def _plan_files(
    db: Any, *, project_id: uuid.UUID, options: Any, storage: Any, history: Optional[HistoryPlan],
) -> AttachedFiles:
    """On the snapshot, BEFORE any member: which files would travel, and whether they fit (``files_too_large``),
    together with the run history's stored objects when the export carries both."""
    from app.services import project_export_files as fx

    found = await fx.plan_files(db, project_id, plan_runs=_option(options, "include_plan_runs"))
    fx.precheck(found, objects=history.objects if history is not None else None)
    _slog.info("project_export_files_planned", project_id=str(project_id), files=found.count, file_bytes=found.bytes)
    return AttachedFiles(plan=found, storage=storage)


def is_large_export(options: Any) -> bool:
    """An export with run history or with the attached files: either can hold far more than the settings and
    the test catalog, so both have the size limit, the member limit and the time limits of a history export."""
    return _include_history(options) or _option(options, "include_files")


def max_export_bytes(*, history: bool, files: bool) -> int:
    return vocab.HISTORY_EXPORT_MAX_BYTES if history or files else vocab.EXPORT_MAX_BYTES


def import_max_ratio(*, history: bool, files: bool) -> int:
    """The ratio limit of the import that will read this archive (``project_import_service._scan_caps``): one with
    run history or with attached files is scanned under the limits of an archive with run history."""
    return vocab.IMPORT_HISTORY_MAX_RATIO if history or files else vocab.IMPORT_MAX_RATIO


def too_large_code(*, history: bool, files: bool) -> str:
    """Why an archive that passed its size limit failed: the sentence names what to leave out."""
    if history:
        return "history_too_large"
    return "files_too_large" if files else "export_too_large"


async def run_project_export(
    db: Any,
    *,
    job_id: uuid.UUID,
    project: Any,
    storage: Any,
    now: datetime,
    on_written: Optional[Callable[[str], Awaitable[Any]]] = None,
    sign_db: Any = None,
    on_table: Optional[OnTable] = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    options: Any = None,
    mongo: Any = None,
    on_progress: Optional[OnProgress] = None,
) -> ProjectExportOutcome:
    """Build → sign → write → RE-READ + verify. Raises :class:`ProjectExportFailed`.

    ``db`` only READS (the runner holds it on a read-only snapshot); ``sign_db`` (default ``db``) is
    where ``_sign_pack`` may CREATE the deployment's signing key and where the public keys are read --
    the caller commits it. ``on_written(key)`` runs right after the upload (the runner commits the key
    there, so a crash before verification leaves the object for the janitor). Any failure after the
    upload removes the object, best effort.

    ``options.include_history`` (W30): the run window, the object plan and its precheck run FIRST on the same
    snapshot (``history_too_large`` before any member), then the history members (``mongo`` = the Motor
    database, default ``get_mongo_db()``), capped at ``HISTORY_EXPORT_MAX_BYTES``; ``on_progress`` receives the
    phase progress. No options = settings and catalog, 50 MiB. W37:
    ``options.include_members`` / ``include_reviews`` / ``include_plan_runs`` add the members / reviews / runs of
    the test plans (with or without history; without history the caps stay phase 1's).
    ``options.include_files`` adds the files attached to test cases and, with the plan runs, to results: planned
    and prechecked on the snapshot like the history (``files_too_large``), read from ``storage`` while the
    archive is built, under the size limit of a history export."""
    from app.services import compliance_pack_service as packs
    from app.services import compliance_signing
    from app.services.retention_export_service import (
        ExportFailed,
        new_spool,
        remove_archive,
        verify_stored_archive,
    )

    signer = sign_db if sign_db is not None else db
    project_id = uuid.UUID(str(project.id))
    stats: dict[str, Any] = {}
    spool = new_spool()
    key: Optional[str] = None
    with_history, with_files = _include_history(options), _option(options, "include_files")
    max_bytes = max_export_bytes(history=with_history, files=with_files)
    too_large = too_large_code(history=with_history, files=with_files)
    try:
        try:
            history = await _plan_history(
                db, project_id=project_id, options=options, storage=storage, mongo=mongo, now=now,
            ) if with_history else None
            files = await _plan_files(
                db, project_id=project_id, options=options, storage=storage, history=history,
            ) if with_files else None
            scope, archive = await _build(
                db, project_id=project_id, project_name=str(project.name), project_slug=str(project.slug),
                sink=spool, now=now, stats=stats, on_table=on_table, history=history, on_progress=on_progress,
                include_members=_option(options, "include_members"), include_reviews=_option(options, "include_reviews"),
                include_plan_runs=_option(options, "include_plan_runs"), files=files,
            )
            # End the read-only snapshot NOW: every row is in the spool, and holding its connection through the
            # sign / write / verify steps needed a THIRD one (on_written, the storage config) — the worker's pool
            # is size 1 + overflow 1, so the reference K3s install's first export waited out two 30 s pool timeouts and failed
            # export_write (TimeoutError). Nothing below reads `project` (its id was taken above).
            await db.rollback()
            spool, signature, signing_key_id, _signing = await packs._sign_pack(
                signer, spool, pack_id=job_id, manifest_sha256=archive.manifest_sha256, actor=None, signed_at=now,
            )
        except packs.ArchiveTooLarge as exc:
            raise ProjectExportFailed(too_large) from exc
        except ProjectExportFailed:
            raise
        except Exception as exc:  # noqa: BLE001 - only the type name reaches the job row
            raise ProjectExportFailed("export_build", error_type=type(exc).__name__) from exc
        archive_sha256 = await asyncio.to_thread(packs.sha256_of_file, spool)
        size = spool.seek(0, 2)
        if size > max_bytes:   # signature.json is appended after the builder's cap
            raise ProjectExportFailed(too_large)
        key = packs.build_export_key(scope, now, job_id)
        try:
            await storage.put_object_stream(
                key, spool, size=size, content_type="application/zip", bucket=packs.COMPLIANCE_BUCKET,
            )
            if on_written is not None:
                await on_written(key)
        except Exception as exc:  # noqa: BLE001
            raise ProjectExportFailed("export_write", error_type=type(exc).__name__) from exc
        if with_history and on_progress is not None:
            total = len(stats.get("entities") or {})
            await on_progress({"done": total, "total": total, "phase": "verify", "phase_done": 0, "phase_total": 1})
        try:
            public_keys = await compliance_signing.public_keys(signer)
        except Exception as exc:  # noqa: BLE001
            raise ProjectExportFailed("export_unverified", reason="signing keys unreadable") from exc
        try:
            attempts = await verify_stored_archive(
                storage, key=key, archive_sha256=archive_sha256, manifest_sha256=archive.manifest_sha256,
                public_keys=public_keys, job_id=job_id, signature=signature, signing_key_id=signing_key_id,
                sleep=sleep,
            )
        except ExportFailed as failed:
            raise ProjectExportFailed(
                "export_unverified", reason=str(failed.params.get("reason") or failed.code),
            ) from failed
        except Exception as exc:  # noqa: BLE001 - an unproven archive is a failed export
            raise ProjectExportFailed("export_unverified", reason=type(exc).__name__) from exc
    except ProjectExportFailed as failed:
        if key is not None:
            await remove_archive(storage, key=key)
        _slog.warning("project_export_failed", job_id=str(job_id), project_id=str(project_id), code=failed.code)
        raise
    finally:
        spool.close()

    counts = counts_of(stats)
    _slog.info(
        "project_export_verified", job_id=str(job_id), project_id=str(project_id), tables=len(counts),
        rows=sum(counts.values()), bytes=size, files=archive.file_count, verify_attempts=attempts,
        history=with_history,
    )
    if with_history:
        from app.services import project_export_history as hx

        counts.update(hx.history_counts(stats))
    return ProjectExportOutcome(
        key=key, bytes=size, file_count=archive.file_count,
        manifest_sha256=archive.manifest_sha256, archive_sha256=archive_sha256,
        signature="signed" if signature else "unsigned", signing_key_id=signing_key_id,
        counts=counts, verify_attempts=attempts,
    )


# ── the janitor's body (E-7) ─────────────────────────────────────────────────

SWEEP_LIMIT = 200


def _modified_at(entry: dict[str, Any]) -> Optional[datetime]:
    """A listing entry's time: S3 gives a datetime, the local provider an epoch float."""
    from datetime import timezone

    value = entry.get("LastModified")
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    return None


async def _remove(storage: Any, key: str) -> bool:
    from app.services.retention_export_service import remove_archive

    return bool(await remove_archive(storage, key=key))


def is_history_job(kind: Any, options: Any) -> bool:
    """A job that runs under the history time limits: an export WITH history or with the attached files, or a
    PARTED import (W30)."""
    raw = options if isinstance(options, dict) else {}
    return is_large_export(raw) if kind == "export" else bool(raw.get("parted"))


def stale_minutes(kind: Any, options: Any) -> int:
    """The janitor's ``running`` threshold for one job: ``HISTORY_JOB_STALE_MINUTES`` for a history job (its
    per-message limit is 3 h), else phase 1's ``JOB_STALE_MINUTES`` (the global 31 min limit + margin)."""
    return vocab.HISTORY_JOB_STALE_MINUTES if is_history_job(kind, options) else vocab.JOB_STALE_MINUTES


async def sweep(
    db: Any, storage: Any, *, now: datetime, limit: int = SWEEP_LIMIT, mongo: Any = None,
) -> dict[str, int]:
    """Stage the janitor's work on ``db`` (the caller commits); idempotent -- every UPDATE is guarded by the
    state it leaves. A storage fault leaves its row for the next run. The ONLY expiry path (no GET expires).

    1. a succeeded export past ``expires_at`` → object removed, ``expired``;
    2. an object no job may keep (an import upload of a finished job; the object of a failed / expired
       export) → removed, ``storage_key`` NULL;
    3. a job ``running`` past ITS threshold (:func:`stale_minutes` — its worker died) → ``failed``
       ``interrupted`` (not a data failure), its partial object removed;
    4. a stray upload under ``project-imports/`` (parts excluded) older than ``IMPORT_UPLOAD_TTL_HOURS`` that no
       queued / running job owns (its route never committed) → removed;
    5. (W30) an ``uploading`` job older than ``UPLOAD_STALE_HOURS`` → its parts removed, then ``failed``
       ``interrupted``; the parts of a finished (or vanished) job older than ``IMPORT_UPLOAD_TTL_HOURS`` → removed;
    6. (W30, I-H9) a finished import that still holds its ``cleanup`` ledger: when the ledger's project does NOT
       exist (the transaction never committed) → ``cleanup_outside_postgres`` by the ledger (idempotent), then
       the ledger cleared; when it DOES exist (the commit happened) → the ledger only cleared. ``mongo`` defaults
       to ``get_mongo_db()``, read only when a ledger needs a cleanup."""
    from sqlalchemy import and_, or_, update

    from app.models.postgres import ProjectDataJob as Job
    from app.services.compliance_pack_service import COMPLIANCE_BUCKET

    out = {"expired": 0, "objects_removed": 0, "interrupted_export": 0, "interrupted_import": 0,
           "strays_removed": 0, "remove_failed": 0, "uploads_interrupted": 0, "parts_removed": 0,
           "ledgers_cleaned": 0, "ledgers_cleared": 0, "ledger_failed": 0}

    due = (await db.execute(
        select(Job.id, Job.storage_key)
        .where(Job.kind == "export", Job.status == "succeeded", Job.expires_at.is_not(None), Job.expires_at <= now)
        .order_by(Job.expires_at).limit(limit)
    )).all()
    for job_id, key in due:
        if key and not await _remove(storage, key):
            out["remove_failed"] += 1
            continue
        result = await db.execute(
            update(Job).where(Job.id == job_id, Job.status == "succeeded").values(status="expired", storage_key=None)
        )
        out["expired"] += int(result.rowcount or 0)

    doomed = (await db.execute(
        select(Job.id, Job.storage_key)
        .where(Job.storage_key.is_not(None), or_(
            and_(Job.kind == "import", Job.status.in_(vocab.TERMINAL_STATUSES)),
            and_(Job.kind == "export", Job.status.in_(("failed", "expired"))),
        ))
        .order_by(Job.requested_at).limit(limit)
    )).all()
    for job_id, key in doomed:
        if not await _remove(storage, key):
            out["remove_failed"] += 1
            continue
        await db.execute(update(Job).where(Job.id == job_id, Job.storage_key == key).values(storage_key=None))
        out["objects_removed"] += 1

    stale_before = now - timedelta(minutes=min(vocab.JOB_STALE_MINUTES, vocab.HISTORY_JOB_STALE_MINUTES))
    stale = (await db.execute(
        select(Job.id, Job.kind, Job.storage_key, Job.options, Job.started_at)
        .where(Job.status == "running", Job.started_at.is_not(None), Job.started_at <= stale_before)
        .order_by(Job.started_at).limit(limit)
    )).all()
    for job_id, kind, key, options, started_at in stale:
        if started_at > now - timedelta(minutes=stale_minutes(kind, options)):
            continue                      # a history job's 3 h limit: not stale yet
        removed = bool(key) and await _remove(storage, key)
        values: dict[str, Any] = {
            "status": "failed", "error_code": "interrupted", "error": vocab.ERROR_SENTENCES["interrupted"],
            "finished_at": now,
        }
        if removed:
            values["storage_key"] = None
        result = await db.execute(update(Job).where(Job.id == job_id, Job.status == "running").values(**values))
        if result.rowcount:
            out["interrupted_export" if kind == "export" else "interrupted_import"] += 1

    stray_before = now - timedelta(hours=vocab.IMPORT_UPLOAD_TTL_HOURS)
    try:
        listing = await storage.list_objects(vocab.STORAGE_PREFIX_IMPORT, bucket=COMPLIANCE_BUCKET)
    except Exception as exc:  # noqa: BLE001 - a listing fault waits for the next run
        _slog.warning("project_data_sweep_list_failed", error_type=type(exc).__name__)
        listing = []
    old = [
        str(entry["Key"]) for entry in listing
        if entry.get("Key") and not str(entry["Key"]).startswith(vocab.STORAGE_PREFIX_IMPORT_PARTS)
        and (_modified_at(entry) or now) <= stray_before
    ][:limit]
    if old:
        owned = {
            row[0] for row in (await db.execute(
                select(Job.storage_key).where(Job.storage_key.in_(old), Job.status.in_(("queued", "running")))
            )).all()
        }
        for key in old:
            if key in owned:
                continue
            if await _remove(storage, key):
                out["strays_removed"] += 1
            else:
                out["remove_failed"] += 1
    await _sweep_uploads(db, storage, now=now, limit=limit, out=out)
    await _sweep_ledgers(db, storage, limit=limit, out=out, mongo=mongo)
    return out


async def _remove_parts(storage: Any, job_id: Any) -> bool:
    """Every part of one parted upload removed (best effort: a fault waits for the next run)."""
    from app.services.compliance_pack_service import COMPLIANCE_BUCKET

    try:
        await storage.delete_prefix(f"{vocab.STORAGE_PREFIX_IMPORT_PARTS}{job_id}/", bucket=COMPLIANCE_BUCKET)
        return True
    except Exception as exc:  # noqa: BLE001 - retried by the next run
        _slog.warning("project_data_sweep_parts_remove_failed", job_id=str(job_id), error_type=type(exc).__name__)
        return False


async def _sweep_uploads(db: Any, storage: Any, *, now: datetime, limit: int, out: dict[str, int]) -> None:
    """W30 step 5: abandoned ``uploading`` jobs, and the parts no job may keep."""
    from sqlalchemy import update

    from app.models.postgres import ProjectDataJob as Job
    from app.services.compliance_pack_service import COMPLIANCE_BUCKET

    upload_before = now - timedelta(hours=vocab.UPLOAD_STALE_HOURS)
    abandoned = (await db.execute(
        select(Job.id).where(Job.status == "uploading", Job.requested_at <= upload_before)
        .order_by(Job.requested_at).limit(limit)
    )).scalars().all()
    for job_id in abandoned:
        if not await _remove_parts(storage, job_id):
            out["remove_failed"] += 1
            continue
        result = await db.execute(
            update(Job).where(Job.id == job_id, Job.status == "uploading").values(
                status="failed", error_code="interrupted", error=vocab.ERROR_SENTENCES["interrupted"],
                finished_at=now, upload=None,
            ).execution_options(synchronize_session=False)
        )
        if result.rowcount:
            out["uploads_interrupted"] += 1
            out["interrupted_import"] += 1
    # The parts of a finished (or vanished) job: the runner removes them when the job ends; this is the backstop.
    try:
        listing = await storage.list_objects(vocab.STORAGE_PREFIX_IMPORT_PARTS, bucket=COMPLIANCE_BUCKET)
    except Exception as exc:  # noqa: BLE001 - a listing fault waits for the next run
        _slog.warning("project_data_sweep_list_failed", step="parts", error_type=type(exc).__name__)
        return
    parts_before = now - timedelta(hours=vocab.IMPORT_UPLOAD_TTL_HOURS)
    owners: dict[uuid.UUID, bool] = {}
    for entry in listing:
        key = str(entry.get("Key") or "")
        job_text = key[len(vocab.STORAGE_PREFIX_IMPORT_PARTS):].split("/", 1)[0]
        try:
            owner = uuid.UUID(job_text)
        except ValueError:
            continue
        if (_modified_at(entry) or now) <= parts_before:
            owners[owner] = True
    if not owners:
        return
    candidates = sorted(owners, key=str)[:limit]
    live = set((await db.execute(
        select(Job.id).where(Job.id.in_(candidates), Job.status.in_(("uploading", "queued", "running")))
    )).scalars().all())
    for owner in candidates:
        if owner in live:
            continue
        if await _remove_parts(storage, owner):
            out["parts_removed"] += 1
        else:
            out["remove_failed"] += 1


async def _sweep_ledgers(db: Any, storage: Any, *, limit: int, out: dict[str, int], mongo: Any) -> None:
    """W30 step 6 (I-H9): a FINISHED import still holding its ledger (a crash before its handler ran — the janitor
    marked it ``interrupted`` above — or a cleanup / post-commit clear that failed). Never touches a project that
    exists: the ledger's ``{project_id}/`` root and run ids are the import's own only while it never committed."""
    from sqlalchemy import null, update

    from app.models.postgres import Project
    from app.models.postgres import ProjectDataJob as Job

    rows = (await db.execute(
        select(Job.id, Job.cleanup)
        .where(Job.kind == "import", Job.cleanup.is_not(None), Job.status.in_(vocab.TERMINAL_STATUSES))
        .order_by(Job.requested_at).limit(limit)
    )).all()
    for job_id, ledger in rows:
        project_id = None
        if isinstance(ledger, dict) and ledger.get("project_id"):
            try:
                project_id = uuid.UUID(str(ledger["project_id"]))
            except ValueError:
                project_id = None
        if project_id is not None:
            exists = (await db.execute(select(Project.id).where(Project.id == project_id))).first() is not None
            if exists:
                out["ledgers_cleared"] += 1
            else:
                try:
                    if mongo is None:
                        from app.db.mongo import get_mongo_db

                        mongo = get_mongo_db()
                    from app.services.project_import_history import cleanup_outside_postgres

                    await cleanup_outside_postgres(mongo, storage, ledger)
                except Exception as exc:  # noqa: BLE001 - the ledger stays: retried next hour (idempotent)
                    out["ledger_failed"] += 1
                    _slog.warning("project_data_sweep_ledger_failed", job_id=str(job_id),
                                  error_type=type(exc).__name__)
                    continue
                out["ledgers_cleaned"] += 1
        await db.execute(
            update(Job).where(Job.id == job_id).values(cleanup=null()).execution_options(synchronize_session=False)
        )
