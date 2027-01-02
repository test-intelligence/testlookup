"""Captured HTTP exchanges keep what a reader needs and never a credential."""

import json

from api_client import expect
from redaction_support import Live, as_json, chars, exchanges_of, free_text_secrets, ids
from reports_support import listed_tests, store_batch

LISTED = (
    "Authorization",
    "Proxy-Authorization",
    "Cookie",
    "Set-Cookie",
    "X-API-Key",
    "Api-Key",
    "X-Auth-Token",
    "X-Access-Token",
    "X-CSRF-Token",
    "X-XSRF-Token",
    "X-Amz-Security-Token",
    "X-Goog-Api-Key",
    "X-Session-Token",
    "Private-Token",
    "X-GitLab-Token",
    "X-Hub-Signature",
    "X-Hub-Signature-256",
)
ENDINGS = (
    "X-Acme-Token",
    "Acme-Secret",
    "X-Db-Password",
    "Acme-Api-Key",
    "X-Acme-Apikey",
    "X-Acme-Signature",
    "Acme-Credential",
)
PLAIN = {
    "Content-Type": "application/json; charset=utf-8",
    "Accept": "text/html,*/*;q=0.8",
    "User-Agent": "suite/1.2 (größe)",
    "X-Request-Id": "req-42",
    "Cache-Control": "no-cache",
    "X-Tokens-Left": "17",
}
QUERY = (
    "token",
    "access_token",
    "id_token",
    "refresh_token",
    "api_key",
    "apikey",
    "key",
    "code",
    "password",
    "secret",
    "client_secret",
    "sig",
    "signature",
    "auth",
    "X-Amz-Signature",
    "X-Amz-Credential",
    "X-Amz-Security-Token",
)
KEYS = ("password", "client_secret", "apiKey", "token", "access_token", "api_key", "secret")


def result(name, exchanges, status="PASSED", **more):
    return {
        "test_name": name,
        "class_name": "Checks",
        "suite_name": "suite",
        "status": status,
        "http_exchanges": exchanges,
        **more,
    }


def secret_headers(names):
    return {name: "hv" + chars(10) for name in names}


def header_exchanges():
    """One exchange per spelling: every credential header with a value of its own, among plain ones."""
    made = []
    for spell in (str, str.upper, str.lower):
        names = [spell(name) for name in LISTED + ENDINGS]
        made.append(
            {
                "method": "POST",
                "url": "https://api.example.test/headers",
                "status": 200,
                "request": {"headers": PLAIN | secret_headers(names)},
                "response": {"headers": PLAIN | secret_headers(names)},
            }
        )
    return made


def url_exchanges():
    made = [
        {"method": "GET", "url": f"https://api.example.test/v1/größe/list?page=2&{name}=uv{chars(10)}&sort=name"}
        for name in QUERY
    ]
    return made + [
        {"method": "GET", "url": f"https://robot:up{chars(10)}@api.example.test:8443/v1/items?page=3&sort=price"}
    ]


def body_exchanges():
    plain = {
        "price": 12.5,
        "id": "ord-1",
        "name": "größe 日本",
        "count": 0,
        "open": True,
        "none": None,
        "reference": "ABCD1234EFGH5678IJKL",
    }
    secret = {name: "bv" + chars(9) for name in KEYS}
    nested = plain | {"lines": [{"sku": "s-1", **secret}, {"deep": {"er": dict(secret)}}], "account": dict(secret)}
    made = [
        {
            "method": "POST",
            "url": "https://api.example.test/bodies",
            "request": {"headers": {}, "body": json.dumps(nested, ensure_ascii=False)},
            "response": {"headers": {}, "body": json.dumps(plain | secret)},
        }
    ]
    texts = free_text_secrets() | {
        "40 characters in a row": (long := chars(40), long),
        "64 characters in a row": (more := chars(64), more),
    }
    for text, _ in texts.values():
        body = f"before größe {text} after ABCD1234EFGH5678IJKL end"
        made.append(
            {
                "method": "POST",
                "url": "https://api.example.test/texts",
                "request": {"headers": {}, "body": body},
                "response": {"headers": {}, "body": body},
            }
        )
    return made, plain, secret, texts


