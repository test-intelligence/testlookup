"""Who may change what, and who may give roles. Each change is tried by every role a person can hold."""

import pytest
from api_client import day_before, expect
from roles_support import (
    JOBS,
    RANKS,
    REFUSED,
    ROLES,
    Person,
    allowed,
    at_least,
    below,
    each,
    failing,
    mark,
    only_test,
    passing,
    refused,
    soon,
)


class Place:
    """A project everybody belongs to with the role they hold on the instance."""


@pytest.fixture(scope="module")
def place(cast, staff):
    here = Place()
    here.lead, here.word = staff["QA_LEAD"], "place" + mark()
    here.name = "Place " + mark()
    here.project = cast.project(here.lead, here.name)
    cast.enrol(here.project, staff)
    results = [failing("fails " + here.word, here.word), passing("passes " + here.word, here.word)]
    here.runs = [cast.run(here.lead, here.project, results, f"{here.word}-{n}") for n in range(2)]
    here.test = only_test(here.lead, here.runs[0])
    return here


def try_all(staff, what, rank, attempt, codes=(200, 201, 202, 204)):
    """Each role tries once. Gives the answers of those who may."""
    answers = {}
    for role in ROLES:
        answer = attempt(staff[role], role)
        if role in at_least(rank):
            answers[role] = allowed(answer, f"{what} as {role}", codes)
        else:
            refused(answer, f"{what} as {role}")
    return answers


def results_of(word):
    return [{"test_name": "sent " + word, "suite_name": "sent", "status": "PASSED"}]


def check_only_engineers_and_above_send_results(cast, staff):
    lead = staff["QA_LEAD"]
    project, other = cast.project(lead), cast.project(cast.person("QA_LEAD"))
    cast.enrol(project, staff)
    report = b'<testsuite name="sent" tests="1"><testcase classname="c" name="n" time="0.1"/></testsuite>'
    receipts = {}

    def send(role):
        person = staff[role]
        for way, answer in (
            ("file", person.upload(project, f"file-{role}", report)),
            ("batch", person.batch(project, f"batch-{role}", results_of(role))),
        ):
            if role in at_least("QA_ENGINEER"):
                receipts[f"{way}-{role}"] = (person, allowed(answer, f"Sending a {way} as {role}", (202,)).json())
            else:
                refused(answer, f"Sending a {way} as {role}", (403,))
                assert "QA Engineer role" in answer.text, (
                    f"The refusal of a {way} sent as {role} does not name the rank"
                )
        if role != "ADMIN":
            refused(person.upload(other, "stray", report), f"A file sent to a foreign project as {role}")
            refused(person.batch(other, "stray", results_of(role)), f"A batch sent to a foreign project as {role}")

    each(ROLES, send)
    for name, (person, receipt) in receipts.items():
        assert person.settled(receipt) == "succeeded", f"The accepted {name} was not stored"
    rows = allowed(lead.get("runs", project_id=project, size=500), "The run list").json()["items"]
    assert {row["build_number"]: row["id"] for row in rows} == {
        name: receipt["run_id"] for name, (_, receipt) in receipts.items()
    }, "The project does not hold exactly the runs that were accepted"
    assert staff["ADMIN"].runs(other) == [], "A refused upload left a run in the foreign project"


def test_a_key_of_the_namesake_leaves_nothing(cast, staff, new_key, lead):
    name = "Namesake " + mark()
    owner = Person(lead.http, expect(lead.get("auth/me"), 200).json())
    own, other = cast.project(owner, name), cast.project(owner, name)
    writer = new_key(own, "project:write")
    report = b'<testsuite name="sent" tests="1"><testcase classname="c" name="n" time="0.1"/></testsuite>'
    body = {"project_id": other, "build_number": "stray", "results": results_of("key"), "run_ai": False}
    refused(writer.upload(other, "stray", report), "A file sent to the namesake with a key")
    refused(writer.http.post("ingest", json=body), "A batch sent to the namesake with a key")
    receipt = expect(writer.http.post("ingest", json={**body, "project_id": own}), 202).json()
    assert writer.settled(receipt) == "succeeded", "The key's own project did not store the batch"
    assert lead.runs(own) == [receipt["run_id"]], "The key's own project holds other runs"
    assert lead.runs(other) == [], "The refused uploads left a run in the namesake"


def check_the_comparison_report_follows_its_permission(cast, staff, place):
    holders = {
        "QA_ENGINEER": "QA Engineer",
        "QA_LEAD": "QA Lead",
        "ADMIN": "Admin",
        "RELEASE_MANAGER": "Release Manager",
        "DEVELOPER": "Developer",
    }
    left, right = place.runs

    def ask(person):
        return person.send("POST", "runs/compare/report", left=left, right=right)

    for role in ROLES:
        if role in holders:
            allowed(ask(staff[role]), f"The comparison report as {role}")
        else:
            answer = ask(staff[role])
            refused(answer, f"The comparison report as {role}", (403,))
            assert "analysis.trigger" in answer.text, "The refusal does not name the missing permission"
            assert all(name in answer.text for name in holders.values()), "The refusal does not name who holds it"
    extra, half = cast.crowd(("VIEWER", ["DEVELOPER"]), ("VIEWER", ["DEVELOPER"]))
    cast.join(place.project, extra, "VIEWER", ["DEVELOPER"])
    allowed(ask(extra), "The comparison report as a viewer who is also a developer")
    refused(extra.batch(place.project, "extra", results_of("extra")), "Sending results as viewer and developer")
    cast.join(place.project, half, "VIEWER")
    refused(ask(half), "The comparison report as a developer on the instance only")


