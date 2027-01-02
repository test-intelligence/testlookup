"""Roles in depth: every way in which a right is given, lowered or taken away, and what a person sees afterwards."""

import re
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from api_client import SetupFailed, day_before, expect
from api_routes import ROUTES
from live_in_depth_support import conclude, each
from roles_support import RANKS, failing, mark, only_test, passing

REFUSALS = (401, 403, 404)


def rank(role):
    """The place of a role among the ranks; a job role counts as a viewer."""
    return RANKS.index(role) if role in RANKS else 0


def status(person, method, path, body=None, **params):
    return person.send(method, path, body, **params).status_code


def may_something(person, project):
    """Whether the permissions answer gives any right in a project."""
    answer = person.get("me/permissions", project_id=project)
    return answer.status_code == 200 and bool(answer.json()["read_permissions"] or answer.json()["write_permissions"])


def roles_of(told):
    """The roles in a permissions answer: instance, extra, project, extra in the project."""
    return (
        told["role"],
        sorted(told["additional_roles"]),
        told["project_role"],
        sorted(told["project_additional_roles"]),
    )


def roles_in(person, project):
    return roles_of(expect(person.get("me/permissions", project_id=project), 200).json())


#: The people of this file. The first four keep their roles; each of the others belongs to one test.
PEOPLE = {
    "lead": "QA_LEAD",
    "both": "QA_LEAD",
    "engineer": "QA_ENGINEER",
    "viewer": "VIEWER",
    "leaver": "QA_ENGINEER",
    "falling": "ADMIN",
    "tester": "TESTER",
    "manager": "RELEASE_MANAGER",
    "absent": "QA_ENGINEER",
    "helper": "VIEWER",
    "away": "QA_ENGINEER",
    "fit": "QA_ENGINEER",
    "subject": "TESTER",
    "guest": "VIEWER",
    "finder": "QA_LEAD",
}


@pytest.fixture(scope="module")
def folk(cast):
    """Everybody at once, which is faster than one by one."""
    people = SimpleNamespace(**dict(zip(PEOPLE, cast.crowd(*PEOPLE.values()))))
    people.admin = cast.admin
    return people


#: Changes for which some job roles hold a permission in the published table, so that their rank alone does not decide.
BY_PERMISSION = ("creating a test case", "proposing a quarantine")


class Side:
    """One of two projects with the same name, the same builds and the same tests. Only the error texts and counts differ."""

    def __init__(self, cast, folk, name, number):
        self.word = f"only{number}{mark()}"
        self.id = cast.project(folk.lead, name)
        cast.join(self.id, folk.both)
        self.results = [
            failing("equal", "Equal suite", error_message=self.word),
            passing("steady", "Equal suite"),
            *(passing(f"extra {n}", "Equal suite") for n in range(number)),
        ]
        self.runs = [cast.run(folk.lead, self.id, self.results, f"build {n}") for n in (1, 2)]
        rows = [expect(folk.lead.get(f"runs/{run}/tests", size=50), 200).json()["items"] for run in self.runs]
        self.tests = [row["id"] for run in rows for row in run]
        self.equal = [next(row["id"] for row in run if row["test_name"] == "equal") for run in rows]
        self.release = expect(folk.lead.get("releases", project_id=self.id), 200).json()["items"][0]["id"]
        self.marks = {
            self.id: "the ID of the project",
            self.word: "an error text",
            self.release: "a release",
            **dict.fromkeys(self.runs, "a run"),
            **dict.fromkeys(self.tests, "a test"),
        }

    def shown_in(self, text):
        return next((what for one, what in self.marks.items() if one in text), None)


def equal_sides(cast, folk):
    name = "Equal " + mark()
    return each((1, 2), lambda number: Side(cast, folk, name, number))


#: Values for the query parameters that a route asks for besides the project.
ASKED = {
    "suite_name": "Equal suite",
    "suite": "Equal suite",
    "q": "equal",
    "from": day_before(300),
    "to": day_before(-2),
    "pattern": "equal",
    "match_field": "test_name",
    "commit": "a" * 40,
    "environment": "none",
    "max_age_hours": 24,
}


def project_routes():
    """Every reading route that takes a project and nothing else that must be looked up first."""
    for route in ROUTES:
        fields = {field["name"]: field for field in route["params"] if field["in"] in ("path", "query")}
        places = re.findall(r"{(\w+)}", route["path"])
        needed = {name for name, field in fields.items() if field.get("required")} | set(places)
        # Streams never end, and the text of these exports cannot be read.
        if (
            route["method"] != "GET"
            or "/stream/sse/" in route["path"]
            or route["path"].endswith(("stream", "/pdf", "/xlsx", "estimate"))
        ):
            continue
        if "project_id" not in {*fields, *places} or not needed <= {"project_id", *ASKED}:
            continue
        query = {name: ASKED[name] for name in needed & set(ASKED) if name not in places}
        yield route["path"].removeprefix("/api/v1/"), places, query


