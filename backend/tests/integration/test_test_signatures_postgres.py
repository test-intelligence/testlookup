"""TM-4 A5 against real PostgreSQL: electronic signatures on test management decisions.

Through the real router, with the signed-in person loaded on the request's own session as in the product, a real
password hash and a real authenticator secret:

* nothing changes for a project without the setting; with it, an approval, a rejection, an approved strategy, a new
  baseline and a closed run are refused without a signature and saved together with one;
* a signature that is refused leaves the decision undone, and the attempt counted;
* a signature refuses content that changed after it was read, and a change made in the database afterwards shows.
"""
from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import timezone

import docx
import openpyxl
import pyotp
import pytest
from fastapi import Depends, FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select, update

from app.core.deps import (
    CREDENTIAL_KIND_API_KEY,
    CREDENTIAL_KIND_JWT,
    _bind_credential_kind,
    get_current_active_user,
    get_db,
)
from app.core.security import get_password_hash
from app.models.postgres import (
    GenerationBatch as BatchRow,
    IdentityEvent,
    ManagedTestCase,
    Project,
    SecretRef,
    TestBaselineItem as FrozenRow,
    TestCaseAuditLog as AuditRow,
    TestCaseVersion as VersionRow,
    TestPlanRun as RunRow,
    TestPlanRunResult as ResultRow,
    TestPlanRunStepResult as StepRow,
    TestSignature as SignatureRow,
    TestStrategy as StrategyRow,
    User,
)
from app.routers import projects as projects_router
from app.routers import test_management as tm_router
from app.services import feature_flags, mfa_service, rag_review_service, secret_service
from app.services import test_baseline_vocab as baseline_vocab
from app.services import test_management_data_export as data_export
from app.services import test_signature_vocab as vocab
from tests.integration.plan_run_world import BASE, case, plan, plan_run_world, record, start

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

PHRASE = "correct horse battery staple"
SEED = "JBSWY3DPEHPK3PXP"


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        real = feature_flags.is_enabled

        async def _is_enabled(key, **kwargs):
            return True if key == baseline_vocab.FLAG else await real(key, **kwargs)

        monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
        made.people = [made.tess.id, made.enzo.id, made.lena.id, made.vera.id, made.outsider.id]
        made.kind = CREDENTIAL_KIND_JWT
        async with made.factory() as session:
            await session.execute(
                update(User).where(User.id.in_(made.people)).values(hashed_password=get_password_hash(PHRASE))
            )
            await session.commit()
        try:
            yield made
        finally:
            async with made.factory() as session:
                await session.execute(delete(SignatureRow).where(SignatureRow.signer_id.in_(made.people)))
                await session.execute(delete(IdentityEvent).where(IdentityEvent.user_id.in_(made.people)))
                await session.execute(
                    delete(SecretRef).where(SecretRef.key_name.in_([str(person) for person in made.people]))
                )
                await session.commit()


async def require(world, on=True):
    async with world.factory() as session:
        await session.execute(
            update(Project).where(Project.id == world.project.id).values(require_electronic_signatures=on)
        )
        await session.commit()


async def send(world, method, path, *, user=None, expect=200, base=BASE, **kwargs):
    """A call as the product makes it: the person is a row of the request's own session."""
    person = (user or world.lena).id
    app = FastAPI()
    app.include_router(tm_router.router)
    app.include_router(projects_router.router)

    async def _db():
        async with world.factory() as session:
            yield session

    async def _signed_in(db=Depends(get_db)):
        return _bind_credential_kind(await db.get(User, person), world.kind)

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = _signed_in
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
        response = await http.request(method, f"{base}{path}", **kwargs)
    assert response.status_code == expect, response.text
    return response.json() if response.content else None


def signed(meaning="approved", proof=PHRASE, method="password"):
    return {"meaning": meaning, "method": method, "proof": proof}


async def one(world, model, row_id):
    async with world.factory() as session:
        return await session.get(model, row_id)


async def signature_rows(world):
    async with world.factory() as session:
        return list((await session.execute(
            select(SignatureRow).where(SignatureRow.project_id == world.project.id)
            .order_by(SignatureRow.created_at, SignatureRow.id)
        )).scalars())