def check_writing_tests_needs_the_published_rank(staff, place):
    lead, project = staff["QA_LEAD"], place.project
    cases = try_all(
        staff,
        "Creating a test case",
        "TESTER",
        lambda person, role: person.send(
            "POST", "test-management/cases", {"project_id": project, "title": f"by {role} {place.word}"}
        ),
        (201,),
    )
    listed = allowed(lead.get("test-management/cases", project_id=project, search="by ", size=200), "The case list")
    titles = {row["title"] for row in listed.json()["items"] if place.word in row["title"]}
    assert titles == {f"by {role} {place.word}" for role in at_least("TESTER")}, (
        "The case list does not hold exactly the cases of those who may write"
    )
    assert set(cases) == set(at_least("TESTER")), "A rank was left out"
    refusal = staff["VIEWER"].send("POST", "test-management/cases", {"project_id": project, "title": "a viewer's"})
    refused(refusal, "Creating a test case as a viewer", (403,))
    assert "Tester role" in refusal.text, "The refusal does not name the rank that may write test cases"

    suites = try_all(
        staff,
        "Creating a suite",
        "QA_ENGINEER",
        lambda person, role: person.send("POST", "suites", {"project_id": project, "name": f"suite by {role}"}),
        (201,),
    )
    suite = suites["QA_LEAD"].json()["id"]

    def read_suite():
        rows = allowed(lead.get("suites", project_id=project), "The suite list").json()["items"]
        return {row["id"]: row for row in rows}

    names = {row["name"] for row in read_suite().values() if row["name"].startswith("suite by ")}
    assert names == {f"suite by {role}" for role in at_least("QA_ENGINEER")}, (
        "The suite list does not hold exactly the suites of those who may write"
    )
    before = read_suite()[suite]["description"]
    for role in ROLES:
        answer = staff[role].send("PATCH", "suites/" + suite, {"description": "by " + role})
        if role in at_least("QA_ENGINEER"):
            allowed(answer, f"Editing a suite as {role}")
            before = "by " + role
            assert read_suite()[suite]["description"] == before, f"The edit as {role} was not kept"
        else:
            refused(answer, f"Editing a suite as {role}")
            assert read_suite()[suite]["description"] == before, f"The refused edit as {role} was kept"
    try_all(
        staff,
        "Adding a timeline note",
        "QA_ENGINEER",
        lambda person, role: person.send(
            "POST", f"projects/{project}/timeline-notes", {"starts_on": day_before(300), "text": "by " + role}
        ),
        (201,),
    )
    try_all(
        staff,
        "Adding a classification hint",
        "QA_LEAD",
        lambda person, role: person.send(
            "POST",
            f"projects/{project}/classification-hints",
            {"match_field": "test_name", "pattern": "by " + role, "category": "PRODUCT_BUG"},
        ),
        (201,),
    )


def test_nobody_reviews_their_own_test_case(cast, staff):
    lead, engineer = staff["QA_LEAD"], staff["QA_ENGINEER"]
    second = cast.person("QA_ENGINEER")
    project = cast.project(lead)
    for person in (engineer, second, staff["TESTER"], staff["VIEWER"], staff["DEVELOPER"]):
        cast.join(project, person)
    expect(lead.send("PUT", "projects/" + project, {"require_case_review": True}), 200)
    case = expect(
        engineer.send("POST", "test-management/cases", {"project_id": project, "title": "reviewed " + mark()}), 201
    ).json()["id"]

    def now():
        return expect(lead.get("test-management/cases/" + case), 200).json()

    def move(person, action):
        return person.send(
            "POST",
            f"test-management/cases/{case}/transition",
            {"action": action, "expected_version": now()["version"], "notes": "looked at", "reason": "looked at"},
        )

    def stays(status, answer, what):
        got = answer.status_code
        assert 400 <= got < 500, f"{what} answered {got}"
        assert now()["status"] == status, f"{what} moved the case"

    stays("draft", move(engineer, "activate"), "Activating a case without its review")
    allowed(move(engineer, "request_review"), "Asking for a review")
    asked = now()["status"]
    for role in ("VIEWER", "DEVELOPER", "TESTER"):
        refused(move(staff[role], "claim_review"), f"Claiming a review as {role}")
        assert now()["status"] == asked, f"The refused claim as {role} moved the case"
    stays(asked, move(engineer, "approve"), "Approving one's own case")
    allowed(move(second, "claim_review"), "Claiming a review as another engineer")
    claimed = now()["status"]
    assert claimed == "under_review", "A claimed case is not under review"
    stays(claimed, move(engineer, "approve"), "Approving one's own claimed case")
    refused(move(staff["TESTER"], "approve"), "Approving a case as TESTER")
    allowed(move(second, "approve"), "Approving as the engineer who claimed the review")
    assert now()["status"] == "approved", "The approved case does not read approved"
    assert now()["approved_by_id"] == second.id, "The approval names somebody else"


