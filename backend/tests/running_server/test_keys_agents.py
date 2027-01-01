"""An AI agent holds no more than its sponsor, acts only by key, and can be stopped at once."""

from datetime import datetime, timedelta

from keys_support import (
    JOBS,
    RANKS,
    acts_as,
    event,
    instant,
    label,
    listed,
    note,
    notes,
    until,
)
from receipts_support import (
    batch,
    outcomes,
    runs,
    send_batch,
    send_file,
    stored,
    stored_all,
    summary,
)
from reports import report

GRANTS = ("run.ingest", "analysis.trigger")


def body(sponsor, projects, permissions=(), **more):
    return {
        "name": label(),
        "purpose": "Synthetic check",
        "sponsor_user_id": sponsor.id,
        "project_ids": list(projects),
        "permissions": list(permissions),
        **more,
    }


def agents(admin, **params):
    answer = admin.get("agent-principals", limit=500, **params)
    assert answer.status_code == 200, f"The agent list answered {answer.status_code}"
    return {row["id"]: row for row in answer.json()}


def record(caller, agent):
    answer = caller.get("agent-principals/" + agent["id"])
    assert answer.status_code == 200, f"An agent's record answered {answer.status_code}"
    return answer.json()


def grants(row):
    return {p["project_id"]: sorted(p["permissions"]) for p in row["projects"]}


def change(admin, agent, **fields):
    answer = admin.http.patch("agent-principals/" + agent["id"], json=fields)
    assert answer.status_code == 200, f"Changing an agent answered {answer.status_code}"
    return answer.json()


def days_ahead(text):
    return (instant(text) - datetime.now().astimezone()) / timedelta(days=1)


def compare(caller, left, right):
    return caller.http.post("runs/compare/report", params={"left": left, "right": right})


def test_only_an_administrator_registers_an_agent(admin, new_project, new_person, someone, register):
    project, second = new_project(), new_project()
    sponsors = [new_person("QA_LEAD", [project, second]), new_person("QA_ENGINEER", [project])]
    for role in (*RANKS[:-1], *JOBS):
        who = (new_person if role in RANKS[2:] else someone)(role, [project])
        answer = who.http.post("agent-principals", json=body(who, [project])).status_code
        assert answer == 403, f"A {role} registering an agent: {answer}"
        assert not agents(admin, sponsor_user_id=who.id), f"A refused {role} left an agent"
    name, purpose = "Prüfer 測試 " + label(), "Zweck: " + "ä" * 1990
    wide = register(sponsors[0], [project, second], GRANTS, name=name, purpose=purpose, expires_days=365)
    plain = register(sponsors[1], [project])
    for made, sponsor, wanted, days in (
        (wide, sponsors[0], {project: sorted(GRANTS), second: sorted(GRANTS)}, 365),
        (plain, sponsors[1], {project: []}, 90),
    ):
        views = {
            "answer": made,
            "record": record(admin, made),
            "list": agents(admin).get(made["id"]),
            "sponsor's list": agents(sponsor, mine=True).get(made["id"]),
        }
        for view, row in views.items():
            assert row, f"The {view} misses an agent"
            assert grants(row) == wanted, f"The {view} shows other projects or permissions"
            assert row["sponsor_user_id"] == sponsor.id, f"The {view} names another sponsor"
            assert row["is_active"] is True, f"The {view} shows a new agent as inactive"
            assert row["active_key_count"] == 0, f"The {view} counts keys of a new agent"
            assert abs(days_ahead(row["expires_at"]) - days) < 0.1, f"The {view}: another end"
            assert row["name"] == made["name"], f"The {view} shows another name"
            assert row["purpose"] == made["purpose"], f"The {view} shows another purpose"
    assert (wide["name"], wide["purpose"]) == (name, purpose), "A name or purpose was changed"
    for sponsor, made in zip(sponsors, (wide, plain), strict=True):
        assert set(agents(sponsor, mine=True)) == {made["id"]}, "A sponsor lists other agents"
    refused = admin.http.post("agent-principals", json=body(sponsors[0], [project], expires_days=366)).status_code
    assert refused == 422, f"An agent for 366 days answered {refused}"

    for params in ({"q": wide["username"]}, {"q": wide["name"][-8:]}, {"role": "AGENT"}, {}):
        rows = admin.get("users", page_size=200, **params)
        assert rows.status_code == 200, f"The user directory answered {rows.status_code}"
        assert wide["id"] not in {r["id"] for r in rows.json()}, "The directory lists an agent"
    for path, json in (
        (f"users/{wide['id']}/role", {"role": "ADMIN"}),
        (f"users/{wide['id']}/status", {"is_active": False}),
        (f"projects/{project}/members/{wide['id']}", {"role": "QA_LEAD"}),
    ):
        answer = admin.http.patch(path, json=json).status_code
        assert 400 <= answer < 500, f"A user or member route changed an agent: {answer}"
    after = record(admin, wide)
    assert after["is_active"] and grants(after) == grants(wide), "A refused change was made"


