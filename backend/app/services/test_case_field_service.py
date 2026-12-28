"""Custom fields: a project's definitions, and the values its test cases have (TM-6 L3).

Values live with the case and with each saved version (``custom_fields``, by
the field's key), so a change of one is an edit like any other: a new version,
an audit row, a line in the history.

A write that names values holds the definitions it names (``FOR SHARE``) until
it is saved, and a removal holds the one it removes. So a field is never
deleted under a case that is being saved with a value of it: whichever comes
second sees the other.

A required field needs a value when a person or an API client creates a case,
or imports one, and cannot be emptied afterwards. A case from before the field
was required, a generated draft, a clone and a restored version are not refused
for having none.

Stages only; the route commits.
"""
from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional, Sequence, cast

from fastapi import HTTPException
from sqlalchemy import Numeric, and_, case, exists, false, func, or_, select, text, type_coerce, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    ManagedTestCase,
    Project,
    ProjectMember,
    TestCaseFieldDefinition,
    TestCaseTemplate,
    TestCaseVersion,
    User,
    UserRole,
)
from app.services import test_case_field_vocab as vocab
from app.services.sql_utils import like_contains
from app.services.test_case_field_vocab import Field, FieldError, FieldTest
from app.services.test_management_audit_service import audit_event

_D = TestCaseFieldDefinition
_C = ManagedTestCase
_ENTITY = vocab.ENTITY


async def fields_enabled(db: AsyncSession, *, project_id: Optional[uuid.UUID], user: Any) -> bool:
    """The ``test_case_custom_fields`` flag for this project (``None``: every project) and caller, read on ``db``."""
    from app.services import feature_flags  # noqa: PLC0415

    return bool(await feature_flags.is_enabled(vocab.FLAG, db=db, project_id=project_id, user=user))


async def require_fields(db: AsyncSession, project_id: uuid.UUID, user: Any) -> None:
    if not await fields_enabled(db, project_id=project_id, user=user):
        raise HTTPException(status_code=404, detail=vocab.OFF)


def refused(exc: FieldError) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


# ── the definitions ──────────────────────────────────────────────────────────


async def lock_project(db: AsyncSession, project_id: uuid.UUID) -> None:
    """Hold the project's row against another change of its settings; a new case can still refer to it."""
    await db.execute(select(Project.id).where(Project.id == project_id).with_for_update(key_share=True))


def field_of(row: TestCaseFieldDefinition) -> Field:
    return Field(
        key=row.key, name=row.name, type=row.type, options=tuple(row.options or ()), required=bool(row.required),
        archived=row.archived_at is not None,
    )


async def definitions(db: AsyncSession, project_id: uuid.UUID, *, lock: bool = False) -> list[TestCaseFieldDefinition]:
    """Every field of the project, removed ones included, in the order the forms show them.

    ``lock``: two changes to one project's fields wait for each other. The
    project's row comes first, for the project that has none yet, then the
    fields in the order of their ids.
    """
    statement = select(_D).where(_D.project_id == project_id)
    if lock:
        await lock_project(db, project_id)
        statement = statement.order_by(_D.id).with_for_update().execution_options(populate_existing=True)
    rows = (await db.execute(statement)).scalars().all()
    return sorted(rows, key=lambda row: (row.position, row.created_at, str(row.id)))


async def project_fields(db: AsyncSession, project_id: uuid.UUID) -> list[Field]:
    """The definitions as the rules read them, removed ones included."""
    return [field_of(row) for row in await definitions(db, project_id)]


async def active_fields(db: AsyncSession, project_id: Optional[uuid.UUID], user: Any) -> list[Field]:
    """The fields in use; none when the project has them off, and none for "every project"."""
    if project_id is None or not await fields_enabled(db, project_id=project_id, user=user):
        return []
    return [field for field in await project_fields(db, project_id) if not field.archived]