def test_quarantine_is_decided_by_leads(staff, place):
    project, lead = place.project, staff["QA_LEAD"]

    def propose(person, role):
        return person.send(
            "POST",
            "quarantine",
            {"project_id": project, "test_fingerprint": mark() + "0000", "test_name": "by " + role},
        )

    def state(request):
        return allowed(staff["VIEWER"].get("quarantine/" + request), "Reading a quarantine").json()["status"]

    proposals = try_all(staff, "Proposing a quarantine", "QA_LEAD", propose, (201,))
    listed = allowed(lead.get("quarantine", project_id=project), "The quarantine list").json()
    assert {row["test_name"] for row in listed} == {"by QA_LEAD", "by ADMIN"}, (
        "The quarantine list does not hold exactly the proposals of leads"
    )
    first, second = (proposals[role].json()["id"] for role in ("QA_LEAD", "ADMIN"))
    for request, actions in ((first, ("approve", "release")), (second, ("reject",))):
        for action in actions:
            before = state(request)
            for role in below("QA_LEAD"):
                answer = staff[role].send("POST", f"quarantine/{request}/{action}", {"notes": "by " + role})
                refused(answer, f"{action} of a quarantine as {role}")
            assert state(request) == before, f"A refused {action} changed the quarantine"
            allowed(
                lead.send("POST", f"quarantine/{request}/{action}", {"notes": "by a lead"}),
                f"{action} of a quarantine as QA_LEAD",
            )
            assert state(request) != before, f"The {action} of a lead changed nothing"

    path = f"projects/{project}/quarantine/policy"

    def days(role):
        return allowed(staff[role].get(path), f"The quarantine policy as {role}").json()["sla_days"]

    before = days("VIEWER")
    for number, role in enumerate(ROLES, 20):
        answer = staff[role].send("PUT", path, {"sla_days": number})
        if role in at_least("QA_LEAD"):
            allowed(answer, f"Changing the quarantine policy as {role}")
            before = number
            assert days("VIEWER") == number, f"The policy changed as {role} was not kept"
        else:
            refused(answer, f"Changing the quarantine policy as {role}")
            assert days(role) == before, f"The refused policy change as {role} was kept"


def check_project_settings_need_a_lead_or_an_administrator(staff, place):
    project, admin = place.project, staff["ADMIN"]

    def described():
        return allowed(staff["VIEWER"].get("projects/" + project), "Reading the project").json()["description"]

    before = described()
    for role in ROLES:
        answer = staff[role].send("PUT", "projects/" + project, {"description": "by " + role})
        if role in at_least("QA_LEAD"):
            allowed(answer, f"Changing the project as {role}")
            before = "by " + role
            assert described() == before, f"The change of the project as {role} was not kept"
        else:
            refused(answer, f"Changing the project as {role}")
            assert described() == before, f"The refused change of the project as {role} was kept"

    holds = f"projects/{project}/retention-holds"
    placed = try_all(
        staff,
        "Placing a retention hold",
        "QA_LEAD",
        lambda person, role: person.send(
            "POST", holds, {"entity_type": "run", "entity_id": place.runs[0], "reason": "by " + role}
        ),
        (201, 409),
    )
    hold = placed["QA_LEAD"].json()["id"]
    try:
        for role in ROLES:
            allowed(staff[role].get(holds), f"Listing retention holds as {role}")
            if role != "ADMIN":
                refused(
                    staff[role].send("POST", f"{holds}/{hold}/release", {"reason": "by " + role}),
                    f"Releasing a retention hold as {role}",
                )
        live = allowed(admin.get(holds, state="live"), "The live holds").text
        assert hold in live, "A refused release ended the retention hold"
    finally:
        for answer in placed.values():
            if answer.status_code == 201:
                released = admin.send("POST", f"{holds}/{answer.json()['id']}/release", {"reason": "done"})
    allowed(released, "Releasing a retention hold as ADMIN")

    policy = f"projects/{project}/retention-policy"
    for role in ROLES:
        before = allowed(staff[role].get(policy), f"The retention policy as {role}").json()["runs_days"]
        answer = staff[role].send("PUT", policy, {"runs_days": before + 1})
        after = allowed(admin.get(policy), "The retention policy").json()["runs_days"]
        if role == "ADMIN":
            allowed(answer, "Changing the retention policy as ADMIN")
            assert after == before + 1, "The administrator's retention policy was not kept"
        else:
            refused(answer, f"Changing the retention policy as {role}")
            assert after == before, f"The refused retention policy as {role} was kept"


def test_release_decisions_need_a_lead(cast, staff, place):
    project, lead, admin = place.project, staff["QA_LEAD"], staff["ADMIN"]
    made = try_all(
        staff,
        "Creating a release",
        "QA_LEAD",
        lambda person, role: person.send(
            "POST", "releases", {"project_id": project, "name": f"by {role} {place.word}"}
        ),
        (201,),
    )
    listed = allowed(lead.get("releases", project_id=project), "The release list").json()["items"]
    assert {row["name"] for row in listed if place.word in row["name"]} == {
        f"by {role} {place.word}" for role in at_least("QA_LEAD")
    }, "A refused release is in the list"
    release = made["QA_LEAD"].json()["id"]
    for role in below("QA_LEAD"):
        for action in ("gate/evaluate", "activate"):
            refused(staff[role].send("POST", f"releases/{release}/{action}"), f"{action} of a release as {role}")
        assert staff["VIEWER"].get(f"releases/{release}/gate").status_code == 404, (
            f"The refused evaluation as {role} recorded a verdict"
        )
    verdict = allowed(lead.send("POST", f"releases/{release}/gate/evaluate"), "Evaluating as QA_LEAD").json()
    standing = allowed(staff["VIEWER"].get(f"releases/{release}/gate"), "The standing verdict").json()
    assert standing["verdict"] == verdict["verdict"], "The standing verdict is not the one recorded"
    allowed(lead.send("POST", f"releases/{release}/activate"), "Activating a release as QA_LEAD")

    drafted = allowed(
        admin.send("POST", "release-gate-policies", {"project_id": project, "name": "policy " + mark(), "rules": {}}),
        "Drafting a gate policy as ADMIN",
        (201,),
    )
    policy = "release-gate-policies/" + drafted.json()["id"]
    before = expect(admin.get(policy), 200).json()
    for role in below("ADMIN"):
        refused(staff[role].send("POST", policy + "/publish"), f"Publishing a gate policy as {role}")
    assert expect(admin.get(policy), 200).json() == before, "A refused publication changed the gate policy"
    allowed(admin.send("POST", policy + "/publish"), "Publishing a gate policy as ADMIN")
    assert expect(admin.get(policy), 200).json() != before, "Publishing changed nothing"
    allowed(admin.send("POST", policy + "/deactivate"), "Deactivating a gate policy as ADMIN")


