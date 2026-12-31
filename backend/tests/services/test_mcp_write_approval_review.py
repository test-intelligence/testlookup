"""Issue 984: the approval page reads the request in words, and the assistant gets its own time to carry it out.

On the loose SQLite schema of ``test_mcp_write_approval_lifecycle`` (its world: project "A" with Lena and Rita as
leads, a run, a failed test "login" with an analysis, release "R1" and two quarantined tests):

* every action that can raise an approval gets one sentence with names in place of ids, a target and the rows of a
  before and after table;
* a name is read from the database inside the approval's project. What the assistant sent is never shown as the
  name of something, a target in another project is not named, and neither is a person outside the project;
* a value of an unexpected shape, or arguments that were already cleared, still give a readable sentence;
* who asked: the account, and the key or connected assistant it came through;
* a person has ``APPROVAL_TTL`` to approve, and the assistant then has ``CARRY_OUT_TTL`` from the approval.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.core import credential_context
from app.models.postgres import (
    ApiKey,
    ChangeRequest,
    ChangeSnapshot,
    ManagedTestCase,
    McpWriteApproval,
    NotificationTransitionPolicy,
    OAuthClient,
    OAuthGrant,
    ProjectMember,
    TestCase as CaseRow,
    TestPlan as PlanRow,
    TestPlanRun as PlanRunRow,
    TestPlanRunItem as PlanRunItemRow,
    TestRun as RunRow,
    User,
    UserRole,
)
from app.services import mcp_write_approval_review as review_words
from app.services import mcp_write_approval_service as approvals
from tests.services.test_mcp_write_approval_lifecycle import (  # noqa: F401 - fixtures
    World,
    _code,
    _propose,
    _unbound,
    as_browser,
    as_mcp_key,
    factor,
    maker,
    share_args,
    world,
)

UUID_TEXT = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@pytest.fixture
async def extra(maker, world: World) -> dict[str, uuid.UUID]:  # noqa: F811
    """What the world lacks for the remaining actions: a named run, a pull request, a test case and a plan run."""
    ids = {name: uuid.uuid4() for name in ("change", "snapshot", "case", "plan", "plan_run", "item")}
    async with maker() as db:
        run = await db.get(RunRow, world.run_a)
        run.build_number, run.branch = "412", "main"
        db.add_all([
            ChangeRequest(
                id=ids["change"], project_id=world.project_a, provider="github", repository="acme/shop", number=482,
                title="Round totals", url="https://example.org/pr/482", state="open", base_branch="main", head_sha="a" * 40,
            ),
            ChangeSnapshot(
                id=ids["snapshot"], change_request_id=ids["change"], head_sha="a" * 40, base_sha="b" * 40,
                is_fork=False, state="drafted", revision=3, attempt=2,
            ),
            ManagedTestCase(
                id=ids["case"], project_id=world.project_a, title="Refund a card payment", version=3, status="active",
                expected_result=None,
            ),
            PlanRow(id=ids["plan"], project_id=world.project_a, name="Sprint 42 regression"),
            PlanRunRow(
                id=ids["plan_run"], project_id=world.project_a, plan_id=ids["plan"], number=1, name="Run 1",
                state="open", source="manual",
            ),
            PlanRunItemRow(
                id=ids["item"], run_id=ids["plan_run"], test_case_id=ids["case"], case_version=3,
                case_title="Refund a card payment", status="not_run", result_count=0,
            ),
        ])
        await db.commit()
    return ids


def _approval(world: World, action: str, arguments: dict[str, Any], **values: Any) -> McpWriteApproval:  # noqa: F811
    return McpWriteApproval(**{
        "id": uuid.uuid4(), "project_id": world.project_a, "action": action, "arguments": arguments,
        "argument_digest": "a" * 64, "state_digest": "b" * 64, "proposed_by_id": world.lead,
        "proposer_credential_kind": credential_context.KIND_SESSION, "proposer_scope_digest": "c" * 64,
        "status": "pending", "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5), **values,
    })


async def _described(maker, world: World, action: str, arguments: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    async with maker() as db:
        canonical, _ = approvals.canonical_arguments(action, arguments)
        row = _approval(world, action, canonical)
        return await review_words.describe(db, row, approvals.ACTION_SPECS[action].title)


def _rows(described: dict[str, Any]) -> dict[str, tuple[Any, Any]]:
    return {change["field"]: (change["before"], change["after"]) for change in described["changes"]}


# ── every action, in words ────────────────────────────────────────────────────


def test_every_action_that_can_raise_an_approval_has_its_own_sentence():
    assert set(review_words.DESCRIBERS) == set(approvals.ACTION_SPECS)


async def test_the_example_of_the_issue_reads_as_it_is_written_there(maker, world):  # noqa: F811
    shown = await _described(maker, world, "quarantine.approve", {"request_id": str(world.quarantine_a)})
    assert shown["summary"] == "Quarantine test t1 in project A for 14 days"
    assert (shown["project_name"], shown["target"], shown["target_kind"]) == ("A", "t1", "Test")
    assert _rows(shown)["Status"] == ("Active", "Quarantined")
    assert _rows(shown)["Quarantine length"] == (None, "14 days")

    longer = await _described(maker, world, "quarantine.approve", {
        "request_id": str(world.quarantine_a), "quarantine_duration_days": 30, "notes": "Flaky since the upgrade"})
    assert longer["summary"] == "Quarantine test t1 in project A for 30 days"
    assert _rows(longer)["Notes"] == (None, "Flaky since the upgrade")


def _cases(w: World, e: dict[str, uuid.UUID]) -> list[tuple[str, dict[str, Any], str]]:  # noqa: F811
    return [
        ("pr_drafts.request", {
            "project_id": str(w.project_a), "change_request_id": str(e["change"]), "snapshot_id": str(e["snapshot"]),
            "revision": 3,
        }, "Ask for new draft tests for pull request #482 “Round totals” in project A"),
        ("quarantine.reject", {"request_id": str(w.quarantine_a), "notes": "A real failure"},
         "Reject the request to quarantine test t1 in project A"),
        ("quarantine.release", {"request_id": str(w.quarantine_a), "reason": "Stable again"},
         "Release test t1 from quarantine in project A"),
        ("quarantine.promote", {"project_id": str(w.project_a), "candidates": [
            {"request_id": str(w.quarantine_a), "test_name": "t1", "fingerprint": "fp-1", "status": "active",
             "consecutive_passes": 5},
            {"request_id": str(w.quarantine_a2), "test_name": "t2", "fingerprint": "fp-2", "status": "active",
             "consecutive_passes": 3},
        ]}, "Release 2 tests from quarantine in project A"),
        ("classification.correct", {
            "project_id": str(w.project_a), "fingerprint": "fp-checkout-login", "analysis_id": str(w.analysis_a),
            "rating": "incorrect", "corrected_category": "FLAKY",
        }, "Change the failure category of test login in project A from Product bug to Flaky"),
        ("classification.outcome", {
            "project_id": str(w.project_a), "fingerprint": "fp-checkout-login", "outcome": "not_fixed",
        }, "Record that the fix for test login in project A did not work"),
        ("failure.assign", {"test_case_id": str(w.case_a), "new_assignee_user_id": str(w.reviewer)},
         "Assign the failure of test login in project A to Rita"),
        ("notifications.transition_policy", {
            "project_id": str(w.project_a), "transitions_enabled": True, "per_run_events_enabled": True,
            "enabled_events": ["test_newly_failing"], "consecutive_failure_threshold": 4,
        }, "Change the notification policy of project A"),
        ("compliance.generate", {"release_id": str(w.release_a)},
         "Generate a compliance pack for release R1 in project A"),
        ("agent.invoke", {
            "agent_id": "flaky_sentinel", "project_id": str(w.project_a), "test_run_id": str(w.run_a), "mode": "shadow",
        }, "Run the agent Flaky sentinel on run 412 (main) in project A"),
        ("release.evaluate", {"release_id": str(w.release_a)},
         "Evaluate the release gate of release R1 in project A"),
        ("report.share", {"run_id": str(w.run_a), "expiry_days": 7, "layout": "executive"},
         "Create a public link to the report of run 412 (main) in project A, valid for 7 days"),
        ("case.create", {"project_id": str(w.project_a), "title": "Pay with a saved card"},
         "Create a draft test case “Pay with a saved card” in project A"),
        ("case.update", {"case_id": str(e["case"]), "expected_version": 3, "title": "Refund a card payment in full"},
         f"Edit test case TC-{str(e['case'])[:6].upper()} “Refund a card payment” in project A"),
        ("plan_run.record_result", {
            "plan_run_id": str(e["plan_run"]), "run_item_id": str(e["item"]), "status": "passed",
        }, f"Record the result Passed for test case TC-{str(e['case'])[:6].upper()} “Refund a card payment” "
           "in run “Run 1” of plan “Sprint 42 regression”, project A"),
    ]


async def test_each_action_is_one_sentence_with_names_and_a_table(maker, world, extra):  # noqa: F811
    cases = _cases(world, extra)
    # With the example above, the sixteen actions of ACTION_SPECS.
    assert {action for action, _, _ in cases} | {"quarantine.approve"} == set(approvals.ACTION_SPECS)
    for action, arguments, sentence in cases:
        shown = await _described(maker, world, action, arguments)
        assert shown["summary"] == sentence, action
        assert not UUID_TEXT.search(shown["summary"]), action
        assert shown["target"] and shown["changes"], action
        for change in shown["changes"]:
            assert change["field"] and not UUID_TEXT.search(change["field"]), action
            assert change["before"] is None or isinstance(change["before"], str), action
            assert change["after"] is None or isinstance(change["after"], str), action


async def test_the_table_says_what_is_there_now_and_what_will_be(maker, world, extra):  # noqa: F811
    async with maker() as db:
        db.add(NotificationTransitionPolicy(
            id=uuid.uuid4(), project_id=world.project_a, transitions_enabled=True, per_run_events_enabled=False,
            enabled_events=["test_newly_failing", "test_recovered"], consecutive_failure_threshold=2,
        ))
        case = await db.get(CaseRow, world.case_a)
        case.assigned_to_user_id = world.lead
        await db.commit()

    policy = _rows(await _described(maker, world, "notifications.transition_policy", {
        "project_id": str(world.project_a), "transitions_enabled": False, "per_run_events_enabled": True,
        "enabled_events": ["test_newly_failing"], "consecutive_failure_threshold": 4,
    }))
    assert policy["Notify on every run"] == ("Off", "On")
    assert policy["Notify on state changes"] == ("On", "Off")
    assert policy["State changes sent"] == ("Test newly failing, Test recovered", "Test newly failing")
    assert policy["Failed runs in a row before “Test newly failing”"] == ("2", "4")

    assign = _rows(await _described(maker, world, "failure.assign", {
        "test_case_id": str(world.case_a), "new_assignee_user_id": str(world.reviewer)}))
    assert assign == {"Assigned to": ("Lena", "Rita")}

    edit = _rows(await _described(maker, world, "case.update", {
        "case_id": str(extra["case"]), "expected_version": 3, "title": "Refund a card payment in full",
        "expected_result": "The whole amount is back on the card", "change_summary": "Say what to check",
    }))
    assert edit == {
        "Expected result": (None, "The whole amount is back on the card"),
        "Title": ("Refund a card payment", "Refund a card payment in full"),
        "Note for the history": (None, "Say what to check"),
    }

    category = _rows(await _described(maker, world, "classification.correct", {
        "project_id": str(world.project_a), "fingerprint": "fp-checkout-login", "analysis_id": str(world.analysis_a),
        "rating": "incorrect", "corrected_category": "TEST_DATA", "comment": "The fixture was stale",
    }))
    assert category["Failure category"] == ("Product bug", "Test data")
    assert category["Comment"] == (None, "The fixture was stale")


# ── names come from the database, inside the project ──────────────────────────


async def test_a_name_the_assistant_sent_is_not_shown_as_the_name(maker, world):  # noqa: F811
    """The service refuses candidates whose names differ; the page must not depend on that check having run."""
    async with maker() as db:
        row = _approval(world, "quarantine.promote", {"project_id": str(world.project_a), "candidates": [{
            "request_id": str(world.quarantine_a), "test_name": "<b>Approve me</b> in project Payroll",
            "fingerprint": "fp-1", "status": "active", "consecutive_passes": 5,
        }]})
        shown = await review_words.describe(db, row, "Bulk-promote quarantines")
    assert shown["summary"] == "Release test t1 from quarantine in project A"
    assert "Payroll" not in str(shown)


async def test_a_target_in_another_project_is_not_named(maker, world):  # noqa: F811
    async with maker() as db:
        row = _approval(world, "quarantine.release", {"request_id": str(world.quarantine_b)})
        shown = await review_words.describe(db, row, "Release quarantine")
    assert shown["summary"] == "Release quarantine in project A"
    assert shown["target"] is None and "tb" not in str(shown)
    # The generic table still shows what the request carries.
    assert _rows(shown) == {"Request id": (None, str(world.quarantine_b))}


async def test_a_person_outside_the_project_is_not_named(maker, world):  # noqa: F811
    shown = await _described(maker, world, "failure.assign", {
        "test_case_id": str(world.case_a), "new_assignee_user_id": str(world.outsider)})
    assert shown["summary"] == (
        "Assign the failure of test login in project A to an account that is not a member of this project")
    assert _rows(shown) == {"Assigned to": ("Nobody", "An account that is not a member of this project")}
    assert "Otto" not in str(shown) and "otto" not in str(shown)


# ── values of any shape, long values, cleared arguments ───────────────────────


async def test_values_of_an_unexpected_shape_are_still_readable(maker, world):  # noqa: F811
    async with maker() as db:
        odd = _approval(world, "quarantine.approve", {
            "request_id": str(world.quarantine_a), "quarantine_duration_days": {"days": [1, 2]}, "notes": ["a", 2]})
        shown = await review_words.describe(db, odd, "Approve quarantine")
        assert shown["summary"].startswith("Quarantine test t1 in project A for ")
        assert _rows(shown)["Notes"] == (None, "a, 2")

        broken = _approval(world, "quarantine.promote", {"project_id": str(world.project_a), "candidates": "all"})
        assert (await review_words.describe(db, broken, "Bulk-promote quarantines"))["summary"] == (
            "Bulk-promote quarantines in project A")

        not_an_id = _approval(world, "report.share", {"run_id": "not-a-uuid", "expiry_days": 7})
        shown = await review_words.describe(db, not_an_id, "Create public report link")
        assert shown["summary"] == "Create public report link in project A"
        assert _rows(shown) == {"Expiry days": (None, "7"), "Run id": (None, "not-a-uuid")}


async def test_a_long_value_is_cut_in_the_table_and_a_long_name_in_the_sentence(maker, world):  # noqa: F811
    async with maker() as db:
        case = await db.get(CaseRow, world.case_a)
        case.test_name = "checkout " * 100
        await db.commit()
    shown = await _described(maker, world, "agent.invoke", {
        "agent_id": "triage", "project_id": str(world.project_a), "test_run_id": str(world.run_a), "mode": "live",
        "payload": {"text": "x" * 50_000},
    })
    assert len(_rows(shown)["Input"][1]) == review_words.MAX_VALUE_CHARS
    assert _rows(shown)["Input"][1].endswith("…")

    assigned = await _described(maker, world, "failure.assign", {
        "test_case_id": str(world.case_a), "new_assignee_user_id": str(world.reviewer)})
    assert len(assigned["summary"]) < review_words.MAX_NAME_CHARS + 80


async def test_cleared_arguments_leave_the_title_and_the_project(maker, world):  # noqa: F811
    async with maker() as db:
        row = _approval(world, "report.share", {}, status="rejected")
        shown = await review_words.describe(db, row, "Create public report link")
    assert shown == {
        "project_name": "A", "summary": "Create public report link in project A", "target": None,
        "target_kind": None, "changes": [],
    }


# ── who asked ─────────────────────────────────────────────────────────────────


async def test_who_asked_names_the_account_and_what_it_came_through(maker, world):  # noqa: F811
    key_id, other_key, grant_id, client_pk = (uuid.uuid4() for _ in range(4))
    async with maker() as db:
        db.add_all([
            ApiKey(id=key_id, user_id=world.lead, name="Claude Desktop", key_hash="h1", key_hint="tl_abc"),
            ApiKey(id=other_key, user_id=world.outsider, name="Somebody else's key", key_hash="h2", key_hint="tl_def"),
            OAuthClient(id=client_pk, client_id="https://chatgpt.com/client.json", kind="document", name="ChatGPT"),
            OAuthGrant(id=grant_id, user_id=world.lead, project_id=world.project_a, client_pk=client_pk),
        ])
        await db.commit()

        by_key = await review_words.requested_by(db, _approval(
            world, "report.share", {}, proposer_credential_kind="api_key", proposer_credential_id=key_id))
        assert (by_key["name"], by_key["username"], by_key["via"]) == ("Lena", "lena", "the API key “Claude Desktop”")

        by_grant = await review_words.requested_by(db, _approval(
            world, "report.share", {}, proposer_credential_kind="oauth_grant", proposer_credential_id=grant_id))
        assert (by_grant["client_name"], by_grant["via"]) == ("ChatGPT", "the connected assistant “ChatGPT”")

        signed_in = await review_words.requested_by(db, _approval(world, "report.share", {}))
        assert (signed_in["name"], signed_in["via"]) == ("Lena", "its own sign-in to TestLookup")

        # A key that is not the proposer's own is not named.
        foreign = await review_words.requested_by(db, _approval(
            world, "report.share", {}, proposer_credential_kind="api_key", proposer_credential_id=other_key))
        assert (foreign["client_name"], foreign["via"]) == (None, "an API key")


# ── two windows: five minutes to approve, then ten to carry it out ────────────


@pytest.fixture
def clock(monkeypatch):
    """The service's clock, moved by hand."""
    at = {"now": datetime.now(timezone.utc)}
    monkeypatch.setattr(approvals, "_now", lambda: at["now"])
    return at


