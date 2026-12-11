"""Regression: the phase gate refuses, and records who went around it (S6b).

W4 made the gate ANSWERABLE — `GET /releases/{id}/phases/gate` — and obliged
nobody: ``update_phase`` marked a phase completed without ever consulting it,
and ``status="skipped"`` counted as done in the all-phases aggregate exactly
like ``completed``. A release could reach "all phases done" having gated none of
them.

Enforcement was held back because it is a breaking change to a live endpoint and
the epic specified it behind a feature flag that did not exist — no release flag
existed at all. Migration 0158 seeds ``release_phase_gate_enforcement``,
disabled, so a deployment that does nothing sees no change.

Three properties, and the third is what stops the gate being routed around
--------------------------------------------------------------------------
1. Off by default, and fails to off. An enforcement gate that starts refusing
   because Redis blinked blocks releases for a reason nobody can see.
2. On, a non-GO verdict refuses — carrying the gate's OWN blocking reasons, so
   the caller is told what to fix rather than merely that they may not proceed.
3. An override is always available and always audited. A gate with no override
   is one a release manager routes around by marking the phase "skipped"
   instead, and then the gate has achieved nothing except a worse audit trail.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy")

pytestmark = pytest.mark.regression

from fastapi import HTTPException  # noqa: E402

from app.models.postgres import AccessAuditLog, ProjectActivityEvent  # noqa: E402
from app.routers.releases import PhaseUpdate  # noqa: E402
from app.services import release_service as svc  # noqa: E402

RELEASE = uuid.uuid4()
PROJECT = uuid.uuid4()


def _audits(db):
    """The access-audit rows. Since W05 REL-10 the same change also stages an
    activity-ledger row, so "one row was added" no longer means "one audit"."""
    return [row for row in db.added if isinstance(row, AccessAuditLog)]


#: W21 ACT-01: every real phase change also stages a ``release.phase_updated``
#: row (and ``release.phase_advanced`` into in_progress). These tests are about
#: the GATE's rows, so the CRUD rows are set aside here and asserted in
#: ``tests/integration/test_activity_ledger_slice_a_postgres.py``.
_PHASE_CRUD_EVENTS = {"release.phase_updated", "release.phase_advanced"}


def _gate_rows(db):
    return [
        row for row in db.added
        if not (isinstance(row, ProjectActivityEvent) and row.event_type in _PHASE_CRUD_EVENTS)
    ]


def _ledger(db):
    return [row for row in _gate_rows(db) if isinstance(row, ProjectActivityEvent)]


class _Phase:
    def __init__(self, status="in_progress"):
        self.id = uuid.uuid4()
        self.name = "QA"
        self.status = status


class _Session:
    """Answers the project lookup and the all_done COUNT; records audit rows."""

    def __init__(self, incomplete=0):
        self._incomplete = incomplete
        self.added: list = []

    async def execute(self, stmt=None, *a, **kw):
        project, incomplete = PROJECT, self._incomplete

        class _R:
            def scalar(self_inner):
                # The project lookup uses scalar_one_or_none; the COUNT uses
                # scalar. Both are served, so the fake cannot pass by answering
                # only the one the test happens to reach first.
                return incomplete

            def scalar_one_or_none(self_inner):
                return project

            def scalars(self_inner):
                return self_inner

            def all(self_inner):
                return []

        return _R()

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        return None

    async def get(self, model, pk):
        # The ledger row names the release (REL-10): ``_record_phase_event``
        # reads it with ``db.get``. Only reached once a bypass is allowed.
        return SimpleNamespace(id=pk, name="2026.11", project_id=PROJECT)


def _actor():
    return SimpleNamespace(id=uuid.uuid4(), username="qa.lead")


def _patch(mp, *, enabled: bool, verdict: str = "GO", reasons=None):
    async def _flag(**_kw):
        return enabled

    async def _evaluate(db, release_id, phase_id, record=True, created_by_id=None):
        return {"verdict": verdict, "blocking_reasons": reasons or []}

    mp.setattr(svc, "_enforcement_enabled", _flag)

    from app.services import release_phase_gate_service

    mp.setattr(release_phase_gate_service, "evaluate_phase", _evaluate)

    async def _get_phase(db, release_id, phase_id):
        return _get_phase.phase

    mp.setattr(svc, "get_phase_or_404", _get_phase)
    return _get_phase


# ── Off by default ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_with_the_flag_off_a_phase_completes_exactly_as_before():
    """The whole reason the flag exists.

    A deployment that has not opted in must see no behaviour change at all —
    including for a phase whose gate would say NO_GO.
    """
    db = _Session()
    with pytest.MonkeyPatch.context() as mp:
        gp = _patch(mp, enabled=False, verdict="NO_GO", reasons=["ui::t1 FAILED"])
        gp.phase = _Phase()
        phase, _ = await svc.update_phase(
            db, str(RELEASE), str(gp.phase.id),
            PhaseUpdate(status="completed"), actor=_actor(),
        )
    assert phase.status == "completed"
    assert _gate_rows(db) == [], "an audit row was written with enforcement off"


@pytest.mark.asyncio
async def test_a_flag_lookup_failure_does_not_block_a_release():
    """Fails to OFF, deliberately.

    A gate that starts refusing because the flag store is unreachable blocks
    shipping for a reason nobody can see or fix from the UI.
    """
    async def _boom(*_args, **_kw):
        raise RuntimeError("redis down")

    db = _Session()
    with pytest.MonkeyPatch.context() as mp:
        gp = _patch(mp, enabled=False)
        gp.phase = _Phase()
        # Restore the REAL helper, then break what it depends on.
        mp.setattr(svc, "_enforcement_enabled", svc._enforcement_enabled)
        mp.setattr("app.services.feature_flags.is_enabled", _boom)
        phase, _ = await svc.update_phase(
            db, str(RELEASE), str(gp.phase.id),
            PhaseUpdate(status="completed"), actor=_actor(),
        )
    assert phase.status == "completed"


# ── On: the gate refuses, and says what to fix ───────────────────────────────


@pytest.mark.asyncio
async def test_completing_a_phase_the_gate_blocks_is_refused():
    db = _Session()
    with pytest.MonkeyPatch.context() as mp:
        gp = _patch(mp, enabled=True, verdict="NO_GO", reasons=["ui::checkout is FAILED"])
        gp.phase = _Phase()
        with pytest.raises(HTTPException) as exc:
            await svc.update_phase(
                db, str(RELEASE), str(gp.phase.id),
                PhaseUpdate(status="completed"), actor=_actor(),
            )

    assert exc.value.status_code == 409
    detail = str(exc.value.detail)
    assert "NO_GO" in detail
    assert "checkout" in detail, (
        "the refusal must carry the gate's OWN reasons — otherwise the caller "
        "is told they may not proceed without being told what to fix"
    )
    assert gp.phase.status == "in_progress", "the row was mutated despite the refusal"


@pytest.mark.asyncio
async def test_an_unevaluated_phase_is_also_refused():
    """NOT_EVALUATED is not a pass.

    A phase nobody ran is the case the evidence floor exists for, and treating
    absence of evidence as approval is how a gate hands out passes for work that
    never happened.
    """
    db = _Session()
    with pytest.MonkeyPatch.context() as mp:
        gp = _patch(mp, enabled=True, verdict="NOT_EVALUATED", reasons=[])
        gp.phase = _Phase()
        with pytest.raises(HTTPException) as exc:
            await svc.update_phase(
                db, str(RELEASE), str(gp.phase.id),
                PhaseUpdate(status="completed"), actor=_actor(),
            )
    assert exc.value.status_code == 409
    assert "could not evaluate" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_a_passing_gate_completes_without_ceremony():
    """The control. Enforcement that refused a GO would be caught by nothing
    else here, and would make the feature unusable."""
    db = _Session()
    with pytest.MonkeyPatch.context() as mp:
        gp = _patch(mp, enabled=True, verdict="GO")
        gp.phase = _Phase()
        phase, _ = await svc.update_phase(
            db, str(RELEASE), str(gp.phase.id),
            PhaseUpdate(status="completed"), actor=_actor(),
        )
    assert phase.status == "completed"
    assert _gate_rows(db) == [], "a clean pass should not write an override audit row"


# ── The override, and the audit that makes it honest ─────────────────────────


@pytest.mark.asyncio
async def test_an_override_completes_the_phase_and_is_recorded():
    db = _Session()
    actor = _actor()
    with pytest.MonkeyPatch.context() as mp:
        gp = _patch(mp, enabled=True, verdict="NO_GO", reasons=["ui::checkout is FAILED"])
        gp.phase = _Phase()
        phase, _ = await svc.update_phase(
            db, str(RELEASE), str(gp.phase.id),
            PhaseUpdate(status="completed", gate_override_reason="hotfix, risk accepted by QA lead"),
            actor=actor,
        )

    assert phase.status == "completed"
    assert len(_audits(db)) == 1, "the override was not recorded"
    row = _audits(db)[0]
    assert row.action == "release.phase_gate_overridden"
    assert row.actor_user_id == actor.id, (
        "an override recorded against nobody answers 'what' and not 'who'"
    )
    assert row.after_value["reason"] == "hotfix, risk accepted by QA lead"
    assert row.after_value["verdict"] == "NO_GO"
    assert row.after_value["blocking_reasons"] == ["ui::checkout is FAILED"], (
        "the audit row must preserve WHAT the gate objected to, since the "
        "verdict is recomputed from data that will have moved on"
    )
    # W05 REL-10: and the activity ledger, which is what /activity reads.
    (event,) = _ledger(db)
    assert event.event_type == "release.phase_gate_overridden"
    assert event.summary.endswith("hotfix, risk accepted by QA lead")
    assert event.context["verdict"] == "NO_GO"
    assert event.actor_id == actor.id


@pytest.mark.asyncio
async def test_the_override_reason_is_not_written_onto_the_phase():
    """It is a control field, not a column. Writing it would fail on a model
    that has no such attribute, and would put an audit trail in a mutable row."""
    db = _Session()
    with pytest.MonkeyPatch.context() as mp:
        gp = _patch(mp, enabled=True, verdict="NO_GO")
        gp.phase = _Phase()
        phase, _ = await svc.update_phase(
            db, str(RELEASE), str(gp.phase.id),
            PhaseUpdate(status="completed", gate_override_reason="risk accepted"),
            actor=_actor(),
        )
    assert not hasattr(phase, "gate_override_reason")


# ── The quieter route past the gate ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_skipping_a_phase_without_a_reason_is_refused():
    """The second, silent route. ``skipped`` counts as done in the all-phases
    aggregate exactly like ``completed``, so an unexplained skip is
    indistinguishable from work that passed."""
    db = _Session()
    with pytest.MonkeyPatch.context() as mp:
        gp = _patch(mp, enabled=True, verdict="NO_GO")
        gp.phase = _Phase()
        with pytest.raises(HTTPException) as exc:
            await svc.update_phase(
                db, str(RELEASE), str(gp.phase.id),
                PhaseUpdate(status="skipped"), actor=_actor(),
            )
    assert exc.value.status_code == 409
    assert "reason" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_a_skip_with_a_reason_is_allowed_and_recorded():
    """Allowed, deliberately. A skip is a legitimate decision not to test
    something, and forbidding it would push people to lie about status —
    strictly worse than an honest recorded skip."""
    db = _Session()
    with pytest.MonkeyPatch.context() as mp:
        gp = _patch(mp, enabled=True, verdict="NO_GO")
        gp.phase = _Phase()
        phase, _ = await svc.update_phase(
            db, str(RELEASE), str(gp.phase.id),
            PhaseUpdate(status="skipped", skip_reason="vendor environment unavailable"),
            actor=_actor(),
        )
    assert phase.status == "skipped"
    assert len(_audits(db)) == 1
    assert _audits(db)[0].action == "release.phase_skipped"
    assert _audits(db)[0].after_value["reason"] == "vendor environment unavailable"
    (event,) = _ledger(db)
    assert event.event_type == "release.phase_skipped"
    assert event.summary.endswith("vendor environment unavailable")


@pytest.mark.asyncio
async def test_a_skip_does_not_evaluate_the_gate():
    """A skip is not a claim that the phase passed, so asking the gate would be
    asking the wrong question — and would refuse a legitimate skip on a phase
    nobody ran."""
    called = False

    async def _evaluate(*a, **kw):
        nonlocal called
        called = True
        return {"verdict": "NO_GO", "blocking_reasons": []}

    db = _Session()
    with pytest.MonkeyPatch.context() as mp:
        gp = _patch(mp, enabled=True)
        gp.phase = _Phase()
        from app.services import release_phase_gate_service

        mp.setattr(release_phase_gate_service, "evaluate_phase", _evaluate)
        await svc.update_phase(
            db, str(RELEASE), str(gp.phase.id),
            PhaseUpdate(status="skipped", skip_reason="not applicable this cycle"),
            actor=_actor(),
        )
    assert not called


# ── Transitions, not re-submissions ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_resubmitting_an_existing_status_is_not_gated():
    """A form that PUTs its whole payload back must not be refused for
    including the status the phase already has. Gating a non-transition would
    make an already-completed phase permanently uneditable."""
    db = _Session()
    with pytest.MonkeyPatch.context() as mp:
        gp = _patch(mp, enabled=True, verdict="NO_GO")
        gp.phase = _Phase(status="completed")
        phase, _ = await svc.update_phase(
            db, str(RELEASE), str(gp.phase.id),
            PhaseUpdate(status="completed", notes="typo fix"), actor=_actor(),
        )
    assert phase.status == "completed"
    assert _gate_rows(db) == []


@pytest.mark.asyncio
async def test_other_status_changes_are_not_gated():
    """Only the statuses that END a phase are gated. Moving to in_progress is
    the opposite of claiming the work is done."""
    db = _Session()
    with pytest.MonkeyPatch.context() as mp:
        gp = _patch(mp, enabled=True, verdict="NO_GO")
        gp.phase = _Phase(status="pending")
        phase, _ = await svc.update_phase(
            db, str(RELEASE), str(gp.phase.id),
            PhaseUpdate(status="in_progress"), actor=_actor(),
        )
    assert phase.status == "in_progress"


async def _override(mp, *, verdict: str = "NO_GO", status: str = "completed", reason: str | None = "risk accepted"):
    db = _Session()
    gp = _patch(mp, enabled=True, verdict=verdict, reasons=["ui::checkout is FAILED"])
    gp.phase = _Phase()
    body = PhaseUpdate(status=status, gate_override_reason=reason) if reason else PhaseUpdate(status=status)
    phase, _ = await svc.update_phase(db, str(RELEASE), str(gp.phase.id), body, actor=_actor())
    return db, phase


@pytest.mark.parametrize("bound", [None, ("api_key", uuid.uuid4())])
async def test_when_governance_needs_a_person_a_key_cannot_override_a_phase_gate(bound):
    """Completing a phase the gate holds is the same decision as overriding a verdict."""
    from app.core import credential_context
    from app.core.config import settings

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(settings, "GOVERNANCE_REQUIRES_INTERACTIVE_SESSION", True)
        credential_context.REQUEST_CREDENTIAL_CTX.set(bound)
        with pytest.raises(HTTPException) as refused:
            await _override(mp)
    assert refused.value.status_code == 403
    assert "GOVERNANCE_REQUIRES_INTERACTIVE_SESSION" in refused.value.detail


async def test_when_governance_needs_a_person_a_signed_in_session_still_overrides():
    from app.core import credential_context
    from app.core.config import settings

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(settings, "GOVERNANCE_REQUIRES_INTERACTIVE_SESSION", True)
        credential_context.bind(credential_context.KIND_SESSION)
        db, phase = await _override(mp)
    assert phase.status == "completed" and len(_audits(db)) == 1


async def test_the_rule_applies_to_the_override_only_not_to_an_ordinary_completion():
    """A key that completes a phase whose gate says GO decides nothing the gate held."""
    from app.core import credential_context
    from app.core.config import settings

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(settings, "GOVERNANCE_REQUIRES_INTERACTIVE_SESSION", True)
        credential_context.bind(credential_context.KIND_API_KEY, uuid.uuid4())
        _db, phase = await _override(mp, verdict="GO", reason=None)
    assert phase.status == "completed"
