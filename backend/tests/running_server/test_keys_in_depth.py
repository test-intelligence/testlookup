"""Every way in which a person, a key or an agent loses or gains a right, and every route on which that must show."""

import uuid

import pytest
from api_client import Api, SetupFailed, expect
from keys_in_depth_support import (
    ENDED,
    FINE,
    REFUSED,
    Place,
    Questions,
    batch_of,
    builds,
    conclude,
    event,
    file_of,
    further_key,
    many,
    post,
    raw_report,
    results_of,
)
from keys_support import instant
from roles_support import mark, soon


@pytest.fixture(scope="module")
def staff(crew):
    """A lead, an engineer and an administrator whom no test leaves changed."""
    return crew.people("QA_LEAD", "QA_ENGINEER", "ADMIN")


@pytest.fixture(scope="module")
def places(crew, staff):
    """Two projects of one lead, both with the engineer."""
    lead, engineer, _ = staff
    first, second = many([lambda: crew.project(lead)] * 2)
    many([lambda project=project: crew.join(project, engineer) for project in (first, second)])
    return many([lambda: Place(crew, lead, first), lambda: Place(crew, lead, second)])


def held_by(crew, who, own, other):
    """All that a person can hold: a sign-in, a key for all projects and a key for each of two."""
    made = many([lambda: crew.key(who), lambda: crew.key(who, own.id), lambda: crew.key(who, other.id)])
    return dict(zip(("sign-in", "personal key", "project key", "far key"), (who, *made), strict=True))


def test_keys_a_lower_role_ends_every_way_of_sending(crew, places):
    """Instance role and project role are lowered in turn, for each credential; reading goes on, and so does another project."""
    here, there = places
    people = crew.people("QA_ENGINEER", "QA_ENGINEER")
    many([lambda who=who, place=place: crew.join(place.id, who) for who in people for place in places])
    held = many([lambda who=who: held_by(crew, who, here, there) for who in people], 2)
    near = [dict(list(one.items())[:3]) for one in held]
    own = here.uploads(*(one["project key"] for one in near))
    asked = Questions()
    for turn, roles in enumerate((("TESTER", "VIEWER"), ("DEVELOPER", "RELEASE_MANAGER"), ("VIEWER", "TESTER"))):
        many([lambda: crew.role(people[0], roles[0]), lambda: crew.role(people[1], roles[1], here.id)])
        for number, level in enumerate(("on the instance", "in the project")):
            who = f"{roles[number]} {level}"
            asked.turn(who, near[number], lambda caller, number=number: here.writes(caller, own[number]), turn, (403,))
            asked.turn(who, near[number], lambda caller, number=number: here.reads(caller, own[number]), turn, (200,))
            request = there.request() if number else batch_of(there.id, results_of())
            asked.add(
                who,
                {
                    "a batch by the key of another project": lambda number=number, request=request: post(
                        held[number]["far key"], request
                    )
                },
                FINE if number else (403,),
            )
        asked.turn(f"{roles[0]} on the instance", near[0], further_key, turn, (403,))
        asked.ask()
    many([lambda: crew.role(people[0], "QA_ENGINEER"), lambda: crew.role(people[1], "QA_ENGINEER", here.id)])
    for number in (0, 1):
        for name, caller in list(near[number].items())[number:]:
            asked.add(
                "QA_ENGINEER again",
                {f"resuming an upload by {name}": here.writes(caller, own[number])["resuming an upload"]},
                FINE,
            )
    request = here.request()
    asked.add("QA_ENGINEER again", {"a batch by a project key": lambda: post(near[0]["project key"], request)}, FINE)
    asked.ask()
    conclude(asked.problems + here.left() + there.left(), "A role below QA engineer")