#: The rows of the guide's permission table that an agent never holds.
NEVER = (
    "run.delete",
    "failure.triage.any",
    "quarantine.decide",
    "testcase.review",
    "testcase.approve",
    "testplan.schedule",
    "testplan.execute",
    "ownership.manage",
    "taxonomy.manage",
    "uat.manage",
    "acceptance.signoff",
    "risk.accept",
    "release.write",
    "release.schedule",
    "release.signoff",
    "release.decide",
    "release.override.request",
    "release.override.approve",
    "release.calendar.manage",
    "release.delete",
    "gate_policy.write",
    "gate_policy.publish",
    "audit.read.project",
    "project.settings",
    "member.manage",
    "apikey.create.own",
    "agent.proposal.approve",
    "agent.manage",
    "instance.admin",
)


def test_an_agent_is_never_granted_too_much(admin, new_project, new_person, register):
    project, second, foreign = (new_project() for _ in range(3))
    boss = new_person("ADMIN", [project])
    engineer = new_person("QA_ENGINEER", [project])
    mixed = new_person("QA_ENGINEER", [project])
    admin.http.post(f"projects/{second}/members", json={"user_id": mixed.id, "role": "VIEWER"})
    kept = {who.id: register(who, [project], ["run.ingest"]) for who in (boss, engineer, mixed)}
    attempts = [(boss, [project], [name]) for name in NEVER]
    attempts += [(boss, [project], ["run.ingest", name]) for name in NEVER[::7]]
    attempts += [
        (engineer, [project], ["quarantine.propose"]),
        (engineer, [project], ["run.ingest", "quarantine.propose"]),
        (engineer, [project], ["report.publish"]),
        (engineer, [foreign], []),
        (engineer, [project, foreign], []),
        (mixed, [second], ["run.ingest"]),
        (mixed, [project, second], ["run.ingest"]),
    ]
    for sponsor, projects, permissions in attempts:
        what = f"{'+'.join(permissions) or 'reads'} in {len(projects)} project(s)"
        answer = admin.http.post("agent-principals", json=body(sponsor, projects, permissions)).status_code
        assert 400 <= answer < 500, f"An agent was registered for {what}: {answer}"
        answer = admin.http.patch(
            "agent-principals/" + kept[sponsor.id]["id"], json={"project_ids": projects, "permissions": permissions}
        ).status_code
        assert 400 <= answer < 500, f"An agent was changed to {what}: {answer}"
    for sponsor in (boss, engineer, mixed):
        rows = agents(admin, sponsor_user_id=sponsor.id)
        assert set(rows) == {kept[sponsor.id]["id"]}, "A refused registration left an agent"
        assert grants(rows[kept[sponsor.id]["id"]]) == {project: ["run.ingest"]}, "A refused change widened an agent"


