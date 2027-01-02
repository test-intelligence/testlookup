"""Import authored test cases from CSV, Excel, Gherkin feature files or another tool's XML export (W13 TCL-04, TM-1 I5, I6).

A dry run first (nothing added, nothing flushed), then the apply re-reads the
same file. Every case lands as a Draft through the ONE create path
(``test_management_service.create_managed_test_case``: membership, suite
resolution, version 1, the audit row), one SAVEPOINT per row. Imported text is
untrusted: caps are checked BEFORE parsing (bytes while reading, an archive's
expanded size before ``load_workbook``, rows while iterating), cells are kept
as typed (a leading ``=`` is data; every export escapes it again) and only the
one ``'`` an export adds before a formula character is removed. Log lines carry
counts and ids only, never a cell, a title or the file's content.

Reading the file is ``test_case_import_file``. The steps here are shared: the
direct import (:func:`import_cases`) judges and applies a small file at once, a
background import (``app/worker/test_case_import_runner.py``) a batch at a time.

A scenario of a feature file has no ``ID`` cell. Its case is found by the
reference its names make (``test_case_import_gherkin.Names``): ``mode=upsert``
updates that case with what the file says now (:func:`_named_before`). A case
of another tool's export is found the same way, by that tool's number for it
(``testrail:C3863``, ``zephyr-scale:SHOP-T12``, ``jira:SHOP-12``, ``qtest:TC-7``;
TM-1 I5).

Stage-only: the router commits (once, when at least one case was created or
changed), and the runner after each batch.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field, replace
from typing import Any, Optional, Sequence

import structlog
from fastapi import HTTPException

from app.core.case_import_mapping import ImportMapping, header_key, read_priority, read_type
from app.core.test_library_vocab import GHERKIN, normalize_external_ref
from app.services import test_case_export_service as export_service
from app.services import test_case_external_ref as external_refs
from app.services import test_case_field_service as field_service
from app.services import test_case_field_vocab as field_vocab
from app.services import test_case_file_columns as file_columns
from app.services import test_case_folder_service as folder_service
from app.services import test_case_import_changes as import_changes
from app.services.requirement_service import retired_facts
from app.services.shared_step_service import kept_links
from app.services.shared_step_vocab import link_keys, link_of, links_in, read_link
from app.services.test_case_field_vocab import Field, FieldError
from app.services.test_case_folder_vocab import FolderNameError, key_of, key_of_names, split_path
from app.services.test_case_import_file import (
    CUSTOM,
    ParsedImport,
    cell_text,
    parse_upload,
    safe_file_name,
    targets_of,
    unquote_export_cell,
)
from app.services.test_management_audit_service import activity_summarised_elsewhere

logger = structlog.get_logger(__name__)

# ── one row -> the create payload's fields, or why not ───────────────────────

_COLUMN_LABELS = {
    "title": "Title", "test_type": "Type", "priority": "Priority", "severity": "Severity",
    "feature_area": "Feature Area", "objective": "Objective", "preconditions": "Preconditions",
    "steps": "Steps", "expected_result": "Expected Result", "is_automated": "Automated",
    "automation_status": "Automation Status", "tags": "Tags", "suite_name": "Suite",
    "description": "Description", "test_data": "Test Data", "status": "Status",
    "steps_json": "Steps JSON", "parameters_json": "Parameters JSON",
    "case_id": "ID", "version": "Version", "folder_path": "Folder path",
    "owner": "Owner", "external_ref": "External Ref", "requirements": "Requirements",
}
#: What the reasons of a scenario call the columns its parts are read into.
_SCENARIO_LABELS = {**_COLUMN_LABELS, "steps_json": "Steps", "parameters_json": "Examples", "test_data": "Examples",
                    "suite_name": "Feature", "objective": "Rule", "preconditions": "Background"}
_YES = {"yes", "true", "1", "y"}
_NO = {"no", "false", "0", "n", ""}
_STEP_SPLIT = re.compile(r"(?:;|\r?\n)\s*(?=step\s+\d+\s*:)", re.IGNORECASE)
_STEP_HEAD = re.compile(r"^\s*step\s+\d+\s*:\s*", re.IGNORECASE)
_SEVERITY_MAX = 20                                         # managed_test_cases.severity is VARCHAR(20)


@dataclass
class RowCheck:
    row: int
    fields: dict[str, Any]
    reasons: list[str]
    warnings: list[str]
    status: Optional[str] = None                           # a non-draft Status the file named
    new_status: Optional[str] = None                       # the status the row gives its case (``apply_status``)
    owner: str = ""                                        # the username or email of its Owner cell
    requirements: Optional[list[dict[str, Any]]] = None    # the links of its Requirements cell, when the row sets them
    folder: list[str] = field(default_factory=list)        # the names of its Folder path; [] = in no folder
    moves: bool = False                                    # the row puts its case in ``folder`` (or in none)
    custom: dict[str, str] = field(default_factory=dict)   # the text of its ``Field: …`` cells, by the field's key


def parse_steps(text: str) -> list[dict]:
    """``Step N: …`` segments (the export's own format), else one step per non-empty line."""
    text = text.strip()
    if not text:
        return []
    parts = _STEP_SPLIT.split(text) if _STEP_HEAD.match(text) else text.splitlines()
    actions = [_STEP_HEAD.sub("", part, count=1).strip() for part in parts]
    return [{"step_number": n, "action": a, "expected_result": ""} for n, a in enumerate((a for a in actions if a), 1)]


def _json_objects(text: str) -> Optional[list[dict]]:
    """A JSON list of objects, or ``None`` when the cell is anything else."""
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        return None
    return value


def parse_steps_json(text: str) -> Optional[list[dict]]:
    """``Steps JSON`` -> steps renumbered 1..n, each expected result kept; ``None`` = not readable.

    Every item needs a text ``action``; ``expected_result`` is text or absent.
    An item from shared steps keeps saying so (:func:`_with_shared_steps` judges it). A blank action is refused (never dropped): a lossless column that silently
    lost a step would not be lossless.
    """
    items = _json_objects(text)
    if items is None:
        return None
    steps: list[dict] = []
    for item in items:
        action = item.get("action")
        expected = item.get("expected_result")
        if not isinstance(action, str) or not action.strip():
            return None
        if expected is not None and not isinstance(expected, str):
            return None
        steps.append({"step_number": len(steps) + 1, "action": action.strip(), "expected_result": expected or "",
                      **link_keys(read_link(item))})
    return steps


def parse_parameters_json(text: str) -> Optional[list[dict]]:
    """``Parameters JSON`` -> parameter rows (name, value, mode, masked); ``None`` = not readable.

    An export writes a masked row with ``value: null``; it is imported as that:
    a masked parameter with no value, for its owner to fill in.
    """
    items = _json_objects(text)
    if items is None:
        return None
    rows: list[dict] = []
    for item in items:
        name, value, mode = item.get("name"), item.get("value"), item.get("mode")
        masked = item.get("masked", False)
        if not isinstance(name, str) or not name.strip():
            return None
        if (value is not None and not isinstance(value, str)) or (mode is not None and not isinstance(mode, str)):
            return None
        if not isinstance(masked, bool):
            return None
        rows.append({"name": name.strip(), "value": value, "mode": mode, "masked": masked})
    return rows


def check_row(row: int, raw: dict[str, str], custom: Sequence[Field] = (), *,
              title_now: Optional[str] = None, scenario: bool = False, as_written: bool = False) -> RowCheck:
    """Validate one data row (vocabularies, lengths, the export's ``'``); never raises.

    The project's own fields (``custom``) are only read here: what their text
    may be depends on the case (:meth:`CustomColumns.judge`).

    ``title_now``: the title of the case the row names, when the row does not change it.

    ``scenario``: the row is one of a feature file. No export wrote it, so a leading ``'`` is its own.

    ``as_written``: the row is a case of another tool's export, where a leading ``'`` is the text's own too."""
    from app.core import test_library_vocab as v

    labels = {**(_SCENARIO_LABELS if scenario else _COLUMN_LABELS), **{CUSTOM + own.key: own.name for own in custom}}
    check = RowCheck(row=row, fields={}, reasons=[], warnings=[])
    cells: dict[str, str] = {}
    for key, text in raw.items():
        text, unquoted = (text, False) if scenario or as_written else unquote_export_cell(text)
        if unquoted:
            check.warnings.append(v.IMPORT_WARN_QUOTE.format(column=labels[key]))
        if len(text) > v.IMPORT_MAX_CELL_CHARS:
            check.reasons.append(v.IMPORT_ROW_CELL_TOO_LONG.format(column=labels[key]))
            continue
        cells[key] = text
        if key.startswith(CUSTOM):
            check.custom[key.removeprefix(CUSTOM)] = text
    title = cells.get("title", "").strip() if title_now is None else title_now
    if title_now is None and not 3 <= len(title) <= 500:
        check.reasons.append(v.IMPORT_ROW_SCENARIO_NAME if scenario else v.IMPORT_ROW_TITLE)
    check.fields["title"] = title
    priority = cells.get("priority", "").strip() or "medium"
    if read_priority(priority) is None:
        check.reasons.append(v.IMPORT_ROW_PRIORITY)
    check.fields["priority"] = read_priority(priority) or priority
    severity = cells.get("severity", "").strip().lower() or "major"
    if severity not in v.CASE_SEVERITIES:
        if len(severity) > _SEVERITY_MAX:
            check.reasons.append(v.IMPORT_SAVE_FAILED.format(detail="Severity is longer than 20 characters."))
        else:
            check.warnings.append(v.IMPORT_WARN_SEVERITY.format(value=cells.get("severity", "").strip(), normalized=severity))
    check.fields["severity"] = severity
    test_type = cells.get("test_type", "").strip() or "functional"
    if read_type(test_type) is None:
        check.reasons.append(v.IMPORT_ROW_TYPE)
    check.fields["test_type"] = read_type(test_type) or test_type
    automated = cells.get("is_automated", "").strip().lower()
    if automated not in _YES | _NO:
        check.reasons.append(v.IMPORT_ROW_AUTOMATED)
    check.fields["is_automated"] = automated in _YES
    automation_status = cells.get("automation_status", "").strip().lower() or "not_automated"
    if automation_status not in v.AUTOMATION_STATUSES:
        check.reasons.append(v.IMPORT_ROW_AUTOMATION_STATUS)
    check.fields["automation_status"] = automation_status
    tags = list(dict.fromkeys(t.strip() for t in re.split(r"[,;]", cells.get("tags", "")) if t.strip()))
    if len(tags) > 20 or any(len(t) > 100 for t in tags):
        check.reasons.append(v.IMPORT_ROW_TAGS)
    check.fields["tags"] = tags or None
    # TM-1 I2: ``Steps JSON`` (a v2 export's lossless column) wins over ``Steps``,
    # which carries the actions alone.
    steps_json = cells.get("steps_json", "").strip()
    if steps_json:
        steps = parse_steps_json(steps_json)
        if steps is None:
            check.reasons.append(v.IMPORT_ROW_STEPS_JSON)
            steps = []
    else:
        steps = parse_steps(cells.get("steps", ""))
    check.fields["steps"] = steps or None
    parameters_json = cells.get("parameters_json", "").strip()
    if parameters_json:
        parameters = parse_parameters_json(parameters_json)
        if parameters is None:
            check.reasons.append(v.IMPORT_ROW_PARAMETERS_JSON)
        else:
            check.fields["parameters"] = parameters or None
    for key in ("feature_area", "objective", "preconditions", "expected_result", "suite_name", "description",
                "test_data"):
        text = cells.get(key, "")
        check.fields[key] = text if text.strip() else None
    try:
        check.folder = split_path(cells.get("folder_path", ""))
    except FolderNameError as exc:
        check.reasons.append(v.IMPORT_ROW_FOLDER.format(detail=exc))
    check.moves = bool(check.folder)
    check.owner = cells.get("owner", "").strip()
    try:
        ref = normalize_external_ref(cells.get("external_ref"))
        if ref is not None:
            check.fields["external_ref"] = ref
    except ValueError as exc:
        check.reasons.append(str(exc))
    if cells.get("requirements", "").strip():
        try:
            check.requirements = file_columns.parse_requirements(cells["requirements"])
        except ValueError as exc:
            check.reasons.append(str(exc))
    status = cells.get("status", "").strip()
    if status and status.lower() != "draft":
        check.status = status
        check.warnings.append(v.IMPORT_WARN_STATUS.format(value=status))
    return check


# ── the project's own fields (TM-6 L3) ────────────────────────────────────────


@dataclass
class CustomColumns:
    """The project's fields, and what reading their cells needs: who a cell can name, and who the cases name."""

    fields: Sequence[Field] = ()
    in_file: frozenset[str] = frozenset()                  # the keys of those the file has a column for
    people: dict[str, str] = field(default_factory=dict)   # a username or email, lower case -> a person's id
    names: dict[str, str] = field(default_factory=dict)    # the id of a person a stored case names -> the username

    def usernames(self) -> dict[str, str]:
        """A person's id -> what to call them: the username, or the address when a cell gives only that."""
        typed = sorted(self.people.items(), key=lambda one: "@" not in one[0])
        return {**{person: text for text, person in typed}, **self.names}

    def judge(self, check: RowCheck, stored: Optional[dict[str, Any]]) -> dict[str, Any]:
        """Field key -> new value (``None``: emptied) for each cell that says something else than the case has.

        ``stored``: the case's values; ``None`` for a new case, which needs every required
        field. What a cell cannot be is a reason of the row.
        """
        has = stored or {}
        changes: dict[str, Any] = {}
        for own in self.fields:
            now = has.get(own.key)
            if own.key in self.in_file:
                text = check.custom.get(own.key, "")
                if text.strip() == field_vocab.text_of(own, now, self.names).strip():
                    text = ""                              # as exported: nothing to change, whatever the rules say now
                    if now is not None:
                        continue
                try:
                    value = field_vocab.value_from_text(own, text, self.people, now)
                except FieldError as exc:
                    check.reasons.append(str(exc))
                    continue
                if value != now:
                    changes[own.key] = value
            if own.required and changes.get(own.key, now) is None and (stored is None or now is not None):
                check.reasons.append(field_vocab.required_sentence([own.name]))
        return changes


async def _custom_columns(db: Any, project_id: Any, parsed: ParsedImport, custom: Sequence[Field],
                          stored: dict[Any, Any]) -> CustomColumns:
    """The fields with the people the file's cells and the stored cases name: at most three reads."""
    if not custom:
        return CustomColumns()
    in_file = frozenset(name.removeprefix(CUSTOM) for name in parsed.fields if name.startswith(CUSTOM))
    persons = [own.key for own in custom if own.type == field_vocab.USER and own.key in in_file]
    written = {unquote_export_cell(raw.get(CUSTOM + key, ""))[0] for _row, raw in parsed.rows for key in persons}
    named = {str(row.custom_fields[key]) for row in stored.values() for key in persons if (row.custom_fields or {}).get(key)}
    return CustomColumns(
        fields=custom, in_file=in_file,
        people=await field_service.people_by_text(db, project_id, written),
        names=await field_service.usernames(db, named),
    )


# ── the import ────────────────────────────────────────────────────────────────


def _fingerprint(title: Any, objective: Any, steps: Any, expected_result: Any) -> str:
    from types import SimpleNamespace

    from app.services.duplicate_detection_service import compute_dup_fingerprint

    return compute_dup_fingerprint(SimpleNamespace(  # type: ignore[arg-type]
        title=title, objective=objective, steps=steps, expected_result=expected_result,
    ))


async def _existing_fingerprints(db: Any, project_id: Any) -> dict[str, tuple[Any, str]]:
    """ONE read: every duplicate-eligible case of the project, fingerprint -> (id, title)."""
    from sqlalchemy import select

    from app.models.postgres import ManagedTestCase as M
    from app.services.duplicate_detection_service import DUPLICATE_ELIGIBLE_STATES

    stmt = select(M.id, M.title, M.objective, M.steps, M.expected_result, M.dup_fingerprint).where(
        M.project_id == project_id, M.status.in_(DUPLICATE_ELIGIBLE_STATES),
    )
    known: dict[str, tuple[Any, str]] = {}
    for r in (await db.execute(stmt)).all():
        fp = r.dup_fingerprint or _fingerprint(r.title, r.objective, r.steps, r.expected_result)
        known.setdefault(fp, (r.id, r.title))
    return known


def _validation_detail(exc: Exception) -> str:
    from pydantic import ValidationError

    if isinstance(exc, HTTPException):
        return str(exc.detail)
    if isinstance(exc, ValidationError) and exc.errors():
        first = exc.errors()[0]
        where = _COLUMN_LABELS.get(str(first.get("loc", ("",))[0]), "A value")
        return f"{where}: {first.get('msg', 'not valid')}."
    return "the database refused one of its values."


def _row_result(check: RowCheck, outcome: str, **extra: Any) -> dict:
    return {"row": check.row, "outcome": outcome, "title": check.fields.get("title") or None,
            "reasons": list(check.reasons), "warnings": list(check.warnings),
            "duplicate_of": extra.get("duplicate_of"), "case_id": extra.get("case_id"),
            "changed_fields": list(extra.get("changed_fields") or ()), "changes": extra.get("changes"),
            "new_status": check.new_status}


@dataclass
class Known:
    """What the project has already, as far as the file's rows need it: read once, before a row is judged."""

    cases: dict[Any, Any] = field(default_factory=dict)          # the cases that ID cells name (:func:`_stored_cases`)
    records: dict[Any, dict] = field(default_factory=dict)       # each as the export writes it now
    exported: dict[Any, dict[str, str]] = field(default_factory=dict)   # and those cells, by what they fill
    protected: dict[Any, set[str]] = field(default_factory=dict)       # cells whose writer added a formula prefix
    folder_keys: dict[Any, str] = field(default_factory=dict)    # the path key of the folder each is in ("" = none)
    columns: CustomColumns = field(default_factory=CustomColumns)
    owners: dict[str, str] = field(default_factory=dict)         # a username or email, lower case -> who can own a case
    refs: dict[str, tuple[Any, str]] = field(default_factory=dict)      # external ref -> (id, title) of its case
    retired: dict[str, dict] = field(default_factory=dict)       # the retired requirements by key, when a row names any
    changed_by: dict[Any, str] = field(default_factory=dict)     # who saved the version of a case the file is behind
    apply_status: bool = False                                   # the row's Status is given to its case
    signatures: bool = False                                     # an approval or a rejection needs a signature here
    allowance: import_changes.Allowance = field(default_factory=import_changes.Allowance)
    scenarios: bool = False                                      # the rows are those of a feature file
    lines: bool = False                                          # and each is numbered by the line it starts on
    tool: bool = False                                           # the rows are the cases of another tool's export
    places: dict[int, Any] = field(default_factory=dict)         # row -> the file and line it is from (an archive)

    def where(self, row: int) -> str:
        """``row 7``, ``line 7`` of a feature file, ``login.feature, line 7`` of an archive."""
        place = self.places.get(row)
        if place is not None:
            return place.file if place.line is None else f"{place.file}, line {place.line}"
        return f"line {row}" if self.lines else f"row {row}"


@dataclass(frozen=True)
class Options:
    """What an import was asked for, and what the project has on.

    ``mode="upsert"``: a row whose ``ID`` cell is filled updates that case
    (:func:`plan_update`); every other row is created as in ``mode="create"``.
    A scenario of a feature file updates the case that an earlier import made of it,
    and so does a case of another tool's export.

    ``folders`` (they are on for the project): the ``Folder path`` column puts
    each case in its folder. A folder the project does not have is named by the
    dry run and added by the apply.

    ``custom``: the project's own fields in use (none while they are off): a
    ``Field: <name>`` column sets the field, and a new case needs the required ones.

    ``shared``: shared steps are on for the project (:func:`_with_shared_steps`).

    ``requirements`` (their links are on): the ``Requirements`` column sets the links of a case.

    ``apply_status``: the ``Status`` column is applied too, past the rules a
    person's change follows. The route lets only an administrator ask for it.

    ``mapping`` (TM-1 I4): what the file's own column names, priorities and types are read as."""

    mode: str = "create"
    folders: bool = False
    custom: Sequence[Field] = ()
    shared: bool = False
    requirements: bool = False
    apply_status: bool = False
    mapping: ImportMapping = ImportMapping()

    @property
    def upsert(self) -> bool:
        return self.mode == "upsert"

    def reading(self) -> dict[str, Any]:
        """The arguments of ``parse_upload`` / ``read_rows``."""
        return {"upsert": self.upsert, "folders": self.folders, "custom": self.custom,
                "requirements": self.requirements, "apply_status": self.apply_status, "mapping": self.mapping}


@dataclass
class Run:
    """One pass over a file: what the project had when it began, and what its earlier rows did.

    A direct import judges the whole file at once. A background import judges it
    in batches and hands the same ``Run`` to each, so a row is told apart from
    every earlier row of the file, not only from those of its own batch."""

    project_id: Any
    file_name: str
    options: Options
    fingerprints: dict[str, tuple[Any, str]] = field(default_factory=dict)   # what the library has -> (id, title)
    signatures: bool = False                                     # an approval or a rejection needs a signature here
    allowance: import_changes.Allowance = field(default_factory=import_changes.Allowance)
    seen_ids: dict[Any, int] = field(default_factory=dict)       # case id -> the row whose ID cell named it
    seen_rows: dict[str, int] = field(default_factory=dict)      # fingerprint -> the row that creates it
    seen_refs: dict[str, int] = field(default_factory=dict)      # external ref -> the row that has it
    own: dict[Any, int] = field(default_factory=dict)            # case id -> the row of an earlier batch that wrote it
    new_folders: list[str] = field(default_factory=list)         # the folders its rows need and the project lacks


@dataclass
class Judged:
    """The rows of one batch as they were judged: a result each, and what an apply writes."""

    results: list[dict] = field(default_factory=list)
    updates: list[tuple[RowCheck, Any, Any]] = field(default_factory=list)      # row, case id, ManagedTestCaseUpdate
    creates: list[tuple[RowCheck, Any, str]] = field(default_factory=list)      # row, ManagedTestCaseCreate, fingerprint
    new_folders: list[str] = field(default_factory=list)                        # of this batch and those before it


@dataclass
class Written:
    """What an apply did to one case, as an undo needs it."""

    case_id: Any
    version_before: Optional[int]                                # None: the import created the case
    version_after: int
    facts: dict[str, list[Any]] = field(default_factory=dict)    # field -> [before, after], for what no version restores


async def start_run(db: Any, *, project_id: Any, file_name: str, options: Options,
                    changes_chars: int = import_changes.ANSWER_CHARS) -> Run:
    from app.services.test_signature_service import signatures_required

    return Run(
        project_id=project_id, file_name=safe_file_name(file_name), options=options,
        fingerprints=await _existing_fingerprints(db, project_id),
        signatures=options.apply_status and await signatures_required(db, project_id),
        allowance=import_changes.Allowance(changes_chars),
    )


async def import_cases(db: Any, *, project_id: Any, actor: Any, file_name: str, content: bytes,
                       dry_run: bool, **asked: Any) -> dict:
    """A ``TestCaseImportResponse`` body: the direct import, a whole small file in one transaction.

    A dry run writes nothing (no add, no flush); an apply creates each valid row
    in its own SAVEPOINT, stages ONE ``test_case.imported`` row and records the
    import (``import_id``), so that it can be undone. ``asked``: :class:`Options`.
    """
    from app.services import test_case_import_record as record

    options = Options(**asked)
    name = safe_file_name(file_name)
    # In a thread: a feature file near its limit takes seconds to parse, and other requests go on meanwhile.
    parsed = await asyncio.to_thread(parse_upload, name, content, **options.reading())
    run = await start_run(db, project_id=project_id, file_name=name, options=options)
    judged = await judge_rows(db, run, parsed)
    response = _response(run, dry_run, parsed, judged)
    if dry_run:
        return response
    written = await apply_rows(db, run, judged, actor)
    response["summary"] = _summary(judged, dry_run=False, mode=options.mode)
    if written:
        response["import_id"] = await record.record_direct(
            db, run, parsed, judged, written, actor=actor, file_bytes=len(content),
        )
    return response


async def judge_rows(db: Any, run: Run, parsed: ParsedImport) -> Judged:
    """Judge ``parsed.rows`` (a whole file, or one batch of it) and remember in ``run`` what a later row needs."""
    options, upsert = run.options, run.options.upsert
    scenarios, by_reference = parsed.format == GHERKIN, parsed.by_reference
    known = Known(apply_status=options.apply_status, signatures=run.signatures, allowance=run.allowance,
                  scenarios=scenarios, lines=scenarios and not parsed.archive, places=parsed.places,
                  tool=by_reference and not scenarios)
    if upsert and by_reference:
        parsed = replace(parsed, rows=await _named_before(db, run, parsed.rows))
    if upsert:
        await _read_stored(db, run.project_id, parsed, known, folders=options.folders, custom=options.custom,
                           requirements=options.requirements)
    known.columns = await _custom_columns(db, run.project_id, parsed, options.custom, known.cases)
    rows: list[tuple[RowCheck, dict[str, str], set[str]]] = []
    for row, raw in parsed.rows:
        if row in parsed.unread:                           # a file of an archive that is not imported: no scenario
            rows.append((RowCheck(row=row, fields={}, reasons=[parsed.unread[row]], warnings=[]), raw, set()))
            continue
        stored = known.cases.get(_stored_id(raw)) if upsert else None
        columns = parsed.fields
        if stored is not None:
            if by_reference:                               # the file has no Version: it is what the case is to say
                raw = {**raw, "version": str(stored.version)}
            raw, columns = import_changes.edited(
                raw, columns, known.exported[stored.id], protected=known.protected.get(stored.id, set()),
            )
        title_now = stored.title if stored is not None and "title" not in columns else None
        check = check_row(row, raw, options.custom, title_now=title_now, scenario=scenarios, as_written=by_reference)
        check.warnings += parsed.notes.get(row, [])
        if stored is not None and scenarios:
            _keep_beside_the_file(check, stored)
        rows.append((check, raw, columns))
    checks = [check for check, _raw, _columns in rows]
    known.owners = await field_service.people_by_text(db, run.project_id, {check.owner for check in checks})
    known.refs = await external_refs.cases_with(
        db, run.project_id,
        {check.fields["external_ref"] for check in checks if check.fields.get("external_ref")},
    )
    if any(check.requirements for check in checks):
        known.retired = await retired_facts(db, run.project_id)
    await _with_shared_steps(db, run.project_id, checks, [raw for _check, raw, _columns in rows], known.cases,
                             enabled=options.shared)
    judged = Judged()
    for check, raw, columns in rows:
        if check.row in parsed.unread:
            judged.results.append(_row_result(check, "invalid"))
        elif upsert and raw.get("case_id", "").strip():
            _judge_update(run, known, judged, check, raw, columns)
        else:
            _judge_create(run, known, judged, check, raw)
    for result in judged.results:
        place = parsed.places.get(result["row"])
        if place is not None:
            result["source_file"], result["source_line"] = place.file, place.line
    run.new_folders = judged.new_folders = await folder_service.missing_paths(
        db, run.project_id,
        [*map(split_path, run.new_folders),
         *(entry[0].folder for entry in (*judged.updates, *judged.creates) if entry[0].moves)],
    )
    return judged


async def _named_before(db: Any, run: Run, rows: Sequence[tuple[int, dict[str, str]]]) -> list[tuple[int, dict[str, str]]]:
    """The rows of a feature file or of another tool's export, each one that the project has a case of naming that
    case as an ``ID`` cell does.

    ONE read. A case that an earlier batch of this import made is not updated by a later one: every
    scenario of an import has a reference of its own, and so has every case of a tool's export."""
    found = await external_refs.cases_with(
        db, run.project_id, {raw["external_ref"] for _row, raw in rows if raw.get("external_ref")},
    )
    return [
        (row, {**raw, "case_id": str(found[raw["external_ref"]][0])} if raw.get("external_ref") in found else raw)
        for row, raw in rows
    ]


def _keep_beside_the_file(check: RowCheck, stored: Any) -> None:
    """What a feature file cannot say stays on the case that its scenario updates.

    A step keeps the expected result of the stored step with the same text, and a
    parameter how it is used and whether it is masked. A masked parameter keeps its
    value too: it was hidden on purpose, and the examples do not put another in its place.
    Without this, an expected result typed into the case would count as a change of
    every later import, and be removed by it."""
    from app.services.test_case_parameters import is_masked_parameter

    expected: dict[str, list[str]] = {}
    for step in stored.steps if isinstance(stored.steps, list) else []:
        if isinstance(step, dict):
            expected.setdefault(str(step.get("action") or "").strip(), []).append(str(step.get("expected_result") or ""))
    for step in check.fields.get("steps") or []:
        left = expected.get(step["action"].strip())
        if left:
            step["expected_result"] = left.pop(0)
    used = {one.get("name"): one for one in (stored.parameters if isinstance(stored.parameters, list) else [])
            if isinstance(one, dict)}
    for parameter in check.fields.get("parameters") or []:
        was = used.get(parameter["name"])
        if was is not None:
            parameter["mode"], parameter["masked"] = was.get("mode"), bool(was.get("masked"))
            if is_masked_parameter(was):
                parameter["value"] = None                  # "unchanged", as a masked row of an export says it


def _judge_update(run: Run, known: Known, judged: Judged, check: RowCheck, raw: dict[str, str],
                  columns: set[str]) -> None:
    from app.core.test_library_vocab import IMPORT_DUPLICATE_REF_ROW

    ref = check.fields.get("external_ref")
    if ref in run.seen_refs:
        check.reasons.append(IMPORT_DUPLICATE_REF_ROW.format(ref=ref, row=run.seen_refs[ref]))
    planned = plan_update(check, raw, columns, known, run.seen_ids, run.file_name)
    judged.results.append(planned.result)
    if planned.payload is not None:
        judged.updates.append((check, planned.case_id, planned.payload))
        if ref is not None:
            run.seen_refs.setdefault(ref, check.row)


def _judge_create(run: Run, known: Known, judged: Judged, check: RowCheck, raw: dict[str, str]) -> None:
    from app.core.test_library_vocab import IMPORT_SAVE_FAILED
    from app.models.schemas import ManagedTestCaseCreate

    own_values = known.columns.judge(check, None)
    check.reasons += file_columns.refused_links(check.requirements or [], [], known.retired)
    if known.apply_status:
        _judge_status(check, raw, known, now="draft")
    if check.reasons:
        judged.results.append(_row_result(check, "invalid"))
        return
    try:
        payload = ManagedTestCaseCreate(
            project_id=run.project_id, custom_fields=own_values or None, assignee_id=_owner_id(check, known),
            **check.fields,
        )
    except Exception as exc:  # noqa: BLE001 -- a schema limit is this row's reason
        check.reasons.append(IMPORT_SAVE_FAILED.format(detail=_validation_detail(exc)))
        judged.results.append(_row_result(check, "invalid"))
        return
    fp = _fingerprint(payload.title, payload.objective, check.fields["steps"], payload.expected_result)
    ref = check.fields.get("external_ref")
    duplicate = _duplicate_of(run, known, ref, fp)
    if duplicate is not None:
        reason, of = duplicate
        check.reasons.append(reason)
        judged.results.append(_row_result(check, "duplicate", duplicate_of=of))
        return
    run.seen_rows[fp] = check.row
    if ref is not None:
        run.seen_refs[ref] = check.row
    judged.results.append(_row_result(check, "create"))
    judged.creates.append((check, payload, fp))


def _duplicate_of(run: Run, known: Known, ref: Optional[str], fp: str) -> Optional[tuple[str, dict[str, Any]]]:
    """Why a new case is one the library or an earlier row has already, and which; ``None`` when it is neither.

    A case that an earlier batch of this import wrote is in the library by now.
    It is still named as the row it came from."""
    from app.core import test_library_vocab as v

    if ref in known.refs and known.refs[ref][0] not in run.own:
        case_id, title = known.refs[ref]
        if known.scenarios or known.tool:                  # nobody typed the reference: say what it means
            same = run.fingerprints.get(fp, (None,))[0] == case_id
            differs = v.IMPORT_DUPLICATE_SCENARIO if known.scenarios else v.IMPORT_DUPLICATE_TOOL_CASE
            return (v.IMPORT_DUPLICATE_EXISTING if same else differs), {"case_id": case_id, "title": title}
        return v.IMPORT_DUPLICATE_REF.format(ref=ref), {"case_id": case_id, "title": title}
    ref_row = run.own[known.refs[ref][0]] if ref in known.refs else run.seen_refs.get(ref) if ref else None
    if ref_row is not None:
        return v.IMPORT_DUPLICATE_REF_ROW.format(ref=ref, row=ref_row), {"row": ref_row}
    if fp in run.fingerprints and run.fingerprints[fp][0] not in run.own:
        case_id, title = run.fingerprints[fp]
        return v.IMPORT_DUPLICATE_EXISTING, {"case_id": case_id, "title": title}
    row = run.own[run.fingerprints[fp][0]] if fp in run.fingerprints else run.seen_rows.get(fp)
    if row is not None:
        return (v.IMPORT_DUPLICATE_LINE if known.lines else v.IMPORT_DUPLICATE_ROW).format(row=row), {"row": row}
    return None


def _owner_id(check: RowCheck, known: Known) -> Any:
    """Who the row's Owner cell names; ``None``, with a warning, when that is nobody who can own a case here."""
    import uuid as _uuid

    from app.core.test_library_vocab import IMPORT_WARN_OWNER

    if not check.owner:
        return None
    found = known.owners.get(check.owner.lower())
    if found is None:
        check.warnings.append(IMPORT_WARN_OWNER.format(value=check.owner[:200]))
        return None
    return _uuid.UUID(found)


def _judge_status(check: RowCheck, raw: dict[str, str], known: Known, *, now: str, case: Any = None) -> None:
    """``apply_status``: the status the row gives its case, or a warning that says why it keeps the one it has."""
    from app.core import test_library_vocab as v
    from app.services.test_case_lifecycle_service import DECIDED_STATUSES, IMPORTABLE_STATUSES, status_is_reviewed

    written = unquote_export_cell(raw.get("status", ""))[0].strip()
    check.warnings = [w for w in check.warnings if w != v.IMPORT_WARN_STATUS.format(value=check.status)]
    status = re.sub(r"[\s-]+", "_", written.lower())
    if not written or status == now:
        return
    if status not in v.LIFECYCLE_STATES:
        check.warnings.append(v.IMPORT_WARN_STATUS_UNKNOWN.format(value=written[:200]))
    elif status not in IMPORTABLE_STATUSES:
        check.warnings.append(v.IMPORT_WARN_STATUS_REVIEW.format(value=written))
    elif case is not None and status_is_reviewed(case):
        check.warnings.append(v.IMPORT_WARN_STATUS_IN_REVIEW)
    elif known.signatures and status in DECIDED_STATUSES:
        check.warnings.append(v.IMPORT_WARN_STATUS_SIGNATURE.format(value=written))
    else:
        check.new_status = status


# ── TM-1 I1: update the case a row's ID names (mode=upsert) ──────────────────

#: Text columns: a column the file has is applied, and an empty cell clears the field.
_UPDATE_TEXT = ("feature_area", "objective", "preconditions", "expected_result", "suite_name", "description",
                "test_data")
#: Vocabulary columns: an empty cell keeps the stored value (the create defaults are not an edit).
_UPDATE_VOCAB = ("test_type", "priority", "severity", "is_automated", "automation_status")


@dataclass
class PlannedUpdate:
    result: dict
    case_id: Any = None
    payload: Any = None                      # a ``ManagedTestCaseUpdate``; ``None`` = nothing to write


async def _stored_cases(db: Any, project_id: Any, parsed: ParsedImport) -> dict[Any, Any]:
    """ONE read: the cases of THIS project the file's ``ID`` cells name, id -> column row.

    The export's own columns, so the row can be compared with what an export
    would write now. Columns, not entities: nothing enters the session's
    identity map, so the apply's ``SELECT ... FOR UPDATE`` reads each case's
    current version.
    """
    from app.models.postgres import ManagedTestCase as M

    ids = {_stored_id(raw) for _row, raw in parsed.rows} - {None}
    if not ids:
        return {}
    stmt = export_service.case_export_statement().add_columns(M.assignee_id, M.pr_draft_decision).where(
        M.project_id == project_id, M.id.in_(ids),
    )
    return {r.id: r for r in (await db.execute(stmt)).all()}


async def _read_stored(db: Any, project_id: Any, parsed: ParsedImport, known: Known, *, folders: bool,
                       custom: Sequence[Field], requirements: bool) -> None:
    """The cases that ID cells name, each as the export writes it now, and who changed those the file is behind."""
    known.cases = await _stored_cases(db, project_id, parsed)
    if not known.cases:
        return
    rows = list(known.cases.values())
    records = await export_service.case_records(db, rows, folders=folders, requirements=requirements, last_run=False)
    targets = targets_of(folders=folders, requirements=requirements)
    for row, record in zip(rows, records):
        known.records[row.id] = record
        file_cells = export_service.file_cells(record)
        known.exported[row.id] = {
            targets[header_key(header)]: cell_text(value)
            for header, value in file_cells.items() if header_key(header) in targets
        }
        plain_cells = export_service.cells_of(record)
        known.protected[row.id] = {
            targets[header_key(header)]
            for header, value in file_cells.items()
            if header_key(header) in targets and value == "'" + cell_text(plain_cells[header])
        }
        known.folder_keys[row.id] = key_of(record.get("folder_path") or "")
    behind = {
        case_id for _row, raw in parsed.rows
        if (case_id := _stored_id(raw)) in known.cases and _version_of(raw) not in (None, known.cases[case_id].version)
    }
    known.changed_by = await file_columns.last_changed_by(db, behind)


def _version_of(raw: dict[str, str]) -> Optional[int]:
    """The version its ``Version`` cell names; ``None`` when it is no version."""
    text = raw.get("version", "").strip()
    if text.endswith(".0"):                                # a workbook's number cell
        text = text[:-2]
    return int(text) if text.isascii() and text.isdigit() and int(text) >= 1 else None


def _stored_id(raw: dict[str, str]) -> Any:
    import uuid as _uuid

    try:
        return _uuid.UUID(raw.get("case_id", "").strip())
    except ValueError:
        return None


async def _with_shared_steps(db: Any, project_id: Any, checks: Sequence[RowCheck], raws: Sequence[dict[str, str]],
                             stored: dict[Any, Any], *, enabled: bool) -> None:
    """TM-6 L2: a step the file says is shared stays so where the project's shared steps read the same.

    The others become the case's own, and the row says it. Reads nothing when
    no row has any."""
    from app.core.test_library_vocab import IMPORT_WARN_SHARED_STEPS

    named = [
        (check, getattr(stored.get(_stored_id(raw)), "steps", None))
        for check, raw in zip(checks, raws) if links_in([check.fields.get("steps")])
    ]
    if not named:
        return
    kept = await kept_links(
        db, project_id, [(check.fields["steps"], has) for check, has in named], enabled=enabled,
    )
    for (check, _has), steps in zip(named, kept):
        if any(link_of(before) and not link_of(after) for before, after in zip(check.fields["steps"], steps)):
            check.warnings.append(IMPORT_WARN_SHARED_STEPS)
        check.fields["steps"] = steps


async def _in_folders(db: Any, project_id: Any, actor: Any, checks: list[RowCheck]) -> dict[int, Any]:
    """Row -> the id of the folder it names (``None`` = none), for the rows that say one; adds the missing folders."""
    moving = [check for check in checks if check.moves]
    found = await folder_service.ensure_paths(db, project_id, actor, [check.folder for check in moving])
    return {check.row: found[key_of_names(check.folder)].id if check.folder else None for check in moving}


def _steps_key(steps: Any) -> list[tuple[str, str]]:
    return [(str(s.get("action") or "").strip(), str(s.get("expected_result") or ""))
            for s in (steps if isinstance(steps, list) else []) if isinstance(s, dict)]


def _parameters_key(parameters: Any) -> list[tuple[Any, Any, Any, bool]]:
    return [(p.get("name"), p.get("value"), p.get("mode") or None, bool(p.get("masked")))
            for p in (parameters if isinstance(parameters, list) else []) if isinstance(p, dict)]


def _changes(check: RowCheck, raw: dict[str, str], columns: set[str], stored: Any) -> dict[str, Any]:
    """Field -> new value, for every field this row would change on the stored case."""
    from app.services.test_case_parameters import merge_masked_parameters

    fields = check.fields
    changes: dict[str, Any] = {}
    if fields["title"] != stored.title:
        changes["title"] = fields["title"]
    for key in _UPDATE_TEXT:
        if key in columns and (fields.get(key) or None) != (getattr(stored, key) or None):
            changes[key] = fields.get(key)
    for key in _UPDATE_VOCAB:
        if raw.get(key, "").strip() and fields[key] != getattr(stored, key):
            changes[key] = fields[key]
    if "external_ref" in columns and fields.get("external_ref") != stored.external_ref:
        changes["external_ref"] = fields.get("external_ref")
    if "tags" in columns and list(fields.get("tags") or []) != list(stored.tags or []):
        changes["tags"] = list(fields.get("tags") or [])
    if "steps_json" in columns and _steps_key(fields.get("steps")) != _steps_key(stored.steps):
        changes["steps"] = fields.get("steps") or []
    if "parameters_json" in columns:
        incoming = fields.get("parameters") or []
        # A masked row exported as ``value: null`` keeps its stored secret: not a change.
        if _parameters_key(merge_masked_parameters(stored.parameters, incoming)) != _parameters_key(stored.parameters):
            changes["parameters"] = incoming
    return changes


def _conflict(expected: int, current: int, name: Optional[str]) -> str:
    """Why a row the file is behind on is left alone, with who changed the case when that is recorded."""
    from app.core.test_library_vocab import IMPORT_ROW_CONFLICT, IMPORT_ROW_CONFLICT_BY

    if name is None:
        return IMPORT_ROW_CONFLICT.format(current=current, expected=expected)
    return IMPORT_ROW_CONFLICT_BY.format(name=name, current=current, expected=expected)


def plan_update(check: RowCheck, raw: dict[str, str], columns: set[str], known: Known,
                seen_ids: dict[Any, int], file_name: str) -> PlannedUpdate:
    """Judge one row that names an ``ID``: invalid, conflict, unchanged, or an update with its fields.

    An ID that is no case of this project (another project's, or none) reads
    the same. ``Version`` must be the case's current version: an edit made
    after the export is never overwritten. The ``Steps`` column is not
    applied (it has no expected results); ``Steps JSON`` is.

    ``raw`` and ``columns`` are what is left of the row once the cells that
    read as exported are out (``test_case_import_changes.edited``).
    """
    from app.core import test_library_vocab as v
    from app.models.schemas import ManagedTestCaseUpdate
    from app.services.test_management_service import RETIRED_STATES

    case_id = _stored_id(raw)
    stored = known.cases.get(case_id)
    if stored is None:
        check.reasons.append(v.IMPORT_ROW_ID)
        return PlannedUpdate(_row_result(check, "invalid"))
    if case_id in seen_ids:
        check.reasons.append(v.IMPORT_ROW_ID_REPEATED.format(row=seen_ids[case_id]))
        return PlannedUpdate(_row_result(check, "invalid", case_id=case_id))
    seen_ids[case_id] = check.row
    version = _version_of(raw)
    if version is None:
        check.reasons.append(v.IMPORT_ROW_VERSION)
    status = str(getattr(stored.status, "value", stored.status))
    own_changes = known.columns.judge(check, stored.custom_fields or {})
    has_links = known.records[case_id].get("requirements") or []
    check.reasons += file_columns.refused_links(check.requirements or [], has_links, known.retired)
    ref = check.fields.get("external_ref")
    if ref in known.refs and known.refs[ref][0] != case_id:
        check.reasons.append(v.EXTERNAL_REF_TAKEN.format(ref=ref, title=known.refs[ref][1]))
    if check.reasons or version is None:
        return PlannedUpdate(_row_result(check, "invalid", case_id=case_id))
    if known.apply_status:
        _judge_status(check, raw, known, now=status.lower(), case=stored)
    else:
        # The Status column is not applied. Only one that differs from the case's is worth saying.
        if check.status is not None:
            check.warnings = [w for w in check.warnings if w != v.IMPORT_WARN_STATUS.format(value=check.status)]
            if check.status.strip().lower() != status.lower():
                check.warnings.append(v.IMPORT_WARN_STATUS_UPDATE.format(value=check.status))
        if raw.get("status", "").strip().lower() == "draft" and status.lower() != "draft":
            check.warnings.append(v.IMPORT_WARN_STATUS_UPDATE.format(value=raw["status"].strip()))
    if raw.get("steps", "").strip() and "steps_json" not in columns:
        check.warnings.append(v.IMPORT_WARN_STEPS_V1)
    changes = _changes(check, raw, columns, stored)
    if "steps" not in changes:                             # the case keeps its steps as they are, shared ones too
        check.warnings = [w for w in check.warnings if w != v.IMPORT_WARN_SHARED_STEPS]
    elif links_in([stored.steps]) - links_in([changes["steps"]]) and v.IMPORT_WARN_SHARED_STEPS not in check.warnings:
        check.warnings.append(v.IMPORT_WARN_SHARED_STEPS)
    if own_changes:
        changes["custom_fields"] = own_changes
    shown = dict(changes)
    if "owner" in columns:
        owner_id = _owner_id(check, known)
        if owner_id is not None and owner_id != stored.owner_id:
            changes["assignee_id"], shown["owner"] = owner_id, check.owner
        elif not check.owner and stored.assignee_id is not None:
            changes["assignee_id"], shown["owner"] = None, None     # the author owns the case again
    if "requirements" in columns and not file_columns.same_links(check.requirements or [], has_links):
        check.requirements = shown["requirement_links"] = check.requirements or []
    else:
        check.requirements = None
    # An empty cell takes the case out of its folder, as it clears any other text.
    check.moves = "folder_path" in columns and key_of_names(check.folder) != known.folder_keys.get(case_id, "")
    if check.moves:
        shown["folder_path"] = "/".join(check.folder)
    if not shown and check.new_status is None:
        return PlannedUpdate(_row_result(check, "unchanged", case_id=case_id))
    if version != stored.version:
        check.new_status = None
        check.reasons.append(_conflict(version, stored.version, known.changed_by.get(case_id)))
        return PlannedUpdate(_row_result(check, "conflict", case_id=case_id))
    if shown and stored.status in RETIRED_STATES:
        check.new_status = None
        check.reasons.append(v.IMPORT_ROW_RETIRED.format(status=status))
        return PlannedUpdate(_row_result(check, "invalid", case_id=case_id))
    if check.new_status is not None:
        shown["status"] = check.new_status
    try:
        payload = ManagedTestCaseUpdate(
            expected_version=stored.version,
            change_summary=f"Imported from {file_name} ({known.where(check.row)})"[:500],
            **changes,
        )
    except Exception as exc:  # noqa: BLE001 -- a schema limit is this row's reason
        check.new_status = None
        check.reasons.append(v.IMPORT_SAVE_FAILED.format(detail=_validation_detail(exc)))
        return PlannedUpdate(_row_result(check, "invalid", case_id=case_id))
    record = known.records[case_id]
    differences = import_changes.field_changes(
        stored, shown, owner=record["owner"], links=has_links, folder=record.get("folder_path"),
        field_names={own.key: own.name for own in known.columns.fields}, people=known.columns.usernames(),
    )
    return PlannedUpdate(
        _row_result(check, "update", case_id=case_id, changed_fields=sorted(shown),
                    changes=known.allowance.take(differences)),
        case_id=case_id, payload=payload,
    )


async def _facts(db: Any, case: Any, *, links: bool) -> dict[str, Any]:
    """What an import can change on a case that restoring a version does not put back."""
    from app.services.test_case_lifecycle_service import requirement_links_of

    found: dict[str, Any] = {
        "status": str(getattr(case.status, "value", case.status)),
        "assignee_id": str(case.assignee_id) if case.assignee_id else None,
        "folder_id": str(case.folder_id) if case.folder_id else None,
        "external_ref": case.external_ref,
    }
    if links:
        found["requirement_links"] = await requirement_links_of(db, case.id)
    return found


async def _edited(db: Any, run: Run, case_id: Any, payload: Any, check: RowCheck, actor: Any) -> Written:
    """The case with the row's requirement links, then its edit, then its status, saved through the editor's
    own path: the version the edit makes has the links as the row says. A row without an edit makes no version."""
    from app.core.test_library_vocab import IMPORT_ROW_ID
    from app.services import test_management_service as cases
    from app.services.duplicate_detection_service import compute_dup_fingerprint

    case = await cases.get_test_case_or_404(db, case_id, for_update=True)
    if case.version != payload.expected_version:
        raise HTTPException(status_code=409, detail={
            "current_version": case.version, "expected_version": payload.expected_version,
        })
    links = check.requirements is not None
    before, version_before = await _facts(db, case, links=links), case.version
    if check.requirements is not None:
        await file_columns.set_requirements(db, case, check.requirements, actor)
    if payload.model_fields_set - {"expected_version", "change_summary"}:
        case = await cases.update_managed_test_case(db, case_id, payload, actor, change_type="imported")
    if case.project_id != run.project_id:                  # moved between the read and the lock
        raise HTTPException(status_code=404, detail=IMPORT_ROW_ID)
    await _set_status(db, case, check, actor, run.file_name, new=False)
    case.dup_fingerprint = compute_dup_fingerprint(case)
    await db.flush()
    after = await _facts(db, case, links=links)
    return Written(case_id, version_before, case.version,
                   {name: [before[name], after[name]] for name in before if before[name] != after[name]})


async def _set_status(db: Any, case: Any, check: RowCheck, actor: Any, file_name: str, *, new: bool) -> None:
    """The status the row gives its case (``apply_status``), last: it is a change of its own, with its own version."""
    from app.core.test_library_vocab import IMPORT_STATUS_REASON
    from app.services.test_case_lifecycle_service import import_status

    if check.new_status is not None:
        await import_status(db, case, check.new_status, actor, announce=not new,
                            reason=IMPORT_STATUS_REASON.format(file=file_name, row=check.row))


async def _apply_updates(db: Any, run: Run, updates: Sequence[tuple[RowCheck, Any, Any]], actor: Any,
                         by_row: dict[int, dict]) -> dict[int, Written]:
    """Each update through the editor's own path, in its own SAVEPOINT: a new version and an audit
    row per case. A case edited since the dry run is a ``conflict``, never overwritten."""
    from app.core.test_library_vocab import IMPORT_SAVE_FAILED

    written: dict[int, Written] = {}
    for check, case_id, payload in updates:
        result = by_row[check.row]
        try:
            async with db.begin_nested():
                edited = await _edited(db, run, case_id, payload, check, actor)
        except HTTPException as exc:
            detail = exc.detail
            result.update(changed_fields=[], changes=None, new_status=None)
            if exc.status_code == 409 and isinstance(detail, dict) and "current_version" in detail:
                name = (await file_columns.last_changed_by(db, [case_id])).get(case_id)
                result.update(outcome="conflict", reasons=[
                    _conflict(detail["expected_version"], detail["current_version"], name)])
            else:
                result.update(outcome="invalid", reasons=[IMPORT_SAVE_FAILED.format(detail=_validation_detail(exc))])
            continue
        except Exception as exc:  # noqa: BLE001 -- the row is reported, the others go on
            logger.warning("test_case_import_row_failed", row=check.row, error_type=type(exc).__name__)
            result.update(outcome="invalid", changed_fields=[], changes=None, new_status=None,
                          reasons=[IMPORT_SAVE_FAILED.format(detail=_validation_detail(exc))])
            continue
        written[check.row] = edited
        result.update(outcome="updated")
    return written


def _placed(payload: Any, places: dict[int, Any], check: RowCheck) -> Any:
    """The payload with the row's folder, when the row says one."""
    return payload.model_copy(update={"folder_id": places[check.row]}) if check.row in places else payload


@activity_summarised_elsewhere
async def apply_rows(db: Any, run: Run, judged: Judged, actor: Any) -> dict[int, Written]:
    """Write a judged batch: each row in its own SAVEPOINT (a failure leaves the others) and its outcome in its
    result. Answers what was written, by row. The import's one row in the feed is :func:`announce`'s."""
    from app.core.test_library_vocab import IMPORT_SAVE_FAILED
    from app.services.test_management_audit_service import audit_event
    from app.services.test_management_service import create_managed_test_case

    by_row = {r["row"]: r for r in judged.results}
    places = await _in_folders(db, run.project_id, actor, [entry[0] for entry in (*judged.updates, *judged.creates)])
    updates = [(check, case_id, _placed(payload, places, check)) for check, case_id, payload in judged.updates]
    written = await _apply_updates(db, run, updates, actor, by_row)
    for check, payload, fp in judged.creates:
        result = by_row[check.row]
        try:
            async with db.begin_nested():
                case = await create_managed_test_case(db, _placed(payload, places, check), actor)
                case.dup_fingerprint = fp
                if check.requirements:
                    await file_columns.set_requirements(db, case, check.requirements, actor)
                await _set_status(db, case, check, actor, run.file_name, new=True)
                if check.status is not None and check.new_status is None:
                    await audit_event(
                        db, "test_case", case.id, run.project_id, "imported", actor,
                        details=f"Imported from {run.file_name} (row {check.row}): its Status "
                                f"'{check.status}' was not applied",
                    )
                await db.flush()
        except Exception as exc:  # noqa: BLE001 -- the row is reported, the others go on
            logger.warning("test_case_import_row_failed", row=check.row, error_type=type(exc).__name__)
            result.update(outcome="invalid", new_status=None,
                          reasons=[IMPORT_SAVE_FAILED.format(detail=_validation_detail(exc))])
            continue
        written[check.row] = Written(case.id, None, case.version)
        result.update(outcome="created", case_id=case.id)
    run.own.update({done.case_id: row for row, done in written.items()})
    return written


async def announce(db: Any, *, project_id: Any, actor: Any, file_name: str, import_id: Any, counts: dict[str, int],
                   updating: bool) -> None:
    """ONE row in the feed and one webhook for an import that changed a case (``counts``: rows by outcome)."""
    from app.services import test_management_webhooks as webhooks
    from app.services.activity.service import ActorRef, record as record_activity

    created, updated, duplicate, invalid = (
        int(counts.get(outcome, 0)) for outcome in ("created", "updated", "duplicate", "invalid")
    )
    await record_activity(
        db,
        project_id=project_id,
        event_type="test_case.imported",
        actor=ActorRef.from_user(actor),
        entity_id=project_id,
        entity_type="test_library",
        entity_label=file_name[:200],
        context=({"count": created, "duplicate": duplicate, "invalid": invalid} if not updating else
                 {"count": created + updated, "created": created, "updated": updated,
                  "duplicate": duplicate, "invalid": invalid}),
    )
    await webhooks.cases_imported(db, project_id, {
        "created": created, "updated": updated, "duplicate": duplicate, "invalid": invalid,
    }, import_id=import_id)


def outcome_counts(results: Sequence[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for result in results:
        counts[result["outcome"]] = counts.get(result["outcome"], 0) + 1
    return counts


def _summary(judged: Judged, *, dry_run: bool, mode: str) -> dict[str, int]:
    counts = outcome_counts(judged.results)
    summary = {"rows": len(judged.results), "create": counts.get("create", 0) if dry_run else len(judged.creates),
               "duplicate": counts.get("duplicate", 0), "invalid": counts.get("invalid", 0),
               "created": counts.get("created", 0)}
    if mode == "upsert":
        summary.update(update=counts.get("update", 0) if dry_run else len(judged.updates),
                       unchanged=counts.get("unchanged", 0), conflict=counts.get("conflict", 0),
                       updated=counts.get("updated", 0))
    return summary


def _response(run: Run, dry_run: bool, parsed: ParsedImport, judged: Judged) -> dict:
    return {
        "project_id": run.project_id,
        "dry_run": dry_run,
        "file_name": run.file_name,
        "format": parsed.format,
        "mode": run.options.mode,
        "apply_status": run.options.apply_status,
        "headers": parsed.headers(),
        "summary": _summary(judged, dry_run=dry_run, mode=run.options.mode),
        "rows": judged.results,
        "new_folders": list(judged.new_folders),
        "mapping_report": parsed.mapping_report(),
    }