def facts(row: TestCaseFieldDefinition, *, cases: Optional[int] = None) -> dict[str, Any]:
    return {
        "id": row.id, "project_id": row.project_id, "key": row.key, "name": row.name, "type": row.type,
        "options": list(row.options or []), "required": bool(row.required), "help_text": row.help_text,
        "position": row.position, "removed": row.archived_at is not None, "cases": cases,
    }


async def case_counts(db: AsyncSession, project_id: uuid.UUID) -> dict[str, int]:
    """Field key -> how many of the project's cases have a value of it."""
    rows = await db.execute(
        text(
            "SELECT k.key, count(*) FROM managed_test_cases c, jsonb_object_keys(c.custom_fields) AS k(key) "
            "WHERE c.project_id = :project_id AND jsonb_typeof(c.custom_fields) = 'object' GROUP BY k.key"
        ),
        {"project_id": project_id},
    )
    return {key: int(count) for key, count in rows.all()}


async def listed(db: AsyncSession, project_id: uuid.UUID, *, usage: bool = False) -> dict[str, Any]:
    counts = await case_counts(db, project_id) if usage else None
    return {
        "project_id": project_id,
        "items": [
            facts(row, cases=counts.get(row.key, 0) if counts is not None else None)
            for row in await definitions(db, project_id)
        ],
        "max_fields": vocab.MAX_FIELDS,
    }


def _taken(rows: Iterable[TestCaseFieldDefinition], name: str, besides: Optional[TestCaseFieldDefinition] = None) -> None:
    for row in rows:
        if row is not besides and row.name_key == vocab.name_key(name):
            sentence = vocab.TAKEN_REMOVED if row.archived_at is not None else vocab.TAKEN
            raise HTTPException(status_code=409, detail=sentence.format(name=row.name))


def _room(rows: Sequence[TestCaseFieldDefinition], *, adding: bool) -> None:
    if sum(1 for row in rows if row.archived_at is None) >= vocab.MAX_FIELDS:
        raise HTTPException(status_code=422, detail=vocab.TOO_MANY)
    if adding and len(rows) >= vocab.MAX_FIELDS_EVER:
        raise HTTPException(status_code=422, detail=vocab.TOO_MANY_EVER)


async def _flushed(db: AsyncSession, name: str) -> None:
    """Send the staged change; a name that a concurrent request took first is the same 409."""
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(status_code=409, detail=vocab.TAKEN.format(name=name)) from None


def _audited(row: TestCaseFieldDefinition) -> dict[str, Any]:
    return {
        "name": row.name, "type": row.type, "options": row.options, "required": bool(row.required),
        "help_text": row.help_text,
    }


async def create(db: AsyncSession, project_id: uuid.UUID, actor: User, *, name: str, type_: str,
                 options: Optional[Sequence[str]], required: bool, help_text: Optional[str]) -> TestCaseFieldDefinition:
    """Add a field after the others. 409 when the name is taken, by a removed field too."""
    if type_ not in vocab.TYPES:
        raise HTTPException(status_code=422, detail=vocab.TYPE_INVALID)
    try:
        name = vocab.clean_name(name)
        kept_options = vocab.clean_options(type_, options)
        kept_help = vocab.clean_help(help_text)
    except FieldError as exc:
        raise refused(exc) from None
    rows = await definitions(db, project_id, lock=True)
    _taken(rows, name)
    _room(rows, adding=True)
    row = TestCaseFieldDefinition(
        id=uuid.uuid4(), project_id=project_id, key=vocab.make_key(name, (other.key for other in rows)), name=name,
        name_key=vocab.name_key(name), type=type_, options=kept_options, required=required, help_text=kept_help,
        position=max((other.position for other in rows), default=-1) + 1, created_by_id=actor.id,
    )
    db.add(row)
    await _flushed(db, name)
    await audit_event(db, _ENTITY, row.id, project_id, "created", actor, new_values=_audited(row))
    return row


async def _locked(db: AsyncSession, row: TestCaseFieldDefinition) -> tuple[list[TestCaseFieldDefinition], Any]:
    rows = await definitions(db, row.project_id, lock=True)
    current = next((other for other in rows if other.id == row.id), None)
    if current is None:
        raise HTTPException(status_code=404, detail=vocab.NOT_FOUND)
    return rows, current