def test_failures_are_handed_on_by_leads(cast, staff, place):
    target = cast.person("QA_ENGINEER")
    cast.join(place.project, target)
    path = f"me/assigned-failures/{place.test}/reassign"
    for role in ROLES:
        answer = staff[role].get("me/assigned-failures", project_id=place.project, scope="team")
        if role in at_least("QA_LEAD"):
            rows = allowed(answer, f"The team's failures as {role}").json()["items"]
            assert "fails " + place.word in {row["test_name"] for row in rows}, "The team's failures miss one"
        else:
            # Refusing and answering only one's own failures are both fair.
            assert answer.status_code in (200, *REFUSED), f"The team's failures as {role} broke"
            assert place.word not in answer.text, f"The team's failures are shown to a {role}"
            refused(staff[role].send("PUT", path, {"new_assignee_user_id": target.id}), f"Reassigning as {role}")
        links = staff[role].send("POST", f"reports/runs/{place.runs[0]}/share", {"expiry_days": 1})
        if role in at_least("QA_LEAD"):
            allowed(links, f"Sharing a report as {role}")
        else:
            refused(links, f"Sharing a report as {role}")

    def holder():
        rows = expect(staff["ADMIN"].get(f"runs/{place.runs[0]}/tests"), 200).json()["items"]
        return next(row["assigned_to_user_id"] for row in rows if row["id"] == place.test)

    first = holder()
    assert first != target.id, "A refused reassignment was kept"
    lead = staff["QA_LEAD"]
    for role in ("TESTER", "VIEWER", "DEVELOPER"):
        got = lead.send("PUT", path, {"new_assignee_user_id": staff[role].id}).status_code
        assert 400 <= got < 500, f"A failure handed to a {role} answered {got}"
        assert holder() == first, f"The refused hand-over to a {role} was kept"
    allowed(lead.send("PUT", path, {"new_assignee_user_id": target.id}), "Reassigning as QA_LEAD")
    assert holder() == target.id, "The reassigned failure belongs to somebody else"


def check_deleting_results_needs_an_administrator_who_confirms(cast, staff):
    lead, admin = staff["QA_LEAD"], staff["ADMIN"]
    name = "Keep " + mark()
    project = cast.project(lead, name)
    runs = [cast.run(lead, project, [passing("kept", "s"), failing("lost", "s")], f"d{n}") for n in range(2)]
    cast.enrol(project, staff)

    def whole():
        assert set(admin.runs(project)) == set(runs), "A refused deletion removed a run"
        for run in runs:
            assert admin.outcomes(run) == {"kept": "PASSED", "lost": "FAILED"}, "A refused deletion removed tests"

    asked = {"confirm": True, "reason": "a test"}
    for role in below("ADMIN"):
        refused(staff[role].send("DELETE", "runs/" + runs[0], asked), f"Deleting a run as {role}")
        for mode in ("runs", "full"):
            refused(
                staff[role].send("POST", f"projects/{project}/reset", {"mode": mode, "confirmation_name": name}),
                f"Resetting a project as {role}",
            )
    whole()
    for body in ({**asked, "confirm": False}, {"reason": "a test"}):
        got = admin.send("DELETE", "runs/" + runs[0], body).status_code
        assert 400 <= got < 500, f"Deleting a run without confirming answered {got}"
    for wrong in (name.upper(), name.lower(), name[:-1], name + "x"):
        got = admin.send("POST", f"projects/{project}/reset", {"mode": "runs", "confirmation_name": wrong}).status_code
        assert 400 <= got < 500, f"Resetting a project under a wrong name answered {got}"
    whole()
    release = expect(admin.get("runs/" + runs[0]), 200).json()["primary_release_id"]
    if release:
        admin.send("DELETE", f"releases/{release}/test-runs/{runs[0]}")
    allowed(admin.send("DELETE", "runs/" + runs[0], asked), "Deleting a run as ADMIN")
    gone = soon(lambda: admin.get("runs/" + runs[0]).status_code, lambda got: got == 404)
    assert gone == 404, "The run an administrator deleted is still there"
    assert admin.runs(project) == [runs[1]], "Deleting one run changed another"
    allowed(
        admin.send("POST", f"projects/{project}/reset", {"mode": "runs", "confirmation_name": name}),
        "Resetting a project as ADMIN",
    )
    assert admin.runs(project) == [], "The project an administrator reset still holds runs"


def check_instance_settings_are_for_administrators(cast, staff):
    """Uses a feature flag of its own that nothing reads, and removes it."""
    admin, key = staff["ADMIN"], "server_test_" + mark()
    expect(admin.send("POST", "feature-flags", {"key": key, "description": "none", "enabled_global": False}), 201)
    try:

        def status():
            return allowed(staff["VIEWER"].get(f"feature-flags/{key}/status"), "A flag's status").json()["enabled"]

        for role in below("ADMIN"):
            refused(
                staff[role].send("PATCH", "feature-flags/" + key, {"enabled_global": True, "rollout_percent": 100}),
                f"Changing a feature flag as {role}",
            )
            refused(staff[role].send("DELETE", "feature-flags/" + key), f"Deleting a feature flag as {role}")
            kept = expect(admin.get("feature-flags/" + key), 200).json()
            assert kept["enabled_global"] is False, f"The refused flag change as {role} was kept"
        assert status() is False, "A switched off flag reads as on"
        changed = allowed(admin.send("PATCH", "feature-flags/" + key, {"description": "changed"}), "A flag as ADMIN")
        assert changed.json()["description"] == "changed", "The administrator's flag change was not kept"
    finally:
        admin.send("DELETE", "feature-flags/" + key)
    name = "rl-" + mark()
    for role in below("ADMIN"):
        refused(
            staff[role].send("POST", "users", {"email": name + "@testlookup.dev", "username": name, "role": "VIEWER"}),
            f"Creating an account as {role}",
        )
    answer = cast.client().post(
        "auth/register",
        json={"email": name + "@example.com", "username": name, "password": "Vf1!" + mark(), "full_name": "None"},
    )
    refused(answer, "Registering oneself while that is switched off", (403,))
    assert expect(admin.get("users", q=name), 200).json() == [], "A refused account was made"