def test_roles_a_member_of_two_equal_projects_reads_them_apart(cast, folk):
    """Somebody who may read both asks every route for one of them, and pairs the tests of one with the runs of the other."""
    sides, problems, routes = equal_sides(cast, folk), [], sorted(project_routes(), key=lambda one: one[0])

    def ask(one):
        number, (path, places, query) = one
        mine, other = sides if number % 2 else sides[::-1]
        full = path.replace("{project_id}", mine.id).replace("{suite_name}", "Equal suite")
        try:
            answer = folk.both.get(full, **query, **({} if "project_id" in places else {"project_id": mine.id}))
        except httpx.TransportError:
            return None
        if answer.status_code != 200:
            return None
        found = other.shown_in(answer.text)
        return f"{path}, asked for one project, shows {found} of the other" if found else "fine"

    told = each(enumerate(routes), ask)
    if told.count("fine") < 90:
        raise SetupFailed(f"only {told.count('fine')} of {len(routes)} routes could be judged")
    problems += [one for one in told if one not in (None, "fine")]

    for mine, other in (sides, sides[::-1]):
        listed = expect(folk.both.get("runs", project_id=mine.id, size=50), 200).json()
        if sorted(row["id"] for row in listed["items"]) != sorted(mine.runs) or listed["total"] != 2:
            problems.append("The run list of one project does not hold exactly its own runs")
        history = expect(folk.both.get(f"runs/{mine.runs[1]}/tests/{mine.equal[1]}/history"), 200).json()
        if {row["run_id"] for row in history["history"]} != set(mine.runs):
            problems.append("The history of a test does not hold exactly the runs of its project")
        if history["flakiness"]["total_runs"] != 2:
            problems.append("The flakiness of a test counts runs of a project with equal tests")
        if history["metadata"]["first_seen_run_id"] != mine.runs[0]:
            problems.append("A test was first seen in a run of another project")
        suites = expect(folk.both.get("test-management/suites", project_id=mine.id), 200).json()
        if [(row["test_count"], row["run_count"]) for row in suites if row["suite_name"] == "Equal suite"] != [
            (len(mine.results), 2)
        ]:
            problems.append("The suite list of one project counts tests or runs of the other")
        found = expect(folk.both.get("search", q=mine.word, project_id=other.id), 200).json()["items"]
        if found:
            problems.append("A search in one project finds an error text of the other")
        for path in ("", "/history", "/rich-detail", "/steps", "/http-exchanges"):
            code = status(folk.both, "GET", f"runs/{mine.runs[0]}/tests/{other.equal[0]}{path}")
            if code not in REFUSALS:
                problems.append(
                    f"A test of one project is read under a run of the other: tests/{{test}}{path} answers {code}"
                )
    names = [row["id"] for row in expect(folk.both.get("projects"), 200).json()]
    if [names.count(side.id) for side in sides] != [1, 1]:
        problems.append("Two projects with equal names are not both listed once")
    conclude(problems, "Two projects with equal names, builds and tests")


def test_roles_membership_ends_in_one_project_only(cast, folk):
    """An engineer of two equal projects leaves one, and comes back with a lower role, always with the same sign-in."""
    sides = left, kept = equal_sides(cast, folk)
    person, problems = folk.leaver, []
    for side in sides:
        cast.join(side.id, person)
        live = expect(
            folk.lead.send(
                "POST", "stream/sessions", {"project_id": side.id, "client_name": "one", "build_number": side.word}
            ),
            201,
        ).json()
        cast.stack.callback(folk.lead.send, "DELETE", "stream/sessions/" + live["session_id"])
    member = f"projects/{left.id}/members"

    def sees(side):
        """The names of the views that show the project, or something of it."""
        views = {
            "the project": (f"projects/{side.id}", {}),
            "a run": (f"runs/{side.runs[0]}", {}),
            "a run's tests": (f"runs/{side.runs[0]}/tests", {}),
            "a test": (f"runs/{side.runs[0]}/tests/{side.equal[0]}", {}),
            "a test's history": (f"runs/{side.runs[1]}/tests/{side.equal[1]}/history", {}),
            "the run list": ("runs", {"project_id": side.id}),
            "all runs": ("runs", {"size": 100}),
            "the project list": ("projects", {}),
            "the members": (f"projects/{side.id}/members", {}),
            "the releases": ("releases", {"project_id": side.id}),
            "the search": ("search", {"q": "equal"}),
            "the search in the project": ("search", {"q": "equal", "project_id": side.id}),
            "the live list": ("stream/active", {}),
            "a comparison": ("runs/compare", {"left": side.runs[0], "right": side.runs[1]}),
            "a comparison across": (
                "runs/compare",
                {"left": side.runs[0], "right": (left if side is kept else kept).runs[0]},
            ),
            "the other way across": (
                "runs/compare",
                {"left": (left if side is kept else kept).runs[0], "right": side.runs[0]},
            ),
        }
        answers = dict(zip(views, each(views.values(), lambda view: person.get(view[0], **view[1]))))
        return {name for name, answer in answers.items() if answer.status_code == 200 and side.shown_in(answer.text)}

    def held(side):
        return may_something(person, side.id)

    everything = sees(left)
    if len(everything) < 13 or not held(left):
        raise SetupFailed(f"a member sees the project in only {len(everything)} views")
    expect(cast.admin.send("DELETE", f"{member}/{person.id}"), 204)
    problems += [f"A person who left still sees the project in {name}" for name in sorted(sees(left))]
    problems += [
        f"Leaving one of two equal projects took away {name} of the other"
        for name in sorted(everything - sees(kept) - {"a comparison across", "the other way across"})
    ]
    if held(left) or not held(kept):
        problems.append("The permissions after leaving one of two equal projects belong to the wrong one")
    if person.batch(left.id, "stray", left.results).status_code not in REFUSALS:
        problems.append("A person who left can still send results")
    if person.batch(kept.id, "still", [passing("still", "Other suite")]).status_code != 202:
        problems.append("Leaving one project stopped an engineer from sending to the other")
    if status(folk.viewer, "GET", f"projects/{left.id}") not in REFUSALS:
        raise SetupFailed("the viewer is a member")
    others = expect(folk.lead.get(f"users/{person.id}/memberships"), 200).json()
    if left.id in {row["project_id"] for row in others}:
        problems.append("The memberships of a person still name the project they left")
    if person.id in {row["user_id"] for row in expect(folk.lead.get(member), 200).json()}:
        problems.append("The member list still names a person who left")

    cast.join(left.id, person, "VIEWER")
    problems += [f"A person who came back does not see {name}" for name in sorted(everything - sees(left))]
    if roles_in(person, left.id)[2] != "VIEWER" or roles_in(person, kept.id)[2] != "QA_ENGINEER":
        problems.append("The permissions answers for two equal projects do not name the role in each")
    if person.batch(left.id, "stray", left.results).status_code not in REFUSALS:
        problems.append("An engineer who came back as a viewer can send results")
    for role, fine in (("QA_ENGINEER", True), ("TESTER", False)):
        expect(folk.lead.send("PATCH", f"{member}/{person.id}", {"role": role}), 200)
        code = person.batch(left.id, "sent as " + role, [passing("sent", "Other suite")]).status_code
        if (code == 202) != fine or (not fine and code not in REFUSALS):
            problems.append(f"Results sent right after the project role became {role} are answered {code}")
    expect(cast.admin.send("DELETE", f"{member}/{person.id}"), 204)
    conclude(problems, "Leaving one of two equal projects")