async def under_review(world, title="Pay by card"):
    """A case that ``lena`` is about to decide on: ``(case id, its version)``."""
    case_id = await case(world, title)
    await send(world, "POST", f"/cases/{case_id}/transition", user=world.tess,
               json={"action": "request_review", "expected_version": 1})
    moved = await send(world, "POST", f"/cases/{case_id}/transition",
                       json={"action": "claim_review", "expected_version": 2})
    return case_id, moved["version"]


async def decide(world, case_id, version, action="approve", *, expect=200, user=None, **body):
    return await send(world, "POST", f"/cases/{case_id}/transition", user=user, expect=expect,
                      json={"action": action, "expected_version": version, **body})


# ── test cases ───────────────────────────────────────────────────────────────


async def test_without_the_setting_nothing_asks_for_a_signature_and_one_that_is_sent_is_kept(world):
    first, version = await under_review(world, "Pay by card")
    assert (await decide(world, first, version))["status"] == "approved"
    assert await signature_rows(world) == []

    second, version = await under_review(world, "Pay by invoice")
    await decide(world, second, version, signature=signed("reviewed"))
    [row] = await signature_rows(world)
    assert (row.entity_id, row.meaning) == (second, "reviewed")
    # Checked although it was not asked for: a signature on record is always one that was proven.
    third, version = await under_review(world, "Pay by phone")
    refused = await decide(world, third, version, expect=400, signature=signed(proof="a guess"))
    assert refused["detail"] == vocab.WRONG_SIGN_IN


async def test_an_approval_is_saved_together_with_its_signature(world):
    await require(world)
    case_id, version = await under_review(world)
    refused = await decide(world, case_id, version, expect=403)
    assert refused["detail"] == {"code": "signature_required", "message": vocab.REQUIRED}
    assert (await one(world, ManagedTestCase, case_id)).status == "under_review"

    approved = await decide(world, case_id, version, signature=signed())
    assert (approved["status"], approved["version"]) == ("approved", version + 1)
    [row] = await signature_rows(world)
    assert (row.entity_type, row.entity_id, row.entity_label, row.entity_version, row.action) == (
        "test_case", case_id, "Pay by card", version + 1, "approve")
    assert (row.meaning, row.method, row.signer_id, row.signer_name) == (
        "approved", "password", world.lena.id, "TM5 Lead")

    [shown] = await send(world, "GET", f"/cases/{case_id}/signatures", user=world.vera)
    assert (shown["id"], shown["content_matches"], shown["content_digest"]) == (str(row.id), True, row.content_digest)
    async with world.factory() as session:
        audit = (await session.execute(select(AuditRow).where(
            AuditRow.entity_id == case_id, AuditRow.action == "signed",
        ))).scalar_one()
    assert audit.actor_id == world.lena.id
    assert audit.new_values == {
        "signature_id": str(row.id), "action": "approve", "meaning": "approved", "method": "password",
        "version": version + 1, "content_digest": row.content_digest,
    }
    # Later work on the case leaves the signed version, and so the signature, as it was.
    await send(world, "PATCH", f"/cases/{case_id}", user=world.tess, json={
        "title": "Pay by card or phone", "expected_version": version + 1,
    })
    [shown] = await send(world, "GET", f"/cases/{case_id}/signatures", user=world.vera)
    assert shown["content_matches"] is True


async def test_a_rejection_needs_one_and_asking_for_changes_does_not(world):
    await require(world)
    case_id, version = await under_review(world)
    await decide(world, case_id, version, "reject", expect=403)
    wrong_meaning = await decide(world, case_id, version, "reject", expect=422, signature=signed("approved"))
    assert wrong_meaning["detail"] == vocab.REJECT_IS_NOT_APPROVED
    await decide(world, case_id, version, "reject", signature=signed("verified"))
    [row] = await signature_rows(world)
    assert (row.action, row.meaning) == ("reject", "verified")

    other, version = await under_review(world, "Pay by phone")
    not_signed = await decide(world, other, version, "request_changes", expect=422, signature=signed("reviewed"))
    assert not_signed["detail"] == vocab.NOT_SIGNED
    assert (await decide(world, other, version, "request_changes"))["status"] == "draft"
    assert len(await signature_rows(world)) == 1