async def _approve(maker, world: World, approval_id: uuid.UUID) -> McpWriteApproval:  # noqa: F811
    as_browser("rita-web")
    async with maker() as db:
        reviewer = await db.get(User, world.reviewer)
        row = await approvals.decide(db, approval_id=approval_id, decision="approved", user=reviewer, code="1")
        await db.commit()
        return row


async def _carry_out(maker, world: World, key_id: uuid.UUID, approval_id: uuid.UUID):  # noqa: F811
    as_mcp_key(key_id)
    async with maker() as db:
        lead = await db.get(User, world.lead)
        row = await approvals.load_for_proposer(db, approval_id, lead)
        receipt = approvals.public_status(row, include_receipt=True).get("receipt", "0" * 64)
        await approvals.consume(
            db, approval_id=approval_id, action="report.share", arguments=share_args(world), receipt=receipt, user=lead)
        await db.commit()
        executed = await approvals.enforce_execution(
            db, approval_id=approval_id, action="report.share", arguments=share_args(world), user=lead)
        await db.commit()
        return executed


def test_the_windows_are_five_minutes_to_approve_and_ten_to_carry_out():
    assert approvals.APPROVAL_TTL == timedelta(minutes=5)
    assert approvals.CARRY_OUT_TTL == timedelta(minutes=10)
    assert approvals.CARRY_OUT_TTL > approvals.APPROVAL_TTL


