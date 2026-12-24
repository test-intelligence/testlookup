"""Commands no test had run: keys, deep, tests, reports, projects get, intelligence
refresh, activity types/export, compliance packs, Jira defects and investigations.

Each test runs the command line through the app against a stubbed API and checks what
a user or a CI job relies on: the request sent, the text or document printed, and the
exit code. ``client.request`` is the seam, so nothing opens a socket.
"""
from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from testlookup_cli import client
from testlookup_cli.app import app
from testlookup_cli.errors import map_http_error

PROJECT = "11111111-1111-4111-8111-111111111111"
RELEASE = "66666666-6666-4666-8666-666666666666"


class Api:
    """Answers by path suffix; records every call."""

    def __init__(self):
        self.calls: list[dict] = []
        self.answers: dict[str, object] = {}

    def _answer(self, method, path, params, body):
        self.calls.append({"method": method, "path": path, "params": params, "json": body})
        for suffix, answer in self.answers.items():
            if path.endswith(suffix):
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise AssertionError(f"unexpected request {method} {path}")

    async def request(self, method, path, *, params=None, json_body=None, **_kw):
        return self._answer(method, path, params, json_body)

    async def download(self, path, *, params=None, **_kw):
        return self._answer("DOWNLOAD", path, params, None)


@pytest.fixture
def api(monkeypatch):
    fake = Api()
    monkeypatch.setattr(client, "request", fake.request)
    monkeypatch.setattr(client, "download", fake.download)
    return fake


def run(*args, stdin=None):
    return CliRunner().invoke(app, list(args), input=stdin, env={"COLUMNS": "200"})


def ok(*args, **kw):
    result = run(*args, **kw)
    assert result.exit_code == 0, result.output
    return result


# ── exit codes: every one of these commands maps a refusal the same way ─────

REFUSED = [
    (["keys", "create", "--name", "ci"], "/keys"),
    (["keys", "list"], "/keys"),
    (["keys", "revoke", "k1", "--yes"], "/keys/k1"),
    (["deep", "start", "r1"], "/deep-investigate/r1"),
    (["deep", "status", "r1"], "/pipeline-status"),
    (["deep", "clusters", "r1"], "/clusters"),
    (["deep", "findings", "r1"], "/findings"),
    (["tests", "list", "r1"], "/tests"),
    (["tests", "get", "r1", "t1"], "/tests/t1"),
    (["reports", "share", "r1"], "/share"),
    (["projects", "get", PROJECT], f"/projects/{PROJECT}"),
    (["intelligence", "refresh", "r1"], "/refresh"),
    (["activity", "types"], "/event-types"),
    (["investigations", "show", "i1"], "/investigations/i1"),
]


@pytest.mark.parametrize(("args", "path"), REFUSED, ids=lambda v: " ".join(v[:2]) if isinstance(v, list) else "")
@pytest.mark.parametrize(("status", "code"), [(401, 3), (403, 4), (404, 5), (422, 2)])
def test_a_refusal_keeps_its_exit_code_and_says_why(api, args, path, status, code):
    api.answers = {path: map_http_error(status, "the server's reason")}
    result = run(*args)
    assert result.exit_code == code
    assert result.stderr.strip()
    assert not result.stdout.strip(), "an error must not look like data"


# ── keys ────────────────────────────────────────────────────────────────────


def test_a_new_key_is_shown_once_with_a_warning(api):
    api.answers = {"/keys": {"raw_key": "raw-value-test-only", "key_hint": "raw-…", "id": "k1"}}
    result = ok("keys", "create", "--name", "ci")
    assert api.calls == [{"method": "POST", "path": "/api/v1/keys", "params": None, "json": {"name": "ci"}}]
    assert result.stdout.count("raw-value-test-only") == 1
    assert "cannot be retrieved again" in result.output