async def change(db: AsyncSession, row: TestCaseFieldDefinition, sent: dict[str, Any], actor: User) -> TestCaseFieldDefinition:
    """Rename a field, change its options, its help text or whether it is required, or bring a removed one back.

    No case changes: a value whose option is gone stays until somebody edits it.
    """
    rows, current = await _locked(db, row)
    if sent.get("type") is not None and sent["type"] != current.type:
        raise HTTPException(status_code=422, detail=vocab.TYPE_FIXED)
    back = sent.get("removed") is False and current.archived_at is not None
    if current.archived_at is not None and not back:
        raise HTTPException(status_code=409, detail=vocab.REMOVED.format(name=current.name))
    before = _audited(current)
    try:
        if sent.get("name") is not None:
            name = vocab.clean_name(sent["name"])
            _taken(rows, name, besides=current)
            current.name, current.name_key = name, vocab.name_key(name)
        if sent.get("options") is not None:
            current.options = vocab.clean_options(current.type, sent["options"])
        if "help_text" in sent:
            current.help_text = vocab.clean_help(sent["help_text"])
    except FieldError as exc:
        raise refused(exc) from None
    if sent.get("required") is not None:
        current.required = bool(sent["required"])
    if back:
        _room(rows, adding=False)
        current.archived_at = None
        current.position = max(other.position for other in rows) + 1
    after = _audited(current)
    if after == before and not back:
        return cast(TestCaseFieldDefinition, current)
    await _flushed(db, current.name)
    changed = {key for key in after if after[key] != before[key]}
    await audit_event(
        db, _ENTITY, current.id, current.project_id, "restored" if back else "updated", actor,
        old_values={"name": before["name"], **{key: before[key] for key in changed}},
        new_values={"name": after["name"], **{key: after[key] for key in changed}},
    )
    return cast(TestCaseFieldDefinition, current)


async def _in_history(db: AsyncSession, project_id: uuid.UUID, key: str) -> bool:
    """Whether a case or a saved version of the project holds a value of the field."""
    in_versions = (
        exists()
        .where(TestCaseVersion.test_case_id == _C.id, _C.project_id == project_id)
        .where(type_coerce(TestCaseVersion.custom_fields, JSONB).has_key(key))
    )
    in_cases = exists().where(_C.project_id == project_id, type_coerce(_C.custom_fields, JSONB).has_key(key))
    return bool((await db.execute(select(or_(in_cases, in_versions)))).scalar())


async def remove(db: AsyncSession, row: TestCaseFieldDefinition, actor: User) -> dict[str, Any]:
    """Take a field out of the forms, the filters and the exports.

    One that no case ever had a value of is deleted. Any other is kept as
    removed: its values stay with the cases and their history, and it can be
    brought back. The templates lose their value of it either way.
    """
    _rows, current = await _locked(db, row)
    if current.archived_at is not None:
        return {"deleted": False, "cases": (await case_counts(db, current.project_id)).get(current.key, 0)}
    kept = await _in_history(db, current.project_id, current.key)
    cases = (await case_counts(db, current.project_id)).get(current.key, 0) if kept else 0
    template_values = type_coerce(TestCaseTemplate.custom_fields, JSONB)
    await db.execute(
        update(TestCaseTemplate)
        .where(TestCaseTemplate.project_id == current.project_id, template_values.has_key(current.key))
        .values(
            custom_fields=func.nullif(template_values.op("-")(current.key), text("'{}'::jsonb")),
            updated_at=TestCaseTemplate.updated_at,
        )
        .execution_options(synchronize_session=False)
    )
    if kept:
        current.archived_at = datetime.now(timezone.utc)
    else:
        await db.delete(current)
    await audit_event(
        db, _ENTITY, current.id, current.project_id, "removed" if kept else "deleted", actor,
        old_values=_audited(current),
        details=f"{cases} test case{'' if cases == 1 else 's'} keep a value" if kept else None,
    )
    await db.flush()
    return {"deleted": not kept, "cases": cases}