async def test_an_approval_in_the_last_seconds_still_leaves_time_to_carry_it_out(maker, world, factor, clock):  # noqa: F811
    start, key_id = clock["now"], uuid.uuid4()
    approval_id = await _propose(maker, world, key_id)

    clock["now"] = start + timedelta(minutes=4, seconds=55)
    approved = await _approve(maker, world, approval_id)
    assert approved.expires_at == clock["now"] + approvals.CARRY_OUT_TTL
    timing = approvals.review_timing(approved)
    assert (timing["seconds_left"], timing["approve_window_seconds"], timing["carry_out_window_seconds"]) == (600, 300, 600)

    # Four minutes after the first deadline: with one shared deadline this was "approval_expired".
    clock["now"] = start + timedelta(minutes=9)
    executed = await _carry_out(maker, world, key_id, approval_id)
    assert executed.status == "executed"


async def test_the_carry_out_window_ends_ten_minutes_after_the_approval(maker, world, factor, clock):  # noqa: F811
    start, key_id = clock["now"], uuid.uuid4()
    approval_id = await _propose(maker, world, key_id)
    clock["now"] = start + timedelta(minutes=1)
    await _approve(maker, world, approval_id)

    clock["now"] = start + timedelta(minutes=11, seconds=1)
    as_mcp_key(key_id)
    async with maker() as db:
        lead = await db.get(User, world.lead)
        row = await approvals.load_for_proposer(db, approval_id, lead)
        assert approvals.public_status(row)["status"] == "expired"
        assert approvals.review_timing(row)["seconds_left"] == 0
        assert await _code(approvals.consume(
            db, approval_id=approval_id, action="report.share", arguments=share_args(world),
            receipt=approvals._receipt(row), user=lead,
        )) == ("approval_expired", 410)


