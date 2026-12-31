"""TM-4 A5: what a signature covers, who may give one, and that no decision goes around it.

The decisions themselves run against a real database in
``tests/integration/test_test_signatures_postgres.py``.
"""
from __future__ import annotations

import ast
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.models import schemas
from app.models.postgres import (
    TestBaseline as BaselineRow,
    TestCaseVersion as CaseVersionRow,
    TestStrategyVersion as StrategyVersionRow,
)
from app.services import test_signature_service as signatures
from app.services import test_signature_vocab as vocab

APP = Path(__file__).resolve().parents[1] / "app"


# ── what is signed ───────────────────────────────────────────────────────────


def _version(**changed):
    row = SimpleNamespace(**{name: None for name in signatures.CASE_FIELDS}, parameters=[], label=None, custom_fields=None, file_ids=None,
                          external_ref=None)
    values = {"test_case_id": uuid.UUID(int=1), "version": 3, "title": "Pay by card", "status": "approved",
              "tags": ["pay"], "steps": [{"step_number": 1, "action": "Pay"}], **changed}
    for name, value in values.items():
        setattr(row, name, value)
    return row


def _digest(row) -> str:
    return signatures.digest_of(vocab.CASE, signatures.case_facts(row))


def test_every_signed_field_changes_the_digest_and_a_label_does_not():
    before = _digest(_version())
    assert re.fullmatch(r"[0-9a-f]{64}", before)
    assert _digest(_version()) == before
    for name in signatures.CASE_FIELDS:
        assert _digest(_version(**{name: "something else"})) != before, name
    assert _digest(_version(label="Release 2.4")) == before


def test_a_masked_value_is_not_in_the_digest_and_its_name_is():
    def with_parameter(name, value, masked):
        return _digest(_version(parameters=[{"name": name, "value": value, "masked": masked}]))

    assert with_parameter("card", "4111", True) == with_parameter("card", "4222", True)
    assert with_parameter("card", "4111", False) != with_parameter("card", "4222", False)
    assert with_parameter("card", "4111", True) != with_parameter("iban", "4111", True)


def test_custom_fields_are_signed_where_there_are_some():
    """A version from before they existed keeps the digest it was signed with (TM-6 L3)."""
    plain = signatures.case_facts(_version())
    assert "custom_fields" not in plain and signatures.case_facts(_version(custom_fields={})) == plain
    chrome, safari = (signatures.case_facts(_version(custom_fields={"browser": one})) for one in ("Chrome", "Safari"))
    assert len({signatures.digest_of("case", facts) for facts in (plain, chrome, safari)}) == 3


def test_files_are_signed_where_there_are_some():
    """As with the custom fields (TM-6 L4)."""
    plain = signatures.case_facts(_version())
    assert "file_ids" not in plain and signatures.case_facts(_version(file_ids=[])) == plain
    one, other = (signatures.case_facts(_version(file_ids=[name])) for name in ("a", "b"))
    assert len({signatures.digest_of("case", facts) for facts in (plain, one, other)}) == 3


def test_the_name_in_another_system_is_signed_where_there_is_one():
    """As with the custom fields (TM-2 E1)."""
    plain = signatures.case_facts(_version())
    assert "external_ref" not in plain
    one, other = (signatures.case_facts(_version(external_ref=ref)) for ref in ("testrail:C1", "testrail:C2"))
    assert len({signatures.digest_of("case", facts) for facts in (plain, one, other)}) == 3


def test_the_digest_does_not_depend_on_the_time_zone_or_the_order_of_the_keys():
    moment = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    other = moment.astimezone(timezone(timedelta(hours=5)))
    assert signatures.digest_of("x", {"a": 1, "at": moment}) == signatures.digest_of("x", {"at": other, "a": 1})
    assert signatures.digest_of("x", {"a": 1}) != signatures.digest_of("y", {"a": 1})


@pytest.mark.parametrize("model, covered, left_out", [
    (CaseVersionRow, (*signatures.CASE_FIELDS, "parameters", "custom_fields", "file_ids", "external_ref"),
     # who saved it and when, how it came about, what is set on it later, ids beside a name that is signed, and the
     # folder it was in (TM-6: a move to another folder is no change of the case)
     {"id", "changed_by_id", "created_at", "change_type", "changed_fields", "change_summary", "source", "label",
      "assignee_id", "test_suite_id", "folder_id"}),
    (StrategyVersionRow, signatures.STRATEGY_FIELDS,
     {"id", "changed_by_id", "created_at", "change_type", "changed_fields", "change_summary", "source"}),
    (BaselineRow, signatures.BASELINE_FIELDS,
     # the project, people and other rows it points at, a digest that is made again from the items, and the
     # digest an imported baseline had in the project it came from (set by the import only; signatures do not travel)
     {"project_id", "release_id", "source_filter", "source_plan_id", "supersedes_id", "content_digest",
      "source_content_digest", "created_by_id", "created_at"}),
])
def test_a_new_column_is_either_signed_or_left_out_on_purpose(model, covered, left_out):
    columns = {column.name for column in model.__table__.columns}
    assert columns == set(covered) | left_out


# ── who signs ────────────────────────────────────────────────────────────────


async def test_a_signature_counts_for_the_person_who_gave_it_only():
    signing = signatures.Signing(signer_id=uuid.uuid4(), meaning="approved", method="password")
    await signatures.require_signature(None, uuid.uuid4(), signing, SimpleNamespace(id=signing.signer_id))
    with pytest.raises(HTTPException) as refused:
        await signatures.require_signature(None, uuid.uuid4(), signing, SimpleNamespace(id=uuid.uuid4()))
    assert refused.value.status_code == 403