def test_roles_an_instance_role_change_counts_at_once(cast, folk):
    """One person, with one sign-in, goes from administrator down to viewer and up to engineer."""
    person, own, foreign = folk.falling, *each(range(2), lambda _: cast.project(folk.lead, "Rank " + mark()))
    word, problems = "rank" + mark(), []
    cast.join(own, person, "QA_LEAD")
    mine = cast.run(folk.lead, own, [failing("mine " + word, "s")])
    theirs = cast.run(folk.lead, foreign, [failing("theirs", "s")], branch=word)
    live = expect(
        folk.lead.send("POST", "stream/sessions", {"project_id": foreign, "client_name": "rank", "build_number": word}),
        201,
    ).json()

    def holds(path, wanted, **params):
        answer = person.get(path, **params)
        return answer.status_code == 200 and wanted in answer.text

    probes = {
        "the project list holds a foreign project": ("ADMIN", lambda: holds("projects", foreign)),
        "a foreign project": ("ADMIN", lambda: holds("projects/" + foreign, foreign)),
        "the runs of a foreign project": ("ADMIN", lambda: holds("runs", theirs, project_id=foreign)),
        "a foreign run": ("ADMIN", lambda: holds("runs/" + theirs, theirs)),
        "all runs hold a foreign run": ("ADMIN", lambda: holds("runs", theirs, branch=word)),
        "the live list holds a foreign run": ("ADMIN", lambda: holds("stream/active", live["run_id"])),
        "the search finds a foreign test": ("ADMIN", lambda: holds("search", theirs, q="theirs", project_id=foreign)),
        "a stranger's account": ("ADMIN", lambda: holds("users/" + folk.viewer.id, folk.viewer.id)),
        "the identity events": ("ADMIN", lambda: holds("identity/events", "")),
        "the export of the audit": ("ADMIN", lambda: holds("audit-dashboard/export", "", project_id=own)),
        "changing a feature flag": ("ADMIN", lambda: status(person, "DELETE", "feature-flags/none-" + word) != 403),
        "permissions in a foreign project": ("ADMIN", lambda: may_something(person, foreign)),
        "the user list": ("QA_LEAD", lambda: holds("users", "")),
        "the audit events": ("QA_LEAD", lambda: holds("audit-dashboard/events", "", project_id=own)),
        "the failures of the team": (
            "QA_LEAD",
            lambda: holds("me/assigned-failures", word, project_id=own, scope="team"),
        ),
        "changing the project": (
            "QA_LEAD",
            lambda: status(person, "PUT", "projects/" + own, {"description": mark()}) == 200,
        ),
        "sending results": (
            "QA_ENGINEER",
            lambda: person.batch(own, word + mark(), [passing("p", "s")]).status_code == 202,
        ),
        "the own project": ("VIEWER", lambda: holds("runs/" + mine, mine)),
    }

    def check(role, step):
        got = each(probes.values(), lambda probe: probe[1]())
        for (name, (needed, _)), open_ in zip(probes.items(), got):
            if open_ != (rank(role) >= rank(needed)):
                problems.append(f"{step}: {name} is {'open to' if open_ else 'closed to'} {role}")
        if expect(person.get("auth/me"), 200).json()["role"] != role:
            problems.append(f"{step}: the own account does not read back {role}")
        told = expect(person.get("me/permissions", project_id=own), 200).json()
        if (told["role"], told["project_role"]) != (role, "QA_LEAD"):
            problems.append(f"{step}: the permissions answer names other roles")

    check("ADMIN", "As made")
    for role, step in (("QA_LEAD", "Lowered"), ("VIEWER", "Lowered again"), ("QA_ENGINEER", "Raised")):
        expect(cast.admin.send("PATCH", f"users/{person.id}/role", {"role": role}), 200)
        check(role, step)
        code = status(person, "DELETE", "runs/" + mine, {"confirm": True, "reason": "a test"})
        if code not in REFUSALS:
            problems.append(f"{step}: deleting a run is answered {code} for {role}")
        code = status(person, "PATCH", f"users/{person.id}/role", {"role": "ADMIN"})
        if code not in REFUSALS:
            problems.append(f"{step}: a former administrator takes the role back ({code})")
    if folk.lead.get("runs/" + mine).status_code != 200:
        problems.append("A refused deletion removed the run")
    folk.lead.send("DELETE", "stream/sessions/" + live["session_id"])
    conclude(problems, "A changed instance role, with the sign-in from before")