def check_headers(stored, sent, route):
    assert len(stored) == len(sent), f"The {route} exchanges are not all stored"
    for shown, given in zip(stored, sent, strict=True):
        for side in ("request", "response"):
            headers, original = shown[side]["headers"], given[side]["headers"]
            assert set(headers) == set(original), f"A {side} header of a {route} exchange lost or changed its name"
            for name, value in original.items():
                if name in PLAIN:
                    assert headers[name] == value, f"The ordinary {side} header {name} of a {route} exchange is changed"
                else:
                    assert headers[name] == "[REDACTED]", (
                        f"The value of the {side} header {name} of a {route} exchange is not [REDACTED]"
                    )


def check_urls(stored, sent, route):
    assert len(stored) == len(sent), f"The {route} exchanges are not all stored"
    for name, shown, given in zip((*QUERY, "a password before the host"), stored, sent, strict=True):
        url, original = shown["url"], given["url"]
        value = (
            original.split(f"{name}=")[1].split("&")[0] if name in QUERY else original.split("robot:")[1].split("@")[0]
        )
        assert value not in as_json(shown), f"The value of {name} in a {route} URL is stored"
        kept = (
            ("api.example.test", "/v1/größe/list", "page=2", "sort=name")
            if name in QUERY
            else ("api.example.test:8443", "/v1/items", "page=3", "sort=price")
        )
        for part in kept:
            assert part in url or part.replace("größe", "gr%C3%B6%C3%9Fe") in url, (
                f"An ordinary part of a {route} URL beside {name} is lost"
            )


def check_bodies(stored, made, route):
    sent, plain, secret, texts = made
    assert len(stored) == len(sent), f"The {route} exchanges are not all stored"
    request, response = (json.loads(stored[0][side]["body"]) for side in ("request", "response"))
    line, deep = request["lines"]
    for where, shown in (
        ("at the top", response),
        ("in an object", request["account"]),
        ("in a list", line),
        ("deep inside", deep["deep"]["er"]),
    ):
        for name, value in secret.items():
            assert name in shown, f"The key {name} {where} of a {route} body is lost"
            assert value not in str(shown[name]), f"The value of {name} {where} of a {route} body is stored"
    for name, value in plain.items():
        assert response.get(name) == value and request.get(name) == value, (
            f"The ordinary field {name} of a {route} body is changed"
        )
    assert line["sku"] == "s-1", f"An ordinary field in a list of a {route} body is changed"
    for (kind, (_, value)), shown in zip(texts.items(), stored[1:], strict=True):
        assert value not in as_json(shown), f"In a {route} body {kind} is stored"
        for side in ("request", "response"):
            body = shown[side]["body"]
            assert body.startswith("before größe ") and body.endswith(" after ABCD1234EFGH5678IJKL end"), (
                f"The words around {kind} in a {route} body are changed"
            )


def test_captured_exchanges_hold_no_credential(lead, project):
    """The same raw exchanges, sent in a batch and in a live session, are redacted by the same rules."""
    made = {"headers": header_exchanges(), "urls": url_exchanges(), "bodies": body_exchanges()}
    sent = {"headers": made["headers"], "urls": made["urls"], "bodies": made["bodies"][0]}
    batch = store_batch(lead, project, "batch", [result(name, given) for name, given in sent.items()])
    live = Live(lead, project)
    live.send(*({"test_name": name, "status": "PASSED"} for name in sent))
    for name, given in sent.items():
        live.exchanges(name, given)
    streamed = live.finish()
    for route, run in (("batch", batch), ("live", streamed)):
        found = ids(lead, run)
        stored = {name: exchanges_of(lead, run, found[name]) for name in sent}
        for name, answer in stored.items():
            assert answer["total"] == len(answer["items"]) == len(sent[name]), (
                f"The {route} test with {name} does not hold its {len(sent[name])} exchanges"
            )
            assert answer["dropped"] == 0, f"A {route} exchange was dropped"
        check_headers(stored["headers"]["items"], made["headers"], route)
        check_urls(stored["urls"]["items"], made["urls"], route)
        check_bodies(stored["bodies"]["items"], made["bodies"], route)