def test_keys_an_end_reaches_every_credential_and_route(crew, places, staff):
    """Removal, deactivation, erasure and a revoked key: what each ends, what it leaves alone, and what coming back does not bring back."""
    here, there = places
    lead, _, chief = staff
    gone, off, erased = crew.people(*["QA_ENGINEER"] * 3)
    many(
        [lambda who=who, place=place: crew.join(place.id, who) for who in (gone, off, erased) for place in places]
        + [lambda: crew.join(here.id, chief)]
    )
    held = many([lambda who=who: held_by(crew, who, here, there) for who in (gone, off, erased, lead)], 3)
    chiefs = crew.key(chief, here.id)
    agents = many([lambda who=who: crew.agent(who, [here.id, there.id]) for who in (off, erased)])
    for number, who in ((1, off), (2, erased)):
        held[number]["key made by a key"] = crew.key(who, by=held[number]["personal key"])
        held[number]["agent key"] = crew.agent_key(agents[number - 1], here.id)
    own = [*here.uploads(held[0]["sign-in"], held[1]["sign-in"]), None, here.first]
    streams = many([lambda who=who: crew.session(who, here.id) for who in (gone, off)])
    for one, who in zip(held, (gone, off, erased, lead), strict=True):
        one["sign-in"] = Api(crew.open({"Authorization": who.http.headers["Authorization"]}))
    asked, send = Questions(), crew.admin.http

    done = many(
        [
            lambda: send.delete(f"projects/{here.id}/members/{gone.id}"),
            lambda: send.delete(f"projects/{here.id}/members/{chief.id}"),
            lambda: send.patch(f"users/{off.id}/status", json={"is_active": False}),
            lambda: send.post(f"users/{erased.id}/erasure", json={"confirm_username": erased.name}),
            lambda: held[3]["personal key"].http.delete("keys/" + held[3]["project key"].key_id),
        ]
    )
    if any(answer.status_code not in FINE for answer in done):
        raise SetupFailed("somebody could not be removed, switched off or erased, or a key not revoked")
    ended = {
        "removed from the project": {"project key": held[0]["project key"]},
        "deactivated": held[1],
        "erased": held[2],
        "revoked": {"project key": held[3]["project key"]},
    }
    for turn, ((what, callers), upload) in enumerate(zip(ended.items(), own, strict=True)):
        if upload:
            asked.turn(what, callers, lambda caller, upload=upload: here.everything(caller, upload), turn, ENDED)
        asked.add(
            what,
            {
                f"who they are by the {name}": lambda caller=caller: caller.get("auth/me")
                for name, caller in callers.items()
            },
            ENDED,
        )
    still = {name: held[0][name] for name in ("sign-in", "personal key")}
    asked.turn(
        "removed from the project",
        still,
        lambda caller: {**here.writes(caller, own[0]), **here.reads(caller, own[0])},
        0,
        (403, 404),
        (own[0][1]["run_id"],),
    )
    for number, title in ((0, "removed from the project"), (1, "deactivated")):
        asked.add(
            title,
            {"events for the session they had opened": lambda number=number: crew.feed(streams[number], "late")},
            REFUSED,
        )
    asked.add(
        "removed from one project",
        {
            "the runs of the other by the far key": lambda: held[0]["far key"].get("runs/" + there.run),
            "the runs of the other by the personal key": lambda: held[0]["personal key"].get("runs/" + there.run),
        },
        (200,),
    )
    asked.add(
        "an administrator removed from a project",
        {"its runs by the project key": lambda: chiefs.get("runs/" + here.run)},
        (200,),
    )
    asked.add(
        "one key revoked",
        {
            f"who they are by the {name}": lambda caller=caller: caller.get("auth/me")
            for name, caller in held[3].items()
            if name != "project key"
        },
        (200,),
    )
    asked.ask()
    conclude(asked.problems, "What has ended")
    listing = expect(chiefs.get("auth/users"), 200).json()
    shown = {row["id"] for row in listing}
    asked.expect(lead.id in shown, "the people a project key sees: a member is missing")
    for who, title in ((gone, "removed"), (off, "deactivated"), (erased, "erased")):
        asked.expect(who.id not in shown, f"the people a project key sees: somebody {title}")
    many(
        [
            lambda: expect(send.patch(f"users/{off.id}/status", json={"is_active": True}), 200),
            lambda: crew.join(here.id, gone),
        ]
    )
    asked.add(
        "reactivated",
        {
            f"reading by the old {name}": lambda caller=caller: caller.get("runs", project_id=there.id)
            for name, caller in held[1].items()
        },
        ENDED,
    )
    asked.add(
        "reactivated",
        {
            f"a batch by the old {name}": lambda caller=caller: post(caller, batch_of(here.id, results_of()))
            for name, caller in held[1].items()
        },
        ENDED,
    )
    asked.add(
        "back in the project",
        {"reading by the old project key": lambda: held[0]["project key"].get("runs/" + here.run)},
        ENDED,
    )
    asked.add(
        "back in the project",
        {
            f"reading by the {name}": lambda caller=caller: caller.get("runs/" + here.run)
            for name, caller in still.items()
        },
        (200,),
    )
    for number, title in ((0, "back in the project"), (1, "reactivated")):
        asked.add(
            title,
            {"events for the session they had opened before": lambda number=number: crew.feed(streams[number], "late")},
            REFUSED,
        )
    asked.ask()
    conclude(asked.problems + here.left() + there.left(), "What has ended")


