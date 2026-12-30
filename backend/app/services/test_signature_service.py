"""Electronic signatures on test management decisions (TM-4 A5).

With ``projects.require_electronic_signatures`` on, a person who approves or
rejects a test case, approves a strategy, creates a baseline or closes a test
plan run proves again who they are and says what the signature means. With it
off nothing asks for one; a request that carries a signature is still checked
and recorded.

The order of a signed request:

1. ``check_signer`` proves the person, under the account's row lock and with
   the sign-in lockout. The router commits it at once: a wrong attempt stays
   counted and a used code stays used whatever happens next.
2. The service that makes the change calls ``require_signature`` before it and
   ``sign`` after it, in one transaction with the change.

What is signed is read back from the database by ``content_digest``, the same
function that later says whether the content still matches. A signature row is
never updated; it is one of the sealed audit tables
(``app/services/audit_seal.py``).
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import func, literal, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import verify_password
from app.models.postgres import (
    Project,
    TestBaseline,
    TestBaselineItem,
    TestCaseVersion,
    TestPlanRun,
    TestPlanRunItem,
    TestPlanRunResult,
    TestPlanRunStepResult,
    TestSignature,
    TestStrategyVersion,
    User,
)
from app.services import mfa_service
from app.services import test_signature_vocab as vocab
from app.services.mcp_write_approval_service import ApprovalRefused, require_fresh_factor
from app.services.test_case_parameters import mask_parameters
from app.services.test_management_audit_service import audit_event

_DIGEST_VERSION = "testlookup-signature-v1"

#: The version's text and status. Who saved it, its label and its fingerprint
#: are not part of what a person reads and signs.
CASE_FIELDS: tuple[str, ...] = (
    "test_case_id", "version", "title", "description", "objective", "preconditions", "steps", "expected_result",
    "test_data", "test_type", "priority", "severity", "feature_area", "suite_name", "tags",
    "estimated_duration_minutes", "is_automated", "automation_status", "test_fingerprint",
    "status", "requirement_links",
)
STRATEGY_FIELDS: tuple[str, ...] = (
    "strategy_id", "version", "name", "version_label", "status", "objective", "scope", "out_of_scope",
    "test_approach", "risk_assessment", "test_types", "entry_criteria", "exit_criteria", "environments",
    "automation_approach", "defect_management",
)
BASELINE_FIELDS: tuple[str, ...] = (
    "id", "name", "description", "release_name", "source_kind", "source_label", "source_plan_version", "item_count",
)
RUN_FIELDS: tuple[str, ...] = ("id", "plan_id", "number", "name", "release_name", "build", "environment_name")


@dataclass(frozen=True, slots=True)
class Signing:
    """A person who has just proved who they are, and what their signature means.

    Made by :func:`check_signer` only.
    """

    signer_id: uuid.UUID
    meaning: str
    method: str


# ── the setting ──────────────────────────────────────────────────────────────


async def signatures_required(db: AsyncSession, project_id: Any) -> bool:
    """Whether the project asks for a signature. ``is True``: a session double's answer is not a setting."""
    if project_id is None:
        return False
    value = (
        await db.execute(select(Project.require_electronic_signatures).where(Project.id == project_id))
    ).scalar_one_or_none()
    return value is True


async def require_signature(db: AsyncSession, project_id: Any, signing: Optional[Signing], actor: Any) -> None:
    """403 when the project requires a signature and the change has none, or it is somebody else's."""
    if signing is not None:
        if signing.signer_id != actor.id:
            raise HTTPException(status_code=403, detail=vocab.PERSON_ONLY)
        return
    if await signatures_required(db, project_id):
        raise HTTPException(status_code=403, detail={"code": vocab.REQUIRED_CODE, "message": vocab.REQUIRED})


# ── who is signing ───────────────────────────────────────────────────────────