READS = "project.read requirement.read ai.chat "
ENGINEER = READS + (
    "run.ingest analysis.trigger failure.triage.assigned classification.correct defect.create testcase.write "
    "testcase.review testcase.request_drafts testplan.write testplan.execute requirement.link risk.write apikey.create.own "
)
LEAD = ENGINEER + (
    "failure.triage.any quarantine.propose quarantine.decide testcase.approve testplan.schedule ownership.manage "
    "taxonomy.manage requirement.write uat.manage acceptance.signoff risk.accept release.write release.schedule "
    "release.gate.evaluate release.checklist.manage release.signoff release.decide release.override.request "
    "release.override.approve release.calendar.manage report.publish audit.read.project project.settings "
    "member.manage agent.proposal.approve "
)
HELD = {
    "VIEWER": READS,
    "TESTER": READS + "testplan.write testplan.execute",
    "QA_ENGINEER": ENGINEER,
    "QA_LEAD": LEAD,
    "ADMIN": LEAD + "run.delete release.delete gate_policy.write gate_policy.publish agent.manage instance.admin",
    "RELEASE_MANAGER": READS
    + (
        "analysis.trigger defect.create testplan.schedule risk.write risk.accept release.write release.schedule "
        "release.gate.evaluate release.checklist.manage release.signoff release.decide release.override.request "
        "release.override.approve release.calendar.manage gate_policy.write report.publish audit.read.project "
        "apikey.create.own"
    ),
    "PROJECT_MANAGER": READS + "testplan.schedule risk.write release.schedule release.calendar.manage report.publish",
    "PRODUCT_MANAGER": READS
    + (
        "defect.create testplan.schedule testplan.execute requirement.write requirement.link uat.manage "
        "acceptance.signoff risk.write risk.accept release.signoff"
    ),
    "DEVELOPER": READS
    + (
        "run.ingest analysis.trigger classification.correct defect.create testcase.write testcase.review "
        "requirement.link risk.write apikey.create.own"
    ),
}
HELD = {role: set(names.split()) for role, names in HELD.items()}
CONDITIONAL = {
    "DEVELOPER": {"failure.triage.assigned", "quarantine.propose", "agent.proposal.approve"},
    "PROJECT_MANAGER": {"release.signoff"},
    "RELEASE_MANAGER": {"agent.proposal.approve"},
}


def held(roles):
    return set().union(*(HELD[role] for role in roles))


def check_the_permissions_answer_equals_the_published_table(cast, staff):
    project = cast.project(staff["QA_LEAD"])
    people = []
    for role in ROLES:
        if role not in ("QA_LEAD", "ADMIN"):
            cast.join(project, staff[role])
        people.append((role, staff[role], (role,), (role,)))
    mixed = (
        ("QA_LEAD", (), "VIEWER", ()),
        ("VIEWER", (), "QA_LEAD", ()),
        ("QA_ENGINEER", (), "TESTER", ()),
        ("TESTER", ("DEVELOPER",), "QA_ENGINEER", ("DEVELOPER", "PRODUCT_MANAGER")),
        ("QA_ENGINEER", ("RELEASE_MANAGER",), "QA_ENGINEER", ("RELEASE_MANAGER",)),
        ("VIEWER", ("DEVELOPER",), "VIEWER", ()),
    )
    made = cast.crowd(*((instance, extra) for instance, extra, _, _ in mixed))
    for person, (instance, extra, member, member_extra) in zip(made, mixed):
        cast.join(project, person, member, member_extra)
        people.append((f"{instance} and {member}", person, (instance, *extra), (member, *member_extra)))

    def check(asked):
        who, person, instance, member = asked
        mine = allowed(person.get("me/permissions", project_id=project), f"The permissions of {who}").json()
        assert (mine["role"], set(mine["additional_roles"])) == (instance[0], set(instance[1:])), (
            f"The instance roles of {who} read back differently"
        )
        if who != "ADMIN":
            assert (mine["project_role"], set(mine["project_additional_roles"])) == (member[0], set(member[1:])), (
                f"The project roles of {who} read back differently"
            )
        # A conditional permission may be listed too, as long as it is marked.
        depends = set(mine["conditional"])
        assert set(mine["write_permissions"]) - depends == held(instance) & held(member), (
            f"What {who} may change is not what both of their roles allow"
        )
        some = set().union(*(CONDITIONAL.get(role, set()) for role in (*instance, *member)))
        assert depends <= some - (held(instance) & held(member)), f"{who} is given conditions the table does not name"
        assert set(mine["read_permissions"]) - depends == held(member) - depends, (
            f"What {who} may read does not follow the project role"
        )
        assert len(mine["write_permissions"]) == len(set(mine["write_permissions"])), "A permission is listed twice"
        if instance == member and len(member) == 1:
            assert depends == CONDITIONAL.get(member[0], set()), (
                f"The conditional permissions of {who} differ from the table"
            )

    each(people, check)