def test_agent_keys_are_made_by_people_and_always_limited(admin, connect, new_project, new_person, register, agent_key):
    project, second = new_project(), new_project()
    sponsor = new_person("QA_LEAD", [project, second])
    others = {
        "another QA lead": new_person("QA_LEAD", [project, second]),
        "an engineer": new_person("QA_ENGINEER", [project]),
    }
    agent = register(sponsor, [project], ["analysis.trigger"])
    route = f"agent-principals/{agent['id']}/keys"
    own = agent_key(agent, project, ["project:read", "project:write"], by=sponsor)
    given = agent_key(agent, project, ["project:read"], expires_days=30)
    for key, scopes, days in ((own, ["project:read", "project:write"], 7), (given, ["project:read"], 30)):
        assert sorted(key.issued["scopes"]) == scopes, "An agent key has other scopes"
        assert key.issued["project_id"] == project, "An agent key is bound elsewhere"
        assert abs(days_ahead(key.issued["expires_at"]) - days) < 0.1, "An agent key: another end"
        assert acts_as(key) == (agent["id"], "AGENT"), "An agent key is someone else"

    def count():
        assert record(admin, agent)["active_key_count"] == 2, "The agent has another number of keys"
        assert set(listed(admin, project_id=project)) == {own.key_id, given.key_id}, "The project has other keys"

    count()
    fair = {"project_id": project, "scopes": ["project:read"]}
    for who, caller in {**others, "the agent": own}.items():
        answer = caller.http.post(route, json=fair).status_code
        assert answer == 403, f"{who} making an agent key: {answer}"
    for what, wanted in {
        "for another project": {**fair, "project_id": second},
        "with project:admin": {**fair, "scopes": ["project:admin"]},
        "with project:admin among others": {**fair, "scopes": ["project:read", "project:admin"]},
        "with no scope": {**fair, "scopes": []},
        "without naming scopes": {"project_id": project},
        "for 31 days": {**fair, "expires_days": 31},
        "for live events without run.ingest": {**fair, "scopes": ["stream:write"]},
        "for reads and live events": {**fair, "scopes": ["project:read", "stream:write"]},
    }.items():
        for by, caller in {"sponsor": sponsor, "administrator": admin}.items():
            answer = caller.http.post(route, json=wanted).status_code
            assert 400 <= answer < 500, f"The {by} made an agent key {what}: {answer}"
    for what, caller, wanted in (
        ("an administrator", admin, {"target_user_id": agent["id"]}),
        (
            "an administrator",
            admin,
            {"target_user_id": agent["id"], "project_id": project, "scopes": ["project:read"], "expires_days": 1},
        ),
        ("the agent", own, {}),
        ("the agent", own, {"project_id": project, "scopes": ["project:read"]}),
        ("the agent", own, {"target_user_id": sponsor.id, "project_id": project}),
    ):
        answer = caller.http.post("keys", json={"name": label(), **wanted}).status_code
        assert 400 <= answer < 500, f"The ordinary key route served {what}: {answer}"
    count()
    guest = connect({})
    for what, answer in {
        "quick": guest.post("auth/dev-login", params={"username": agent["username"]}),
        "password": guest.post("auth/login", data={"username": agent["username"], "password": agent["name"]}),
    }.items():
        assert 400 <= answer.status_code < 500, f"An agent's {what} sign-in: {answer.status_code}"
        assert "access_token" not in answer.text, "An agent was given a session"
    change(admin, agent, permissions=["run.ingest"])
    streamer = agent_key(agent, project, ["stream:write"], by=sponsor)
    answer = streamer.http.post("stream/ingest", json=event()).status_code
    assert answer == 202, f"An agent that holds run.ingest streams: {answer}"