def test_roles_both_roles_meet_on_every_kind_of_route(cast, folk):
    """Sixteen pairs of an instance role and another project role, on routes that ask for each rank."""
    project, problems = cast.project(folk.lead, "Meet " + mark()), []
    word = "meet" + mark()
    run = cast.run(folk.lead, project, [failing(word, "s")])
    people = {
        "QA_LEAD": folk.both,
        "QA_ENGINEER": folk.engineer,
        "TESTER": folk.tester,
        "RELEASE_MANAGER": folk.manager,
    }
    rounds = (
        {"QA_LEAD": "QA_ENGINEER", "QA_ENGINEER": "QA_LEAD", "TESTER": "QA_LEAD", "RELEASE_MANAGER": "QA_LEAD"},
        {"QA_LEAD": "TESTER", "QA_ENGINEER": "TESTER", "TESTER": "QA_ENGINEER", "RELEASE_MANAGER": "QA_ENGINEER"},
        {"QA_LEAD": "RELEASE_MANAGER", "QA_ENGINEER": "DEVELOPER", "TESTER": "VIEWER", "RELEASE_MANAGER": "ADMIN"},
        {"QA_LEAD": "QA_LEAD", "QA_ENGINEER": "QA_ENGINEER", "TESTER": "TESTER", "RELEASE_MANAGER": "RELEASE_MANAGER"},
    )

    def changes(person):
        """Route, the rank it asks for, and the answer."""
        return (
            (
                "creating a test case",
                "TESTER",
                lambda: status(
                    person, "POST", "test-management/cases", {"project_id": project, "title": "case " + mark()}
                ),
            ),
            ("sending a batch", "QA_ENGINEER", lambda: person.batch(project, mark(), [passing("p", "s")]).status_code),
            (
                "creating a suite",
                "QA_ENGINEER",
                lambda: status(person, "POST", "suites", {"project_id": project, "name": "suite " + mark()}),
            ),
            ("opening a live session", "QA_ENGINEER", lambda: open_and_close(person)),
            (
                "changing the project",
                "QA_LEAD",
                lambda: status(person, "PUT", "projects/" + project, {"description": mark()}),
            ),
            (
                "changing the quarantine policy",
                "QA_LEAD",
                lambda: status(person, "PUT", f"projects/{project}/quarantine/policy", {"sla_days": 9}),
            ),
            (
                "creating a release",
                "QA_LEAD",
                lambda: status(person, "POST", "releases", {"project_id": project, "name": "release " + mark()}),
            ),
            (
                "proposing a quarantine",
                "QA_LEAD",
                lambda: status(
                    person,
                    "POST",
                    "quarantine",
                    {"project_id": project, "test_fingerprint": mark() + "abcd", "test_name": word},
                ),
            ),
            (
                "sharing a report",
                "QA_LEAD",
                lambda: status(person, "POST", f"reports/runs/{run}/share", {"expiry_days": 1}),
            ),
            (
                "adding a member",
                "QA_LEAD",
                lambda: status(
                    person, "POST", f"projects/{project}/members", {"user_id": folk.lead.id, "role": "VIEWER"}
                ),
            ),
        )

    def open_and_close(person):
        answer = person.send(
            "POST", "stream/sessions", {"project_id": project, "client_name": "meet", "build_number": "m"}
        )
        if answer.status_code == 201:
            person.send("DELETE", "stream/sessions/" + answer.json()["session_id"])
        return answer.status_code

    def reads(person, member, who):
        """Reads follow the project role alone."""
        found = []
        rows = person.get("runs", project_id=project)
        if rows.status_code != 200 or run not in rows.text:
            found.append(f"{who} does not see the runs")
        if member not in ("QA_LEAD", "ADMIN") and person.get(f"projects/{project}/activity/export").status_code == 200:
            found.append(f"{who} reads the export of the activity")
        if member not in ("QA_LEAD", "ADMIN"):
            if word in person.get("me/assigned-failures", project_id=project, scope="team").text:
                found.append(f"{who} reads the failures of the team")
        return found

    first = True
    for pairs in rounds:
        for instance, member in pairs.items():
            if first:
                cast.join(project, people[instance], member)
            else:
                expect(
                    cast.admin.send("PATCH", f"projects/{project}/members/{people[instance].id}", {"role": member}), 200
                )
        first = False
        jobs = [
            (instance, member, *change) for instance, member in pairs.items() for change in changes(people[instance])
        ]

        def judge(job):
            instance, member, what, needed, ask = job
            who, code = f"{instance} on the instance and {member} in the project", ask()
            if what in BY_PERMISSION and {instance, member} - set(RANKS):
                return []
            # The lead is a member already, so that a caller who may add members gets 409.
            open_ = code < 300 or (what == "adding a member" and code == 409)
            if open_ == (min(rank(instance), rank(member)) >= rank(needed)) and (open_ or code in REFUSALS):
                return []
            return [f"{what} is answered {code} for {who}"]

        problems += sum(each(jobs, judge), [])
        problems += sum(
            each(
                pairs.items(),
                lambda pair: reads(people[pair[0]], pair[1], f"{pair[0]} on the instance and {pair[1]} in the project"),
            ),
            [],
        )
    conclude(problems, "Pairs of an instance role and a project role")


def test_roles_archiving_takes_a_project_out_of_sight(cast, folk):
    """A project that is the only one two people share is archived and brought back."""
    project, other = each(range(2), lambda _: cast.project(folk.lead, "Shelf " + mark()))
    cast.join(project, folk.guest)
    run, problems = cast.run(folk.lead, project, [passing("kept", "s")]), []
    person = folk.guest.id

    def names(path, **params):
        answer = folk.lead.get(path, **params)
        return {row["id"] for row in answer.json()} if answer.status_code == 200 else set()

    views = {
        "the user list": lambda: person in names("users", page_size=200),
        "the list for assigning": lambda: person in names("auth/users", limit=500),
        "the page of the person": lambda: folk.lead.get("users/" + person).status_code == 200,
        "the memberships of the person": lambda: project in folk.lead.get(f"users/{person}/memberships").text,
        "the project list": lambda: project in names("projects"),
        "the project list of the viewer": lambda: project in folk.guest.get("projects").text,
        "all runs": lambda: run in folk.lead.get("runs", size=100).text,
        "the runs of the viewer": lambda: run in folk.guest.get("runs", size=100).text,
    }

    def look(wanted, state):
        for name, shown in zip(views, each(views.values(), lambda view: view())):
            if shown != wanted:
                problems.append(f"{state}, {name} {'still holds' if shown else 'lacks'} what belongs to the project")

    look(True, "Before archiving")
    expect(cast.admin.send("DELETE", "projects/" + project), 204)
    look(False, "Once the project is archived")
    if other not in names("projects"):
        problems.append("Archiving one project hides another")
    for who, asker in (("lead", folk.lead), ("viewer", folk.guest)):
        for what, code in (
            ("lists archived projects", status(asker, "GET", "projects", include_archived=True)),
            ("restores the project", status(asker, "POST", f"projects/{project}/restore")),
        ):
            if code not in REFUSALS:
                problems.append(f"A {who} {what} ({code})")
    if folk.lead.batch(project, "stray", [passing("stray", "s")]).status_code < 400:
        problems.append("An archived project takes results")
    expect(cast.admin.send("POST", f"projects/{project}/restore"), 200)
    look(True, "Once the project is restored")
    roles = {row["user_id"]: row["role"] for row in expect(folk.lead.get(f"projects/{project}/members"), 200).json()}
    if (roles.get(person), roles.get(folk.lead.id)) != ("VIEWER", "QA_LEAD"):
        problems.append("The members of a restored project have other roles than before")
    if folk.lead.batch(project, "again", [passing("again", "s")]).status_code != 202:
        problems.append("The lead of a restored project cannot send results")
    if folk.guest.batch(project, "stray", [passing("stray", "s")]).status_code not in REFUSALS:
        problems.append("A viewer of a restored project can send results")
    conclude(problems, "A project that is archived and restored")


