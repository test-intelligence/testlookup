"""Who may read what: membership decides, whatever the role."""

import uuid

import pytest
from api_client import expect
from roles_support import (
    JOBS,
    ROLES,
    allowed,
    each,
    failing,
    mark,
    only_test,
    passing,
    refused,
)

OUTSIDERS = ("VIEWER", "QA_ENGINEER", "QA_LEAD")


class Side:
    """One of two projects that hold the same names."""


@pytest.fixture(scope="module")
def twins(cast, staff):
    """Two projects with one name. All of the staff belong to the first only."""
    name, word = "Twins " + mark(), "twin" + mark()
    other_lead = cast.person("QA_LEAD")
    sides = []
    for lead, tests in ((staff["QA_LEAD"], 2), (other_lead, 5)):
        side = Side()
        side.lead, side.word, side.total = lead, word, tests
        side.project = cast.project(lead, name)
        # Found by searching, and never in an answer to the other side.
        side.secret = "only" + mark()
        results = [failing("fails " + word, "suite " + word, stack_trace=side.secret)]
        results += [passing(f"{side.secret} passes {n}", "suite " + word) for n in range(tests - 1)]
        side.run = cast.run(lead, side.project, results, "build " + word, commit_hash="c" * 40)
        side.test = only_test(lead, side.run)
        side.case = expect(
            lead.send(
                "POST",
                "test-management/cases",
                {
                    "project_id": side.project,
                    "title": "case " + word,
                    "description": side.secret,
                },
            ),
            201,
        ).json()["id"]
        expect(
            lead.send("POST", f"test-management/cases/{side.case}/requirements", {"requirement_key": "REQ-" + word}),
            201,
        )
        side.release = expect(
            lead.send("POST", "releases", {"project_id": side.project, "name": "release " + word}), 201
        ).json()["id"]
        expect(lead.send("POST", f"releases/{side.release}/gate/evaluate"), 200)
        sides.append(side)
    cast.enrol(sides[0].project, staff)
    return sides


def evidence(side):
    return (
        f"releases/{side.release}/gate/evidence",
        {
            "project_id": side.project,
            "commit": "c" * 40,
            "environment": "e",
            "suite": "suite " + side.word,
            "max_age_hours": 24,
        },
    )


def test_a_sign_in_reads_back_its_person_and_role(cast, staff):
    def check(role):
        for person in (cast.enter({"role": role.lower()}), staff[role]):
            for _ in range(2):
                me = allowed(person.get("auth/me"), f"Reading oneself as {role}").json()
                assert me["role"] == role, f"A person signed in as {role} reads back another role"
                assert (me["id"], me["username"]) == (person.id, person.name), (
                    f"A person signed in as {role} reads back another person"
                )
        return staff[role].id

    assert len(set(each(ROLES, check))) == len(ROLES), "Two people read back as one"


def check_nothing_is_answered_without_signing_in(cast, twins):
    side = twins[0]
    paths = [
        ("runs", {}),
        ("runs", {"project_id": side.project}),
        ("projects", {}),
        ("users", {}),
        ("suites", {}),
        ("releases", {}),
        ("reports/summary", {}),
        ("search", {"q": side.word}),
        ("search/global", {"q": side.word}),
        ("stream/active", {}),
        ("me/permissions", {}),
        ("test-management/cases", {}),
        (f"analyze/{side.test}/triage-evidence", {}),
        (f"releases/{side.release}/gate", {}),
        (f"test-management/cases/{side.case}", {}),
    ]
    paths += [(f"runs/{side.run}{rest}", {}) for rest in ("", "/tests", "/timing", "/timing.csv")]
    paths += [(f"runs/{side.run}/tests/{side.test}{rest}", {}) for rest in ("", "/rich-detail", "/history")]
    paths += [(f"projects/{side.project}{rest}", {}) for rest in ("", "/members", "/activity")]
    for header in (None, "Bearer " + uuid.uuid4().hex):
        http = cast.client()
        if header:
            http.headers["Authorization"] = header

        def closed(asked):
            path, params = asked
            answer = http.get(path, params=params)
            what = path.replace(side.run, "RUN").replace(side.test, "TEST").replace(side.project, "PROJECT")
            what = what.replace(side.release, "RELEASE").replace(side.case, "CASE")
            refused(answer, f"Reading {what} without a valid sign-in", (401, 403))
            assert side.secret not in answer.text, "A refusal held part of the project"

        each(paths, closed)


