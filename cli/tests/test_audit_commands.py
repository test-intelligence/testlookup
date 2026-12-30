"""``testlookup audit verify`` and ``audit verify-export`` (TM-4 A4): what they print, and exit codes a job can trust.

0: everything matches. 1: something was changed. 2: no answer. A refused sign-in, a missing permission and a time-out
keep their own codes, so a scheduled check never reads "the server was down" as "the records were changed".

The exported file is built here in the server's shape, signed with a FIXED Ed25519 seed (no private key is committed);
``backend/tests/test_audit_export_cli_parity.py`` checks the same verifier against files the server's code writes.
"""
from __future__ import annotations

import base64
import hashlib
import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from typer.testing import CliRunner

from testlookup_cli import audit_verify, client
from testlookup_cli.app import app
from testlookup_cli.commands import audit as audit_commands
from testlookup_cli.errors import CLIError, map_http_error

INTEGRITY = "/api/v1/admin/maintenance/audit-integrity"
PROJECT = "11111111-1111-4111-8111-111111111111"


def run(*args):
    return CliRunner().invoke(app, list(args), env={"COLUMNS": "200"})


# ── verify ──────────────────────────────────────────────────────────────────


def _table(name="test_case_audit_logs", *problems, count=None):
    return {
        "table": name, "checkpoints": 3, "entries_covered": 1200, "entries_not_yet_covered": 4,
        "covered_through": "2026-12-29T10:00:00Z", "problem_count": len(problems) if count is None else count,
        "problems": list(problems),
    }


PROBLEM = {"seq": 2, "problem": "rows_missing", "message": "1 of 400 entries are missing.",
           "from": "2026-12-01T09:00:00Z", "to": "2026-12-01T10:00:00Z"}


def _state(*tables, running=False, error=None):
    last = {"checked_at": "2026-12-29T11:00:00Z", "intact": not any(t["problem_count"] for t in tables), "tables": list(tables)}
    return {"sealing": True, "running": running, "started_at": None, "error": error, "last": last if tables else None}


@pytest.fixture
def server(monkeypatch):
    """Answers the start, then each read, in order."""
    class Server:
        answers: list = []
        calls: list = []

    seen = Server()
    seen.answers, seen.calls = [], []

    async def request(method, path, **_kw):
        seen.calls.append((method, path))
        answer = seen.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(client, "request", request)
    monkeypatch.setattr(audit_commands, "POLL_SECONDS", 0)
    return seen


def test_verify_starts_a_check_waits_for_it_and_prints_each_table(server):
    # The answer of an earlier check is there while the new one runs: it is not taken for the new one's.
    stale = {**_state(_table(problems := "identity_events")), "running": True}
    server.answers = [stale, stale, _state(_table(), _table("test_signatures"))]
    result = run("audit", "verify")
    assert result.exit_code == 0, result.output
    assert server.calls == [("POST", f"{INTEGRITY}/check"), ("GET", INTEGRITY), ("GET", INTEGRITY)]
    assert result.stdout.splitlines() == [
        "OK: changes in test management: 1,200 entries in 3 checkpoints match, 4 newer entries are not covered yet",
        "OK: signatures: 1,200 entries in 3 checkpoints match, 4 newer entries are not covered yet",
    ]
    assert problems not in result.stdout


def test_verify_prints_every_period_that_no_longer_matches_and_exits_1(server):
    server.answers = [_state(_table("identity_events", PROBLEM), _table("test_case_audit_logs", PROBLEM, count=3))]
    result = run("audit", "verify")
    assert result.exit_code == 1
    assert result.stdout.splitlines() == [
        "CHANGED: sign-ins: 1 problem in 1,200 entries in 3 checkpoints",
        "  2026-12-01T09:00:00Z to 2026-12-01T10:00:00Z (checkpoint 2): 1 of 400 entries are missing.",
        "CHANGED: changes in test management: 3 problems in 1,200 entries in 3 checkpoints",
        "  2026-12-01T09:00:00Z to 2026-12-01T10:00:00Z (checkpoint 2): 1 of 400 entries are missing.",
        "  and 2 more",
    ]


def test_verify_as_json_is_one_document(server):
    server.answers = [_state(_table("test_case_audit_logs", PROBLEM))]
    result = run("audit", "verify", "--json")
    assert result.exit_code == 1 and json.loads(result.stdout)["tables"][0]["problems"] == [PROBLEM]