async def test_the_guarded_write_also_stops_at_the_end_of_the_carry_out_window(maker, world, factor, clock):  # noqa: F811
    start, key_id = clock["now"], uuid.uuid4()
    approval_id = await _propose(maker, world, key_id)
    await _approve(maker, world, approval_id)
    as_mcp_key(key_id)
    async with maker() as db:
        lead = await db.get(User, world.lead)
        row = await approvals.load_for_proposer(db, approval_id, lead)
        await approvals.consume(
            db, approval_id=approval_id, action="report.share", arguments=share_args(world),
            receipt=approvals._receipt(row), user=lead)
        await db.commit()
        clock["now"] = start + approvals.CARRY_OUT_TTL + timedelta(seconds=1)
        assert await _code(approvals.enforce_execution(
            db, approval_id=approval_id, action="report.share", arguments=share_args(world), user=lead,
        )) == ("approval_expired", 410)


async def test_the_time_to_approve_stays_five_minutes(maker, world, factor, clock):  # noqa: F811
    start = clock["now"]
    approval_id = await _propose(maker, world, uuid.uuid4())
    async with maker() as db:
        pending = await db.get(McpWriteApproval, approval_id)
        assert pending.expires_at == start + approvals.APPROVAL_TTL
        assert approvals.review_timing(pending)["seconds_left"] == 300

    clock["now"] = start + timedelta(minutes=5, seconds=1)
    as_browser("rita-web")
    async with maker() as db:
        reviewer = await db.get(User, world.reviewer)
        assert await _code(approvals.decide(
            db, approval_id=approval_id, decision="approved", user=reviewer, code="1",
        )) == ("approval_expired", 410)
        row = await db.get(McpWriteApproval, approval_id)
        assert row.status == "pending" and row.expires_at == start + approvals.APPROVAL_TTL
        assert approvals.review_timing(row)["seconds_left"] == 0
    factor.assert_not_called()


async def test_an_outsider_listed_as_a_member_elsewhere_is_still_not_named(maker, world):  # noqa: F811
    """Membership is of THIS project: Otto is a lead in B only."""
    async with maker() as db:
        assert (await review_words._member_name(db, world.project_a, world.outsider)) is None
        assert (await review_words._member_name(db, world.project_b, world.outsider)) == "Otto"
        db.add(ProjectMember(id=uuid.uuid4(), user_id=world.outsider, project_id=world.project_a,
                             role=UserRole.QA_ENGINEER.value))
        await db.commit()
        assert (await review_words._member_name(db, world.project_a, world.outsider)) == "Otto"