def found(reader, side):
    """What lists without a project say about the word both projects hold."""

    def rows(path, **params):
        body = allowed(reader.get(path, **params), f"Listing {path} without a project").json()
        return body["items"] if isinstance(body, dict) else body

    return {
        "project list": {row["id"] for row in rows("projects")},
        "run list": {row["project_id"] for row in rows("runs", q=side.word, size=500)},
        "suite list": {row["project_id"] for row in rows("suites") if side.word in row["name"]},
        "case list": {row["project_id"] for row in rows("test-management/cases", search=side.word)},
        "release list": {row["project_id"] for row in rows("releases") if side.word in row["name"]},
        "global search": {row["project_id"] for row in rows("search/global", q=side.word, size=100, record=False)},
    }


def test_lists_hold_only_the_projects_a_person_belongs_to(cast, staff, twins):
    first, second = twins
    both, nobody = cast.crowd("VIEWER", "QA_LEAD")
    for side in twins:
        cast.join(side.project, both)
    readers = [(role, staff[role], {first.project}) for role in ROLES if role != "ADMIN"]
    readers += [("member of both", both, {first.project, second.project})]
    readers += [("lead of the second", second.lead, {second.project})]

    def check(asked):
        who, reader, own = asked
        for name, projects in found(reader, first).items():
            if name == "case list":
                # The text does not say that cases can be listed without naming a project.
                assert projects <= own, f"The case list of a {who} holds another project"
                continue
            assert projects == own, f"The {name} of a {who} does not hold exactly their projects"
        for side in twins:
            hits = allowed(reader.get("search", q=side.secret, record=False), "Searching").json()["items"]
            assert bool(hits) == (side.project in own), f"Search as {who} does not follow membership"
        report = allowed(reader.get("reports/summary"), "The summary report").json()
        wanted = sum(side.total for side in twins if side.project in own)
        assert report["run_count"] <= len(own), f"The summary of a {who} counts runs of other projects"
        assert report["totals"]["total_test_cases"] <= wanted, f"The summary of a {who} counts others' tests"
        for side in twins:
            answer = reader.get("reports/summary", project_id=side.project)
            if side.project in own:
                report = allowed(answer, f"The summary of one's own project as {who}").json()
                assert (report["run_count"], report["totals"]["total_test_cases"]) == (1, side.total), (
                    f"The summary of one project read as {who} counts something else"
                )
            else:
                refused(answer, f"The summary of another project as {who}")

    each(readers, check)
    for name, projects in found(staff["ADMIN"], first).items():
        assert projects >= {first.project, second.project}, f"An administrator's {name} misses a project"
    for path, params in (
        ("projects", {}),
        ("runs", {"q": first.word}),
        ("search/global", {"q": first.word}),
        ("reports/summary", {}),
    ):
        answer = nobody.get(path, **params)
        assert answer.status_code in (200, 403, 404), f"{path} for a person in no project broke"
        assert first.project not in answer.text and second.project not in answer.text, (
            f"A person who belongs to no project sees one in {path}"
        )
    alone = nobody.get("reports/summary")
    assert alone.status_code != 200 or alone.json()["run_count"] == 0, (
        "The summary of a person in no project counts runs"
    )
    refused(staff["QA_LEAD"].get("projects", include_archived=True), "Archived projects as a lead", (403,))
    allowed(staff["ADMIN"].get("projects", include_archived=True), "Archived projects as an administrator")


def check_every_member_reads_the_project_and_nobody_else_does(cast, staff, twins):
    first, second = twins
    nobody = cast.person("QA_ENGINEER")
    paths = [
        (path, True)
        for path in (
            "runs",
            "suites",
            "releases",
            "test-management/cases",
            "reports/summary",
            "stream/active",
            "quarantine",
            "me/permissions",
        )
    ]
    paths += [
        (f"projects/PROJECT/{part}", False)
        for part in (
            "members",
            "activity",
            "quarantine/policy",
            "retention-policy",
            "retention-holds",
            "classification-hints",
        )
    ]

    def read(person, side, path, named):
        return person.get(path.replace("PROJECT", side.project), **({"project_id": side.project} if named else {}))

    def check(asked):
        path, named = asked
        for role in ROLES:
            allowed(read(staff[role], first, path, named), f"{path} as {role} of the project")
        for role in (*OUTSIDERS, *JOBS, "TESTER", "nobody"):
            answer = read(nobody if role == "nobody" else staff[role], second, path, named)
            if path == "me/permissions" and answer.status_code == 200:
                body = answer.json()
                assert not body["read_permissions"] and not body["write_permissions"], (
                    f"A {role} holds permissions in a project they do not belong to"
                )
                continue
            refused(answer, f"{path} as {role} outside the project")
            assert second.secret not in answer.text, f"The refusal of {path} held part of the project"

    each(paths, check)