def _locked(user: User) -> Optional[HTTPException]:
    until = mfa_service.locked_until(user)
    if until is None:
        return None
    seconds = max(1, int((until - datetime.now(timezone.utc)).total_seconds()))
    return HTTPException(
        status_code=429, detail=vocab.LOCKED.format(minutes=max(1, seconds // 60)),
        headers={"Retry-After": str(seconds)},
    )


async def check_signer(
    db: AsyncSession, user: User, *, meaning: str, method: str, proof: str, ip_address: Optional[str] = None,
) -> Signing:
    """Prove that the signed-in person is at the keyboard. The caller commits, also when this refuses.

    A wrong answer is 400, not 401: the web app reads 401 as an expired
    session and would sign the person out. It counts toward the same lockout
    as a failed sign-in.
    """
    if not mfa_service.mfa_gate_applies(user):
        raise HTTPException(status_code=403, detail=vocab.PERSON_ONLY)
    if method == vocab.AUTHENTICATOR:
        await _check_code(db, user, proof, ip_address)
    else:
        await _check_sign_in(db, user, proof, ip_address)
    return Signing(signer_id=user.id, meaning=meaning, method=method)


async def _check_code(db: AsyncSession, user: User, proof: str, ip_address: Optional[str]) -> None:
    try:
        await require_fresh_factor(
            db, user, code=proof, recovery_code=None, ip_address=ip_address, reason=vocab.ATTEMPT_REASON,
        )
    except ApprovalRefused:
        if locked := _locked(user):
            raise locked from None
        if not user.mfa_enabled:
            raise HTTPException(status_code=409, detail=vocab.NO_AUTHENTICATOR) from None
        if not (await mfa_service.load_totp_secret(db, user)).usable:
            raise HTTPException(status_code=503, detail=vocab.AUTHENTICATOR_UNAVAILABLE) from None
        raise HTTPException(status_code=400, detail=vocab.WRONG_CODE) from None


async def _check_sign_in(db: AsyncSession, user: User, proof: str, ip_address: Optional[str]) -> None:
    await db.execute(select(User.id).where(User.id == user.id).with_for_update())
    await db.refresh(user)
    if locked := _locked(user):
        raise locked
    # Nothing is counted: there is nothing to guess.
    if not user.has_local_password:
        raise HTTPException(status_code=409, detail=vocab.NO_LOCAL_SIGN_IN)
    if verify_password(proof, user.hashed_password):
        # An account with a second factor keeps its count: knowing the password
        # must not give someone more guesses at the code.
        if not user.mfa_enabled:
            user.failed_login_attempts = 0
        return
    await mfa_service.register_failed_attempt(
        db, user, await mfa_service.load_policy(db), reason=vocab.ATTEMPT_REASON, ip_address=ip_address,
    )
    raise _locked(user) or HTTPException(status_code=400, detail=vocab.WRONG_SIGN_IN)


# ── what is signed ───────────────────────────────────────────────────────────


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        moment = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")
    if hasattr(value, "value") and not isinstance(value, (str, int, float, bool)):
        return value.value
    return str(value)


def digest_of(entity_type: str, facts: dict[str, Any]) -> str:
    """SHA-256 (hex) of the facts as canonical JSON."""
    document = json.dumps(facts, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=_plain)
    return hashlib.sha256(f"{_DIGEST_VERSION}\n{entity_type}\n{document}".encode("utf-8")).hexdigest()


def _fields(row: Any, names: Iterable[str]) -> dict[str, Any]:
    return {name: getattr(row, name) for name in names}


def case_facts(version: Any) -> dict[str, Any]:
    """A saved version as it is signed. A masked parameter counts by its name only: a digest
    over a short secret value could be tried against guesses.

    The custom fields, the files and the external ref count only where the version
    has some: what was signed before they existed (0312, 0313, 0316) keeps the
    digest it was signed with."""
    facts = {**_fields(version, CASE_FIELDS), "parameters": mask_parameters(version.parameters)}
    later = ("custom_fields", "file_ids", "external_ref")
    return {**facts, **{name: value for name in later if (value := getattr(version, name))}}


async def _case(db: AsyncSession, case_id: uuid.UUID, number: Optional[int]) -> Optional[dict[str, Any]]:
    row = await _fresh(db, TestCaseVersion, TestCaseVersion.test_case_id == case_id, TestCaseVersion.version == number)
    return None if row is None else case_facts(row)


async def _strategy(db: AsyncSession, strategy_id: uuid.UUID, number: Optional[int]) -> Optional[dict[str, Any]]:
    saved = TestStrategyVersion
    row = await _fresh(db, saved, saved.strategy_id == strategy_id, saved.version == number)
    return None if row is None else _fields(row, STRATEGY_FIELDS)


async def _baseline(db: AsyncSession, baseline_id: uuid.UUID, _number: Optional[int]) -> Optional[dict[str, Any]]:
    baseline = await _fresh(db, TestBaseline, TestBaseline.id == baseline_id)
    if baseline is None:
        return None
    item = TestBaselineItem
    rows = await db.execute(select(item.test_case_id, item.case_version).where(item.baseline_id == baseline_id))
    # From the items, not from the digest the baseline keeps: a changed item must show.
    return {**_fields(baseline, BASELINE_FIELDS), "cases": sorted(f"{row[0]}:{row[1]}" for row in rows)}


async def _plan_run(db: AsyncSession, run_id: uuid.UUID, _number: Optional[int]) -> Optional[dict[str, Any]]:
    """The run's own facts and every result recorded in it, with the steps. Who a case is assigned to, the files
    on a result and the defects linked to it can change after the run is closed, so they are not in it."""
    run = await _fresh(db, TestPlanRun, TestPlanRun.id == run_id)
    if run is None:
        return None
    item, result, step = TestPlanRunItem, TestPlanRunResult, TestPlanRunStepResult
    items = await db.execute(select(item.id, item.test_case_id, item.case_version).where(item.run_id == run_id))
    cases: dict[uuid.UUID, dict[str, Any]] = {
        row[0]: {"case": f"{row[1]}:{row[2]}", "results": []} for row in items
    }
    results: dict[uuid.UUID, dict[str, Any]] = {}
    for row in await db.execute(
        select(
            result.id, result.run_item_id, result.number, result.status, result.notes, result.duration_minutes,
            result.case_version, result.recorded_at,
        ).join(item, item.id == result.run_item_id).where(item.run_id == run_id)
        .order_by(result.run_item_id, result.number)
    ):
        results[row.id] = {
            "number": row.number, "status": row.status, "notes": row.notes, "minutes": row.duration_minutes,
            "version": row.case_version, "at": row.recorded_at, "steps": [],
        }
        cases[row.run_item_id]["results"].append(results[row.id])
    steps = await db.execute(
        select(step.result_id, step.step_number, step.status, step.note)
        .join(result, result.id == step.result_id).join(item, item.id == result.run_item_id)
        .where(item.run_id == run_id).order_by(step.result_id, step.step_number)
    )
    for result_id, number, status, note in steps:
        results[result_id]["steps"].append([number, status, note])
    return {**_fields(run, RUN_FIELDS), "cases": sorted(cases.values(), key=lambda one: one["case"])}


async def _fresh(db: AsyncSession, model: Any, *conditions: Any) -> Any:
    """The row as the database holds it now, not as this session read or wrote it."""
    return (
        await db.execute(select(model).where(*conditions).execution_options(populate_existing=True))
    ).scalar_one_or_none()


_READERS = {vocab.CASE: _case, vocab.STRATEGY: _strategy, vocab.BASELINE: _baseline, vocab.PLAN_RUN: _plan_run}


async def content_digest(
    db: AsyncSession, entity_type: str, entity_id: uuid.UUID, version: Optional[int] = None,
) -> Optional[str]:
    """The digest of what is stored now, or None when it is not there any more."""
    facts = await _READERS[entity_type](db, entity_id, version)
    return None if facts is None else digest_of(entity_type, facts)


# ── signing ──────────────────────────────────────────────────────────────────


async def sign(
    db: AsyncSession, signing: Optional[Signing], actor: User, *, project_id: uuid.UUID, entity_type: str,
    entity_id: uuid.UUID, label: str, action: str, version: Optional[int] = None,
) -> Optional[TestSignature]:
    """Record the signature on a change this transaction has just made. Nothing without a ``signing``."""
    if signing is None:
        return None
    await db.flush()
    digest = await content_digest(db, entity_type, entity_id, version)
    if digest is None:
        raise RuntimeError(f"nothing to sign: {entity_type} {entity_id} version {version} is not stored")
    row = TestSignature(
        id=uuid.uuid4(), project_id=project_id, entity_type=entity_type, entity_id=entity_id,
        entity_label=label[:500], entity_version=version, action=action, meaning=signing.meaning,
        method=signing.method, content_digest=digest, signer_id=actor.id,
        signer_name=(actor.full_name or actor.username)[:200],
    )
    db.add(row)
    signed = {"signature_id": str(row.id), "action": action, "meaning": signing.meaning, "method": signing.method,
              "version": version, "content_digest": digest}
    await audit_event(
        db, entity_type, entity_id, project_id, "signed", actor,
        new_values={key: value for key, value in signed.items() if value is not None},
        details=f"\"{label[:200]}\" signed as {signing.meaning}",
    )
    await db.flush()
    return row


# ── reading ──────────────────────────────────────────────────────────────────


async def signature_rows(
    db: AsyncSession, entity_type: str, entity_ids: Sequence[uuid.UUID], *, limit: int = vocab.LIST_LIMIT,
) -> list[TestSignature]:
    """The signatures on these items, newest first."""
    if not entity_ids:
        return []
    return list((
        await db.execute(
            select(TestSignature)
            .where(TestSignature.entity_type == entity_type, TestSignature.entity_id.in_(list(entity_ids)))
            .order_by(TestSignature.created_at.desc(), TestSignature.id.desc())
            .limit(limit)
        )
    ).scalars().all())


async def signatures_of(
    db: AsyncSession, entity_type: str, entity_id: uuid.UUID, *, limit: int = vocab.LIST_LIMIT,
) -> list[dict[str, Any]]:
    """The signatures on one item, newest first, each with whether what was signed is still what is stored.

    ``content_matches`` is None where that cannot be said: an older signature
    of a run that was opened again covers results that have changed since for a
    recorded reason, and so does the last one while the run is open.
    """
    rows = await signature_rows(db, entity_type, [entity_id], limit=limit)
    stored: dict[Optional[int], Optional[str]] = {}
    reopened = entity_type == vocab.PLAN_RUN and rows and await db.scalar(
        select(TestPlanRun.state).where(TestPlanRun.id == entity_id)
    ) != "closed"
    out: list[dict[str, Any]] = []
    for position, row in enumerate(rows):
        matches: Optional[bool] = None
        if entity_type != vocab.PLAN_RUN or (position == 0 and not reopened):
            if row.entity_version not in stored:
                stored[row.entity_version] = await content_digest(db, entity_type, entity_id, row.entity_version)
            matches = stored[row.entity_version] == row.content_digest
        out.append({**facts_of(row), "content_matches": matches})
    return out


def facts_of(row: TestSignature) -> dict[str, Any]:
    """One signature as the API and the exports write it."""
    return {
        "id": row.id, "entity_type": row.entity_type, "entity_id": row.entity_id, "entity_label": row.entity_label,
        "entity_version": row.entity_version, "action": row.action, "meaning": row.meaning, "method": row.method,
        "content_digest": row.content_digest, "signer_id": row.signer_id, "signer_name": row.signer_name,
        "signed_at": row.created_at,
    }


def sentence(row: TestSignature) -> str:
    """One signature as a document prints it."""
    version = f" of version {row.entity_version}" if row.entity_version is not None else ""
    signed_at = _plain(row.created_at)[:19].replace("T", " ")
    return (
        f"{vocab.ACTION_LABELS[row.action]}{version} signed by {row.signer_name} as {row.meaning} on "
        f"{signed_at} UTC, with {vocab.METHOD_LABELS[row.method]}. "
        f"SHA-256 of the signed content: {row.content_digest}"
    )


def sentence_in_sql() -> Any:
    """The signatures on a saved case version as one text, oldest first, for the version-history export.

    A subquery of a statement that selects from ``test_case_versions``: that export reads its rows in one
    statement, also as a background job.
    """
    row, saved = TestSignature, TestCaseVersion
    signed_at = func.to_char(func.timezone("UTC", row.created_at), "YYYY-MM-DD HH24:MI:SS")
    text = row.signer_name + ", " + row.meaning + ", " + signed_at + " UTC, SHA-256 " + row.content_digest
    return (
        select(func.string_agg(text, aggregate_order_by(literal("; "), row.created_at, row.id)))
        .where(
            row.entity_type == vocab.CASE, row.entity_id == saved.test_case_id, row.entity_version == saved.version,
        )
        .correlate(saved)
        .scalar_subquery()
    )