def test_a_new_key_as_json_is_one_document(api):
    api.answers = {"/keys": {"raw_key": "raw-value-test-only", "id": "k1"}}
    assert json.loads(ok("keys", "create", "-n", "ci", "-o", "json").stdout)["raw_key"] == "raw-value-test-only"


def test_revoking_a_key_asks_first(api):
    api.answers = {"/keys/k1": None}
    assert run("keys", "revoke", "k1", stdin="n\n").exit_code != 0
    assert api.calls == []
    ok("keys", "revoke", "k1", stdin="y\n")
    ok("keys", "revoke", "k1", "--yes")
    assert [(c["method"], c["path"]) for c in api.calls] == [("DELETE", "/api/v1/keys/k1")] * 2


# ── deep ────────────────────────────────────────────────────────────────────


def test_deep_start_asks_for_the_deep_mode_and_names_the_task(api):
    api.answers = {"/deep-investigate/r1": {"message": "queued", "task_id": "task-9"}}
    result = ok("deep", "start", "r1")
    assert api.calls[0]["json"] == {"mode": "deep"}
    assert "task-9" in result.output


def test_deep_status_asks_about_the_deep_pipeline(api):
    api.answers = {"/pipeline-status": {"status": "running"}}
    ok("deep", "status", "r1", "-o", "json")
    assert api.calls[0]["params"] == {"workflow_type": "deep"}


@pytest.mark.parametrize("command", ["clusters", "findings"])
@pytest.mark.parametrize("wrap", [lambda rows: rows, lambda rows: {"items": rows}], ids=["list", "page"])
def test_deep_lists_read_a_bare_list_or_a_page(api, command, wrap):
    api.answers = {f"/{command}": wrap([{"cluster_id": "c1", "label": "timeouts"}])}
    assert json.loads(ok("deep", command, "r1", "-o", "json").stdout) == [{"cluster_id": "c1", "label": "timeouts"}]


# ── tests ───────────────────────────────────────────────────────────────────


def test_listing_tests_sends_only_the_filters_given(api):
    api.answers = {"/tests": {"items": [{"id": "t1", "test_name": "pays"}]}}
    ok("tests", "list", "r1")
    ok("tests", "list", "r1", "--status", "FAILED", "--suite", "cart", "--page", "2", "--size", "5")
    assert [c["params"] for c in api.calls] == [
        {"page": 1, "size": 50},
        {"page": 2, "size": 5, "status": "FAILED", "suite": "cart"},
    ]


STEPS = {"steps": [
    {"name": "open", "status": "PASSED", "steps": [{"name": "load page", "status": "PASSED"}]},
    {"name": "pay", "status": "failed", "assertion_message": "expected 200", "steps": [
        {"name": "post card", "status": "BROKEN", "assertion_message": "later"}]},
    "not a step",
]}


def test_show_steps_folds_a_summary_into_one_json_document(api):
    api.answers = {"/tests/t1/steps": STEPS, "/tests/t1": {"id": "t1"}}
    assert json.loads(ok("tests", "get", "r1", "t1", "--show-steps", "-o", "json").stdout) == {
        "id": "t1",
        "steps_summary": {
            "step_count": 4, "first_step": "open", "last_step": "post card",
            "failing_step": "pay", "failing_assertion": "expected 200",
        },
    }


@pytest.mark.parametrize("steps", [{"steps": []}, map_http_error(404, "none")], ids=["empty", "refused"])
def test_a_test_without_steps_is_still_shown(api, steps):
    api.answers = {"/tests/t1/steps": steps, "/tests/t1": {"id": "t1"}}
    assert json.loads(ok("tests", "get", "r1", "t1", "--show-steps", "-o", "json").stdout) == {
        "id": "t1", "steps_summary": None,
    }
    assert "No granular steps" in ok("tests", "get", "r1", "t1", "--show-steps").output


def test_steps_are_not_fetched_unless_asked(api):
    api.answers = {"/tests/t1": {"id": "t1"}}
    ok("tests", "get", "r1", "t1")
    assert len(api.calls) == 1