def test_keys_an_agent_loses_a_right_in_every_way(crew, places, staff):
    """What stops an agent: its sponsor's role, place or account, its grant, its project, one key, its own end. The other project goes on."""
    here, there = places
    _, steady, chief = staff
    lowered, low_here, removed = crew.people(*["QA_ENGINEER"] * 3)
    sponsors = [lowered, low_here, removed, steady, steady, steady, steady, chief]
    names = (
        "a sponsor lowered on the instance",
        "a sponsor lowered in the project",
        "a sponsor removed",
        "a grant taken away",
        "a project taken away",
        "one key revoked",
        "an agent revoked",
        "a sponsor who stops being administrator",
    )
    many(
        [
            lambda who=who, place=place: crew.join(place.id, who, "QA_ENGINEER")
            for who in sponsors[:3]
            for place in places
        ]
    )
    agents = many(
        [lambda who=who: crew.agent(who, [here.id, there.id], ("run.ingest", "analysis.trigger")) for who in sponsors]
    )
    near = many([lambda one=one: crew.agent_key(one, here.id, ("project:read", "stream:write")) for one in agents])
    far = many([lambda one=one: crew.agent_key(one, there.id, ("project:read", "stream:write")) for one in agents])
    second = crew.agent_key(agents[5], here.id, ("project:read", "stream:write"))
    asked, sent = Questions(), {name: ["open-" + mark(), 0] for name in names}

    def stream(key, run, *events):
        return key.http.post("stream/ingest", json={"run_id": run, "events": list(events)})

    def says(number, wanted, title):
        """The permissions the agent itself is told."""
        told = near[number].get("me/permissions", project_id=here.id)
        if told.status_code == 200:
            now = {"run.ingest", "analysis.trigger"} & set(told.json()["write_permissions"])
            asked.expect(now == wanted, f"{title}: me/permissions names other rights")

    def stopped(number, title, codes, reads=(200,)):
        run, key = sent[names[number]][0], near[number]
        asked.add(
            title,
            {
                "a new run": lambda: stream(key, "new-" + mark(), event()),
                "a run it had open": lambda: stream(key, run, event("late")),
                "ending the run it had open": lambda: stream(key, run, {"event_type": "run_complete"}),
            },
            codes,
        )
        asked.add(
            title,
            {
                "reading a run": lambda: key.get("runs/" + here.run),
                "the run list": lambda: key.get("runs", project_id=here.id),
            },
            reads,
        )

    def goes_on(number, title):
        asked.add(
            title,
            {"a run it had open": lambda: stream(near[number], sent[names[number]][0], event("again " + mark()))},
            FINE,
        )
        sent[names[number]][1] += 1

    def elsewhere(number, title, reads=False):
        asked.add(
            title,
            {
                "its key for the other project": lambda: (
                    far[number].get("runs/" + there.run) if reads else stream(far[number], "far-" + mark(), event())
                )
            },
            FINE,
        )

    for number, name in enumerate(names):
        goes_on(number, "before " + name)
    asked.ask()
    many(
        [
            lambda: crew.role(lowered, "TESTER"),
            lambda: crew.role(low_here, "VIEWER", here.id),
            lambda: expect(crew.admin.http.delete(f"projects/{here.id}/members/{removed.id}"), 204),
            lambda: crew.patch(agents[3], permissions=["analysis.trigger"]),
            lambda: crew.patch(agents[4], project_ids=[there.id]),
            lambda: expect(crew.admin.http.delete("keys/" + near[5].key_id), 204),
            lambda: expect(
                steady.http.post(f"agent-principals/{agents[6]['id']}/revoke", json={"reason": "Synthetic check"}), 200
            ),
        ]
    )
    for number, codes, reads in (
        (0, (403,), (200,)),
        (1, (403,), (200,)),
        (2, REFUSED, REFUSED),
        (3, (403,), (200,)),
        (4, REFUSED, REFUSED),
        (5, ENDED, ENDED),
        (6, ENDED, ENDED),
        (7, REFUSED, REFUSED),
    ):
        stopped(number, names[number], codes, reads)
    for number in (1, 2, 3, 4, 5):
        elsewhere(number, names[number], reads=number == 3)
    asked.add(names[0], {"a new run in the other project": lambda: stream(far[0], "far-" + mark(), event())}, (403,))
    asked.add(names[6], {"its key for the other project": lambda: far[6].get("runs/" + there.run)}, ENDED)
    asked.add(names[5], {"another key of the agent": lambda: second.get("runs/" + here.run)}, (200,))
    asked.add(
        "a revoked agent",
        {
            "being given its projects again": lambda: crew.admin.http.patch(
                f"agent-principals/{agents[6]['id']}", json={"project_ids": [here.id]}
            )
        },
        (200, 404, 409, 422),
    )
    with crew.changed(chief, "QA_ENGINEER"):
        asked.ask()
    conclude(asked.problems, "An agent's rights")
    says(0, set(), names[0])
    says(1, set(), names[1])
    says(3, {"analysis.trigger"}, names[3])
    asked.add(
        "after an attempt to revive a revoked agent", {"reading a run": lambda: near[6].get("runs/" + here.run)}, ENDED
    )
    many(
        [
            lambda: crew.role(lowered, "QA_ENGINEER"),
            lambda: crew.role(low_here, "QA_ENGINEER", here.id),
            lambda: crew.patch(agents[3], permissions=["run.ingest", "analysis.trigger"]),
        ]
    )
    asked.ask()
    for number in (0, 1, 3):
        goes_on(number, "the right given back after " + names[number])
    asked.ask()
    held = {row["run_id"]: row["total"] for row in here.live()}
    for name, (run, wanted) in sent.items():
        asked.expect(held.get(run) == wanted, f"{name}: the open run does not hold exactly the accepted events")
    conclude(asked.problems, "An agent's rights")