async def test_the_older_review_route_and_a_generated_draft_need_one_too(world):
    await require(world)
    case_id = await case(world, "Pay by card")
    await send(world, "POST", f"/cases/{case_id}/transition", user=world.tess,
               json={"action": "request_review", "expected_version": 1})
    review = {"action": "approve", "notes": "Fine"}
    await send(world, "POST", f"/cases/{case_id}/review-action", expect=403, json=review)
    await send(world, "POST", f"/cases/{case_id}/review-action", expect=422, json={**review, "signature": signed()})
    stale = await send(world, "POST", f"/cases/{case_id}/review-action", expect=409,
                       json={**review, "expected_version": 1, "signature": signed()})
    assert stale["detail"]["current_version"] == 2
    # The claim and the approval are two versions; the signature is on the second.
    done = await send(world, "POST", f"/cases/{case_id}/review-action",
                      json={**review, "expected_version": 2, "signature": signed()})
    [row] = await signature_rows(world)
    assert (done["status"], done["version"], row.entity_version) == ("approved", 4, 4)

    draft = await case(world, "A generated case")
    batch = uuid.uuid4()
    async with world.factory() as session:
        session.add(BatchRow(id=batch, project_id=world.project.id, created_by_id=world.tess.id))
        await session.flush()
        await session.execute(update(ManagedTestCase).where(ManagedTestCase.id == draft).values(
            ai_generated=True, generation_batch_id=batch,
        ))
        await session.commit()
    async with world.factory() as session:
        with pytest.raises(HTTPException) as refused:
            await rag_review_service.reject_case(
                session, batch, draft, "Wrong", await session.get(User, world.lena.id))
        assert refused.value.status_code == 403 and refused.value.detail["code"] == vocab.REQUIRED_CODE


async def test_a_signature_refuses_a_version_that_moved_on_and_leaves_nothing_behind(world):
    await require(world)
    case_id, version = await under_review(world)
    stale = await decide(world, case_id, version - 1, expect=409, signature=signed())
    assert stale["detail"]["current_version"] == version
    assert await signature_rows(world) == []
    assert (await one(world, ManagedTestCase, case_id)).status == "under_review"


# ── who signs ────────────────────────────────────────────────────────────────


async def test_wrong_attempts_are_counted_and_lock_the_account(world, monkeypatch):
    await require(world)
    policy = mfa_service.MfaPolicy(lockout_enabled=True, lockout_threshold=3, lockout_duration_minutes=15)

    async def _policy(_db):
        return policy

    monkeypatch.setattr(mfa_service, "load_policy", _policy)
    case_id, version = await under_review(world)
    for count in (1, 2):
        wrong = await decide(world, case_id, version, expect=400, signature=signed(proof="a guess"))
        assert wrong["detail"] == vocab.WRONG_SIGN_IN
        assert (await one(world, User, world.lena.id)).failed_login_attempts == count
    locked = await decide(world, case_id, version, expect=429, signature=signed(proof="a guess"))
    assert "locked" in locked["detail"] and "15 minute" not in locked["detail"].replace("14 minute", "")
    # The right password does not help while the account is locked.
    await decide(world, case_id, version, expect=429, signature=signed())
    assert (await one(world, ManagedTestCase, case_id)).status == "under_review"
    assert await signature_rows(world) == []
    async with world.factory() as session:
        lock = (await session.execute(select(IdentityEvent).where(IdentityEvent.user_id == world.lena.id))).scalar_one()
        assert lock.detail["reason"] == "electronic_signature"
        await session.execute(update(User).where(User.id == world.lena.id).values(
            locked_until=None, failed_login_attempts=2))
        await session.commit()
    await decide(world, case_id, version, signature=signed())
    assert (await one(world, User, world.lena.id)).failed_login_attempts == 0


async def with_authenticator(world, person):
    async with world.factory() as session:
        await secret_service.store_secret(session, mfa_service.TOTP_SECRET_SCOPE, str(person.id), SEED)
        await session.execute(update(User).where(User.id == person.id).values(mfa_enabled=True))
        await session.commit()


async def test_a_code_signs_once(world):
    await require(world)
    first, version = await under_review(world, "Pay by card")
    second, other = await under_review(world, "Pay by phone")
    none = await decide(world, first, version, expect=409, signature=signed(proof="123456", method="totp"))
    assert none["detail"] == vocab.NO_AUTHENTICATOR

    await with_authenticator(world, world.lena)
    code = pyotp.TOTP(SEED).now()
    await decide(world, first, version, signature=signed(proof=code, method="totp"))
    again = await decide(world, second, other, expect=400, signature=signed(proof=code, method="totp"))
    assert again["detail"] == vocab.WRONG_CODE
    [row] = await signature_rows(world)
    assert (row.entity_id, row.method) == (first, "totp")
    # The password signs too, and does not give back the guess at the code.
    assert (await one(world, User, world.lena.id)).failed_login_attempts == 1
    await decide(world, second, other, signature=signed())
    assert (await one(world, User, world.lena.id)).failed_login_attempts == 1