# ── reports ─────────────────────────────────────────────────────────────────


def test_a_pdf_is_saved_as_sent(api, tmp_path):
    api.answers = {"/pdf": b"%PDF-1.7\r\n\x00"}
    out = tmp_path / "r.pdf"
    ok("reports", "pdf", "r1", "--out", str(out), "--layout", "engineering")
    assert out.read_bytes() == b"%PDF-1.7\r\n\x00"
    assert api.calls[0]["params"] == {"layout": "engineering"}


def test_a_refused_pdf_leaves_an_existing_file_alone(api, tmp_path):
    out = tmp_path / "r.pdf"
    out.write_bytes(b"last week's")
    api.answers = {"/pdf": map_http_error(403, "no")}
    assert run("reports", "pdf", "r1", "--out", str(out)).exit_code == 4
    assert out.read_bytes() == b"last week's"


def test_a_share_link_carries_its_expiry(api):
    api.answers = {"/share": {"url": "https://app.example/s/1"}}
    assert json.loads(ok("reports", "share", "r1", "--expires", "3", "-o", "json").stdout)["url"]
    assert api.calls[0]["json"] == {"expiry_days": 3, "layout": "executive"}


# ── activity ────────────────────────────────────────────────────────────────


def test_activity_types_lists_every_event_with_its_category(api):
    api.answers = {"/event-types": {"events": {"run": [{"event_type": "run.created"}, "run.deleted"], "odd": None}}}
    result = ok("activity", "types")
    for text in ("(2)", "run.created", "run.deleted"):
        assert text in result.stdout
    assert json.loads(ok("activity", "types", "--json").stdout)["events"]["run"]


def test_activity_export_saves_the_filtered_file(api, tmp_path):
    api.answers = {f"/projects/{PROJECT}/activity/export": b"a,b\r\n", f"/projects/{PROJECT}": {"id": PROJECT}}
    out = tmp_path / "a.csv"
    ok("activity", "export", "-p", PROJECT, "-o", str(out), "--category", "run", "--category", "gate", "--since", "2026-01-02")
    assert out.read_bytes() == b"a,b\r\n"
    params = api.calls[-1]["params"]
    assert params["category"] == ["run", "gate"] and params["format"] == "csv"
    assert params["since"].startswith("2026-01-02")


def test_activity_export_refuses_an_unknown_format_before_any_request(api, tmp_path):
    out = tmp_path / "a.xml"
    assert run("activity", "export", "-p", PROJECT, "-o", str(out), "--format", "xml").exit_code == 2
    assert api.calls == [] and not out.exists()


# ── compliance packs ────────────────────────────────────────────────────────

PACKS = [
    {"id": "old", "generated_at": "2026-01-01T00:00:00Z", "manifest_sha256": "a" * 64},
    {"id": "new", "generated_at": "2026-03-01T00:00:00Z", "manifest_sha256": "b" * 64},
    {"id": "undated"},
]


def test_the_newest_pack_is_downloaded_by_default(api, tmp_path):
    api.answers = {"/compliance-packs": PACKS, "/download": b"PK", f"/releases/{RELEASE}": {"id": RELEASE}}
    out = tmp_path / "p.zip"
    ok("compliance-pack", "download", RELEASE, "-o", str(out))
    assert api.calls[-1]["path"] == "/api/v1/compliance-packs/new/download"
    assert out.read_bytes() == b"PK"


def test_a_release_without_a_pack_is_not_found_and_writes_nothing(api, tmp_path):
    api.answers = {"/compliance-packs": [], f"/releases/{RELEASE}": {"id": RELEASE}}
    out = tmp_path / "p.zip"
    result = run("compliance-pack", "download", RELEASE, "-o", str(out))
    assert result.exit_code == 5 and not out.exists()
    assert "compliance-pack generate" in " ".join(result.output.split())


