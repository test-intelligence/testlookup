"""Run contexts, pasted agent input, settings history and personal exports hold no secret."""

import io
import json
import re
import zipfile

from api_client import SetupFailed, expect
from redaction_support import chars, leaks, personal_data, provider_tokens
from reports_support import (
    case,
    junit,
    mark,
    read,
    run_of,
    store_batch,
    store_file,
    until,
)

CHECKSUMS = ("manifest.json", "signature.json")
SHA256 = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")
VARIABLES = (
    "LANG",
    "LC_ALL",
    "PYTHONHASHSEED",
    "NODE_ENV",
    "ImageOS",
    "ImageVersion",
    "RUNNER_OS",
    "RUNNER_ARCH",
    "CI_RUNNER_VERSION",
    "CI_SERVER_VERSION",
)


def test_a_run_context_hides_tokens_and_keeps_the_rest(lead, project):
    tokens = provider_tokens() | {"40 characters in a row": chars(40), "64 characters in a row": chars(64)}
    password = "cx" + chars(9)
    env = dict(zip(VARIABLES, tokens.values(), strict=False)) | {
        "BUILD_IMAGE": f"https://robot:{password}@registry.example.test:5000/team/app:1.2.3",
        "TZ": "America/Argentina/Buenos_Aires",
    }
    context = {
        "v": 1,
        "runtime": {"java": "21.0.2+13", "node": "20.11.1"},
        "image_digests": {"app": "sha256:" + "0123456789abcdef" * 4},
        "dependency_fingerprints": {"poetry.lock": "fedcba9876543210" * 4},
        "env": env,
    }
    store_file(lead, project, "good", junit([case("a")]), run_context=json.dumps({"v": 1, "env": {}}))
    red = [{"test_name": "a", "class_name": "Checks", "suite_name": "suite", "status": "FAILED"}]
    runs = {
        "file": store_file(
            lead, project, "file", junit([case("a", "failed", message="m")]), run_context=json.dumps(context)
        ),
        "batch": store_batch(lead, project, "batch", red, run_context=context),
    }
    for route, run in runs.items():
        drift = read(lead, f"runs/{run}/regression-diff", "The run's changes view")["config_drift"]
        shown = {entry["key"]: entry["new"] for entry in drift["entries"]}
        assert set(shown) == {*env, "java", "node", "app", "poetry.lock"}, (
            f"The context of a {route} run shows other keys than were sent"
        )
        for (kind, value), name in zip(tokens.items(), VARIABLES, strict=False):
            assert value not in json.dumps(drift), f"The context of a {route} run shows {kind}"
            assert shown[name] == "[REDACTED]", f"{kind} in the context of a {route} run is not replaced by [REDACTED]"
        assert password not in json.dumps(drift), f"The context of a {route} run shows the password of a URL"
        image = shown["BUILD_IMAGE"]
        assert image.startswith("https://robot:") and image.endswith("@registry.example.test:5000/team/app:1.2.3"), (
            f"The rest of a URL with a password is lost from a {route} run's context"
        )
        for name, wanted in (
            ("TZ", env["TZ"]),
            ("java", "21.0.2+13"),
            ("node", "20.11.1"),
            ("app", context["image_digests"]["app"]),
        ):
            assert shown[name] == wanted, f"The ordinary value of {name} in a {route} run's context is changed"
        assert shown["poetry.lock"] and ("fedcba9876543210" * 4).startswith(shown["poetry.lock"]), (
            f"A lockfile hash of a {route} run is changed"
        )
        page = json.dumps(run_of(lead, run))
        assert not leaks(page, tokens | {"the password of a URL": password}), (
            f"The page of a {route} run shows a secret of its context"
        )