async def test_a_code_that_signed_is_used_up_also_when_the_decision_is_refused(world):
    await require(world)
    case_id, version = await under_review(world)
    await with_authenticator(world, world.lena)
    code = pyotp.TOTP(SEED).now()
    await decide(world, case_id, version - 1, expect=409, signature=signed(proof=code, method="totp"))
    await decide(world, case_id, version, expect=400, signature=signed(proof=code, method="totp"))


async def test_only_a_person_with_something_to_sign_with_signs(world):
    await require(world)
    case_id, version = await under_review(world)
    world.kind = CREDENTIAL_KIND_API_KEY
    refused = await decide(world, case_id, version, expect=403, signature=signed())
    assert refused["detail"] == vocab.PERSON_ONLY
    await decide(world, case_id, version, expect=403)
    world.kind = CREDENTIAL_KIND_JWT
    async with world.factory() as session:
        await session.execute(update(User).where(User.id == world.lena.id).values(has_local_password=False))
        await session.commit()
    no_sign_in = await decide(world, case_id, version, expect=409, signature=signed())
    assert no_sign_in["detail"] == vocab.NO_LOCAL_SIGN_IN
    assert (await one(world, User, world.lena.id)).failed_login_attempts == 0
    # The rules of a review stay: signing does not let the author approve.
    mine = await case(world, "Pay by gift card")
    await send(world, "POST", f"/cases/{mine}/transition", user=world.tess,
               json={"action": "request_review", "expected_version": 1})
    await send(world, "POST", f"/cases/{mine}/review-action", user=world.tess, expect=403,
               json={"action": "approve", "expected_version": 2, "signature": signed()})
    assert await signature_rows(world) == []


async def test_signatures_are_read_by_the_project_only(world):
    case_id, version = await under_review(world)
    await decide(world, case_id, version, signature=signed())
    assert len(await send(world, "GET", f"/cases/{case_id}/signatures", user=world.vera)) == 1
    await send(world, "GET", f"/cases/{case_id}/signatures", user=world.outsider, expect=403)


# ── strategies, baselines, runs ──────────────────────────────────────────────


async def test_a_strategy_is_approved_with_a_signature_and_edited_without(world):
    await require(world)
    strategy = uuid.uuid4()
    async with world.factory() as session:
        session.add(StrategyRow(id=strategy, project_id=world.project.id, name="Payments", scope="Cards"))
        await session.commit()
    path = f"/strategies/{strategy}"
    edited = await send(world, "PUT", path, user=world.tess, json={"scope": "Cards, invoices", "expected_version": 1})
    await send(world, "PUT", path, expect=403, json={"status": "approved", "expected_version": 2})
    await send(world, "PUT", path, expect=422, json={"scope": "Cards", "expected_version": 2, "signature": signed()})
    await send(world, "PUT", path, expect=422, json={"status": "approved", "signature": signed()})
    await send(world, "PUT", path, expect=409, json={
        "status": "approved", "expected_version": edited["version"] - 1, "signature": signed()})
    assert await signature_rows(world) == []
    approved = await send(world, "PUT", path, json={
        "status": "approved", "expected_version": edited["version"], "signature": signed()})
    [row] = await signature_rows(world)
    assert (row.entity_type, row.entity_id, row.entity_version, row.action) == (
        "test_strategy", strategy, approved["version"], "approve")
    [shown] = await send(world, "GET", f"{path}/signatures", user=world.vera)
    assert shown["content_matches"] is True
    await send(world, "GET", f"{path}/signatures", user=world.outsider, expect=403)
    assert (await one(world, StrategyRow, strategy)).status == "approved"