def test_captured_exchanges_are_capped_and_counted(lead, project):
    def many(amount):
        return [{"method": "GET", "url": f"https://api.example.test/n?page={number}"} for number in range(amount)]

    good = {
        "method": "PUT",
        "url": "https://api.example.test/api/products/42/items/0b1f7e4a-3c55-4c1e-9f4e-2f3a5b6c7d8e?page=1",
        "status": 204,
        "duration_ms": 17,
    }
    words = "größe and words " * 1500
    bodies = {"short": "word " * 3000, "long": words}
    sent = [
        result("twenty", many(20)),
        result("more", many(25)),
        result("fine", [good, {**good, "endpoint": "/api/things/{thing}"}]),
        result("malformed", [good, {"method": "GET"}, {**good, "method": "NOT A METHOD"}, good], "FAILED"),
        result("bodies", [{**good, "response": {"headers": {}, "body": body}} for body in bodies.values()]),
    ]
    run = store_batch(lead, project, "caps", sent)
    rows = {row["test_name"]: row for row in listed_tests(lead, run)[0]}
    assert {name: row["status"] for name, row in rows.items()} == {one["test_name"]: one["status"] for one in sent}, (
        "A batch with malformed exchanges does not keep all its results"
    )
    stored = {name: exchanges_of(lead, run, row["id"]) for name, row in rows.items()}
    for name, kept, dropped in (("twenty", 20, 0), ("more", 20, 5), ("malformed", 2, 2), ("fine", 2, 0)):
        answer = stored[name]
        assert len(answer["items"]) == answer["total"] == kept, (
            f"Of the {name} exchanges {len(answer['items'])} are kept"
        )
        assert answer["dropped"] == dropped, f"Of the {name} exchanges {answer['dropped']} are counted as dropped"
    crowd = store_batch(lead, project, "crowd", [result(f"t{number}", many(20)) for number in range(52)])
    amounts = [exchanges_of(lead, crowd, test)["total"] for test in ids(lead, crowd).values()]
    assert sum(amounts) == 1000, f"A run sent 1,040 exchanges keeps {sum(amounts)}"
    pages = [item["url"].split("page=")[1] for item in stored["more"]["items"]]
    assert pages == [str(number) for number in range(20)], "The kept exchanges are not the first 20 in their order"
    derived, named = stored["fine"]["items"]
    assert (derived["method"], derived["status"], derived["duration_ms"]) == ("PUT", 204, 17), (
        "An exchange's facts read back changed"
    )
    assert derived["endpoint"] == "/api/products/{id}/items/{id}", (
        "The endpoint derived from a URL is not its path template"
    )
    assert named["endpoint"] == "/api/things/{thing}", "The endpoint sent with an exchange is not kept"
    short, long = (item["response"] for item in stored["bodies"]["items"])
    assert short["body"] == bodies["short"] and not short["body_truncated"], "A body under 16 KB is not kept whole"
    text, _, marker = long["body"].partition("…[truncated: ")
    assert long["body_truncated"] and marker.endswith(" bytes not stored]"), "A cut body does not end with its marker"
    kept = len(text.encode())
    assert words.startswith(text) and 15_000 < kept <= 16_384, f"A body over 16 KB is cut to {kept} bytes"
    assert int(marker.split()[0]) == len(words.encode()) - kept, (
        "The marker does not give the number of bytes not stored"
    )


def test_captured_exchanges_are_read_only_within_their_project_and_run(lead, person, project):
    secret = {
        "method": "GET",
        "url": "https://api.example.test/mine",
        "response": {"headers": {}, "body": "only for members"},
    }
    runs = [store_batch(lead, project, build, [result("a " + build, [secret])]) for build in ("one", "two")]
    tests = [listed_tests(lead, run)[0][0]["id"] for run in runs]
    crossed = lead.get(f"runs/{runs[0]}/tests/{tests[1]}/http-exchanges").status_code
    assert crossed == 404, f"Another run's test answered {crossed}"
    path = f"runs/{runs[0]}/tests/{tests[0]}/http-exchanges"
    for role in ("viewer", "tester", "qa_engineer"):
        someone = person(role)
        answer = someone.get(path).status_code
        assert answer in (403, 404), f"A {role} outside the project read its exchanges: {answer}"
        who = expect(someone.get("auth/me"), 200).json()["id"]
        expect(lead.http.post(f"projects/{project}/members", json={"user_id": who, "role": role.upper()}), 201)
        shown = someone.get(path)
        assert shown.status_code == 200, f"A {role} of the project was answered {shown.status_code}"
        assert shown.json()["items"][0]["response"]["body"] == "only for members", (
            f"A {role} reads other exchanges than were sent"
        )