def test_roles_deactivation_and_back(cast, folk):
    """An account is switched off, gets a lower role meanwhile, and is switched on again."""
    project, person, problems = cast.project(folk.lead, "Off " + mark()), folk.absent, []
    cast.join(project, person)
    run = cast.run(person, project, [failing("own", "s")])
    second, away = cast.enter({"username": person.name}), cast.enter({"username": person.name})
    expect(away.send("POST", "auth/logout"), 204)

    def closed(who, sign_in):
        asks = {
            "the account": lambda: status(sign_in, "GET", "auth/me"),
            "the project list": lambda: status(sign_in, "GET", "projects"),
            "the project": lambda: status(sign_in, "GET", "projects/" + project),
            "a run": lambda: status(sign_in, "GET", "runs/" + run),
            "the run list": lambda: status(sign_in, "GET", "runs"),
            "the members": lambda: status(sign_in, "GET", f"projects/{project}/members"),
            "a search": lambda: status(sign_in, "GET", "search", q="own"),
            "the live list": lambda: status(sign_in, "GET", "stream/active"),
            "sending results": lambda: sign_in.batch(project, "stray", [passing("stray", "s")]).status_code,
        }
        return [
            f"{name} is answered {code} for {who}"
            for name, code in zip(asks, each(asks.values(), lambda ask: ask()))
            if code not in REFUSALS
        ]

    def shown(active):
        found = []
        rows = [row for row in expect(folk.lead.get("users", page_size=200), 200).json() if row["id"] == person.id]
        if [row["is_active"] for row in rows] != [active]:
            found.append("the user list")
        for asked in (True, False):
            told = expect(folk.lead.get("users", page_size=200, is_active=asked), 200).json()
            if (person.id in {row["id"] for row in told}) != (asked == active):
                found.append(f"the user list filtered by is_active={asked}")
        if (person.id in {row["id"] for row in expect(folk.lead.get("auth/users", limit=500), 200).json()}) != active:
            found.append("the list for assigning")
        members = expect(folk.lead.get(f"projects/{project}/members"), 200).json()
        if [row["is_active"] for row in members if row["user_id"] == person.id] not in (
            [active],
            [] if not active else [active],
        ):
            found.append("the member list")
        return found

    problems += closed("a session that was signed out", away)
    if status(second, "GET", "auth/me") != 200:
        problems.append("Signing out in one place ended another session")
    problems += [f"{name[0].upper() + name[1:]} is wrong about an active account" for name in shown(True)]
    expect(cast.admin.send("PATCH", f"users/{person.id}/status", {"is_active": False}), 200)
    problems += [one for sign_in in (person, second) for one in closed("a switched off account", sign_in)]
    problems += [f"{name[0].upper() + name[1:]} is wrong about a switched off account" for name in shown(False)]
    expect(cast.admin.send("PATCH", f"projects/{project}/members/{person.id}", {"role": "TESTER"}), 200)
    expect(cast.admin.send("PATCH", f"users/{person.id}/status", {"is_active": True}), 200)
    problems += closed("an old session of an account that is on again", second)
    problems += [f"{name[0].upper() + name[1:]} is wrong about an account that is on again" for name in shown(True)]
    back = cast.enter({"username": person.name})
    told = expect(back.get("me/permissions", project_id=project), 200).json()
    if (told["role"], told["project_role"]) != ("QA_ENGINEER", "TESTER"):
        problems.append("An account that is on again has other roles than it was given")
    if back.batch(project, "stray", [passing("stray", "s")]).status_code not in REFUSALS:
        problems.append("A role lowered while the account was off does not count")
    if status(back, "GET", "runs/" + run) != 200:
        problems.append("An account that is on again does not read its project")
    conclude(problems, "An account switched off and on")


def test_roles_an_invitation_gives_what_it_says(cast, folk):
    """An invitation with extra roles and two projects, used once, used again and withdrawn, and one for an agent."""
    first, second, third = each(range(3), lambda _: cast.project(folk.lead, "Invited " + mark()))
    name, problems, visitor = "inv-" + mark(), [], cast.client()

    def invite(**more):
        return cast.admin.send("POST", "users/invite", {"email": f"{mark()}@testlookup.dev", "role": "VIEWER", **more})

    def accept(invitation, username):
        return visitor.post(
            "auth/invitations/accept",
            json={
                "token": invitation["invitation_link"].split("token=")[-1],
                "username": username,
                "password": "Vf1!" + mark() * 2,
            },
        )

    invitation = expect(
        invite(
            role="QA_ENGINEER",
            additional_roles=["DEVELOPER"],
            project_memberships=[
                {"project_id": first, "role": "TESTER", "additional_roles": ["PRODUCT_MANAGER"]},
                {"project_id": second, "role": "QA_ENGINEER"},
            ],
        ),
        201,
    ).json()
    withdrawn = expect(invite(role="QA_LEAD"), 201).json()
    expect(cast.admin.send("POST", f"users/invitations/{withdrawn['id']}/revoke"), 200)
    if accept(withdrawn, name + "-w").status_code < 400:
        problems.append("A withdrawn invitation still makes an account")
    before = {row["user_id"] for row in expect(folk.lead.get(f"projects/{first}/members"), 200).json()}
    expect(accept(invitation, name), 201)
    person = cast.enter({"username": name})
    cast.stack.callback(cast.admin.send, "PATCH", f"users/{person.id}/status", {"is_active": False})
    if person.id in before:
        problems.append("Somebody who was only invited is a member already")
    if accept(invitation, name + "-again").status_code < 400:
        problems.append("An invitation makes a second account")
    if roles_in(person, first) != ("QA_ENGINEER", ["DEVELOPER"], "TESTER", ["PRODUCT_MANAGER"]):
        problems.append("The first project of an invitation gives other roles than it names")
    if roles_in(person, second) != ("QA_ENGINEER", ["DEVELOPER"], "QA_ENGINEER", []):
        problems.append("The second project of an invitation gives other roles than it names")
    if {row["id"] for row in expect(person.get("projects"), 200).json()} != {first, second}:
        problems.append("An invited person does not see exactly the projects of the invitation")
    if may_something(person, third):
        problems.append("An invited person has rights in a project the invitation does not name")
    for project, fine in ((first, False), (second, True), (third, False)):
        code = person.batch(project, "invited", [passing("p", "s")]).status_code
        if (code == 202) != fine or (not fine and code not in REFUSALS):
            problems.append(
                f"Results of an invited person are answered {code} where {'both' if fine else 'not both'} "
                "roles allow them"
            )
    agents = {
        "the role": {"role": "AGENT"},
        "the role in lower case": {"role": "agent"},
        "an extra role": {"additional_roles": ["AGENT"]},
        "the role in a project": {"project_memberships": [{"project_id": first, "role": "AGENT"}]},
        "an extra role in a project": {
            "project_memberships": [{"project_id": first, "role": "VIEWER", "additional_roles": ["AGENT"]}]
        },
    }
    for form, body in agents.items():
        code = invite(**body).status_code
        if not 400 <= code < 500:
            problems.append(f"An invitation with AGENT as {form} is answered {code}")
    for who, asker in (("a lead", folk.lead), ("the invited engineer", person)):
        code = status(asker, "POST", "users/invite", {"email": mark() + "@testlookup.dev", "role": "VIEWER"})
        if code not in REFUSALS:
            problems.append(f"An invitation by {who} is answered {code}")
    conclude(problems, "Invitations")