async def test_a_baseline_is_created_from_the_cases_that_were_counted(world):
    await require(world)
    await case(world, "Pay by card")
    pay = await case(world, "Pay by phone")
    source = {"kind": "filter"}
    body = {"project_id": str(world.project.id), "name": "Release 2.4", "source": source}
    await send(world, "POST", "/baselines", expect=403, json=body)
    counted = await send(world, "POST", "/baselines/preview",
                         json={"project_id": str(world.project.id), "source": source})
    await send(world, "POST", "/baselines", expect=422, json={**body, "signature": signed("verified")})
    await case(world, "Pay by invoice")
    body = {**body, "expected_digest": counted["content_digest"], "signature": signed("verified")}
    changed = await send(world, "POST", "/baselines", expect=409, json=body)
    assert changed["detail"] == vocab.BASELINE_CHANGED
    assert await signature_rows(world) == []

    counted = await send(world, "POST", "/baselines/preview",
                         json={"project_id": str(world.project.id), "source": source})
    made = await send(world, "POST", "/baselines", expect=201,
                      json={**body, "expected_digest": counted["content_digest"]})
    path = f"/baselines/{made['id']}/signatures"
    [shown] = await send(world, "GET", path, user=world.vera)
    assert (made["item_count"], shown["action"], shown["meaning"], shown["content_matches"]) == (
        3, "create", "verified", True)
    async with world.factory() as session:
        await session.execute(update(FrozenRow).where(
            FrozenRow.baseline_id == uuid.UUID(made["id"]), FrozenRow.test_case_id == pay,
        ).values(case_version=9))
        await session.commit()
    [shown] = await send(world, "GET", path, user=world.vera)
    assert shown["content_matches"] is False


async def test_a_run_is_closed_on_the_results_that_were_read(world):
    await require(world)
    plan_id, cases = await plan(world, "Pay by card", "Pay by phone")
    run = await start(world, plan_id)
    path = f"/plan-runs/{run['id']}"
    items = {item["case_title"]: item["id"] for item in (
        await send(world, "GET", f"{path}/items", user=world.vera))["items"]}
    await record(world, run["id"], items["Pay by card"], status="passed")
    await send(world, "POST", f"{path}/close", expect=403)
    read = await send(world, "GET", f"{path}/sign-off", user=world.vera)
    assert {key: read[key] for key in ("total", "passed", "not_run")} == {"total": 2, "passed": 1, "not_run": 1}
    await send(world, "POST", f"{path}/close", expect=422, json={"signature": signed("reviewed")})

    await record(world, run["id"], items["Pay by phone"], status="failed", notes="Declined")
    body = {"expected_digest": read["content_digest"], "signature": signed("reviewed")}
    changed = await send(world, "POST", f"{path}/close", expect=409, json=body)
    assert changed["detail"] == vocab.RUN_CHANGED
    assert (await one(world, RunRow, uuid.UUID(run["id"]))).state != "closed"
    assert await signature_rows(world) == []

    read = await send(world, "GET", f"{path}/sign-off")
    closed = await send(world, "POST", f"{path}/close",
                        json={**body, "expected_digest": read["content_digest"]})
    assert closed["state"] == "closed"
    [shown] = await send(world, "GET", f"{path}/signatures", user=world.vera)
    assert (shown["entity_label"], shown["content_matches"]) == (f"{run['name']}, Sprint 42", True)
    # What the person read is what is on record.
    assert shown["content_digest"] == read["content_digest"]

    # Opened again, closed again: the first signature covered other results, for a recorded reason.
    await send(world, "POST", f"{path}/reopen", json={"reason": "One more try"})
    [shown] = await send(world, "GET", f"{path}/signatures")
    assert shown["content_matches"] is None
    await record(world, run["id"], items["Pay by phone"], status="passed")
    read = await send(world, "GET", f"{path}/sign-off")
    await send(world, "POST", f"{path}/close", json={**body, "expected_digest": read["content_digest"]})
    newest, oldest = await send(world, "GET", f"{path}/signatures")
    assert (newest["content_matches"], oldest["content_matches"]) == (True, None)
    async with world.factory() as session:
        await session.execute(update(ResultRow).where(ResultRow.status == "passed", ResultRow.run_item_id.in_(
            [uuid.UUID(item) for item in items.values()])).values(notes="Edited in the database"))
        await session.commit()
    newest, _oldest = await send(world, "GET", f"{path}/signatures")
    assert newest["content_matches"] is False