def test_an_agent_reads_its_project_and_writes_as_a_viewer(admin, lead, new_project, new_person, register, agent_key):
    project, second = new_project(), new_project()
    sponsor = new_person("QA_LEAD", [project, second])
    raw, expected = report(passed=2, failure=1)
    run, far, beyond = (
        sent["run_id"] for sent in stored_all(lead, [send_file(lead, p, raw) for p in (project, second, second)])
    )
    failed = next(
        (row["id"] for row in lead.get(f"runs/{run}/tests").json()["items"] if row["status"] == "FAILED"), None
    )
    assert failed, "The failed test is missing from its run"
    agent = register(sponsor, [project, second], GRANTS)
    everything = ["project:read", "project:write", "stream:write"]
    key = agent_key(agent, project, everything)
    assert summary(key, run) == summary(lead, run), "An agent reads another run"
    assert outcomes(key, run) == expected, "An agent reads other results"
    seen = key.get(f"runs/{run}/tests/{failed}")
    assert seen.status_code == 200, f"An agent reading a failed test: {seen.status_code}"
    assert seen.json()["status"] == "FAILED", "An agent reads another outcome"
    assert runs(key, project) == [run], "An agent lists other runs"
    evidence = f"analyze/{failed}/triage-evidence"
    assert sponsor.get(evidence).status_code == 200, "A QA lead cannot read triage evidence"
    answer = key.get(evidence).status_code
    assert answer == 403, f"An agent reading triage evidence: {answer}"

    held = {row["user_id"] for row in lead.get(f"projects/{project}/members").json()}
    guest = new_person("TESTER")
    for what, answer in {
        "file": send_file(key, project, raw),
        "batch": send_batch(key, project, batch(PASSED=1)[0]),
        "note": key.http.post(f"projects/{project}/timeline-notes", json=note()),
        "suite": key.http.post("suites", json={"project_id": project, "name": label()}),
        "member": key.http.post(f"projects/{project}/members", json={"user_id": guest.id, "role": "VIEWER"}),
    }.items():
        assert answer.status_code == 403, f"An agent sending a {what}: {answer.status_code}"
    assert notes(lead, project) == 0, "A refused agent left a note"
    now = {row["user_id"] for row in lead.get(f"projects/{project}/members").json()}
    assert now == held, "A refused agent changed the members"

    for path, params in (
        ("runs", {"project_id": second}),
        ("runs/" + far, {}),
        (f"runs/{far}/tests", {}),
        (f"projects/{second}/activity", {}),
    ):
        answer = key.get(path, **params).status_code
        assert answer in (403, 404), f"An agent reading another project: {answer}"
    assert compare(key, far, beyond).status_code in (403, 404), "An agent compared foreign runs"
    for what, answer in {
        "file": send_file(key, second, raw),
        "batch": send_batch(key, second, batch(PASSED=1)[0]),
    }.items():
        assert answer.status_code == 403, f"An agent, foreign {what}: {answer.status_code}"
    listing = key.get("runs")
    assert listing.status_code == 200, f"An agent listing runs: {listing.status_code}"
    assert [row["id"] for row in listing.json()["items"]] == [run], "An agent's run list is not its project's"
    assert (runs(lead, project), runs(lead, second)) == ([run], sorted([far, beyond])), "A refused upload stayed"


def test_an_agent_acts_only_while_grant_and_sponsor_allow(admin, lead, new_project, new_person, register, agent_key):
    project, second = new_project(), new_project()
    sponsor = new_person("QA_ENGINEER", [project, second])
    raw, _ = report(passed=1, failure=1)
    left, right, far = (
        sent["run_id"] for sent in stored_all(lead, [send_file(lead, p, raw) for p in (project, project, second)])
    )
    agent = register(sponsor, [project, second], GRANTS)
    everything = ["project:read", "project:write", "stream:write"]
    key, other = agent_key(agent, project, everything), agent_key(agent, second, everything)
    member = f"projects/{project}/members/{sponsor.id}"

    def acts(when, stream, comparison):
        answer = key.http.post("stream/ingest", json=event()).status_code
        assert answer == (202 if stream else 403), f"Streaming {when} answered {answer}"
        if comparison is not None:  # A comparison is slow, so it is asked for only where it tells.
            answer = compare(key, left, right).status_code
            assert answer == (200 if comparison else 403), f"Comparing {when} answered {answer}"
        assert key.get("runs/" + left).status_code == 200, f"Reading {when} is refused"

    acts("with both grants", True, None)
    change(admin, agent, permissions=["analysis.trigger"])
    acts("without run.ingest", False, True)

    def actors():
        rows = lead.get(f"projects/{project}/activity", limit=200).json()["items"]
        return {(row["actor"]["id"], row["actor"]["name"]) for row in rows if row["event_type"] == "analysis.triggered"}

    until(actors)
    assert actors() == {(agent["id"], agent["name"])}, (
        "The activity does not name the agent for the comparison it asked for"
    )

    change(admin, agent, permissions=["run.ingest"])
    acts("without analysis.trigger", True, False)
    change(admin, agent, permissions=[])
    acts("without any grant", False, False)
    change(admin, agent, permissions=list(GRANTS))
    for role in ("VIEWER", "TESTER"):
        lowered = admin.http.patch(member, json={"role": role}).status_code
        assert lowered == 200, f"Changing a member answered {lowered}"
        acts(f"while the sponsor is a {role}", False, False)
    answer = other.http.post("stream/ingest", json=event()).status_code
    assert answer == 202, f"The sponsor still holds the grant in another project: {answer}"
    answer = admin.http.patch(member, json={"role": "QA_ENGINEER"})
    assert answer.status_code == 200, "Restore"
    acts("after the sponsor's role is back", True, None)

    answer = admin.http.delete(member)
    assert answer.status_code == 204, "Removing the sponsor failed"
    for what, answer in {
        "reading": key.get("runs/" + left),
        "listing": key.get("runs", project_id=project),
        "comparing": compare(key, left, right),
        "streaming": key.http.post("stream/ingest", json=event()),
    }.items():
        assert answer.status_code in (401, 403), f"{what} after the sponsor left the project: {answer.status_code}"
    assert other.get("runs/" + far).status_code == 200, "The agent lost its other project"
    change(admin, agent, project_ids=[second])
    assert other.get("runs/" + far).status_code == 200, "An agent lost a project it keeps"

    pair = register(new_person("QA_ENGINEER", [project, second]), [project, second])
    first, last = agent_key(pair, project), agent_key(pair, second)
    assert set(grants(change(admin, pair, project_ids=[second]))) == {second}, "Wrong projects"
    for path in ("runs/" + left, "runs"):
        answer = first.get(path).status_code
        assert answer in (401, 403), f"A key for a project taken from its agent: {answer}"
    assert last.get("runs/" + far).status_code == 200, "A key for a kept project was stopped"