def test_roles_nobody_raises_themselves(cast, folk):
    """An engineer and a lead try every way to change their own roles, also with their own key."""
    project, problems = cast.project(folk.both, "Self " + mark()), []
    cast.join(project, folk.engineer)
    keys = {}
    for name, person in (("an engineer", folk.engineer), ("a lead", folk.both)):
        issued = expect(person.send("POST", "keys", {"name": "self " + mark(), "expires_days": 1}), 201).json()
        cast.stack.callback(cast.admin.send, "DELETE", "keys/" + issued["id"])
        http = cast.client()
        http.headers["X-API-Key"] = issued["raw_key"]
        keys[name] = (
            person,
            SimpleNamespace(
                send=lambda method, path, body=None, http=http, **params: http.request(
                    method, path, json=body, params=params
                )
            ),
        )

    def ways(person, higher, extra):
        member = f"projects/{project}/members"
        return {
            "the own profile": ("PATCH", "auth/me", {"role": higher, "additional_roles": extra}),
            "the general edit": ("PATCH", f"users/{person.id}", {"role": higher}),
            "extra roles in the general edit": ("PATCH", f"users/{person.id}", {"additional_roles": extra}),
            "the instance role": ("PATCH", f"users/{person.id}/role", {"role": higher}),
            "joining again": ("POST", member, {"user_id": person.id, "role": higher}),
            "joining again with extra roles": (
                "POST",
                member,
                {"user_id": person.id, "role": person.role, "additional_roles": extra},
            ),
            "the project role": ("PATCH", f"{member}/{person.id}", {"role": higher}),
            "extra roles in the project": (
                "PATCH",
                f"{member}/{person.id}",
                {"role": person.role, "additional_roles": extra},
            ),
            "AGENT in the general edit": ("PATCH", f"users/{person.id}", {"role": "AGENT"}),
        }

    for name, (person, key) in keys.items():
        before = roles_in(person, project)
        higher = {"QA_ENGINEER": "QA_LEAD", "QA_LEAD": "ADMIN"}[person.role]
        for hand, asker in (("signed in", person), ("with a key", key)):
            for way, (method, path, body) in ways(person, higher, ["DEVELOPER"]).items():
                code = asker.send(method, path, body).status_code
                if way != "the own profile" and not 400 <= code < 500:  # the profile takes a name and ignores the rest
                    problems.append(f"{name.capitalize()}, {hand}, changes the own roles by {way} ({code})")
        after = roles_in(person, project)
        if after != before:
            problems.append(f"The roles of {name} are {after} instead of {before} after trying")
        if expect(person.get("auth/me"), 200).json()["role"] != person.role:
            problems.append(f"The account of {name} reads back another role after trying")

    cast.join(project, folk.helper, "VIEWER")
    member = f"projects/{project}/members"
    for name, person in (("a lead", folk.both), ("an engineer", folk.engineer)):
        code = status(person, "DELETE", f"{member}/{person.id}")
        if code not in REFUSALS:
            problems.append(f"Leaving a project as {name}, which only an administrator may decide, is answered {code}")
    offers = {
        "adding a member again with a higher role": ("POST", member, {"user_id": folk.helper.id, "role": "QA_LEAD"}),
        "keeping the role and adding a manager": (
            "PATCH",
            f"{member}/{folk.helper.id}",
            {"role": "VIEWER", "additional_roles": ["RELEASE_MANAGER"]},
        ),
        "the general edit of somebody else": ("PATCH", f"users/{folk.helper.id}", {"additional_roles": ["DEVELOPER"]}),
        "adding a stranger with a manager's extra role": (
            "POST",
            member,
            {"user_id": folk.viewer.id, "role": "VIEWER", "additional_roles": ["DEVELOPER", "PRODUCT_MANAGER"]},
        ),
    }
    for form, (method, path, body) in offers.items():
        code = folk.both.send(method, path, body).status_code
        if not 400 <= code < 500:
            problems.append(f"A lead gives roles by {form} ({code})")
    if roles_in(folk.helper, project) != ("VIEWER", [], "VIEWER", []):
        problems.append("A refused gift of a lead was kept")
    if folk.viewer.id in {row["user_id"] for row in expect(folk.both.get(member), 200).json()}:
        problems.append("A person whose extra role was refused is a member all the same")
    conclude(problems, "Ways to raise oneself")