async def test_the_result_of_a_step_is_part_of_what_is_signed(world):
    await require(world)
    plan_id, _cases = await plan(world, "Pay by card")
    run = await start(world, plan_id)
    path = f"/plan-runs/{run['id']}"
    [item] = (await send(world, "GET", f"{path}/items"))["items"]
    await record(world, run["id"], item["id"], status="failed", notes="Declined",
                 steps=[{"step_number": 1, "status": "failed", "note": "The card was declined"}])
    read = await send(world, "GET", f"{path}/sign-off")
    await send(world, "POST", f"{path}/close",
               json={"expected_digest": read["content_digest"], "signature": signed("reviewed")})
    [shown] = await send(world, "GET", f"{path}/signatures")
    assert shown["content_matches"] is True
    async with world.factory() as session:
        changed = await session.execute(update(StepRow).where(StepRow.result_id.in_(
            select(ResultRow.id).where(ResultRow.run_item_id == uuid.UUID(item["id"])))).values(note="The card was accepted"))
        await session.commit()
    assert changed.rowcount == 1
    [shown] = await send(world, "GET", f"{path}/signatures")
    assert shown["content_matches"] is False


async def test_a_run_of_a_project_without_the_setting_closes_without_a_body(world):
    plan_id, _cases = await plan(world, "Pay by card")
    run = await start(world, plan_id)
    assert (await send(world, "POST", f"/plan-runs/{run['id']}/close"))["state"] == "closed"
    assert await signature_rows(world) == []


# ── changed in the database ──────────────────────────────────────────────────


async def test_a_signed_version_that_was_changed_in_the_database_is_reported(world):
    case_id, version = await under_review(world)
    await decide(world, case_id, version, signature=signed())
    for values in ({"title": "Pay by cheque"}, {"status": "rejected"}, {"steps": []}):
        async with world.factory() as session:
            row = (await session.execute(select(VersionRow).where(
                VersionRow.test_case_id == case_id, VersionRow.version == version + 1))).scalar_one()
            before = {name: getattr(row, name) for name in values}
            await session.execute(update(VersionRow).where(VersionRow.id == row.id).values(**values))
            await session.commit()
        [shown] = await send(world, "GET", f"/cases/{case_id}/signatures")
        assert shown["content_matches"] is False, values
        async with world.factory() as session:
            await session.execute(update(VersionRow).where(VersionRow.id == row.id).values(**before))
            await session.commit()
    [shown] = await send(world, "GET", f"/cases/{case_id}/signatures")
    assert shown["content_matches"] is True
    async with world.factory() as session:
        await session.execute(delete(VersionRow).where(VersionRow.id == row.id))
        await session.commit()
    [shown] = await send(world, "GET", f"/cases/{case_id}/signatures")
    assert shown["content_matches"] is False


async def test_a_signature_outlives_the_project_and_the_person(world):
    case_id, version = await under_review(world)
    await decide(world, case_id, version, signature=signed())
    async with world.factory() as session:
        await session.execute(delete(AuditRow).where(AuditRow.project_id == world.project.id))
        await session.execute(delete(Project).where(Project.id == world.project.id))
        await session.commit()
        row = (await session.execute(select(SignatureRow).where(SignatureRow.entity_id == case_id))).scalar_one()
        assert (row.project_id, row.signer_name) == (None, "TM5 Lead")


# ── exports ──────────────────────────────────────────────────────────────────


async def download(world, path, **params):
    app = FastAPI()
    app.include_router(tm_router.router)

    async def _db():
        async with world.factory() as session:
            yield session

    async def _signed_in(db=Depends(get_db)):
        return _bind_credential_kind(await db.get(User, world.lena.id), CREDENTIAL_KIND_JWT)

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = _signed_in
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
        response = await http.get(f"{BASE}{path}", params=params)
    assert response.status_code == 200, response.text
    return response.content


