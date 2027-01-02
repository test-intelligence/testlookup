"""What a reader sees must be what the report said."""

from reports import report


def stored(caller, project, build, raw, **options):
    response = caller.upload(project, build, raw, **options)
    assert response.status_code == 202, f"Upload answered {response.status_code}"
    receipt = response.json()
    state = caller.settled(receipt)
    assert state == "succeeded", f"A valid report ended {state}"
    return receipt


def test_run_totals_and_outcomes_equal_the_report(lead, project):
    raw, expected = report(passed=5, failure=3, error=2, skipped=1)
    run = stored(lead, project, "totals", raw)["run_id"]
    assert lead.outcomes(run) == expected, "Stored outcomes differ from the report"
    summary = lead.get("runs/" + run).json()
    totals = tuple(summary[key + "_tests"] for key in ("total", "passed", "failed", "broken", "skipped"))
    assert totals == (11, 5, 3, 2, 1), f"Run totals read {totals}"


def test_a_repeated_delivery_stays_one_run(lead, project):
    raw, expected = report(passed=2, failure=1)
    first = stored(lead, project, "repeat", raw, delivery="repeat-1")
    for _ in range(2):
        again = stored(lead, project, "repeat", raw, delivery="repeat-1")
        same = all(again[key] == first[key] for key in ("run_id", "task_id"))
        assert same, "A repeated delivery got a new identity"
    assert lead.runs(project) == [first["run_id"]], "Repeats changed the run list"
    assert lead.outcomes(first["run_id"]) == expected, "Repeats changed the stored outcomes"


def test_changed_results_cannot_reuse_a_delivery_key(lead, project):
    raw, expected = report(passed=1, failure=2)
    first = stored(lead, project, "conflict", raw, delivery="conflict-1")
    better, _ = report(passed=3)
    answer = lead.upload(project, "conflict", better, delivery="conflict-1").status_code
    assert answer == 409, f"Changed results under a used key answered {answer}"
    assert lead.runs(project) == [first["run_id"]], "The refused upload left a run"
    assert lead.outcomes(first["run_id"]) == expected, "The refused upload changed the results"


def never_a_run(caller, project, raw):
    response = caller.upload(project, "damaged", raw)
    if response.status_code == 202:
        state = caller.settled(response.json())
        assert state == "failed", f"A report without results ended {state}"
    else:
        assert 400 <= response.status_code < 500, f"Upload answered {response.status_code}"
    assert caller.runs(project) == [], "A report without results left a run"


def test_a_truncated_report_is_never_a_run(lead, project):
    raw, _ = report(passed=3)
    never_a_run(lead, project, raw[: raw.index(b"<testcase") + 20])


def test_an_empty_suite_is_never_a_run(lead, project):
    never_a_run(lead, project, b'<testsuite name="empty" tests="0"/>')
