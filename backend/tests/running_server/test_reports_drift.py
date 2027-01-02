"""What changed around the code between two runs."""

import json

from reports_support import case, junit, read, store_batch, store_file

BEFORE = {
    "v": 1,
    "runtime": {"python": "3.11.8", "node": "20.11.1"},
    "dependency_fingerprints": {"poetry.lock": "a1" * 32, "go.sum": "c3" * 32, "Cargo.lock": "e5" * 32},
    "image_digests": {"app": "sha256:" + "1f" * 32, "db": "sha256:" + "3d" * 32},
    "env": {"TZ": "UTC", "LANG": "C.UTF-8"},
}
AFTER = {
    "v": 1,
    "runtime": {"python": "3.11.9", "node": "20.11.1"},
    "dependency_fingerprints": {"poetry.lock": "b2" * 32, "yarn.lock": "d4" * 32, "Cargo.lock": "e5" * 32},
    "image_digests": {"app": "sha256:" + "2e" * 32, "db": "sha256:" + "3d" * 32},
    "env": {"TZ": "Europe/Berlin", "LANG": "C.UTF-8"},
}


def drift(caller, run):
    return read(caller, f"runs/{run}/regression-diff", "The run's changes view")["config_drift"]


def changes(shown):
    return {(entry["key"], entry["change"]): (entry["old"], entry["new"]) for entry in shown["entries"]}


def test_the_changes_view_lists_configuration_drift(lead, project):
    green = junit([case("a"), case("b")])
    place = {"branch": "main", "environment": "staging"}
    baseline = store_file(lead, project, "1", green, run_context=json.dumps(BEFORE), **place)
    red = [{"test_name": name, "class_name": "Checks", "suite_name": "suite", "status": "FAILED"} for name in "ab"]
    same = drift(lead, store_batch(lead, project, "2", red, run_context=BEFORE, **place))
    assert same["baseline_run_id"] == baseline, "The changes view does not compare with the last good run"
    assert same["entries"] == [], "Two runs with the same context show drift"
    for route in ("file", "batch"):
        failing = junit([case("a", "failed", message="m"), case("b", "failed", message="m")])
        run = (
            store_file(lead, project, "3", failing, run_context=json.dumps(AFTER), **place)
            if route == "file"
            else store_batch(lead, project, "4", red, run_context=AFTER, **place)
        )
        shown = changes(drift(lead, run))
        assert set(shown) == {
            ("poetry.lock", "changed"),
            ("go.sum", "removed"),
            ("yarn.lock", "added"),
            ("python", "changed"),
            ("app", "changed"),
            ("TZ", "changed"),
        }, f"The drift of a {route} run lists other changes than were sent"
        assert shown["python", "changed"] == ("3.11.8", "3.11.9"), f"The versions of a {route} run read back changed"
        assert shown["TZ", "changed"] == ("UTC", "Europe/Berlin"), f"The time zones of a {route} run read back changed"
        old, new = shown["app", "changed"]
        assert old in (BEFORE["image_digests"]["app"],) and new in (AFTER["image_digests"]["app"],), (
            f"An image digest of a {route} run is changed"
        )
        old, new = shown["poetry.lock", "changed"]
        assert old and new and ("a1" * 32).startswith(old) and ("b2" * 32).startswith(new), (
            f"A lockfile hash of a {route} run is changed"
        )
    bare = drift(lead, store_file(lead, project, "5", failing, branch="feature/größe", environment="prod"))
    assert bare["context_state"] != "recorded", "A run without a context is shown as if it had one"
    assert changes(bare) == {
        ("branch", "changed"): ("main", "feature/größe"),
        ("environment", "changed"): ("staging", "prod"),
    }, "Without a context the changed branch and environment are not the only drift listed"
