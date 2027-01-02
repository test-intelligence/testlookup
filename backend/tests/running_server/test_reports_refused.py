"""An upload that breaks a rule is refused with the promised answer and leaves nothing behind."""

import json
import time

from api_client import expect
from reports_support import (
    FORMATS,
    JUNIT,
    case,
    junit,
    mark,
    post_batch,
    post_file,
    run_rows,
    settled_error,
    store_file,
    until,
)

GOOD = junit([case("a")])


def test_a_refused_file_leaves_no_run(lead, project):
    def plain(**data):
        parts = (
            {"file": ("r.xml", GOOD, "application/xml")} if data.pop("with_file", True) else {"other": ("r.xml", GOOD)}
        )
        return lead.http.post(
            "ingest/file", data={"project_id": project, "build_number": "x", "run_ai": "false"} | data, files=parts
        )

    def context(body):
        return post_file(
            lead, project, "x", GOOD, run_context=body if isinstance(body, str) else json.dumps({"v": 1, **body})
        )

    answers = {
        "an empty file": (400, post_file(lead, project, "x", b"")),
        "an empty file with format auto": (400, post_file(lead, project, "x", b"", "auto")),
        "an unsupported format": (400, post_file(lead, project, "x", GOOD, "nosuch")),
        "a file over 50 MiB": (413, post_file(lead, project, "x", b"<testsuite>" + b" " * (50 * 1024 * 1024))),
        "a date that is none": (422, post_file(lead, project, "x", GOOD, executed_at="yesterday")),
        "no build number": (422, plain(build_number="")),
        "no project": (422, plain(project_id="")),
        "no file": (422, plain(with_file=False)),
        "an overlong build number": (422, post_file(lead, project, "n" * 101, GOOD)),
        "an unlisted variable": (422, context({"env": {"PATH": "/bin"}})),
        "an unlisted lockfile": (422, context({"dependency_fingerprints": {"foo.lock": "a" * 64}})),
        "a short hash": (422, context({"dependency_fingerprints": {"go.sum": "a" * 63}})),
        "a hash that is not hex": (422, context({"dependency_fingerprints": {"go.sum": "g" * 64}})),
        "a context that is not JSON": (422, context("{nope")),
        "a commit range that is not JSON": (422, post_file(lead, project, "x", GOOD, commit_range="nope")),
    }
    for what, (status, response) in answers.items():
        assert response.status_code == status, f"A file upload with {what} answered {response.status_code}"
    for what, code in (
        ("a context that is not JSON", "bad_json"),
        ("a short hash", "invalid_run_context"),
        ("an unlisted variable", "invalid_run_context"),
    ):
        assert answers[what][1].json()["detail"]["code"] == code, f"The refusal of {what} carries another code"
    assert run_rows(lead, project) == [], "A refused file left a run"


def test_a_refused_batch_leaves_no_run(lead, project):
    good = {"test_name": "a", "status": "PASSED"}
    base = {"project_id": project, "build_number": "x", "results": [good], "run_ai": False}

    def without(name):
        return {key: value for key, value in base.items() if key != name}

    bodies = {
        "no project": without("project_id"),
        "no build number": without("build_number"),
        "no results": without("results"),
        "an empty result list": base | {"results": []},
        "an overlong build number": base | {"build_number": "n" * 101},
        "an overlong test name": base | {"results": [good, good | {"test_name": "ab " * 333 + "ab"}]},
        "a result without a name": base | {"results": [good, {"status": "PASSED"}]},
        "a date that is none": base | {"executed_at": "yesterday"},
        "an unlisted variable": base | {"run_context": {"v": 1, "env": {"HOME": "/root"}}},
        "an unlisted lockfile": base | {"run_context": {"v": 1, "dependency_fingerprints": {"my.lock": "a" * 64}}},
        "a hash that is not hex": base | {"run_context": {"v": 1, "dependency_fingerprints": {"go.sum": "z" * 64}}},
    }
    for status in ("passed", "Failed", "skipped", "UNKNOWN", "ERROR", ""):
        bodies[f"the status {status or 'nothing'}"] = base | {"results": [good, {"test_name": "b", "status": status}]}
    for what, body in bodies.items():
        answer = lead.http.post("ingest", json=body).status_code
        assert answer == 422, f"A batch with {what} answered {answer}"
    assert run_rows(lead, project) == [], "A refused batch left a run"
    longest = post_batch(lead, project, "b" * 100, [good | {"test_name": ("ab " * 334)[:1000]}])
    assert longest.status_code == 202, f"The longest allowed names answered {longest.status_code}"


def test_a_report_over_the_result_limit_is_refused(lead, project):
    rows = "".join(f'<testcase classname="c" name="t{number}"/>' for number in range(50_001))
    response = post_file(lead, project, "too many", f'<testsuite name="s">{rows}</testsuite>'.encode())
    reason = settled_error(lead, response)
    assert reason == "too_many_results", f"A report of 50,001 results ended with the reason {reason}"
    assert run_rows(lead, project) == [], "A report over the limit left a run"


def test_a_switched_off_format_is_refused(admin, lead, new_project):
    """Turns the cypress_ingest and playwright_ingest flags of the whole instance off, and back on afterwards."""
    trial, project = new_project(), new_project()
    flags = {"cypress": "cypress_ingest", "playwright": "playwright_ingest"}
    listed = {flag["key"]: flag["enabled_global"] for flag in expect(admin.get("feature-flags"), 200).json()}

    def answers(home):
        shown = []
        for form in flags:
            build, kind = FORMATS[form]
            for named in (form, "auto"):
                files = {"file": (kind[0], build([case("a")]), kind[1])}
                data = {"project_id": home, "build_number": mark(), "format": named, "run_ai": "false"}
                shown.append(lead.http.post("ingest/file", data=data, files=files).status_code)
        return shown

    def switch(name, on):
        expect(admin.http.patch("feature-flags/" + name, json={"enabled_global": on, "reason": "test"}), 200)

    def settle(status):
        """Wait up to a minute: a switched flag may take 30 s to reach every process."""
        deadline = time.monotonic() + 60
        while (shown := answers(trial)) != [status] * 4 and time.monotonic() < deadline:
            time.sleep(1)
        return shown

    try:
        for name in flags.values():
            switch(name, False)
        for form, shown in zip(
            ("cypress", "cypress as auto", "playwright", "playwright as auto"), settle(503), strict=True
        ):
            assert shown == 503, f"A switched off {form} upload answered {shown}"
        assert answers(project) == [503] * 4, "A switched off format is taken again"
        assert run_rows(lead, project) == [], "A switched off format left a run"
        kept = store_file(lead, project, "still on", junit([case("a")]), "auto", JUNIT)
        assert [row["id"] for row in run_rows(lead, project)] == [kept], (
            "Another format does not work while two are off"
        )
    finally:
        for name in flags.values():
            switch(name, listed[name])
        until(lambda: answers(trial), lambda shown: 503 not in shown, "Switching the formats on again")
