"""Failure text loses its secrets, keeps its words, and leaks nowhere."""

import json
import threading
import time

import httpx
from api_client import SetupFailed
from redaction_support import (
    Live,
    count_of,
    free_text_secrets,
    leaks,
    personal_data,
    provider_tokens,
    raw,
)
from reports_support import (
    ZIP,
    allure_result,
    case,
    details,
    junit,
    listed_tests,
    mark,
    read,
    run_of,
    run_rows,
    store_batch,
    store_file,
    totals,
    zipped,
)

CLEAN = {
    "assertion": (
        "AssertionError: expected größe 日本 to be 3, got 4\n  - left\n  + right\t(tab)",
        'Traceback (most recent call last):\n  File "cart.py", line 7, in total\n    assert a == b',
    ),
    "short": ("x", "at Cart.total(Cart.java:42)\n\tat Main.main(Main.java:3)"),
    "symbols": ("<div class=\"a\"> & 'b' != {c: [1, 2]} 100% #7 é", "a\n\n\nb  c   d"),
}


def failures():
    """(kind, message, trace, hidden value or None) for secrets, personal data and ordinary text."""
    listed = [(kind, text, value) for kind, (text, value) in free_text_secrets().items()]
    listed += [(kind, value, value) for kind, value in personal_data().items()]
    made = {
        kind: (f"before größe {text} after it", f"first line\n  found {text} here\nlast line é", value)
        for kind, text, value in listed
    }
    return made, {name: (*texts, None) for name, texts in CLEAN.items()}


def test_failure_text_is_cleaned_on_every_route(lead, project):
    routes = {}
    for route in ("file", "batch", "live"):
        hidden, clean = failures()
        texts = hidden | clean
        rows = [
            {
                "test_name": name,
                "class_name": "Checks",
                "suite_name": "suite",
                "status": "FAILED",
                "error_message": text[0],
                "stack_trace": text[1],
            }
            for name, text in texts.items()
        ] + [{"test_name": "passes", "class_name": "Checks", "suite_name": "suite", "status": "PASSED"}]
        if route == "file":
            run = store_file(
                lead,
                project,
                route,
                junit(
                    [case(name, "failed", message=text[0], trace=text[1]) for name, text in texts.items()]
                    + [case("passes")]
                ),
            )
        elif route == "batch":
            run = store_batch(lead, project, route, rows)
        else:
            live = Live(lead, project)
            live.send(*rows)
            run = live.finish()
        routes[route] = run, hidden, clean
    for route, (run, hidden, clean) in routes.items():
        stored = details(lead, run)
        assert set(stored) == {*hidden, *clean, "passes"}, f"Redacting a {route} run changed its test names"
        assert totals(run_of(lead, run)) == count_of(failed=len(hidden) + len(clean), passed=1), (
            f"Redacting a {route} run changed its counts"
        )
        for name, (message, trace, _) in clean.items():
            assert stored[name]["error_message"] == message, (
                f"An ordinary {name} message sent by {route} reads back changed"
            )
            assert stored[name]["execution"]["stack_trace"] == trace, (
                f"An ordinary {name} trace sent by {route} reads back changed"
            )
        for kind, (_, _, value) in hidden.items():
            body = stored[kind]
            assert body["status"] == "FAILED", f"Redacting {kind} sent by {route} changed the outcome"
            shown = {"message": body["error_message"], "stack trace": body["execution"]["stack_trace"]}
            for where, text in shown.items():
                assert value not in (text or ""), f"A {where} sent by {route} shows {kind}"
            assert value not in json.dumps(body, ensure_ascii=False), (
                f"The detail of a test sent by {route} shows {kind}"
            )
            assert shown["message"].startswith("before größe ") and shown["message"].endswith(" after it"), (
                f"The words around {kind} sent by {route} are lost"
            )
            assert shown["stack trace"].startswith("first line\n") and shown["stack trace"].endswith("\nlast line é"), (
                f"The lines around {kind} sent by {route} are lost"
            )


def test_no_view_of_a_run_shows_a_secret(lead, project):
    m = mark()
    secrets = {kind: text for kind, text in free_text_secrets().items()}
    values = {kind: value for kind, (_, value) in secrets.items()}
    whole = " ; ".join(text for text, _ in secrets.values())
    text = f"pays {m} {whole} end"
    names = [f"pays {m}", f"ships {m}"]
    first = store_batch(
        lead, project, "1", [{"test_name": name, "suite_name": "suite", "status": "PASSED"} for name in names]
    )
    second = store_file(
        lead,
        project,
        "2",
        junit([case(name, "failed", cls="", message=text, trace=text) for name in names]),
        branch="main",
    )
    third = store_batch(
        lead,
        project,
        "3",
        [
            {"test_name": name, "suite_name": "suite", "status": "FAILED", "error_message": text, "stack_trace": text}
            for name in names
        ],
    )
    for run in (second, third):
        test = listed_tests(lead, run)[0][0]["id"]
        views = {
            "test list": (f"runs/{run}/tests", {}),
            "run page": (f"runs/{run}", {}),
            "test detail": (f"runs/{run}/tests/{test}", {}),
            "enriched detail": (f"runs/{run}/tests/{test}/rich-detail", {}),
            "steps": (f"runs/{run}/tests/{test}/steps", {}),
            "history": (f"runs/{run}/tests/{test}/history", {}),
            "inbox": ("me/assigned-failures", {"project_id": project, "scope": "team"}),
            "search by name": ("search", {"q": m, "project_id": project}),
            "comparison": ("runs/compare", {"left": first, "right": run}),
            "changes view": (f"runs/{run}/regression-diff", {}),
            "summary report": ("reports/summary", {"project_id": project}),
            "run export": (f"runs/{run}/export", {}),
            "failure signatures": ("runs/failure-signatures", {"run_id": run}),
            "run list": ("runs", {"project_id": project}),
        }
        for view, (path, params) in views.items():
            answer = lead.get(path, **params)
            found = leaks(answer.content.decode("utf-8", "replace"), values)
            assert not found, f"The {view} shows {found[0]}"
            needed = view in (
                "test list",
                "test detail",
                "enriched detail",
                "inbox",
                "search by name",
                "comparison",
                "failure signatures",
            )
            assert not needed or answer.status_code == 200, f"The {view} answered {answer.status_code}"
        assert m in raw(lead, "me/assigned-failures", project_id=project, scope="team"), (
            "The inbox does not hold the failures"
        )
    assert len(run_rows(lead, project)) == 3, "A run with secrets in it is not listed"
    for kind, value in values.items():
        found = read(lead, "search", "The search", q=value, project_id=project)
        assert found["total"] == 0, f"A search for {kind} finds a stored result"