def check_the_lower_of_two_roles_decides_changes(cast, staff):
    lead = staff["QA_LEAD"]
    project = cast.project(lead)
    run = cast.run(lead, project, [passing("p", "s"), failing("f", "s")], "first")
    stranger = cast.person("VIEWER")
    description = expect(lead.get("projects/" + project), 200).json()["description"]
    release = expect(lead.get("releases", project_id=project), 200).json()["items"][0]["id"]

    def changes(person):
        return (
            ("Sending a batch", person.batch(project, "stray", [passing("x", "s")])),
            ("Sending a file", person.upload(project, "stray", b'<testsuite><testcase name="n"/></testsuite>')),
            (
                "Adding a member",
                person.send("POST", f"projects/{project}/members", {"user_id": stranger.id, "role": "VIEWER"}),
            ),
            ("Changing a member", person.send("PATCH", f"projects/{project}/members/{lead.id}", {"role": "VIEWER"})),
            (
                "Proposing a quarantine",
                person.send(
                    "POST", "quarantine", {"project_id": project, "test_fingerprint": "ab" * 8, "test_name": "f"}
                ),
            ),
            ("Changing the project", person.send("PUT", "projects/" + project, {"description": "taken"})),
            ("Creating a suite", person.send("POST", "suites", {"project_id": project, "name": "taken"})),
            (
                "Creating a test case",
                person.send("POST", "test-management/cases", {"project_id": project, "title": "taken"}),
            ),
            ("Creating a release", person.send("POST", "releases", {"project_id": project, "name": "taken"})),
            ("Evaluating a release", person.send("POST", f"releases/{release}/gate/evaluate")),
        )

    def reads_only(pair):
        instance, member = pair
        person, who = cast.person(instance), f"{instance} on the instance and {member} in the project"
        cast.join(project, person, member)
        assert person.runs(project) == [run], f"A {who} does not read the runs"
        assert person.outcomes(run) == {"p": "PASSED", "f": "FAILED"}, f"A {who} reads other results"
        for what, answer in changes(person):
            refused(answer, f"{what} as {who}")

    each(
        (
            ("QA_LEAD", "VIEWER"),
            ("VIEWER", "QA_LEAD"),
            ("QA_ENGINEER", "VIEWER"),
            ("DEVELOPER", "QA_LEAD"),
            ("QA_LEAD", "PROJECT_MANAGER"),
        ),
        reads_only,
    )
    # In between: an engineer and a lead together change what an engineer may.
    for instance, member in (("QA_LEAD", "QA_ENGINEER"), ("QA_ENGINEER", "QA_LEAD")):
        person, who = cast.person(instance), f"{instance} on the instance and {member} in the project"
        cast.join(project, person, member)
        allowed(person.send("POST", "suites", {"project_id": project, "name": f"by {instance}"}), f"A suite as {who}")
        refused(person.send("PUT", "projects/" + project, {"description": "taken"}), f"Changing the project as {who}")
    assert lead.runs(project) == [run], "A refused upload left a run"
    after = expect(lead.get("projects/" + project), 200).json()
    assert after["description"] == description, "A refused change of the project was kept"
    suites = expect(lead.get("suites", project_id=project), 200).json()["items"]
    assert "taken" not in {row["name"] for row in suites}, "A refused suite was made"
    members = {row["user_id"]: row["role"] for row in expect(lead.get(f"projects/{project}/members"), 200).json()}
    assert stranger.id not in members and members[lead.id] == "QA_LEAD", "A refused change of members was kept"


def roster(reader, project):
    """Role and extra roles by person."""
    rows = expect(reader.get(f"projects/{project}/members"), 200).json()
    return {row["user_id"]: (row["role"], frozenset(row["additional_roles"])) for row in rows}


def check_only_leads_of_the_project_manage_its_members(cast, staff):
    lead, admin = staff["QA_LEAD"], staff["ADMIN"]
    project, foreign = cast.project(lead), cast.project(cast.person("QA_LEAD"))
    cast.enrol(project, staff)
    guest, member = cast.crowd("QA_ENGINEER", "QA_ENGINEER")
    for place in (project, foreign):
        cast.join(place, member, "TESTER")
    path = f"projects/{project}/members"
    before = roster(admin, project)
    for role in below("QA_LEAD"):
        person = staff[role]
        refused(person.send("POST", path, {"user_id": guest.id, "role": "VIEWER"}), f"Adding a member as {role}")
        refused(person.send("PATCH", f"{path}/{member.id}", {"role": "VIEWER"}), f"Changing a member as {role}")
        refused(person.send("PATCH", f"{path}/{person.id}", {"role": "QA_LEAD"}), f"Raising oneself as {role}")
    for role in below("ADMIN"):
        refused(staff[role].send("DELETE", f"{path}/{member.id}"), f"Removing a member as {role}")
    assert roster(admin, project) == before, "A refused change of the members was kept"

    away = f"projects/{foreign}/members"
    kept = roster(admin, foreign)
    refused(lead.send("POST", away, {"user_id": guest.id, "role": "VIEWER"}), "Adding a member to another project")
    refused(lead.send("POST", away, {"user_id": lead.id, "role": "VIEWER"}), "Adding oneself to another project")
    refused(lead.send("PATCH", f"{away}/{member.id}", {"role": "VIEWER"}), "Changing a member of another project")
    assert roster(admin, foreign) == kept, "A lead changed the members of another project"

    # The administrator leads the way in, so that the lead can see the guest.
    allowed(lead.send("PATCH", f"{path}/{member.id}", {"role": "QA_ENGINEER"}), "Changing a member as QA_LEAD")
    assert roster(admin, project)[member.id] == ("QA_ENGINEER", frozenset()), "A lead's change was not kept"
    assert roster(admin, foreign)[member.id] == ("TESTER", frozenset()), "A change reached another project"
    allowed(admin.send("DELETE", f"{path}/{member.id}"), "Removing a member as ADMIN")
    assert member.id not in roster(admin, project), "The removed member is still listed"
    assert roster(admin, foreign) == kept, "Removing a member reached another project"