async def test_the_exports_print_the_signatures(world):
    case_id, version = await under_review(world)
    await decide(world, case_id, version, signature=signed())
    [row] = await signature_rows(world)
    lines = list(csv.DictReader(io.StringIO((await download(
        world, f"/cases/{case_id}/history/export", format="csv")).decode("utf-8-sig"))))
    moment = row.created_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    assert [line["Signatures"] for line in lines] == [
        "", "", "", f"TM5 Lead, approved, {moment} UTC, SHA-256 {row.content_digest}"]
    assert list(lines[0])[-2:] == ["Requirements", "Signatures"]
    everything = json.loads(await download(
        world, "/cases/history/export", project_id=str(world.project.id), format="json"))
    assert [one["signatures"] for one in everything["rows"]][-1] == lines[-1]["Signatures"]

    # A baseline and a run: a list of their own in JSON, a second sheet in Excel, and CSV as it was.
    source = {"project_id": str(world.project.id), "source": {"kind": "filter"}}
    counted = await send(world, "POST", "/baselines/preview", json=source)
    baseline = await send(world, "POST", "/baselines", expect=201, json={
        **source, "name": "Release 2.4", "expected_digest": counted["content_digest"], "signature": signed("verified")})
    plan_id, _cases = await plan(world, "Pay by phone")
    run = await start(world, plan_id)
    read = await send(world, "GET", f"/plan-runs/{run['id']}/sign-off")
    await send(world, "POST", f"/plan-runs/{run['id']}/close",
               json={"expected_digest": read["content_digest"], "signature": signed("reviewed")})
    frozen, results = f"/baselines/{baseline['id']}/export", f"/plans/{plan_id}/export"
    [written] = json.loads(await download(world, frozen, format="json"))["signatures"]
    assert (written["signed_item"], written["action"], written["method"]) == ("Release 2.4", "create", "password")
    for workbook, sheet, label, meaning in (
        (await download(world, frozen, format="xlsx"), await download(world, frozen, format="csv"),
         "Release 2.4", "verified"),
        (await download(world, f"{results}/xlsx", run_id=run["id"]), await download(world, f"{results}/csv"),
         f"{run['name']}, Sprint 42", "reviewed"),
    ):
        book = openpyxl.load_workbook(io.BytesIO(workbook))
        assert book.sheetnames[1:] == ["Signatures"]
        [header, values] = book["Signatures"].iter_rows(values_only=True)
        assert header == tuple(name for _key, name in data_export.SIGNATURE_COLUMNS)
        assert (values[0], values[2], values[3]) == (label, meaning, "TM5 Lead")
        assert "Signed By" not in sheet.decode("utf-8-sig")
    report = await send(world, "GET", f"/plan-runs/{run['id']}/report")
    assert [(one["meaning"], one["content_matches"]) for one in report["signatures"]] == [("reviewed", True)]


async def test_a_strategy_document_prints_who_signed_the_approval(world):
    strategy = uuid.uuid4()
    async with world.factory() as session:
        session.add(StrategyRow(id=strategy, project_id=world.project.id, name="Payments", scope="Cards"))
        await session.commit()
    await send(world, "PUT", f"/strategies/{strategy}", json={
        "status": "approved", "expected_version": 1, "signature": signed()})
    [row] = await signature_rows(world)
    text = "\n".join(line.text for line in docx.Document(io.BytesIO(
        await download(world, f"/strategies/{strategy}/export/word"))).paragraphs)
    assert f"Approval of version {row.entity_version} signed by TM5 Lead as approved on " in text
    assert f"with password. SHA-256 of the signed content: {row.content_digest}" in text
    assert (await download(world, f"/strategies/{strategy}/export/pdf"))[:5] == b"%PDF-"


# ── the setting ──────────────────────────────────────────────────────────────


async def test_a_person_turns_the_setting_on_and_off_and_it_is_in_the_audit_trail(world):
    path = f"/{world.project.id}"

    async def put(on, **kwargs):
        return await send(world, "PUT", path, base="/api/v1/projects",
                          json={"require_electronic_signatures": on}, **kwargs)

    world.kind = CREDENTIAL_KIND_API_KEY
    refused = await put(True, expect=403)
    assert refused["detail"] == vocab.SETTING_NEEDS_A_PERSON
    await put(False)  # the stored value: not a change
    world.kind = CREDENTIAL_KIND_JWT
    assert (await put(True))["require_electronic_signatures"] is True
    await put(True)
    assert (await put(False))["require_electronic_signatures"] is False
    async with world.factory() as session:
        rows = (await session.execute(
            select(AuditRow.action, AuditRow.old_values, AuditRow.new_values, AuditRow.actor_id)
            .where(AuditRow.project_id == world.project.id, AuditRow.entity_type == "project")
            .order_by(AuditRow.created_at)
        )).all()
        assert await session.scalar(select(func.count()).select_from(SignatureRow).where(
            SignatureRow.project_id == world.project.id)) == 0
    key = "require_electronic_signatures"
    assert [tuple(row) for row in rows] == [
        ("signatures_required", {key: False}, {key: True}, world.lena.id),
        ("signatures_not_required", {key: True}, {key: False}, world.lena.id),
    ]
