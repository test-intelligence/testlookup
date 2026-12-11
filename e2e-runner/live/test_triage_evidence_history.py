"""Disposable proof of how triage evidence grades stored history.

One synthetic test fails in five runs of one project. Its history is built
only from records a person can create: analyses classified by a project
hint (no model is called for those) and corrections. The journey then reads
the stored evidence for each run and checks the grade it reports.
"""

import pytest
from test_integrated_journeys import account, data, fixture_label, upload

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]


def brief(source):
    return source["kind"], source["category"], source["build_number"]


def test_triage_evidence_grades_history_and_rechecks_access(project, role_client):
    lead, pid, name = project
    engineer, person = account(project, role_client, "QA_ENGINEER")
    admin, _ = role_client("ADMIN")
    label = fixture_label(project)
    leaf = label + "_failure_a"
    hints = f"projects/{pid}/classification-hints"
    runs, cases, siblings = {}, {}, {}

    def record(suffix):
        runs[suffix], rows = upload(project, label, suffix)
        cases[suffix] = rows[leaf]["id"]
        siblings[suffix] = rows[label + "_failure_b"]["id"]

    def build(suffix):
        return f"{label}-{suffix}"

    def evidence(client, suffix):
        return data(client.get(f"analyze/{cases[suffix]}/triage-evidence"))

    def analyze(suffix, category):
        result = data(engineer.post("analyze", json={"test_case_id": cases[suffix]}))
        assert result["failure_category"] == category
        assert result["provenance"]["mode_used"] == "hint"
        return result["analysis_id"]

    def prior(category, suffix):
        return "prior_analysis", category, build(suffix)

    def human(category, suffix):
        return "human_correction", category, build(suffix)

    for suffix in ("one", "two", "three"):
        record(suffix)

    # Nothing is stored yet: the answer is a grade, not an error.
    empty = evidence(engineer, "three")
    assert (empty["history_status"], empty["sources"]) == ("insufficient", [])
    assert empty["current_category"] is None and empty["classification_source"] is None

    # One analysis of the first run. It is history for later runs only.
    hint = data(
        lead.post(
            hints,
            json={"match_field": "test_name", "pattern": leaf, "category": "INFRASTRUCTURE"},
        ),
        201,
    )
    first = analyze("one", "INFRASTRUCTURE")
    own = evidence(engineer, "one")
    assert (own["current_category"], own["classification_source"]) == (
        "INFRASTRUCTURE",
        "analysis",
    )
    assert (own["history_status"], own["sources"]) == ("insufficient", [])
    later = evidence(engineer, "two")
    assert later["current_category"] is None and later["history_status"] == "available"
    [source] = later["sources"]
    assert brief(source) == prior("INFRASTRUCTURE", "one")
    assert (source["run_id"], source["test_case_id"]) == (runs["one"], cases["one"])
    assert evidence(engineer, "three")["sources"] == later["sources"]
    sibling = data(engineer.get(f"analyze/{siblings['two']}/triage-evidence"))
    assert (sibling["history_status"], sibling["sources"]) == ("insufficient", [])

    # A second analysis that disagrees: newest run first, graded as a conflict.
    data(lead.patch(f"{hints}/{hint['id']}", json={"category": "PRODUCT_BUG"}))
    second = analyze("two", "PRODUCT_BUG")
    analyses = evidence(engineer, "three")
    assert [brief(item) for item in analyses["sources"]] == [
        prior("PRODUCT_BUG", "two"),
        prior("INFRASTRUCTURE", "one"),
    ]
    assert analyses["history_status"] == "conflicting"
    middle = evidence(engineer, "two")
    assert (middle["current_category"], middle["classification_source"]) == (
        "PRODUCT_BUG",
        "analysis",
    )
    assert [brief(item) for item in middle["sources"]] == [prior("INFRASTRUCTURE", "one")]
    assert middle["history_status"] == "conflicting"
    assert evidence(engineer, "one")["sources"] == []

    # A person's correction is listed first, with the record it was made on.
    correction = data(
        engineer.post(
            f"feedback/{second}",
            json={"rating": "incorrect", "corrected_category": "TEST_DATA"},
        ),
        201,
    )["feedback_id"]
    corrected = evidence(engineer, "three")
    made, *kept = corrected["sources"]
    assert brief(made) == human("TEST_DATA", "two")
    assert (made["source_id"], made["run_id"], made["test_case_id"]) == (
        correction,
        runs["two"],
        cases["two"],
    )
    # The corrected analysis is not counted again as a prior analysis.
    assert kept == analyses["sources"]
    assert corrected["history_status"] == "conflicting"
    target = evidence(engineer, "two")
    assert (target["current_category"], target["classification_source"]) == (
        "TEST_DATA",
        "human",
    )
    assert [brief(item) for item in target["sources"]] == [
        human("TEST_DATA", "two"),
        prior("INFRASTRUCTURE", "one"),
    ]
    earliest = evidence(engineer, "one")
    assert [brief(item) for item in earliest["sources"]] == [human("TEST_DATA", "two")]
    assert earliest["history_status"] == "conflicting"

    # Editing a correction keeps its identity. A newer one, by another
    # person on another run, replaces it as the single correction listed.
    data(
        engineer.put(
            f"feedback/{second}",
            json={"rating": "incorrect", "corrected_category": "AUTOMATION_DEFECT"},
        )
    )
    edited = evidence(engineer, "three")["sources"][0]
    assert (edited["source_id"], edited["recorded_at"], edited["category"]) == (
        correction,
        made["recorded_at"],
        "AUTOMATION_DEFECT",
    )
    newer = data(
        lead.post(
            f"feedback/{first}",
            json={"rating": "incorrect", "corrected_category": "FLAKY"},
        ),
        201,
    )["feedback_id"]
    replaced = evidence(engineer, "three")
    assert [
        item["source_id"]
        for item in replaced["sources"]
        if item["kind"] == "human_correction"
    ] == [newer]
    assert brief(replaced["sources"][0]) == human("FLAKY", "one")
    assert evidence(lead, "three") == replaced

    # Withdrawing a correction removes it as a source. The next newest one
    # is listed again, and with none left only the analyses remain.
    data(lead.put(f"feedback/{first}", json={"rating": "correct"}))
    fallback = evidence(engineer, "three")["sources"][0]
    assert (fallback["source_id"], fallback["category"]) == (
        correction,
        "AUTOMATION_DEFECT",
    )
    data(engineer.put(f"feedback/{second}", json={"rating": "correct"}))
    withdrawn = evidence(engineer, "three")
    assert withdrawn["sources"] == analyses["sources"]
    assert withdrawn["history_status"] == "conflicting"

    # Another project runs a test of the same name and analyses it. Its
    # run is older than this project's fifth run and must not be read.
    other_name = name + "-hist"
    other_id = data(
        lead.post("projects", json={"name": other_name, "slug": other_name}), 201
    )["id"]
    try:
        _, foreign = upload((lead, other_id, other_name), label)
        data(
            lead.post(
                f"projects/{other_id}/classification-hints",
                json={"match_field": "test_name", "pattern": leaf, "category": "FLAKY"},
            ),
            201,
        )
        outside = data(
            lead.post("analyze", json={"test_case_id": foreign[leaf]["id"]})
        )
        assert outside["failure_category"] == "FLAKY"

        # Only the newest three analyses are read. They agree, so the older
        # analysis that disagreed no longer makes the history a conflict.
        analyze("three", "PRODUCT_BUG")
        record("four")
        analyze("four", "PRODUCT_BUG")
        record("five")
        window = evidence(engineer, "five")
        assert [brief(item) for item in window["sources"]] == [
            prior("PRODUCT_BUG", "four"),
            prior("PRODUCT_BUG", "three"),
            prior("PRODUCT_BUG", "two"),
        ]
        assert window["history_status"] == "available"
        assert window["current_category"] is None
        assert {item["run_id"] for item in window["sources"]} <= set(runs.values())
        assert evidence(engineer, "five") == window

        # Access is checked on every request. Removing the reader's
        # membership refuses the read and both writes, and changes nothing.
        path = f"analyze/{cases['five']}/triage-evidence"
        member = f"projects/{pid}/members/{person['id']}"
        removed = admin.delete(member)
        assert removed.status_code == 204
        refusal = data(engineer.get(path), 403)
        assert "sources" not in refusal
        data(engineer.post("analyze", json={"test_case_id": cases["five"]}), 403)
        data(
            engineer.put(
                f"feedback/{second}",
                json={"rating": "incorrect", "corrected_category": "FLAKY"},
            ),
            403,
        )
        assert evidence(lead, "five") == window
        data(
            admin.post(
                f"projects/{pid}/members",
                json={"user_id": person["id"], "role": "QA_ENGINEER"},
            ),
            201,
        )
        assert evidence(engineer, "five") == window
    finally:
        deleted = lead.delete(f"projects/{other_id}")
        assert deleted.status_code == 204