def check_nobody_gives_a_role_they_may_not_give(cast, staff):
    lead, admin = staff["QA_LEAD"], staff["ADMIN"]
    project, elsewhere = cast.project(lead), cast.project(lead)
    path = f"projects/{project}/members"
    managers = ("RELEASE_MANAGER", "PROJECT_MANAGER", "PRODUCT_MANAGER")
    guest = cast.person("QA_ENGINEER")
    # They share a project with the lead, who can therefore find them.
    cast.join(elsewhere, guest)

    def now():
        return roster(admin, project).get(guest.id)

    for role in ("ADMIN", *managers, "AGENT"):
        got = lead.send("POST", path, {"user_id": guest.id, "role": role}).status_code
        assert 400 <= got < 500, f"A lead adding a member as {role} answered {got}"
        assert now() is None, f"A refused member was added as {role}"
    for extra in managers:
        refused(
            lead.send("POST", path, {"user_id": guest.id, "role": "VIEWER", "additional_roles": [extra]}),
            f"A lead adding a member with the extra role {extra}",
        )
        assert now() is None, f"A refused member was added with the extra role {extra}"
    allowed(lead.send("POST", path, {"user_id": guest.id, "role": "TESTER"}), "A lead adding a TESTER")
    assert now() == ("TESTER", frozenset()), "The member added as TESTER reads another role"
    for role in ("VIEWER", "QA_ENGINEER", "DEVELOPER", "TESTER"):
        allowed(lead.send("PATCH", f"{path}/{guest.id}", {"role": role}), f"A lead giving {role}")
        assert now()[0] == role, f"The role {role} a lead gave reads differently"
    allowed(
        lead.send("PATCH", f"{path}/{guest.id}", {"role": "VIEWER", "additional_roles": ["DEVELOPER"]}),
        "A lead giving the extra role DEVELOPER",
    )
    held_now = ("VIEWER", frozenset(["DEVELOPER"]))
    assert now() == held_now, "The extra role a lead gave reads differently"
    for role in ("ADMIN", *managers, "AGENT"):
        got = lead.send("PATCH", f"{path}/{guest.id}", {"role": role}).status_code
        assert 400 <= got < 500, f"A lead giving {role} answered {got}"
        assert now() == held_now, f"The refused role {role} was kept"
    for extra in managers:
        refused(
            lead.send("PATCH", f"{path}/{guest.id}", {"role": "VIEWER", "additional_roles": [extra]}),
            f"A lead giving the extra role {extra}",
        )
        assert now() == held_now, f"The refused extra role {extra} was kept"
    for role in managers:
        allowed(
            admin.send("PATCH", f"{path}/{guest.id}", {"role": role, "additional_roles": []}),
            f"An administrator giving {role}",
        )
        assert now() == (role, frozenset()), f"The role {role} an administrator gave reads differently"
    allowed(
        admin.send("PATCH", f"{path}/{guest.id}", {"role": "TESTER", "additional_roles": list(managers)}),
        "An administrator giving the three manager roles as extra roles",
    )
    assert now() == ("TESTER", frozenset(managers)), "The extra roles an administrator gave read differently"
    for way in (("PATCH", f"{path}/{guest.id}"), ("PATCH", f"users/{guest.id}/role"), ("PATCH", f"users/{guest.id}")):
        got = admin.send(*way, {"role": "AGENT"}).status_code
        assert 400 <= got < 500, f"An administrator giving AGENT to a person answered {got}"
    assert now()[0] == "TESTER", "A person holds the AGENT role in a project"

    # Nobody changes their own role.
    mine = roster(admin, project)[lead.id]
    for role in ("VIEWER", "ADMIN", "DEVELOPER"):
        refused(
            lead.send("PATCH", f"{path}/{lead.id}", {"role": role}),
            f"A lead making themselves {role}",
            (400, 403, 409, 422),
        )
    assert roster(admin, project)[lead.id] == mine, "A lead changed their own project role"
    chief = cast.person("ADMIN")
    for way in (f"users/{chief.id}/role", f"users/{chief.id}"):
        got = chief.send("PATCH", way, {"role": "VIEWER"}).status_code
        role = expect(chief.get("auth/me"), 200).json()["role"]
        assert 400 <= got < 500 and role == "ADMIN", f"An administrator changing their own role answered {got}"


def check_instance_roles_change_only_through_an_administrator_and_leave_a_trace(cast, staff):
    lead, admin = staff["QA_LEAD"], staff["ADMIN"]
    project = cast.project(lead)
    person = cast.person("TESTER")
    cast.join(project, person)

    def account():
        body = expect(admin.get("users/" + person.id), 200).json()
        return body["role"], set(body["additional_roles"])

    for who, caller in (("the person", person), *((role, staff[role]) for role in below("ADMIN"))):
        refused(caller.send("PATCH", f"users/{person.id}/role", {"role": "ADMIN"}), f"An instance role as {who}")
        refused(
            caller.send("PATCH", "users/" + person.id, {"additional_roles": ["DEVELOPER"]}),
            f"An instance extra role as {who}",
        )
        refused(caller.send("PATCH", "users/" + person.id, {"role": "QA_LEAD"}), f"An instance profile as {who}")
        assert account() == ("TESTER", set()), f"A refused instance role given as {who} was kept"
    allowed(admin.send("PATCH", f"users/{person.id}/role", {"role": "QA_ENGINEER"}), "An instance role as ADMIN")
    assert account() == ("QA_ENGINEER", set()), "The administrator's instance role was not kept"
    allowed(admin.send("PATCH", "users/" + person.id, {"additional_roles": ["PRODUCT_MANAGER"]}), "An extra role")
    assert account() == ("QA_ENGINEER", {"PRODUCT_MANAGER"}), "The administrator's extra role was not kept"
    allowed(lead.send("PATCH", f"projects/{project}/members/{person.id}", {"role": "VIEWER"}), "A project role")

    trail = allowed(admin.get(f"users/{person.id}/access-audit"), "The access audit").json()

    def final(role):
        return (role or "").split(".")[-1]

    for what, by, before, after in (
        ("instance role", admin, "TESTER", "QA_ENGINEER"),
        ("project role", lead, "TESTER", "VIEWER"),
    ):
        entries = [
            entry
            for entry in trail
            if final((entry["before_value"] or {}).get("role")) == before
            and final((entry["after_value"] or {}).get("role")) == after
        ]
        assert len(entries) == 1, f"The {what} change is not once in the access audit"
        assert entries[0]["actor_user_id"] == by.id, f"The access audit names somebody else for the {what}"
        assert entries[0]["target_user_id"] == person.id, f"The access audit files the {what} under somebody else"
    assert any(
        "PRODUCT_MANAGER" in str(entry["after_value"]) and "PRODUCT_MANAGER" not in str(entry["before_value"])
        for entry in trail
    ), "The extra role is not in the access audit"