def check_a_run_of_another_project_is_not_found(staff, twins):
    own, other = twins
    run_parts = ("", "/tests", "/timing", "/timing.csv", "/commit-range", "/regression-diff")
    test_parts = ("", "/rich-detail", "/history", "/http-exchanges", "/steps")

    def check(role):
        reader = staff[role]
        # Every role tries the run and the test themselves, some of them every part.
        some = slice(None) if role in ("VIEWER", "QA_ENGINEER", "QA_LEAD", "DEVELOPER") else slice(2)
        for part in run_parts[some]:
            allowed(reader.get(f"runs/{own.run}{part}"), f"Own run{part} as {role}")
            answer = reader.get(f"runs/{other.run}{part}")
            refused(answer, f"Another project's run{part} as {role}", (404,))
            assert other.word not in answer.text, f"The refusal of run{part} named the run"
        for part in test_parts[some]:
            allowed(reader.get(f"runs/{own.run}/tests/{own.test}{part}"), f"Own test{part} as {role}")
            for run, how in ((other.run, "in its run"), (own.run, "in a run of one's own")):
                answer = reader.get(f"runs/{run}/tests/{other.test}{part}")
                refused(answer, f"Another project's test{part} {how} as {role}")
                assert other.word not in answer.text and other.secret not in answer.text, (
                    f"The refusal of test{part} held part of the test"
                )

    each([role for role in ROLES if role != "ADMIN"], check)
    for left, right in ((own, other), (other, own)):
        for path in ("runs/compare", "runs/compare/advisory"):
            for role in OUTSIDERS:
                answer = staff[role].get(path, left=left.run, right=right.run)
                refused(answer, f"{path} with a foreign run as {role}", (403,))
                assert other.word not in answer.text, "The refused comparison named a test"


def check_a_namesake_project_keeps_its_records_to_itself(staff, twins):
    own, other = twins

    def records(side):
        base = "test-management/cases/" + side.case
        path, params = evidence(side)
        return [
            ("the triage evidence", f"analyze/{side.test}/triage-evidence", {}),
            ("the test case", base, {}),
            ("the case history", base + "/history", {}),
            ("the requirement links", base + "/requirements", {}),
            ("the reviews", base + "/reviews", {}),
            ("the release", "releases/" + side.release, {}),
            ("the standing verdict", f"releases/{side.release}/gate", {}),
            ("the release evidence", path, params),
        ]

    def kept():
        lead = other.lead
        state = []
        for name, path, params in records(other):
            state.append((name, allowed(lead.get(path, **params), f"Reading {name} as its lead").json()))
        return state

    before = kept()
    for role in ("QA_ENGINEER", "QA_LEAD", "VIEWER"):
        for name, path, params in records(own):
            if role != "VIEWER" or name != "the triage evidence":
                allowed(staff[role].get(path, **params), f"Reading {name} of one's own project as {role}")
        for name, path, params in records(other):
            answer = staff[role].get(path, **params)
            refused(answer, f"Reading {name} of the namesake as {role}", (403,))
            assert other.secret not in answer.text and other.word not in answer.text, (
                f"The refusal of {name} held part of it"
            )
    lead = staff["QA_LEAD"]
    for what, method, path, body in (
        ("Activating a release", "POST", f"releases/{other.release}/activate", None),
        ("Evaluating a release", "POST", f"releases/{other.release}/gate/evaluate", None),
        ("Editing a case", "PATCH", "test-management/cases/" + other.case, {"title": "taken", "expected_version": 1}),
        (
            "Moving a case",
            "POST",
            f"test-management/cases/{other.case}/transition",
            {"action": "activate", "expected_version": 1},
        ),
        (
            "Linking a requirement",
            "POST",
            f"test-management/cases/{other.case}/requirements",
            {"requirement_key": "REQ-taken"},
        ),
    ):
        refused(lead.send(method, path, body), what + " of the namesake as the other lead")
    for (name, old), (_, new) in zip(before, kept()):
        assert old == new, f"The refused attempts changed {name}"


def test_triage_evidence_is_for_engineers_and_above(staff, twins):
    side = twins[0]
    for role in ROLES:
        answer = staff[role].get(f"analyze/{side.test}/triage-evidence")
        if role in ("QA_ENGINEER", "QA_LEAD", "ADMIN"):
            body = allowed(answer, f"Triage evidence as {role}").json()
            assert (body["run_id"], body["test_case_id"], body["status"]) == (side.run, side.test, "FAILED"), (
                f"The triage evidence read as {role} is about another test"
            )
        else:
            refused(answer, f"Triage evidence as {role}", (403,))
            assert side.word not in answer.text, "The refused evidence held part of the test"