async def reorder(db: AsyncSession, project_id: uuid.UUID, ids: Sequence[uuid.UUID], actor: User) -> None:
    """The order the forms show the fields in: every field in use, once."""
    rows = await definitions(db, project_id, lock=True)
    active = {row.id: row for row in rows if row.archived_at is None}
    if len(ids) != len(set(ids)) or set(ids) != set(active):
        raise HTTPException(status_code=422, detail=vocab.ORDER_INVALID)
    was = [row.name for row in rows if row.archived_at is None]
    for position, field_id in enumerate(ids):
        active[field_id].position = position
    names = [active[field_id].name for field_id in ids]
    if names == was:
        return
    await db.flush()
    await audit_event(
        db, _ENTITY, project_id, project_id, "reordered", actor,
        old_values={"order": was}, new_values={"order": names},
    )


# ── the values of a case ─────────────────────────────────────────────────────


async def assignable_people(db: AsyncSession, project_id: uuid.UUID, ids: Iterable[str]) -> set[str]:
    """Those of these ids that a ``user`` field may name: an active member of the project, or an administrator."""
    wanted = {uuid.UUID(one) for one in ids}
    if not wanted:
        return set()
    member = and_(ProjectMember.user_id == User.id, ProjectMember.project_id == project_id)
    rows = await db.execute(
        select(User.id).outerjoin(ProjectMember, member).where(
            User.id.in_(wanted), User.is_active.is_(True),
            or_(ProjectMember.id.is_not(None), User.role == UserRole.ADMIN.value),
        )
    )
    return {str(one) for one in rows.scalars().all()}


async def usernames(db: AsyncSession, ids: Iterable[str]) -> dict[str, str]:
    """User id -> username, for the accounts there are."""
    wanted = {uuid.UUID(str(one)) for one in ids}
    if not wanted:
        return {}
    rows = await db.execute(select(User.id, User.username).where(User.id.in_(wanted)))
    return {str(row.id): row.username for row in rows.all()}


async def people_in_cases(db: AsyncSession, rows: Iterable[tuple[uuid.UUID, Any]]) -> dict[str, str]:
    """User id -> the name to show, for everybody the ``user`` fields of these (project id, values) name.

    Reads nothing when no row has a value. A person who has left has a name here too.
    """
    given = [(project_id, values) for project_id, values in rows if isinstance(values, dict) and values]
    if not given:
        return {}
    found = await db.execute(
        select(_D.project_id, _D.key).where(
            _D.project_id.in_({project_id for project_id, _ in given}), _D.type == vocab.USER,
        )
    )
    keys = {(row.project_id, row.key) for row in found.all()}
    ids = {uuid.UUID(str(value)) for project_id, values in given for key, value in values.items()
           if (project_id, key) in keys}
    if not ids:
        return {}
    people = await db.execute(select(User.id, User.full_name, User.username).where(User.id.in_(ids)))
    return {str(row.id): (row.full_name or "").strip() or row.username for row in people.all()}


def people_of(values: Any, names: Mapping[str, str]) -> Optional[dict[str, str]]:
    """Those of the names that one case's values are about; ``None`` for none."""
    if not isinstance(values, dict) or not names:
        return None
    return {value: names[value] for value in values.values() if isinstance(value, str) and value in names} or None


async def people_by_text(db: AsyncSession, project_id: uuid.UUID, written: Iterable[str]) -> dict[str, str]:
    """A username or an email address, lower case -> the id of the person of the project it names."""
    wanted = {one.strip().lower() for one in written if one.strip()}
    if not wanted:
        return {}
    rows = (
        await db.execute(
            select(User.id, User.username, User.email).where(
                or_(func.lower(User.username).in_(wanted), func.lower(User.email).in_(wanted))
            )
        )
    ).all()
    allowed = await assignable_people(db, project_id, (str(row.id) for row in rows))
    found: dict[str, str] = {}
    # A username wins over another person's address that reads the same.
    for row in sorted(rows, key=lambda one: str(one.id)):
        if str(row.id) in allowed:
            found.setdefault((row.email or "").lower(), str(row.id))
    for row in rows:
        if str(row.id) in allowed:
            found[row.username.lower()] = str(row.id)
    return found