def test_pasted_agent_input_is_stored_without_secrets(lead, project):
    runs = [
        store_batch(lead, project, build, [{"test_name": "a", "status": "FAILED", "error_message": "m"}])
        for build in ("1", "2")
    ]

    def pasted():
        secrets = provider_tokens()
        texts = {kind: value for kind, value in secrets.items()}
        named = {
            "a bearer token": ("Authorization: Bearer ", chars(24)),
            "a password": ("password=", "pw" + chars(8)),
            "a token value": ("token=", "tk" + chars(8)),
            "an API key value": ("api_key=", "ak" + chars(8)),
            "a connection password": ("postgres://bob:", "cp" + chars(8)),
        }
        data = {"an e-mail address": f"jane.{chars(6).lower()}@corp.example.com"} | {
            kind: value for kind, value in personal_data().items() if kind in ("a phone number", "an IP address")
        }
        values = texts | {kind: value for kind, (_, value) in named.items()} | data
        lines = (
            [value for value in texts.values()]
            + [
                before + value + ("@db.example.test/x" if "postgres" in before else "")
                for before, value in named.values()
            ]
            + [*data.values()]
        )
        failures = [
            {
                "test_name": f"pays é {number}",
                "suite_name": "payments",
                "failure_category": "PRODUCT_BUG",
                "confidence_score": 70,
                "root_cause": f"cause é {line}",
                "log_excerpt": f"first line\n{line}\nlast line é",
            }
            for number, line in enumerate(lines)
        ]
        return values, [{"schema_version": 1, "failures": part} for part in (failures[:7], failures[7:])]

    def invoke(run, body):
        return lead.http.post(
            "agents/agent.summary.v1/invoke",
            json={
                "project_id": project,
                "input": {"agent_id": "agent.summary.v1", "payload": {"test_run_id": run}},
                "inline_input": body,
            },
        )

    values, (first, second) = pasted()
    hashes = []
    for run, body in zip(runs, (first, second), strict=True):
        answer = expect(invoke(run, body), 202).json()
        shown = expect(lead.get("agents/invocations/" + answer["id"]), 200)
        text = shown.content.decode()
        found = leaks(json.dumps(shown.json(), ensure_ascii=False) + text, values)
        assert not found, f"A stored agent input shows {found[0]}"
        assert not leaks(json.dumps(answer, ensure_ascii=False), values), (
            "The answer to an invocation shows a pasted secret"
        )
        stored = shown.json()["input"]["failures"]
        assert [one["test_name"] for one in stored] == [one["test_name"] for one in body["failures"]], (
            "The names of pasted failures are changed"
        )
        for one in stored:
            assert "[REDACTED" in one["root_cause"] and one["root_cause"].startswith("cause é "), (
                "A pasted cause is not kept around its secret"
            )
            assert "[REDACTED" in one["log_excerpt"] and one["log_excerpt"].startswith("first line\n"), (
                "A pasted log is not kept around its secret"
            )
        hashes.append(shown.json()["input_sha256"])
    assert all(hashes) and hashes[0] != hashes[1], "Different pasted inputs have one hash"
    # A run takes one invocation at a time, so the twins go to runs of their own.
    twins = [
        store_batch(lead, project, build, [{"test_name": "a", "status": "FAILED", "error_message": "m"}])
        for build in ("3", "4")
    ]
    same = []
    for run in twins:
        body = {
            "schema_version": 1,
            "failures": [
                {
                    "test_name": "t",
                    "suite_name": "s",
                    "failure_category": "UNKNOWN",
                    "confidence_score": 60,
                    "root_cause": f"found ghp_{chars(36)} here",
                    "log_excerpt": "log",
                }
            ],
        }
        answer = expect(invoke(run, body), 202).json()
        same.append(expect(lead.get("agents/invocations/" + answer["id"]), 200).json()["input_sha256"])
    assert same[0] == same[1], "Two inputs that differ only in a redacted secret have different hashes"
    for field, wrong in (
        ("unknown_field", "UV" + chars(12)),
        ("confidence_score", "UV" + chars(12)),
        ("failure_category", "UV" + chars(12)),
    ):
        body = {"schema_version": 1, "failures": [first["failures"][0] | {field: wrong}]}
        refused = invoke(runs[0], body)
        assert refused.status_code == 422, f"A pasted input with a wrong {field} answered {refused.status_code}"
        assert wrong not in refused.text, f"The refusal of a wrong {field} repeats its value"
        assert refused.json()["detail"]["errors"], f"The refusal of a wrong {field} lists no error"