def test_people_are_listed_only_to_those_who_share_a_project(cast, staff, twins):
    first, second = twins
    stranger, shared = cast.crowd("VIEWER", "TESTER")
    cast.join(second.project, stranger)
    for side in twins:
        cast.join(side.project, shared)
    lead = staff["QA_LEAD"]

    def listed(reader, person):
        rows = allowed(reader.get("users", q=person.name), "Searching the user list").json()
        return person.id in {row["id"] for row in rows}

    for role in ROLES:
        if role not in ("QA_LEAD", "ADMIN"):
            refused(staff[role].get("users"), f"The user list as {role}", (403,))
    everybody = {row["id"] for row in allowed(staff["ADMIN"].get("users", page_size=200), "The user list").json()}
    assert staff["ADMIN"].id in everybody, "The administrator's user list misses themselves"
    for person in (stranger, shared, lead):
        assert listed(staff["ADMIN"], person), "The administrator does not find a person"
    assert listed(lead, lead) and listed(lead, shared) and listed(lead, staff["VIEWER"]), (
        "A lead does not find a person of their own project"
    )
    assert not listed(lead, stranger), "A lead finds a person who shares no project with them"
    whole = {row["id"] for row in allowed(lead.get("users", page_size=200), "The lead's user list").json()}
    assert stranger.id not in whole and second.lead.id not in whole, "A lead's user list holds strangers"

    def places(reader):
        text = allowed(reader.get(f"users/{shared.id}/memberships"), "Reading memberships").text
        return {side.project for side in twins if side.project in text}

    assert places(staff["ADMIN"]) == {first.project, second.project}, "The administrator misses a membership"
    assert places(lead) == {first.project}, "A lead reads memberships of a project that is not theirs"
    assert places(second.lead) == {second.project}, "The other lead reads memberships that are not theirs"


def test_audit_events_stay_within_a_leads_projects(staff, twins):
    for side in twins:
        expect(side.lead.send("PUT", "projects/" + side.project, {"description": "changed " + mark()}), 200)
    first, second = twins

    def projects(reader, **params):
        events = allowed(reader.get("audit-dashboard/events", days=1, page_size=200, **params), "Audit events")
        return {event["project_id"] for event in events.json()["items"]}

    for own, other in ((first, second), (second, first)):
        assert projects(own.lead) <= {own.project}, "A lead reads audit events of another project"
        assert own.project in projects(own.lead), "A lead's audit events miss their own project"
        answer = own.lead.get("audit-dashboard/events", project_id=other.project)
        assert answer.status_code in (403, 404) or not answer.json()["items"], (
            "A lead reads audit events by naming another project"
        )
    for side in twins:
        other = second if side is first else first
        for reader, who in ((staff["ADMIN"], "administrator"), (side.lead, "lead")):
            named = projects(reader, project_id=side.project)
            assert side.project in named, f"The {who}'s audit events of a named project miss it"
            assert other.project not in named, f"The {who}'s audit events of one project hold another's"
    for role in ROLES:
        reader = staff[role]
        if role not in ("QA_LEAD", "ADMIN"):
            refused(reader.get("audit-dashboard/events"), f"Audit events as {role}", (403,))
            refused(reader.get(f"projects/{first.project}/activity/export"), f"Activity export as {role}", (403,))
        if role != "ADMIN":
            refused(reader.get("audit-dashboard/export"), f"Audit export as {role}", (403,))
            refused(reader.get("identity/events"), f"Identity events as {role}", (403,))
    allowed(staff["ADMIN"].get("audit-dashboard/export", project_id=first.project), "Audit export as ADMIN")
    allowed(staff["ADMIN"].get("identity/events"), "Identity events as ADMIN")
    refused(first.lead.get(f"projects/{second.project}/activity/export"), "Another project's activity export")
    allowed(first.lead.get(f"projects/{first.project}/activity/export"), "Activity export as the lead")


def test_only_signed_in_members_read_a_project(cast, staff, twins):
    """Without a sign-in, as every role inside, and as every role outside."""
    check_nothing_is_answered_without_signing_in(cast, twins)
    check_every_member_reads_the_project_and_nobody_else_does(cast, staff, twins)


def test_records_of_a_namesake_project_are_out_of_reach(staff, twins):
    """Runs, tests and records of a project with the same names."""
    check_a_run_of_another_project_is_not_found(staff, twins)
    check_a_namesake_project_keeps_its_records_to_itself(staff, twins)