async def held_fields(db: AsyncSession, project_id: uuid.UUID) -> dict[str, Field]:
    """The project's fields by key, kept from being changed or removed until this change is saved."""
    rows = await db.execute(select(_D).where(_D.project_id == project_id).order_by(_D.id).with_for_update(read=True)
                            .execution_options(populate_existing=True))
    return {row.key: field_of(row) for row in rows.scalars().all()}


async def _cleaned(db: AsyncSession, project_id: uuid.UUID, fields: Mapping[str, Field], sent: Mapping[str, Any],
                   stored: Mapping[str, Any]) -> dict[str, Any]:
    """The values of ``sent`` that are new for the case, as they are kept (``None``: emptied); 422 otherwise."""
    new: dict[str, Any] = {}
    for key, value in sent.items():
        if value == stored.get(key):
            continue
        field = fields.get(key)
        if field is None or field.archived:
            raise HTTPException(status_code=422, detail=vocab.UNKNOWN.format(key=str(key)[:vocab.KEY_MAX]))
        try:
            cleaned = vocab.clean_value(field, value, stored.get(key))
        except FieldError as exc:
            raise refused(exc) from None
        if cleaned != stored.get(key):
            new[key] = cleaned
    people = vocab.people_in((fields[key] for key in new), new)
    allowed = await assignable_people(db, project_id, people)
    for key, value in new.items():
        if fields[key].type == vocab.USER and value is not None and value not in allowed:
            raise HTTPException(status_code=422, detail=vocab.VALUE_USER.format(name=fields[key].name))
    return new


async def values_for_new(db: AsyncSession, project_id: uuid.UUID, sent: Optional[Mapping[str, Any]],
                         user: Any) -> Optional[dict[str, Any]]:
    """What a new case is saved with; 422 when a required field has no value, 404 for values while fields are off."""
    if not await fields_enabled(db, project_id=project_id, user=user):
        if sent:
            raise HTTPException(status_code=404, detail=vocab.OFF)
        return None
    fields = await held_fields(db, project_id)
    values = {key: value for key, value in (await _cleaned(db, project_id, fields, sent or {}, {})).items()
              if value is not None}
    missing = [field.name for field in fields.values()
               if field.required and not field.archived and field.key not in values]
    if missing:
        raise HTTPException(status_code=422, detail=vocab.required_sentence(sorted(missing, key=str.lower)))
    return values or None


async def edited_values(db: AsyncSession, project_id: uuid.UUID, stored: Optional[Mapping[str, Any]],
                        sent: Mapping[str, Any], user: Any) -> Optional[dict[str, Any]]:
    """The case's values after an edit: what ``sent`` leaves out stays, a null empties."""
    before = dict(stored or {})
    await require_fields(db, project_id, user)
    fields = await held_fields(db, project_id)
    new = await _cleaned(db, project_id, fields, sent, before)
    emptied = [fields[key].name for key, value in new.items() if value is None and fields[key].required]
    if emptied:
        raise HTTPException(status_code=422, detail=vocab.required_sentence(emptied))
    after = {key: value for key, value in {**before, **new}.items() if value is not None}
    return after or None