def test_keys_sign_out_and_archive_end_what_they_say(crew, places, staff):
    """Signing out everywhere with keys, and an administrator ending sessions, or sessions and keys; and a project put away and back."""
    _, there = places
    with_keys, by_admin, keys_too = people = crew.people(*["QA_ENGINEER"] * 3)
    lead, engineer, _ = staff
    away = crew.project(lead)
    many(
        [lambda who=who, project=project: crew.join(project, who) for who in people for project in (away, there.id)]
        + [lambda: crew.join(away, engineer)]
    )
    bound = many([lambda who=who: crew.key(who, there.id) for who in people])
    archived = many(
        [
            lambda: crew.key(engineer, away),
            lambda: crew.key(lead, away),
            lambda: crew.key(engineer, away, ["project:read"]),
        ]
    )
    loose = many([lambda who=who: crew.key(who) for who in people])
    made = many([lambda key=key: crew.key(None, by=key) for key in loose])
    archived.append(crew.agent_key(crew.agent(engineer, [away, there.id]), away))
    everywhere = crew.key(engineer)
    running = crew.session(engineer, away)
    kept = builds(lead, away)
    asked = Questions()

    first, second = (many([lambda who=who: crew.session_of(who) for who in people]) for _ in range(2))
    own = [row["id"] for row in expect(first[1].get("auth/sessions"), 200).json()]
    asked.add(
        "a personal key",
        {
            "ending a session of its owner": lambda: loose[1].http.delete("auth/sessions/" + own[0]),
            "ending sessions with keys": lambda: loose[1].http.post(
                "auth/logout", params={"all": "true", "revoke_api_keys": "true"}
            ),
            "asking for the owner's erasure": lambda: loose[1].http.post("me/erasure-request"),
        },
        (403,),
    )
    asked.ask()
    asked.add(
        "before",
        {f"session {number}": lambda one=one: one.get("auth/me") for number, one in enumerate(first + second)},
        (200,),
    )
    asked.add(
        "before",
        {f"key {number}": lambda one=one: one.get("runs", project_id=away) for number, one in enumerate(archived)},
        (200,),
    )
    if any(answer.status_code != 200 for answer in asked.ask()):
        raise SetupFailed("a fresh credential does not work")
    answers = many(
        [
            lambda: first[0].http.post("auth/logout", params={"all": "true", "revoke_api_keys": "true"}),
            lambda: crew.admin.http.post(f"users/{by_admin.id}/revoke-sessions"),
            lambda: crew.admin.http.post(f"users/{keys_too.id}/revoke-sessions", json={"include_api_keys": True}),
            lambda: crew.admin.http.delete("projects/" + away),
        ]
    )
    if any(answer.status_code not in FINE for answer in answers):
        raise SetupFailed("a sign-out or an archive was refused")
    titles = (
        "signed out everywhere with keys",
        "sessions ended by an administrator",
        "sessions and keys ended by an administrator",
    )
    for number, title in enumerate(titles):
        gone = number != 1
        asked.add(
            title,
            {
                "one session": lambda number=number: first[number].get("auth/me"),
                "another session": lambda number=number: second[number].get("auth/me"),
            },
            ENDED,
        )
        for place, (name, keys) in enumerate(
            (("a project key", bound), ("a personal key", loose), ("a key made by a key", made))
        ):
            asked.add(
                title,
                {f"{name}, reading": lambda keys=keys, number=number: keys[number].get("runs/" + there.run)},
                ENDED if gone else (200,),
            )
            if gone or place < 2:
                request = batch_of(there.id, results_of()) if gone else there.request()
                asked.add(
                    title,
                    {f"{name}, sending": lambda keys=keys, number=number, request=request: post(keys[number], request)},
                    ENDED if gone else FINE,
                )
    kinds = ("a project key", "the lead's project key", "a read-only project key", "an agent key")
    for name, key in zip(kinds, archived, strict=True):
        asked.add(
            "project archived",
            {
                f"{name}, reading": lambda key=key: key.get("runs", project_id=away),
                f"{name}, sending": lambda key=key: post(key, batch_of(away, results_of())),
                f"{name}, live": lambda key=key: key.http.post(
                    "stream/ingest", json={"run_id": "late", "events": [event()]}
                ),
            },
            ENDED,
        )
    asked.add(
        "project archived",
        {
            "a batch by a personal key": lambda: post(everywhere, batch_of(away, results_of())),
            "a file by a personal key": lambda: post(everywhere, file_of(away, raw_report())),
            "a live session by a member": lambda: engineer.http.post(
                "stream/sessions", json={"project_id": away, "client_name": "forms", "build_number": "late"}
            ),
            "more results for a live session of before": lambda: crew.feed(running, "late"),
        },
        (403, 404, 409),
    )
    asked.ask()
    conclude(asked.problems, "After a sign-out or an archive")
    expect(crew.admin.http.post(f"projects/{away}/restore"), 200)
    for name, key in zip(kinds, archived, strict=True):
        asked.add("project restored", {f"{name}, reading": lambda key=key: key.get("runs", project_id=away)}, ENDED)
    asked.add(
        "project restored",
        {"a member's personal key, reading": lambda: everywhere.get("runs", project_id=away)},
        (200,),
    )
    asked.ask()
    asked.expect(builds(lead, away) == kept, "project restored: a run sent while it was archived is there")
    held = expect(lead.get(f"runs/{running['run_id']}/tests"), 200).json()["items"]
    asked.expect([row["test_name"] for row in held] == ["first"], "project restored: a late live result is there")
    conclude(asked.problems + there.left(), "After a sign-out or an archive")


