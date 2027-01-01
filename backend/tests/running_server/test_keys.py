"""A project key does what it was issued for, in its own project, until revoked."""

from reports import report


def accepted(caller, project, build):
    raw, expected = report(passed=1, failure=1)
    response = caller.upload(project, build, raw)
    assert response.status_code == 202, f"Upload answered {response.status_code}"
    receipt = response.json()
    assert caller.settled(receipt) == "succeeded", "A valid report was not stored"
    return receipt["run_id"], expected


def test_a_key_cannot_read_another_project(lead, new_project, new_key):
    # Both projects have the same owner, so only the key's own limit can refuse.
    own, other = new_project(), new_project()
    own_run, expected = accepted(lead, own, "own")
    other_run, _ = accepted(lead, other, "other")
    reader = new_key(own, "project:read")
    assert reader.outcomes(own_run) == expected, "The key cannot read its own project"
    for path, params in (
        (f"runs/{other_run}", {}),
        (f"runs/{other_run}/tests", {}),
        ("runs", {"project_id": other}),
    ):
        answer = reader.get(path, **params).status_code
        assert answer in (403, 404), f"Reading another project answered {answer}"


def test_a_key_cannot_write_to_another_project(lead, new_project, new_key):
    own, other = new_project(), new_project()
    writer = new_key(own, "project:write")
    accepted(writer, own, "own")
    answer = writer.upload(other, "stray", report(passed=1)[0]).status_code
    assert answer in (403, 404), f"Writing to another project answered {answer}"
    assert lead.runs(other) == [], "The refused upload left a run"


def test_a_read_key_cannot_upload(lead, project, new_key):
    reader = new_key(project, "project:read")
    assert reader.runs(project) == [], "A new project already lists runs"
    answer = reader.upload(project, "read-only", report(passed=1)[0]).status_code
    assert answer == 403, f"Uploading with a read key answered {answer}"
    assert lead.runs(project) == [], "The refused upload left a run"


def test_a_revoked_key_stops_at_once(admin, lead, project, new_key):
    writer = new_key(project, "project:write")
    run, expected = accepted(writer, project, "before")
    answer = admin.http.delete("keys/" + writer.key_id).status_code
    assert answer == 204, f"Revoking the key answered {answer}"
    answer = writer.upload(project, "after", report(passed=1)[0]).status_code
    assert answer == 401, f"A revoked key answered {answer}"
    assert lead.runs(project) == [run], "The revoked key left a run"
    assert lead.outcomes(run) == expected, "Revoking the key changed an accepted run"