def test_a_change_of_membership_counts_on_the_next_request(cast, staff):
    lead, admin = staff["QA_LEAD"], staff["ADMIN"]
    project = cast.project(lead)
    run = cast.run(lead, project, [passing("p", "s"), failing("f", "s")], "first")
    test, person = only_test(lead, run), cast.person("QA_ENGINEER")
    member = f"projects/{project}/members"
    reads = [
        (f"runs/{run}", {}),
        (f"runs/{run}/tests", {}),
        ("runs", {"project_id": project}),
        (f"runs/{run}/tests/{test}", {}),
        (f"analyze/{test}/triage-evidence", {}),
        ("test-management/cases", {"project_id": project}),
        (member, {}),
        (f"projects/{project}/activity", {}),
    ]

    def sees(yes, when):
        def check(asked):
            path, params = asked
            answer = person.get(path, **params)
            what = path.replace(run, "RUN").replace(test, "TEST").replace(project, "PROJECT")
            if yes:
                allowed(answer, f"{what} {when}")
            else:
                refused(answer, f"{what} {when}")

        each(reads, check)
        listed = project in {row["id"] for row in expect(person.get("projects"), 200).json()}
        assert listed == yes, f"The project list is out of date {when}"

    accepted = [run]
    for turn in ("first", "second"):
        sees(False, f"before joining the {turn} time")
        refused(person.batch(project, "stray", [passing("p", "s")]), "Sending results before joining")
        expect(admin.send("POST", member, {"user_id": person.id, "role": "QA_ENGINEER"}), 201)
        sees(True, f"right after joining the {turn} time")
        sent = allowed(person.batch(project, "as engineer " + turn, [passing("p", "s")]), "Sending as an engineer")
        accepted.append(sent.json()["run_id"])
        expect(lead.send("PATCH", f"{member}/{person.id}", {"role": "VIEWER"}), 200)
        refused(person.batch(project, "stray", [passing("p", "s")]), "Sending results right after becoming a viewer")
        allowed(person.get(f"runs/{run}"), "Reading a run as a viewer")
        expect(lead.send("PATCH", f"{member}/{person.id}", {"role": "QA_ENGINEER"}), 200)
        sees(True, "right after becoming an engineer again")
        assert lead.settled(sent.json()) == "succeeded", "The engineer's batch was not stored"
        expect(admin.send("DELETE", f"{member}/{person.id}"), 204)
    sees(False, "right after being removed")
    refused(person.batch(project, "stray", [passing("p", "s")]), "Sending results after being removed")
    assert set(lead.runs(project)) == set(accepted), "A refused upload left a run"


def check_who_creates_a_project_belongs_to_it(staff, cast):
    for role in ("QA_LEAD", "ADMIN"):
        project = cast.project(staff[role])
        assert staff[role].id in roster(staff[role], project), f"A {role} does not belong to the project they made"
        assert not set(roster(staff[role], project)) & {staff[other].id for other in (*JOBS, *RANKS[:3])}, (
            "Somebody else belongs to a new project"
        )


def test_sending_comparing_and_writing_need_an_engineer(cast, staff, place):
    """Results, the comparison report, suites and test cases, tried by every role."""
    check_only_engineers_and_above_send_results(cast, staff)
    check_the_comparison_report_follows_its_permission(cast, staff, place)
    check_writing_tests_needs_the_published_rank(staff, place)


def test_settings_and_deletions_need_their_rank(cast, staff, place):
    """Settings of a project and the instance, and deleting. Uses a feature flag of its own and removes it."""
    check_project_settings_need_a_lead_or_an_administrator(staff, place)
    check_deleting_results_needs_an_administrator_who_confirms(cast, staff)
    check_instance_settings_are_for_administrators(cast, staff)


def test_permissions_follow_the_table_and_the_lower_role(cast, staff):
    """What a person may do is what both of their roles allow."""
    check_the_permissions_answer_equals_the_published_table(cast, staff)
    check_the_lower_of_two_roles_decides_changes(cast, staff)


def test_membership_is_managed_by_leads_of_the_project(cast, staff):
    """Adding, changing and removing members, and who belongs to a new project."""
    check_who_creates_a_project_belongs_to_it(staff, cast)
    check_only_leads_of_the_project_manage_its_members(cast, staff)


def test_roles_are_given_only_by_those_who_may(cast, staff):
    """Project and instance roles, and the trace they leave."""
    check_nobody_gives_a_role_they_may_not_give(cast, staff)
    check_instance_roles_change_only_through_an_administrator_and_leave_a_trace(cast, staff)