def test_keys_every_view_of_a_key_agrees(crew, places, staff):
    """The answer that made a key, the lists of its owner, of a project key and of an administrator, the activity, the events and the agent's record."""
    here, _ = places
    owner, other = crew.person(), staff[1]
    crew.join(here.id, owner)
    asked = Questions()
    plain = crew.key(owner)
    named = {"name": "<b>nightly</b> \"é\" & 'x' 🔑", "scopes": ["project:read", "stream:write"], "expires_days": 12}
    keys = {
        "made by its owner": crew.key(owner, by=owner, **named),
        "made by a key": crew.key(owner, by=plain, scopes=["project:read"]),
        "made by an administrator for a project": crew.key(owner, here.id, ["project:write"], expires_days=3),
        "without scopes or an end": plain,
        "for a project, by an administrator": crew.key(owner, here.id),
    }
    foreign = crew.key(other, here.id)
    agent = crew.agent(owner, [here.id])
    agents = [crew.agent_key(agent, here.id), crew.agent_key(agent, here.id, ("project:read",), expires_days=30)]
    issued = {name: key.issued for name, key in keys.items()}
    bound = keys["for a project, by an administrator"]
    facts = ("name", "key_hint", "scopes", "project_id", "is_active", "expires_at", "created_at")

    def rows(reader, **params):
        return {row["id"]: row for row in expect(reader.get("keys", **params), 200).json()}

    asked.expect(issued["made by its owner"]["name"] == named["name"], "the name of a new key was changed")
    for name, one in issued.items():
        asked.expect(
            one["raw_key"].startswith(one["key_hint"].rstrip(".…")) and len(one["key_hint"]) < 13,
            f"{name}: the hint is not a short start of the key",
        )
        asked.expect(one["last_used_at"] is None, f"{name}: a key that was never used has a last use")
    own, admins, seen = many([lambda: rows(owner), lambda: rows(crew.admin, project_id=here.id), lambda: rows(bound)])
    mine = {one["id"] for one in issued.values()}
    ours = {one["id"] for one in issued.values() if one["project_id"]}
    asked.expect(set(own) == mine, "the owner's list does not hold exactly their keys")
    asked.expect(
        ours | {foreign.key_id, *(key.key_id for key in agents)} <= set(admins)
        and all(row["project_id"] == here.id for row in admins.values()),
        "the administrator's list of a project's keys is wrong",
    )
    asked.expect(
        ours <= set(seen) and all(row["project_id"] == here.id for row in seen.values()),
        "the list a project key reads is wrong",
    )
    for view, listed in (("their own list", own), ("the administrator's list", admins), ("a project key's list", seen)):
        for name, one in issued.items():
            for fact in facts:
                if one["id"] in listed and listed[one["id"]].get(fact) != one[fact]:
                    asked.expect(False, f"{name}, {view}: {fact} differs from the answer that made it")
    record = expect(crew.admin.get("agent-principals/" + agent["id"]), 200).json()
    asked.expect(record["active_key_count"] == 2, "an agent's record does not count its two keys")

    begun = {key.key_id: instant(rows(crew.admin, project_id=here.id)[key.key_id]["created_at"]) for key in agents}
    many([lambda key=key: expect(key.get("runs/" + here.run), 200) for key in (keys["made by its owner"], agents[0])])
    used = soon(lambda: rows(owner), lambda now: now[issued["made by its owner"]["id"]]["last_used_at"])
    asked.expect(
        instant(used[issued["made by its owner"]["id"]]["last_used_at"])
        >= instant(issued["made by its owner"]["created_at"]),
        "a key was last used before it was made",
    )
    asked.expect(
        used[issued["made by a key"]["id"]]["last_used_at"] is None,
        "a key reads as used that only its owner's other key was used",
    )
    asked.expect(
        instant(
            expect(crew.admin.get("agent-principals/" + agent["id"]), 200).json()["last_used_at"]
            or "1970-01-01T00:00:00Z"
        )
        >= begun[agents[0].key_id],
        "an agent's record does not show that it was used",
    )

    # Only keys that made no others: revoking a key ends those too.
    ends = {
        "by the owner signed in": (owner, keys["made by its owner"], owner),
        "by another key of the owner": (plain, keys["made by a key"], owner),
        "by a key of the same project": (bound, keys["made by an administrator for a project"], owner),
        "by an administrator": (crew.admin, foreign, other),
    }
    for name, (who, key, _) in ends.items():
        expect(who.http.delete("keys/" + key.key_id), 204)
    expect(crew.admin.http.delete("keys/" + agents[1].key_id), 204)
    left, admins, record = many(
        [
            lambda: rows(owner),
            lambda: rows(crew.admin, project_id=here.id),
            lambda: expect(crew.admin.get("agent-principals/" + agent["id"]), 200).json(),
        ]
    )
    dead = {key.key_id for _, key, _ in ends.values()} | {agents[1].key_id}
    asked.expect(
        not any(row["is_active"] for row in [*left.values(), *admins.values()] if row["id"] in dead),
        "a revoked key is listed as active",
    )
    asked.expect(
        {plain.key_id, bound.key_id} <= set(left) and agents[0].key_id in admins,
        "a key that was not revoked has left a list",
    )
    asked.expect(record["active_key_count"] == 1, "an agent's record counts a revoked key")
    for name, (who, key, whose) in ends.items():
        asked.add("a key revoked " + name, {"reading": lambda key=key: key.get("runs/" + here.run)}, ENDED)
        events = [
            row
            for row in expect(
                crew.admin.get("identity/events", user_id=whose.id, event_type="API_KEY_REVOKED", page_size=200), 200
            ).json()["items"]
            if row["detail"].get("key_id") == key.key_id
        ]
        actor = crew.admin.id if who is crew.admin else owner.id
        asked.expect(
            len(events) == 1 and events[0]["actor_id"] == actor and events[0]["user_id"] == whose.id,
            f"a key revoked {name}: not one event with who did it and whose key it was",
        )
    asked.ask()

    secrets = [key.issued["raw_key"] for key in (*keys.values(), foreign, *agents)]
    views = {
        path: lambda path=path: crew.admin.get(path, page_size=200)
        for path in ("identity/events", "audit-dashboard/events")
    }
    views |= {
        "keys, " + name: lambda who=who, params=params: who.get("keys", **params)
        for name, who, params in (
            ("owner", owner, {}),
            ("administrator", crew.admin, {"project_id": here.id}),
            ("project key", bound, {}),
        )
    }
    views |= {
        "the events of the owner": lambda: crew.admin.get("identity/events", user_id=owner.id, page_size=200),
        "the activity": lambda: here.lead.get(f"projects/{here.id}/activity", limit=200),
        "the audit of the project": lambda: crew.admin.get("audit-dashboard/events", project_id=here.id, page_size=200),
        "the agents": lambda: crew.admin.get("agent-principals", limit=200),
        "an agent": lambda: owner.get("agent-principals/" + agent["id"]),
        "who they are": lambda: plain.get("auth/me"),
        "the members": lambda: here.lead.get(f"projects/{here.id}/members"),
    }
    checked = 0
    for view, answer in zip(views, many(list(views.values())), strict=True):
        checked += answer.status_code == 200
        if any(secret[len(secret) // 2 :] in answer.text or secret[:16] in answer.text for secret in secrets):
            asked.expect(False, f"{view}: shows a key")
    if checked < 10:
        raise SetupFailed("too few views of keys could be read")
    conclude(asked.problems, "Views of keys")


def test_keys_nothing_wider_is_ever_passed_on(crew, places, staff):
    """Each odd way of asking for a key, by each limited key and its descendants; and what keys, leads and engineers may not do to keys."""
    here, there = places
    lead, owner, chief = staff
    days = {"expires_days": 9}
    makers = dict(
        zip(
            ("ending", "scoped, ending", "an administrator's for a project"),
            many(
                [
                    lambda: crew.key(owner, **days),
                    lambda: crew.key(owner, scopes=["project:read", "stream:write"], **days),
                    lambda: crew.key(chief, here.id, ["project:read", "project:write"]),
                ]
            ),
            strict=True,
        )
    )
    for name in ("scoped, ending", "an administrator's for a project"):
        makers["made by one that is " + name] = crew.holder(makers[name].http.post("keys", json={"name": "child"}))
    asks = {
        "nothing named": {},
        "no scopes": {"scopes": []},
        "an empty scope": {"scopes": [""]},
        "null scopes": {"scopes": None},
        "a wider scope": {"scopes": ["project:read", "project:write", "stream:write", "project:admin"]},
        "admin only": {"scopes": ["project:admin"]},
        "a scope in capitals": {"scopes": ["PROJECT:ADMIN"]},
        "every scope by a star": {"scopes": ["*"]},
        "no end": {"expires_days": None},
        "a longer life": {"expires_days": 300},
        "a shorter life": {"expires_days": 2},
        "another project": {"project_id": there.id},
        "another person": {"target_user_id": lead.id},
        "an administrator": {"target_user_id": crew.admin.id},
    }
    asked, made = Questions(), []
    wanted = [(maker, what) for maker in makers for what in asks]
    # All at once: each maker asks for several keys at the same moment.
    answers = many(
        [
            lambda maker=maker, what=what: makers[maker].http.post("keys", json={"name": "asked for", **asks[what]})
            for maker, what in wanted
        ]
    )
    for (maker, what), answer in zip(wanted, answers, strict=True):
        title, by = f"a key that is {maker} asks for {what}", makers[maker].issued
        if answer.status_code not in (201, 403, 404, 422):
            asked.expect(False, f"{title}: {answer.status_code}")
        if answer.status_code != 201:
            continue
        got = answer.json()
        made.append(got["id"])
        asked.expect(
            not by["scopes"] or got["scopes"] and set(got["scopes"]) <= set(by["scopes"]), f"{title}: gets wider scopes"
        )
        asked.expect(
            not by["expires_at"] or got["expires_at"] and instant(got["expires_at"]) <= instant(by["expires_at"]),
            f"{title}: gets a longer life",
        )
        asked.expect(
            got["project_id"] == by["project_id"] if by["project_id"] else got["project_id"] is None,
            f"{title}: gets another project",
        )
        asked.expect(what not in ("another person", "an administrator"), f"{title}: gets a key for somebody else")
    if len(made) < 2 * len(makers):
        raise SetupFailed("too few narrower keys were made")

    conclude(asked.problems, "Keys that make keys")
    before = {who.id: len(expect(who.get("keys"), 200).json()) for who in (owner, lead)}
    full, narrow = crew.key(owner), crew.key(owner, there.id)
    asked.add(
        "a signed-in engineer",
        {
            "a key for a project": lambda: owner.http.post("keys", json={"name": "mine", "project_id": here.id}),
            "a key for somebody else": lambda: owner.http.post(
                "keys", json={"name": "mine", "target_user_id": lead.id}
            ),
        },
        (403,),
    )
    asked.add(
        "a full key of an engineer",
        {
            "a key for a project": lambda: full.http.post("keys", json={"name": "mine", "project_id": here.id}),
            "a key for somebody else": lambda: full.http.post("keys", json={"name": "mine", "target_user_id": lead.id}),
        },
        (403,),
    )
    asked.add(
        "a lead of the project",
        {
            "a key for the project": lambda: lead.http.post("keys", json={"name": "mine", "project_id": here.id}),
            "a key for a member": lambda: lead.http.post("keys", json={"name": "mine", "target_user_id": owner.id}),
            "revoking a member's key": lambda: lead.http.delete("keys/" + narrow.key_id),
        },
        (403, 404),
    )
    bound = makers["an administrator's for a project"]
    asked.add(
        "a project key",
        {
            "revoking a key of another project": lambda: bound.http.delete("keys/" + narrow.key_id),
            "revoking a key without a project": lambda: bound.http.delete("keys/" + full.key_id),
        },
        (403, 404),
    )
    secret, reader = full.issued["raw_key"], crew.key(chief, here.id, ["project:read"])
    asked.add(
        "nobody",
        {
            "revoking a key": lambda: crew.nobody.delete("keys/" + full.key_id),
            "a key in the address": lambda: crew.nobody.get(
                "runs", params={"api_key": secret, "X-API-Key": secret, "token": secret}
            ),
            "a key as a cookie": lambda: crew.nobody.get(
                "runs", headers={"Cookie": f"X-API-Key={secret}; access_token={secret}"}
            ),
            "a key as the token of a session": lambda: crew.feed({**here.session, "session_token": secret}, "late"),
        },
        ENDED,
    )
    member = f"projects/{here.id}/members"
    asked.add(
        "an administrator's key that only reads",
        {
            **here.writes(reader, here.first),
            "a member's role": lambda: reader.http.patch(f"{member}/{owner.id}", json={"role": "VIEWER"}),
            "removing a member": lambda: reader.http.delete(f"{member}/{owner.id}"),
            "adding a member": lambda: reader.http.post(member, json={"user_id": chief.id, "role": "VIEWER"}),
            "an instance role": lambda: reader.http.patch(f"users/{owner.id}/role", json={"role": "VIEWER"}),
            "revoking a key": lambda: reader.http.delete("keys/" + bound.key_id),
            "live events": lambda: reader.http.post("stream/ingest", json={"run_id": "late", "events": [event()]}),
            "archiving the project": lambda: reader.http.delete("projects/" + here.id),
        },
        (403,),
    )
    asked.add(
        "an administrator's key that only reads", {"reading a run": lambda: reader.get("runs/" + here.run)}, (200,)
    )
    asked.add(
        "an engineer", {"revoking a key that never was": lambda: owner.http.delete(f"keys/{uuid.uuid4()}")}, (403, 404)
    )
    for what, body in {
        "an empty name": {"name": ""},
        "a name of 101 characters": {"name": "n" * 101},
        "a life of 0 days": {"expires_days": 0},
        "a life of 366 days": {"expires_days": 366},
        "a life below 0": {"expires_days": -1},
        "an unknown scope": {"scopes": ["project:everything"]},
    }.items():
        asked.add(
            "a signed-in engineer",
            {what: lambda body=body: owner.http.post("keys", json={"name": "limit", **body})},
            (422,),
        )
    asked.ask()
    asked.add(
        "after refused attempts",
        {
            "a key of somebody else": lambda: full.get("auth/me"),
            "a key of another project": lambda: narrow.get("runs/" + there.run),
        },
        (200,),
    )
    longest = expect(owner.http.post("keys", json={"name": "n" * 100, "expires_days": 365}), 201).json()
    asked.ask()
    asked.expect(longest["name"] == "n" * 100, "a name of 100 characters was changed")
    mine = expect(owner.get("keys"), 200).json()
    asked.expect(not {"limit", "mine"} & {row["name"] for row in mine}, "a refused key is in its owner's list")
    asked.expect(
        len(expect(lead.get("keys"), 200).json()) == before[lead.id], "a refused request made a key for the lead"
    )
    conclude(asked.problems + here.left(), "Keys that make keys")


def test_keys_an_agent_is_used_and_changed_only_by_right(crew, places, staff):
    """What an agent with every grant still may not do, how its keys may not be made, and routes for people that must not touch it."""
    here, there = places
    lead, sponsor, _ = staff
    agent = crew.agent(sponsor, [here.id], ("run.ingest", "analysis.trigger"))
    key, spare = many([lambda: crew.agent_key(agent, here.id)] * 2)
    route, person = "agent-principals/" + agent["id"], "users/" + agent["id"]
    before = expect(crew.admin.get(route), 200).json()
    asked, send = Questions(), crew.admin.http
    writes = here.writes(key, here.first)
    asked.add("an agent", writes, (403,))
    asked.add(
        "an agent",
        {
            "a key for itself": lambda: key.http.post("keys", json={"name": "mine"}),
            "a key by its own route": lambda: key.http.post(
                route + "/keys", json={"project_id": here.id, "scopes": ["project:read"]}
            ),
            "changing its grants": lambda: key.http.patch(route, json={"permissions": ["analysis.trigger"]}),
            "registering an agent": lambda: key.http.post(
                "agent-principals",
                json={
                    "name": "forms " + mark(),
                    "purpose": "x",
                    "sponsor_user_id": sponsor.id,
                    "project_ids": [here.id],
                    "permissions": [],
                },
            ),
            "revoking itself": lambda: key.http.post(route + "/revoke", json={"reason": "Synthetic check"}),
            "revoking its other key": lambda: key.http.delete("keys/" + spare.key_id),
            "adding a member": lambda: key.http.post(
                f"projects/{here.id}/members", json={"user_id": agent["id"], "role": "QA_LEAD"}
            ),
        },
        (403,),
    )
    for who, caller in (("its sponsor", sponsor), ("a lead of the project", lead)):
        asked.add(
            who,
            {
                "changing an agent's grants": lambda caller=caller: caller.http.patch(route, json={"permissions": []}),
                "giving it another project": lambda caller=caller: caller.http.patch(
                    route, json={"project_ids": [here.id, there.id]}
                ),
            },
            (403, 404),
        )
    asked.add(
        "a lead of the project",
        {
            "reading the agent": lambda: lead.get(route),
            "every agent": lambda: lead.get("agent-principals"),
            "agents of the sponsor": lambda: lead.get("agent-principals", sponsor_user_id=sponsor.id),
        },
        (403, 404),
    )
    asked.add(
        "a lead of the project",
        {
            "a key for the agent": lambda: lead.http.post(
                route + "/keys", json={"project_id": here.id, "scopes": ["project:read"]}
            ),
            "revoking the agent": lambda: lead.http.post(route + "/revoke", json={"reason": "Synthetic check"}),
            "revoking an agent's key": lambda: lead.http.delete("keys/" + spare.key_id),
        },
        (403, 404),
    )
    for what, body in {
        "null scopes": {"scopes": None},
        "an empty scope": {"scopes": [""]},
        "every scope by a star": {"scopes": ["*"]},
        "project:admin in capitals": {"scopes": ["PROJECT:ADMIN"]},
        "a scope for AI": {"scopes": ["project:admin", "ai"]},
        "no end": {"expires_days": None},
        "an end today": {"expires_days": 0},
        "no project": {"project_id": None},
    }.items():
        asked.add(
            "a key for an agent",
            {
                what: lambda body=body: send.post(
                    route + "/keys", json={"project_id": here.id, "scopes": ["project:read"], **body}
                )
            },
            (400, 403, 404, 409, 422),
        )
    asked.add(
        "a route for people, for an agent",
        {
            "joining a project": lambda: send.post(
                f"projects/{there.id}/members", json={"user_id": agent["id"], "role": "QA_LEAD"}
            ),
            "leaving a project": lambda: send.delete(f"projects/{here.id}/members/{agent['id']}"),
            "another name": lambda: send.patch(person, json={"full_name": "Somebody"}),
            "a role": lambda: send.patch(person + "/role", json={"role": "ADMIN"}),
            "a password": lambda: send.post(person + "/password-reset-link"),
        },
        (400, 403, 404, 409, 422),
    )
    asked.ask()
    conclude(asked.problems, "An agent beyond its rights")
    mine = expect(lead.get("agent-principals", mine="true"), 200).json()
    asked.expect(
        agent["id"] not in {row["id"] for row in mine},
        "a lead of the project lists an agent of somebody else as theirs",
    )
    with crew.changed(sponsor, "QA_LEAD", there.id):
        beyond = send.post(
            "agent-principals",
            json={
                "name": "forms " + mark(),
                "purpose": "x",
                "sponsor_user_id": sponsor.id,
                "project_ids": [there.id],
                "permissions": ["quarantine.propose"],
            },
        ).status_code
    asked.expect(
        400 <= beyond < 500,
        f"an agent with a lead's permission, for a sponsor who is lead in the project only: {beyond}",
    )
    after = expect(crew.admin.get(route), 200).json()
    for fact in ("name", "is_active", "projects", "active_key_count", "sponsor_user_id", "expires_at"):
        asked.expect(after[fact] == before[fact], f"after refused attempts: another {fact} in the agent's record")
    renamed = crew.patch(agent, purpose="Another purpose")
    asked.expect(
        renamed["projects"] == before["projects"] and renamed["expires_at"] == before["expires_at"],
        "a change of the purpose alone changed an agent's grants or end",
    )
    asked.add("the agent after all that", {"reading": lambda: spare.get("runs/" + here.run)}, (200,))
    asked.ask()
    conclude(asked.problems + here.left() + there.left(), "An agent beyond its rights")