def test_roles_extra_roles_come_and_go(cast, folk):
    """A viewer becomes a developer on the instance, in the project, in both, and stops being one, with one sign-in."""
    project, person, problems = cast.project(folk.lead, "Extra " + mark()), cast.person("VIEWER"), []
    runs = [cast.run(folk.lead, project, [failing("f", "s")]) for _ in range(2)]
    cast.join(project, person)

    def on_instance(roles):
        expect(cast.admin.send("PATCH", f"users/{person.id}", {"additional_roles": roles}), 200)

    def in_project(roles, by):
        expect(
            by.send("PATCH", f"projects/{project}/members/{person.id}", {"role": "VIEWER", "additional_roles": roles}),
            200,
        )

    steps = (
        ("at first", None, [], []),
        ("a developer on the instance", lambda: on_instance(["DEVELOPER"]), ["DEVELOPER"], []),
        ("a developer in both", lambda: in_project(["DEVELOPER"], folk.lead), ["DEVELOPER"], ["DEVELOPER"]),
        (
            "a product manager on the instance",
            lambda: on_instance(["PRODUCT_MANAGER"]),
            ["PRODUCT_MANAGER"],
            ["DEVELOPER"],
        ),
        (
            "a developer and more",
            lambda: on_instance(["DEVELOPER", "PROJECT_MANAGER"]),
            ["DEVELOPER", "PROJECT_MANAGER"],
            ["DEVELOPER"],
        ),
        (
            "no developer in the project any more",
            lambda: in_project([], folk.lead),
            ["DEVELOPER", "PROJECT_MANAGER"],
            [],
        ),
    )
    for state, change, instance, member in steps:
        if change:
            change()
        both = "DEVELOPER" in instance and "DEVELOPER" in member
        told = expect(person.get("me/permissions", project_id=project), 200).json()
        if roles_of(told) != ("VIEWER", sorted(instance), "VIEWER", sorted(member)):
            problems.append(f"With {state}, the permissions answer names other roles")
        if ("analysis.trigger" in told["write_permissions"]) != both:
            problems.append(f"With {state}, the permission for a comparison report is wrong")
        code = status(person, "POST", "runs/compare/report", left=runs[0], right=runs[1])
        if (code < 300) != both or (not both and code not in REFUSALS):
            problems.append(f"With {state}, the comparison report is answered {code}")
        if person.batch(project, "stray", [passing("stray", "s")]).status_code not in REFUSALS:
            problems.append(f"With {state}, a viewer sends results")
        if status(person, "PUT", "projects/" + project, {"description": "stray"}) not in REFUSALS:
            problems.append(f"With {state}, a viewer changes the project")
    conclude(problems, "Extra roles given and taken away")


def test_roles_a_failure_goes_only_to_those_who_may_have_it(cast, folk):
    """Handing on a failure to people who are engineers elsewhere, on the instance only, or not any more.

    An engineer of the project whose account is off can be chosen today; no text says whether that is right.
    """
    project, problems = cast.project(folk.lead, "Hand " + mark()), []
    run = cast.run(folk.lead, project, [failing("f", "s")])
    test = only_test(folk.lead, run)
    left = folk.away
    each(
        ((folk.fit, "QA_ENGINEER"), (folk.engineer, "TESTER"), (left, "QA_ENGINEER"), (folk.tester, "DEVELOPER")),
        lambda one: cast.join(project, *one),
    )
    expect(cast.admin.send("DELETE", f"projects/{project}/members/{left.id}"), 204)
    path = f"me/assigned-failures/{test}/"

    def holder():
        rows = expect(folk.lead.get(f"runs/{run}/tests"), 200).json()["items"]
        return rows[0]["assigned_to_user_id"]

    first = holder()
    options = expect(folk.lead.get(path + "reassign-options"), 200).text
    wrong = {
        "an engineer of the instance who tests here": folk.engineer,
        "an engineer who left the project": left,
        "a developer of the project": folk.tester,
        "a viewer who was never a member": folk.viewer,
        "a lead of the instance who was never a member": folk.both,
    }
    for who, target in wrong.items():
        code = status(folk.lead, "PUT", path + "reassign", {"new_assignee_user_id": target.id})
        if not 400 <= code < 500:
            problems.append(f"A failure handed to {who} is answered {code}")
        if target.id in options:
            problems.append(f"The choice for handing on a failure offers {who}")
        if holder() != first:
            problems.append(f"The failure belongs to {who} now")
            break
    if folk.fit.id not in options:
        problems.append("The choice for handing on a failure lacks an engineer of the project")
    for who, asker in (("the engineer", folk.fit), ("a lead of the instance who is not here", folk.both)):
        for what, code in (
            ("hands it on", status(asker, "PUT", path + "reassign", {"new_assignee_user_id": folk.fit.id})),
            ("reads the choice", status(asker, "GET", path + "reassign-options")),
        ):
            if code not in REFUSALS:
                problems.append(f"{who.capitalize()} {what} ({code})")
    code = status(folk.lead, "PUT", path + "reassign", {"new_assignee_user_id": folk.fit.id})
    if code != 200 or holder() != folk.fit.id:
        problems.append(f"A failure handed to an engineer of the project is answered {code} or not kept")
    mine = expect(folk.fit.get("me/assigned-failures", project_id=project), 200).json()["items"]
    if [row["test_name"] for row in mine] != ["f"]:
        problems.append("A failure handed on is not in the list of its new owner")
    conclude(problems, "Handing on a failure")