@pytest.mark.parametrize(("answer", "code", "said"), [
    (map_http_error(401), 3, "Authentication failed"),
    (map_http_error(403), 4, "Permission denied"),
    (map_http_error(503, "The task queue is unavailable"), 2, "The task queue is unavailable"),
    (CLIError("the server could not be reached"), 2, "could not be reached"),
    (_state(error="The check stopped with an error (OSError). Start it again."), 2, "NO ANSWER: The check stopped"),
], ids=["signed out", "not an administrator", "no worker", "unreachable", "stopped"])
def test_no_answer_is_never_exit_1(server, answer, code, said):
    server.answers = [answer]
    result = run("audit", "verify")
    assert (result.exit_code, result.stdout) == (code, ""), result.output
    assert said in result.stderr


@pytest.mark.parametrize("as_json", [(), ("--json",)])
def test_no_checkpoint_at_all_is_no_answer_and_never_a_match(server, as_json):
    """Signed checkpoints are off by default: a scheduled job must not read "nothing to compare" as "all is well"."""
    empty = {"checkpoints": 0, "entries_covered": 0, "entries_not_yet_covered": 90}
    server.answers = [_state({**_table(), **empty}, {**_table("test_signatures"), **empty})]
    result = run("audit", "verify", *as_json)
    assert (result.exit_code, result.stdout) == (2, ""), result.output
    assert "AUDIT_SEAL_ENABLED=true" in result.stderr


def test_a_problem_without_a_checkpoint_is_still_a_problem(server):
    server.answers = [_state({**_table("identity_events", PROBLEM), "checkpoints": 0})]
    assert run("audit", "verify").exit_code == 1


def test_a_failed_check_is_not_answered_with_the_one_before(server):
    server.answers = [_state(_table(), error="The check stopped with an error (OSError). Start it again.")]
    result = run("audit", "verify")
    assert result.exit_code == 2 and "OK" not in result.output


def test_verify_stops_waiting_after_the_time_given(server):
    server.answers = [_state(running=True)] * 3
    result = run("audit", "verify", "--timeout", "0")
    assert result.exit_code == 6 and "has not finished after 0 seconds" in result.stderr


# ── verify-export ───────────────────────────────────────────────────────────


def _private(seed=5):
    return Ed25519PrivateKey.from_private_bytes(bytes([seed]) * 32)


def _pem(seed=5):
    return _private(seed).public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def _key_id(seed=5):
    raw = _private(seed).public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return "k-" + hashlib.sha256(raw).hexdigest()[:16]


def _export(*, signed=True):
    entries = [{"id": "e1", "action": "updated", "new_values": {"title": "Zahlung ü"}}, {"id": "e2", "action": "deleted"}]
    manifest = {"kind": audit_verify.KIND, "project_id": PROJECT, "row_count": 2, "filters": {}, "seal": None,
                "sha256": audit_verify.entries_digest(entries), "exported_at": "2026-12-29T10:00:00+00:00"}
    signature = None
    if signed:
        digest = hashlib.sha256(audit_verify.canonical_json_bytes(manifest)).hexdigest()
        statement = f"testlookup-test-management-audit-v1\n{PROJECT}\n{digest}\n{_key_id()}\n".encode()
        signature = {"algorithm": "ed25519", "statement": "testlookup-test-management-audit-v1", "manifest_sha256": digest,
                     "key_id": _key_id(), "signature": base64.b64encode(_private().sign(statement)).decode()}
    return {"manifest": manifest, "signature": signature, "entries": entries}


@pytest.fixture
def check(tmp_path):
    def _check(document, *args, key=None):
        path = tmp_path / "audit.json"
        path.write_bytes(document if isinstance(document, bytes) else json.dumps(document).encode())
        if key is not None:
            (tmp_path / "key.pem").write_bytes(key)
            args = (*args, "--public-key", str(tmp_path / "key.pem"))
        return run("audit", "verify-export", str(path), *args)
    return _check