def test_a_revoked_agent_stops_and_leaves_the_record(admin, lead, new_project, new_person, register, agent_key, issue):
    project, second = new_project(), new_project()
    sponsor = new_person("QA_LEAD", [project, second])
    strangers = {
        "another QA lead": new_person("QA_LEAD", [project, second]),
        "an engineer": new_person("QA_ENGINEER", [project]),
    }
    raw, expected = report(passed=1, failure=1)
    run = stored(lead, send_file(lead, project, raw))["run_id"]
    before = summary(lead, run), runs(lead, project)
    agent, byname = (register(sponsor, [project, second], ["run.ingest"]) for _ in range(2))
    spare = register(sponsor, [project])
    keys = [
        agent_key(agent, project),
        agent_key(agent, project, ["project:read", "stream:write"]),
        agent_key(agent, second),
    ]
    named, still = agent_key(byname, project), agent_key(spare, project)
    person = issue(sponsor, project)
    change(admin, agent, permissions=[])
    route = f"agent-principals/{agent['id']}/revoke"
    for who, caller in {**strangers, "the agent": keys[0]}.items():
        answer = caller.http.post(route, json={"reason": "Synthetic"}).status_code
        assert answer == 403, f"{who} revoking an agent: {answer}"
    for reason in ({}, {"reason": ""}):
        answer = admin.http.post(route, json=reason).status_code
        assert answer == 422, f"Revoking an agent without a reason: {answer}"
    row = record(admin, agent)
    assert (row["is_active"], row["active_key_count"]) == (True, 3), "A refused revoke was made"
    assert all(k.get("auth/me").status_code == 200 for k in keys), "A refused revoke stopped a key"
    for caller, target, gone in ((admin, agent, keys), (sponsor, byname, [named])):
        answer = caller.http.post(f"agent-principals/{target['id']}/revoke", json={"reason": "Synthetic"}).status_code
        assert answer == 200, f"Revoking an agent answered {answer}"
        row = record(admin, target)
        assert (row["is_active"], row["active_key_count"]) == (False, 0), (
            "A revoked agent reads as active or keeps a key"
        )
        shown = agents(admin).get(target["id"], {"is_active": False})
        assert shown["is_active"] is False, "The list shows a revoked agent as active"
        for key in gone:
            for path in ("auth/me", "runs/" + run, "projects"):
                seen = key.get(path).status_code
                assert seen == 401, f"A revoked agent's key answered {seen}"
        answer = admin.http.post(
            f"agent-principals/{target['id']}/keys", json={"project_id": project, "scopes": ["project:read"]}
        ).status_code
        assert 400 <= answer < 500, f"A revoked agent was given a key: {answer}"
    assert still.get("runs/" + run).status_code == 200, "Another agent was stopped"
    assert person.get("runs/" + run).status_code == 200, "The sponsor's own key was stopped"
    assert (summary(lead, run), runs(lead, project)) == before, "Revoking changed the runs"
    assert outcomes(lead, run) == expected, "Revoking changed the results"

    rows = lead.get(f"projects/{project}/activity", limit=200).json()["items"]
    boss = admin.get("auth/me").json()["id"]
    steps = {
        row["event_type"]: row["actor"]["id"]
        for row in rows
        if row["entity"] and row["entity"]["id"] == agent["id"] and row["event_type"] != "agent.key_created"
    }
    assert "agent.registered" in steps and "agent.revoked" in steps, "A step is not in the activity"
    assert len(steps) >= 3, "The change of an agent is not in the activity"
    assert set(steps.values()) == {boss}, "The activity names another actor than the administrator"

    out = admin.http.patch(f"users/{sponsor.id}/status", json={"is_active": False}).status_code
    assert out == 200, f"Deactivating the sponsor answered {out}"
    row = record(admin, spare)
    assert (row["is_active"], row["active_key_count"]) == (False, 0), (
        "The agent of a deactivated sponsor is still active"
    )
    for path in ("auth/me", "runs/" + run):
        seen = still.get(path).status_code
        assert seen == 401, f"The key of a deactivated sponsor's agent answered {seen}"