def test_a_streaming_run_shows_no_secret(lead, project):
    hidden, _ = failures()
    values = {kind: value for kind, (_, _, value) in hidden.items()}
    live = Live(lead, project)
    ready, done, heard = threading.Event(), threading.Event(), []

    def listen():
        with httpx.Client(
            base_url=lead.http.base_url, headers=dict(lead.http.headers), timeout=3, trust_env=False
        ) as http:
            while not done.is_set():
                try:
                    with http.stream("GET", "stream/sse/" + project) as stream:
                        for line in stream.iter_lines():
                            heard.append(line)
                            ready.set()
                            if done.is_set():
                                break
                except httpx.TransportError:
                    """A quiet stream is opened again until the test is done."""

    listener = threading.Thread(target=listen)
    listener.start()
    ready.wait(20)
    try:
        for number, (kind, (message, trace, _)) in enumerate(hidden.items()):
            live.send({"test_name": f"t{number}", "status": "FAILED", "error_message": message, "stack_trace": trace})
        end = time.monotonic() + 60
        while (listing := listed_tests(lead, live.run))[1] < len(hidden) and time.monotonic() < end:
            time.sleep(0.2)
        rows, total = listing
        assert total == len(hidden), f"The streaming run lists {total} of {len(hidden)} tests"
        paths = {
            "run page": f"runs/{live.run}",
            "test list": f"runs/{live.run}/tests",
            "live sessions": f"stream/active?project_id={project}",
            "inbox": f"me/assigned-failures?project_id={project}&scope=team",
        }
        for row in rows[:4]:
            paths |= {
                f"{view} of {row['test_name']}": f"runs/{live.run}/tests/{row['id']}{path}"
                for view, path in (("detail", ""), ("enriched detail", "/rich-detail"))
            }
        for view, path in paths.items():
            found = leaks(lead.http.get(path).content.decode("utf-8", "replace"), values)
            assert not found, f"While streaming, the {view.split(' of ')[0]} shows {found[0]}"
        while len(heard) <= 2 and time.monotonic() < end:
            time.sleep(0.2)
        if len(heard) <= 2:
            raise SetupFailed("the live stream sent nothing, so it could not be read for secrets")
        found = leaks("\n".join(heard), values)
        assert not found, f"The live stream shows {found[0]}"
    finally:
        done.set()
        live.finish()
        listener.join(30)


def test_steps_and_captured_output_show_no_secret(lead, project):
    def step(name, title, value, *steps):
        return {
            "name": f"{name} {title}",
            "status": "failed",
            "stage": "finished",
            "steps": list(steps),
            "attachments": [],
            "start": 1,
            "stop": 2,
            "parameters": [{"name": "sent", "value": f"value {value}"}],
            "statusDetails": {"message": f"step {value}", "trace": f"in {value}"},
        }

    secrets = {kind: text for kind, text in free_text_secrets().items()}
    values = {kind: value for kind, (_, value) in secrets.items()}
    titles = list(provider_tokens().values())
    values |= {f"the token of title {number}": title for number, title in enumerate(titles)}
    results = []
    for number, (text, _) in enumerate(secrets.values()):
        title = titles[number % len(titles)]
        one = allure_result(
            case(f"t{number}", "failed", message="plain", trace="plain"),
            steps=[step("opens", title, text, step("enters", title, text))],
            parameters=[{"name": "input", "value": f"given {text}"}],
        )
        results.append(one)
    allure = store_file(
        lead,
        project,
        "allure",
        zipped({one["uuid"] + "-result.json": json.dumps(one) for one in results}),
        "allure",
        ZIP,
    )
    rows = "".join(
        f'<testcase classname="c" name="t{number}"><failure message="m"/><system-out>out {text} end</system-out><system-err>err {text} end</system-err></testcase>'
        for number, (text, _) in enumerate(secrets.values())
    )
    output = store_file(lead, project, "output", f'<testsuite name="s">{rows}</testsuite>'.encode())
    for source, run in (("an Allure step or parameter", allure), ("captured output", output)):
        for row in listed_tests(lead, run)[0]:
            for view in ("", "/rich-detail", "/steps"):
                found = leaks(raw(lead, f"runs/{run}/tests/{row['id']}{view}"), values)
                assert not found, f"The text of {source} shows {found[0]}"
    for row in listed_tests(lead, allure)[0]:
        top = read(lead, f"runs/{allure}/tests/{row['id']}/steps", "The test's steps")["steps"]
        assert [one["name"].split()[0] for one in top] == ["opens"], "Redacting an Allure step removed it"
        assert [one["name"].split()[0] for one in top[0]["steps"]] == ["enters"], (
            "Redacting an inner Allure step removed it"
        )