async def bulk_value(db: AsyncSession, project_id: uuid.UUID, key: Optional[str], value: Any,
                     user: Any) -> tuple[tuple[str, Any], str]:
    """The bulk edit's ``set_field``: ((key, the value as it is kept), what the change says); 422 / 404 as an edit."""
    await require_fields(db, project_id, user)
    fields = {field.key: field for field in await project_fields(db, project_id) if not field.archived}
    if key not in fields:
        raise HTTPException(status_code=422, detail=vocab.UNKNOWN.format(key=key or ""))
    field = fields[key]
    wanted = (await _cleaned(db, project_id, fields, {key: value}, {})).get(key)
    if wanted is None and field.required:
        raise HTTPException(status_code=422, detail=vocab.required_sentence([field.name]))
    names = await people_in_cases(db, [(project_id, {key: wanted})] if field.type == vocab.USER and wanted else [])
    shown = names.get(str(wanted), "someone") if field.type == vocab.USER and wanted else vocab.text_of(field, wanted, {})
    return (key, wanted), f"{field.name} → {shown[:200] or 'empty'}"


async def template_values(db: AsyncSession, project_id: uuid.UUID, fields: Mapping[str, Field],
                          stored: Optional[Mapping[str, Any]], sent: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """All the values of a template, as they are kept: judged like a case's, but none is required.

    ``fields``: the project's, from :func:`held_fields`.
    """
    before = dict(stored or {})
    new = await _cleaned(db, project_id, fields, sent, before)
    after = {key: new.get(key, before.get(key)) for key in sent}
    return {key: value for key, value in after.items() if value is not None} or None


# ── the list filter ──────────────────────────────────────────────────────────


async def parse_filters(db: AsyncSession, project_id: Optional[uuid.UUID], raw: object, user: Any) -> tuple[FieldTest, ...]:
    """The QUERY's ``custom_field`` values (``browser:Chrome``) as tests of the project's fields.

    422 without a project, for a field the project does not have, and for a
    value the field cannot be asked for; 404 while fields are off.
    """
    if not isinstance(raw, (list, tuple)):
        return ()
    written = list(dict.fromkeys(one.strip() for one in raw if isinstance(one, str) and one.strip()))
    if not written:
        return ()
    if project_id is None:
        raise HTTPException(status_code=422, detail=vocab.FILTER_NEEDS_PROJECT)
    if len(written) > vocab.FILTER_MAX:
        raise HTTPException(status_code=422, detail=vocab.FILTER_TOO_MANY)
    await require_fields(db, project_id, user)
    fields = {field.key: field for field in await project_fields(db, project_id) if not field.archived}
    tests: list[FieldTest] = []
    try:
        for one in written:
            key, value = vocab.split_filter(one)
            if key not in fields:
                raise FieldError(vocab.UNKNOWN.format(key=key[:vocab.KEY_MAX]))
            tests.append(vocab.parse_filter(fields[key], value))
    except FieldError as exc:
        raise refused(exc) from None
    if any(test.field.type == vocab.USER and test.value for test in tests):
        names = await people_in_cases(db, ((project_id, {test.field.key: test.value}) for test in tests if test.value))
        tests = [replace(test, shown=names.get(str(test.value), "")) for test in tests]
    return tuple(tests)


def _test_clause(test: FieldTest) -> Any:
    values = type_coerce(_C.custom_fields, JSONB)
    key = test.field.key
    if test.empty:
        return func.coalesce(values.has_key(key), false()).is_(False)
    if test.field.type == vocab.TEXT:
        return values[key].astext.ilike(like_contains(str(test.value)), escape="\\")
    if test.field.type == vocab.MULTI:
        return values[key].contains([test.value])
    if test.field.type in (vocab.SINGLE, vocab.USER):
        return values[key].astext == test.value
    kept: Any = values[key].astext
    if test.field.type == vocab.NUMBER:
        # Judged by its JSON type first: a cast of anything else would fail the whole list.
        kept = case((func.jsonb_typeof(values[key]) == "number", kept.cast(Numeric)))
    ends = []
    if test.low is not None:
        ends.append(kept >= test.low)
    if test.high is not None:
        ends.append(kept <= test.high)
    return and_(*ends)


def filter_clause(tests: Sequence[FieldTest]) -> Any:
    """Every field that is asked about has one of the values asked for."""
    by_field: dict[str, list[Any]] = {}
    for test in tests:
        by_field.setdefault(test.field.key, []).append(_test_clause(test))
    return and_(*(or_(*clauses) for clauses in by_field.values()))