def test_the_switch_and_the_mass_revoke_stop_every_agent(admin, lead, project, new_person, register, agent_key, issue):
    """Turns agent_principals off for the instance and back, then revokes ALL its agents."""
    sponsors = [new_person("QA_ENGINEER", [project]) for _ in range(2)]
    raw, _ = report(passed=1)
    run = stored(lead, send_file(lead, project, raw))["run_id"]
    made = [register(sponsor, [project], ["run.ingest"]) for sponsor in sponsors]
    keys = [agent_key(agent, project) for agent in made]
    keys.append(agent_key(made[0], project, ["project:read", "stream:write"]))
    people = [issue(sponsors[0], project, ["project:read"]), issue(sponsors[1]), sponsors[0], lead]
    flag = "feature-flags/agent_principals"
    was = admin.get(flag).json()["enabled_global"]

    def answers():
        return [caller.get("runs/" + run).status_code for caller in (*keys, *people)]

    def switched(on):
        done = admin.http.patch(flag, json={"enabled_global": on}).status_code
        assert done == 200, f"Changing the switch answered {done}"
        wanted = [200 if on else 401] * len(keys) + [200] * len(people)
        until(lambda: answers() == wanted)
        return answers()

    assert answers() == [200] * 7, "A new credential cannot read the run"
    before = [record(admin, agent) for agent in made]
    try:
        seen = switched(False)
        assert seen[:3] == [401] * 3, "An agent's key works while agents are off"
        assert seen[3:] == [200] * 4, "Turning agents off stopped a person"
        until(lambda: admin.get("agent-principals").status_code == 404)
        for who, caller in {"administrator": admin, "sponsor": sponsors[0]}.items():
            agent = "agent-principals/" + made[0]["id"]
            for answer in (
                caller.get("agent-principals", mine=True),
                caller.get(agent),
                caller.http.post(agent + "/revoke", json={"reason": "Synthetic"}),
                caller.http.post(agent + "/keys", json={"project_id": project, "scopes": ["project:read"]}),
            ):
                assert answer.status_code == 404, (
                    f"An agent route for the {who} while agents are off: {answer.status_code}"
                )
    finally:
        back = admin.http.patch(flag, json={"enabled_global": was}).status_code
    assert back == 200, f"Restoring the switch answered {back}"
    assert switched(True)[:3] == [200] * 3, "An agent's key did not come back with the switch"
    until(lambda: admin.get("agent-principals").status_code == 200)
    for agent, old in zip(made, before, strict=True):
        new = record(admin, agent)
        for field in ("is_active", "projects", "active_key_count", "expires_at", "purpose"):
            assert new[field] == old[field], f"The switch changed the {field} of an agent"

    every = [row for row in agents(admin).values() if row["is_active"]]
    done = admin.http.post("agent-principals/revoke-all", json={"reason": "Synthetic"})
    assert done.status_code == 200, f"Revoking all agents answered {done.status_code}"
    assert answers() == [401] * 3 + [200] * 4, "Revoking all agents stopped too much or too little"
    assert done.json() == {
        "revoked_agents": len(every),
        "revoked_keys": sum(r["active_key_count"] for r in every),
    }, "Revoking all agents reports other numbers than there were"
    assert not [r for r in agents(admin).values() if r["is_active"] or r["active_key_count"]], (
        "An agent is still active after all were revoked"
    )