def test_an_untouched_export_verifies_offline(check):
    result = check(_export(), key=_pem())
    assert (result.exit_code, result.stdout) == (0, f"OK: 2 entries match; signature valid (key {_key_id()})\n")
    unchecked = check(_export())
    assert unchecked.exit_code == 0 and "signature not checked (no --public-key)" in unchecked.stdout
    # An editor on Windows may have put a byte order mark in front of it.
    assert check(b"\xef\xbb\xbf" + json.dumps(_export()).encode(), key=_pem()).exit_code == 0


def _changed(change):
    document = _export()
    change(document)
    return document


@pytest.mark.parametrize(("change", "said"), [
    (lambda d: d["entries"][0].update(action="created"), "an entry was changed after the export"),
    (lambda d: d["entries"].pop(), "the export had 2 entries and the file holds 1"),
    (lambda d: d["entries"].reverse(), "an entry was changed after the export"),
    (lambda d: d["manifest"].update(filters={"action": ["updated"]}), "the signature does not match the file"),
    (lambda d: d["signature"].update(signature="AAAA"), "the signature does not match the file"),
    (lambda d: d.update(signature=None), "carries no signature to check"),
], ids=["edited", "removed", "reordered", "filters edited", "signature replaced", "signature removed"])
def test_a_changed_export_is_exit_1(check, change, said):
    result = check(_changed(change), key=_pem())
    assert result.exit_code == 1 and said in result.stdout, result.output


@pytest.mark.parametrize("change", [
    lambda d: d["signature"].update(algorithm="none"),
    lambda d: d["signature"].update(statement="testlookup-compliance-pack-v1"),
    lambda d: d["signature"].update(signature=None),
    lambda d: d.update(signature={}),
], ids=["another algorithm", "another kind of file", "no value", "empty"])
@pytest.mark.parametrize("key", [None, _pem()], ids=["without a key", "with the key"])
def test_a_signature_of_another_shape_is_never_taken_for_a_good_one(check, change, key):
    result = check(_changed(change), key=key)
    assert result.exit_code == 1 and result.stdout == "CHANGED: the signature does not match the file\n", result.output


def test_a_file_that_lists_more_entries_than_it_holds_is_exit_1(check):
    short = _export(signed=False)
    short["manifest"]["row_count"] = 5
    result = check(short)
    assert (result.exit_code, result.stdout) == (1, "CHANGED: the export had 5 entries and the file holds 2\n")


def test_entries_and_digest_forged_together_need_the_key_to_be_seen(check):
    def forge(document):
        document["entries"][0]["action"] = "created"
        document["manifest"]["sha256"] = audit_verify.entries_digest(document["entries"])
    # The stored signature no longer fits the manifest, whether or not a key is given.
    assert check(_changed(forge)).exit_code == 1
    unsigned = _changed(forge)
    unsigned["signature"] = None
    result = check(unsigned)
    assert result.exit_code == 0 and "not signed, so it proves only that it is complete" in result.stdout
    assert check(unsigned, key=_pem()).exit_code == 1


def test_another_deployments_key_is_exit_1(check):
    result = check(_export(), key=_pem(9))
    assert result.exit_code == 1 and f"signed with key {_key_id()}, not with --public-key" in result.stdout


@pytest.mark.parametrize("content", [
    b"\xef\xbb\xbfcreated_at,id\n", b"\xff\xfe", b"[]", b'{"manifest": {"kind": "another"}, "entries": []}',
], ids=["the CSV export", "not text", "a list", "another file"])
def test_a_file_of_another_kind_is_exit_2(check, content):
    result = check(content)
    assert result.exit_code == 2 and result.stderr.startswith("NO ANSWER: ") and result.stdout == ""


def test_an_unreadable_file_or_key_is_exit_2(check, tmp_path):
    missing = run("audit", "verify-export", str(tmp_path / "gone.json"))
    assert missing.exit_code == 2 and "could not read" in missing.stderr
    for not_a_key in (b"not a key", b"\xff\xfe\x00"):
        result = check(_export(), key=not_a_key)
        assert result.exit_code == 2 and result.stderr.startswith("NO ANSWER: ")


def test_verify_export_as_json(check):
    good, bad = check(_export(), "--json", key=_pem()), check(_changed(lambda d: d["entries"].pop()), "--json")
    assert (good.exit_code, json.loads(good.stdout)["verified"]) == (0, True)
    assert (bad.exit_code, json.loads(bad.stdout)["verified"]) == (1, False)