def test_the_audit_views_never_show_a_secret(admin, lead, project):
    """Sets the mail password of the whole instance for a moment, then empties it again."""
    before = expect(admin.get("settings/smtp"), 200).json()
    if before["password_set"]:
        raise SetupFailed("the instance already has a mail password, which could not be put back")
    kept = {name: before[name] for name in ("enabled", "host", "port", "user", "from_address", "implicit_tls")}
    password, address, word = "Mail-" + chars(12), f"kim.{mark()}@corp.example.com", "pw" + chars(9)
    secrets = {"the mail password": password}
    try:
        expect(admin.http.put("settings/smtp", json=kept | {"password": password}), 200)
        log = expect(admin.get("settings/audit-log", limit=20), 200)
        entry = next((one for one in log.json() if "smtp" in one["setting_key"]), None)
        assert entry, "Setting a mail password leaves no entry in the settings audit log"
        assert "password" in json.dumps(entry["changed_fields"]), (
            "The audit entry does not say that the password changed"
        )
        for side in ("before", "after"):
            shown = (entry[side] or {}).get("password", "[not set]")
            assert shown in ("[set]", "[not set]"), (
                f"The audit log's {side} shows a password as something else than set or not set"
            )
        for who, reader in (("an administrator", admin), ("a QA lead", lead)):
            assert not leaks(reader.get("settings/audit-log", limit=20).text, secrets), (
                f"The settings audit log shows {who} the mail password"
            )
        assert not leaks(admin.get("settings/smtp").text, secrets), "The mail settings show the password"
    finally:
        expect(admin.http.put("settings/smtp", json=kept | {"password": ""}), 200)
    text = f"agreed with {address} password={word}"
    made = expect(
        lead.http.post("test-management/cases", json={"project_id": project, "title": "plain " + mark()}), 201
    ).json()
    expect(
        lead.http.post(
            f"test-management/cases/{made['id']}/transition",
            json={"action": "request_review", "reason": text, "notes": text, "expected_version": made["version"]},
        ),
        200,
    )
    export = until(
        lambda: expect(admin.get("audit-dashboard/export", days=1), 200).text,
        lambda text: made["id"] in text,
        "The change in the audit export",
    )
    found = leaks(export, secrets | {"an e-mail address": address, "a password in a text": word})
    assert not found, f"The audit export shows {found[0]}"


def test_a_personal_export_holds_no_credential(admin, lead, connect, project):
    """Creates one person, who stays behind deactivated: people cannot be deleted."""
    name = "server-test-" + mark()
    person = expect(
        admin.http.post("users", json={"email": name + "@example.com", "username": name, "role": "QA_ENGINEER"}), 201
    ).json()
    try:
        own = "Own-" + chars(14)
        http = connect({})

        def sign_in(password):
            session = expect(http.post("auth/login", data={"username": name, "password": password}), 200).json()
            http.headers["Authorization"] = "Bearer " + session["access_token"]
            return session

        first = sign_in(person["temp_password"])
        expect(http.post("auth/first-time-reset", json={"new_password": own, "confirm_password": own}), 204)
        second = sign_in(own)
        expect(
            lead.http.post(f"projects/{project}/members", json={"user_id": person["id"], "role": "QA_ENGINEER"}), 201
        )
        key = expect(
            admin.http.post(
                "keys",
                json={
                    "name": name,
                    "project_id": project,
                    "target_user_id": person["id"],
                    "expires_days": 1,
                    "scopes": ["project:read"],
                },
            ),
            201,
        ).json()
        expect(http.post("me/data-export"), 202)
        job = until(
            lambda: expect(http.get("me/data-exports"), 200).json()["items"][0],
            lambda one: one["status"] not in ("queued", "running"),
            "The personal export",
        )
        assert job["status"] == "succeeded", f"A personal export ended {job['status']}"
        archive = zipfile.ZipFile(io.BytesIO(expect(http.get(f"subject-data-jobs/{job['id']}/download"), 200).content))
        files = {each: archive.read(each).decode("utf-8", "replace") for each in archive.namelist()}
        text = "\n".join(files.values())
        assert name in text, "The export does not hold the person's own account"
        plain = {"the first password": person["temp_password"], "the password": own, "the API key": key["raw_key"]}
        for which, session in (("first", first), ("current", second)):
            plain |= {
                f"the {which} access token": session["access_token"],
                f"the {which} refresh token": session["refresh_token"],
            }
        found = leaks(text, plain)
        assert not found, f"A personal export holds {found[0]}"
        # Keys and sessions are stored as SHA-256. Only the checksums of the files themselves may look like one.
        hashed = [each for each, held in files.items() if each not in CHECKSUMS and SHA256.search(held)]
        assert not hashed, f"A personal export holds a stored hash in {hashed}"
        for shape in (
            "$2b$",
            "$2a$",
            "$argon2",
            "pbkdf2",
            '"password_hash"',
            '"hashed_password"',
            '"key_hash"',
            '"token_hash"',
            '"mfa_secret"',
        ):
            assert shape not in text, f"A personal export holds a field or value of the form {shape}"
    finally:
        expect(admin.http.patch(f"users/{person['id']}/status", json={"is_active": False}), 200)