def test_a_refused_pack_download_writes_nothing(api, tmp_path):
    api.answers = {"/download": map_http_error(403, "no")}
    out = tmp_path / "p.zip"
    assert run("compliance-pack", "download", RELEASE, "--pack", "p1", "-o", str(out)).exit_code == 4
    assert not out.exists()


def test_packs_are_listed_and_generated(api):
    api.answers = {
        "/compliance-packs": PACKS, f"/releases/{RELEASE}": {"id": RELEASE},
        "/compliance-pack": {"id": "p9", "file_count": 4, "bytes": 10, "manifest_sha256": "c" * 64},
    }
    listed = ok("compliance-pack", "list", RELEASE).stdout
    assert "(3)" in listed and "undated" in listed
    assert json.loads(ok("compliance-pack", "list", RELEASE, "--json").stdout) == PACKS
    ok("compliance-pack", "generate", RELEASE)
    assert api.calls[-1]["json"] == {}, "the server's defaults apply unless given"
    generated = ok("compliance-pack", "generate", RELEASE, "--notes", "audit", "--retention-days", "0")
    assert api.calls[-1]["json"] == {"notes": "audit", "retention_days": 0}
    assert "c" * 64 in "".join(generated.output.split())


# ── defects jira, investigations ────────────────────────────────────────────


@pytest.mark.parametrize("command", ["preview", "create"])
@pytest.mark.parametrize("sig", [[], ["--fingerprint", "f", "--cluster", "c"]], ids=["none", "both"])
def test_a_defect_needs_exactly_one_signature(api, command, sig):
    assert run("defects", "jira", command, "-p", PROJECT, *sig).exit_code == 2
    assert api.calls == []


def test_a_defect_preview_reads_and_a_create_posts_only_what_was_given(api):
    api.answers = {"/jira/preview": {"summary": "Pay fails", "duplicate_of": "PAY-1", "internal": "x"},
                   "/defects/jira": {"status": "created", "external_key": "PAY-2"},
                   f"/projects/{PROJECT}": {"id": PROJECT}}
    preview = ok("defects", "jira", "preview", "-p", PROJECT, "--fingerprint", "f1")
    assert "PAY-1" in preview.stdout and "internal" not in preview.stdout
    assert (api.calls[-1]["method"], api.calls[-1]["params"]) == ("GET", {"fingerprint": "f1"})
    created = ok("defects", "jira", "create", "-p", PROJECT, "--cluster", "c1", "--assignee", "sam")
    assert "PAY-2" in created.output
    assert api.calls[-1]["json"] == {"cluster_id": "c1", "target": "jira", "assignee": "sam"}


@pytest.mark.parametrize(("asked", "sent"), [("0", 1), ("20", 20), ("500", 100)])
def test_investigations_are_listed_within_the_servers_limit(api, asked, sent):
    api.answers = {"/investigations": {"items": [
        {"id": "i1", "primary_cause": "disk full"}, {"id": "i2", "primary_cause": {"summary": "bad deploy"}}, {"id": "i3"},
    ]}, f"/projects/{PROJECT}": {"id": PROJECT}}
    result = ok("investigations", "list", "-p", PROJECT, "--limit", asked)
    assert api.calls[-1]["params"] == {"limit": sent, "offset": 0}
    for text in ("(3)", "disk full", "bad deploy"):
        assert text in result.stdout


def test_an_investigation_is_shown_whole_as_json_and_short_as_a_table(api):
    api.answers = {"/investigations/i1": {"id": "i1", "status": "done", "evidence": ["log line"]}}
    assert json.loads(ok("investigations", "show", "i1", "-o", "json").stdout)["evidence"] == ["log line"]
    table = ok("investigations", "show", "i1").stdout
    assert "done" in table and "log line" not in table


def test_refreshing_intelligence_posts_for_that_run(api):
    api.answers = {"/intelligence/refresh": None}
    assert "r1" in ok("intelligence", "refresh", "r1").output
    assert api.calls[0]["method"] == "POST"