def test_roles_the_people_list_finds_and_pages(cast, folk):
    """A lead's lists of people: everybody they share a project with, once, in pages, by name, role and state."""
    here = each(range(2), lambda _: cast.project(folk.finder, "People " + mark()))
    each(
        [(project, folk.tester) for project in here]
        + [(here[0], one) for one in (folk.engineer, folk.viewer, folk.helper)],
        lambda one: cast.join(*one, "VIEWER"),
    )
    problems, reader, other = [], folk.finder, cast.project(folk.lead, "People " + mark())
    cast.join(other, folk.manager)
    projects = [row["id"] for row in expect(reader.get("projects"), 200).json()]
    known = {
        row["user_id"]
        for project in projects
        for row in expect(cast.admin.get(f"projects/{project}/members"), 200).json()
    } | {reader.id}

    def people(size=200, **params):
        """All pages of the list, and the number it states."""
        rows, page = [], 1
        while True:
            answer = expect(reader.get("users", page=page, page_size=size, **params), 200)
            rows += answer.json()
            if len(answer.json()) < size:
                return rows, int(answer.headers.get("x-total-count", len(rows)))
            page += 1

    everybody, total = people()
    if {row["id"] for row in everybody} != known:
        problems.append("The user list of a lead is not exactly the people of their projects")
    for size in (200, 3):
        rows, stated = people(size)
        if len(rows) != len({row["id"] for row in rows}) or {row["id"] for row in rows} != known:
            problems.append(f"Pages of {size} repeat or lack somebody")
        if stated != len(known):
            problems.append(f"The user list states {stated} people instead of {len(known)}")
    assign = expect(reader.get("auth/users", limit=500), 200).json()
    active = {row["id"] for row in everybody if row["is_active"]}
    if sorted(row["id"] for row in assign) != sorted(active):
        problems.append("The list for assigning is not the active part of the user list")
    for form, params in {
        "the name in capitals": {"q": folk.tester.name.upper()},
        "a part of the name": {"q": folk.tester.name[3:]},
        "the address": {"q": folk.tester.name + "@"},
        "name and role": {"q": folk.tester.name, "role": "TESTER"},
    }.items():
        rows, stated = people(**params)
        if [row["id"] for row in rows] != [folk.tester.id] or stated != 1:
            problems.append(f"The user list searched by {form} gives {len(rows)} people and states {stated}")
    for form, params in {
        "another role": {"q": folk.tester.name, "role": "ADMIN"},
        "somebody of another project": {"q": folk.manager.name},
        "a sign for anything": {"q": "%" + mark()},
    }.items():
        if people(**params) != ([], 0):
            problems.append(f"The user list searched by {form} gives somebody")
    for role in ("TESTER", "QA_LEAD"):
        rows, _ = people(role=role)
        if {row["id"] for row in rows} != {row["id"] for row in everybody if row["role"] == role}:
            problems.append(f"The user list filtered by {role} differs from the roles it shows")
    conclude(problems, "Lists of people")


def test_roles_every_role_change_is_in_the_access_audit(cast, folk):
    """Joining, both kinds of role, both kinds of extra role, leaving and switching off, each once, and a refused change."""
    project, person, problems = cast.project(folk.both, "Audit " + mark()), folk.subject, []
    member = f"projects/{project}/members"
    since = datetime.now(timezone.utc)
    cast.join(project, person, "VIEWER")
    expect(folk.both.send("PATCH", f"{member}/{person.id}", {"role": "TESTER"}), 200)
    refused = [
        status(folk.both, "PATCH", f"{member}/{person.id}", {"role": "ADMIN"}),
        status(folk.lead, "PATCH", f"{member}/{person.id}", {"role": "QA_ENGINEER"}),
        status(folk.both, "PATCH", f"users/{person.id}/role", {"role": "QA_LEAD"}),
    ]
    if [code for code in refused if not 400 <= code < 500]:
        problems.append("A change of roles that must be refused went through")
    expect(folk.both.send("PATCH", f"{member}/{person.id}", {"role": "TESTER", "additional_roles": ["DEVELOPER"]}), 200)
    expect(cast.admin.send("PATCH", f"users/{person.id}/role", {"role": "QA_ENGINEER"}), 200)
    expect(cast.admin.send("PATCH", f"users/{person.id}", {"additional_roles": ["PROJECT_MANAGER"]}), 200)
    expect(cast.admin.send("DELETE", f"{member}/{person.id}"), 204)
    expect(cast.admin.send("PATCH", f"users/{person.id}/status", {"is_active": False}), 200)

    def trail(reader):
        rows = expect(reader.get(f"users/{person.id}/access-audit", limit=200), 200).json()
        return [
            row
            for row in rows
            if datetime.fromisoformat(row["created_at"].replace("Z", "+00:00")) >= since.replace(microsecond=0)
            and row["target_user_id"] == person.id
        ]

    def words(value):
        """The roles in a stored value, whatever its form."""
        return set(re.findall(r"[A-Z]+(?:_[A-Z]+)*", str(value or "").replace("UserRole.", ""))) & {
            "VIEWER",
            "TESTER",
            "QA_ENGINEER",
            "QA_LEAD",
            "ADMIN",
            "DEVELOPER",
            "PROJECT_MANAGER",
        }

    rows = trail(cast.admin)
    here = [row for row in rows if row["project_id"] == project]
    wide = [row for row in rows if row["project_id"] is None]
    wanted = {
        "joining": (here, cast.admin.id, set(), {"VIEWER"}),
        "a project role": (here, folk.both.id, {"VIEWER"}, {"TESTER"}),
        "an extra role in the project": (here, folk.both.id, {"TESTER"}, {"TESTER", "DEVELOPER"}),
        "leaving": (here, cast.admin.id, {"TESTER"}, set()),
        "an instance role": (wide, cast.admin.id, {"TESTER"}, {"QA_ENGINEER"}),
        "an extra role of the instance": (wide, cast.admin.id, set(), {"PROJECT_MANAGER"}),
    }
    for form, (among, by, before, after) in wanted.items():
        found = [
            row
            for row in among
            if row["actor_user_id"] == by
            and before <= words(row["before_value"])
            and after <= words(row["after_value"])
            and not (after - before) & words(row["before_value"])
            and not (before - after) & words(row["after_value"])
            and (before or after == words(row["after_value"]) or form != "joining")
            and (after or not words(row["after_value"]))
        ]
        if len(found) != 1:
            problems.append(f"The access audit holds {form} {len(found)} times with its roles and author")
    if not any("is_active" in str(row["before_value"]) and "False" in str(row["after_value"]) for row in wide):
        problems.append("The access audit lacks the switching off")
    if any(words(row["after_value"]) & {"ADMIN", "QA_LEAD"} for row in rows):
        problems.append("The access audit holds a change that was refused")
    if any(row["project_id"] == project and row["actor_user_id"] == folk.lead.id for row in rows):
        problems.append("The access audit holds a refused change of a lead of another project")
    answer = folk.lead.get(f"users/{person.id}/access-audit", limit=200)
    if answer.status_code == 200 and project in answer.text:
        problems.append("The access audit shows a project to a lead who is not in it")
    conclude(problems, "The access audit")