def test_only_the_check_of_the_person_makes_a_signing():
    """``Signing`` says "this person was just checked": nothing else in the application may say so."""
    makers = set()
    for path in APP.rglob("*.py"):
        for scope, call in _calls(path):
            if _name(call.func) == "Signing":
                makers.add((path.name, scope))
    assert makers == {("test_signature_service.py", "check_signer")}


# ── the request ──────────────────────────────────────────────────────────────

SIGNED = {"meaning": "approved", "method": "password", "proof": "a phrase"}


@pytest.mark.parametrize("model, body, names", [
    (schemas.ReviewActionRequest, {"action": "approve"}, {"expected_version": 1}),
    (schemas.TestStrategyUpdate, {"status": "approved"}, {"expected_version": 1}),
    (schemas.RejectCaseRequest, {"reason": "Wrong"}, {"expected_version": 1}),
    (schemas.TestPlanRunClose, {}, {"expected_digest": "0" * 64}),
    (schemas.TestBaselineCreate, {"project_id": str(uuid.uuid4()), "name": "R", "source": {"kind": "filter"}},
     {"expected_digest": "0" * 64}),
])
def test_a_signature_says_what_was_read(model, body, names):
    assert model.model_validate(body).signature is None
    with pytest.raises(ValidationError) as refused:
        model.model_validate({**body, "signature": SIGNED})
    assert next(iter(names)) in str(refused.value)
    assert model.model_validate({**body, **names, "signature": SIGNED}).signature.meaning == "approved"


def test_the_proof_is_not_in_the_text_of_a_request():
    request = schemas.ReviewActionRequest(action="approve", expected_version=1, signature=SIGNED)
    assert "a phrase" not in repr(request) and "a phrase" not in str(request.model_dump())
    assert "a phrase" not in request.model_dump_json()


# ── no decision goes around it ───────────────────────────────────────────────


def _name(node) -> str:
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def _calls(path: Path):
    """``(the function it is in, the call)`` for every call in the module."""
    for scope in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for node in ast.walk(scope):
                if isinstance(node, ast.Call):
                    yield scope.name, node


def _writes(scope) -> set[str]:
    """The signed decisions this function makes."""
    found = set()
    for node in ast.walk(scope):
        if isinstance(node, ast.Call):
            if _name(node.func) == "TestBaseline":
                found.add("baseline")
            # Which change is saved is decided at run time: it can be an approval.
            if _name(node.func) == "_stage_change" and not re.fullmatch(
                r"LifecycleAction\.(?!APPROVE|REJECT)\w+", ast.unparse(node.args[3])):
                found.add("case")
            if _name(node.func) == "record_strategy_version" and _name(node.args[3]) not in ("CREATED", "RESTORED"):
                found.add("strategy")
        if isinstance(node, ast.Assign):
            for target in node.targets:
                text = f"{ast.unparse(target)} = {ast.unparse(node.value)}"
                if re.fullmatch(r"run\.state = (vocab\.)?CLOSED", text):
                    found.add("run")
                if re.fullmatch(r"(test_case|case|managed)\.(status|approved_at|approved_by_id) = (?!None).*", text):
                    found.add("case written")
                if re.fullmatch(r"strategy\.approved_\w+ = (?!None).*", text):
                    found.add("approval written")
    return found


WRITERS = {
    "case written": "test_case_lifecycle_service.py:_stage_change",
    "approval written": "test_strategy_history_service.py:record_strategy_version",
}


def test_every_function_that_makes_a_signed_decision_asks_for_the_signature_and_records_it():
    """A second way to approve a case or a strategy, freeze a baseline or close a run would be a way around the
    setting. The scan reads the whole application, so a new one is reported here."""
    deciders: dict[str, set[str]] = {}
    for path in APP.rglob("*.py"):
        for scope in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)) and (made := _writes(scope)):
                where = f"{path.name}:{scope.name}"
                deciders[where] = made
                if made & set(WRITERS):
                    # Writes the change its caller names: every caller that can name one of these is found above.
                    assert {WRITERS[one] for one in made} == {where}
                    continue
                calls = [node for node in ast.walk(scope) if isinstance(node, ast.Call)]
                asked = [ast.unparse(node.args[2]) for node in calls if _name(node.func) == "require_signature"]
                # Without a signature to hand on, the call refuses wherever one is required: there is none to record.
                needed = {"require_signature"} if asked == ["None"] else {"require_signature", "sign"}
                missing = needed - {_name(node.func) for node in calls}
                assert not missing, f"{where} makes a {made} decision without {missing}"
    found = set().union(*deciders.values())
    assert found == {"baseline", "strategy", "run", "case", *WRITERS}, f"the scan no longer sees them: {deciders}"


def test_an_approval_or_a_rejection_is_always_the_lifecycle_service_s():
    """Every other caller goes through ``transition``, and hands on the signature it was given."""
    callers = set()
    for path in APP.rglob("*.py"):
        for scope, call in _calls(path):
            text = ast.unparse(call)
            if _name(call.func) not in ("transition", "auto_claim_and_decide", "apply_review_action", "reject_case") and not (
                    _name(call.func) == "_reject" and path.name == "rag_generation.py"):
                continue
            decides = _name(call.func) != "transition" or re.search(
                r"LifecycleAction\.(APPROVE|REJECT)\b|, action\b|payload\.action", text)
            if decides:
                assert "signing=signing" in text, f"{path.name}:{scope} drops the signature: {text}"
                callers.add(f"{path.name}:{scope}")
    assert len(callers) >= 5, f"the scan no longer sees them: {callers}"
