"""What a person's API key is, may do and may pass on, and what ends it."""

from datetime import datetime, timedelta

from keys_support import (
    JOBS,
    RANKS,
    WINDOW,
    acts_as,
    event,
    instant,
    label,
    listed,
    note,
    notes,
    sign_in,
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


def works(caller):
    return caller.get("auth/me").status_code == 200


def test_a_new_key_is_its_owner_and_shows_its_secret_once(admin, project, new_person, as_key):
    keys = []
    for role in ("QA_ENGINEER", "QA_LEAD", "ADMIN"):
        owner = new_person(role, [project])
        for body in (
            {"name": "ci"},
            {"name": "Schlüssel 測試 " + "x" * 87, "scopes": ["project:read"], "expires_days": 1},
            {"name": "ci", "scopes": ["stream:write", "project:read"], "expires_days": 365},
        ):
            asked = datetime.now().astimezone()
            answer = owner.http.post("keys", json=body)
            assert answer.status_code == 201, f"A {role} creating a key: {answer.status_code}"
            key = as_key(answer)
            made = key.issued
            assert made["name"] == body["name"], "A key has another name than asked for"
            assert sorted(made["scopes"]) == sorted(body.get("scopes", [])), "A key has other scopes than asked for"
            if "expires_days" in body:
                gap = instant(made["expires_at"]) - asked - timedelta(days=body["expires_days"])
                assert abs(gap) < timedelta(minutes=5), "A key expires on another day than asked"
            else:
                assert made["expires_at"] is None, "A key without an expiry was given one"
            row = listed(owner).get(key.key_id)
            assert row, "A new key is missing from its owner's list"
            assert row["last_used_at"] is None, "An unused key reads as used"
            assert acts_as(key) == (owner.id, role), "A key does not act as its owner"
            row = listed(owner).get(key.key_id)
            assert row, "A used key is missing from its owner's list"
            assert row["last_used_at"], "A used key reads as unused"
            for field in ("name", "scopes", "expires_at", "project_id", "is_active"):
                assert row[field] == made[field], f"The list shows another {field} for a key"
            keys.append((owner, key))
        for days in (0, 366, -1):
            answer = owner.http.post("keys", json={"name": "ci", "expires_days": days})
            assert answer.status_code == 422, f"An expiry of {days} days: {answer.status_code}"
    assert len({key.issued["raw_key"] for _, key in keys}) == len(keys), "Two keys are the same"
    for owner, key in keys:
        secret = key.issued["raw_key"]
        for reader in (owner, key, admin):
            answer = reader.get("keys")
            assert answer.status_code in (200, 403), f"The key list answered {answer.status_code}"
            assert secret not in answer.text and secret[-16:] not in answer.text, "A key's secret can be read again"


def test_only_an_intact_key_in_its_own_header_is_admitted(connect, lead, project, new_person, issue):
    key = issue(new_person("QA_ENGINEER", [project]), project)
    secret = key.issued["raw_key"]

    def swap(place):
        other = "A" if secret[place] != "A" else "B"
        return secret[:place] + other + secret[place + 1 :]

    raw, _ = report(passed=1)
    results, _ = batch(PASSED=1)
    assert key.runs(project) == [], "An intact key cannot read its project"
    credentials = {
        "no credential": {},
        "an unknown key": {"X-API-Key": "qai_" + "Zz9-" * 10 + "abc"},
        "a key with its first secret letter changed": {"X-API-Key": swap(4)},
        "a key with a middle letter changed": {"X-API-Key": swap(len(secret) // 2)},
        "a key with its last letter changed": {"X-API-Key": swap(len(secret) - 1)},
        "a key in other letter case": {"X-API-Key": secret[:4] + secret[4:].swapcase()},
        "a shortened key": {"X-API-Key": secret[:-1]},
        "a lengthened key": {"X-API-Key": secret + "A"},
        "the shown hint": {"X-API-Key": key.issued["key_hint"]},
        "the key's ID": {"X-API-Key": key.key_id},
        "a key as bearer": {"Authorization": "Bearer " + secret},
        "a key without its header's scheme": {"Authorization": secret},
    }
    for what, headers in credentials.items():
        http = connect(headers)
        stranger = type(lead)(http)
        for where, answer in {
            "auth/me": stranger.get("auth/me"),
            "runs": stranger.get("runs", project_id=project),
            "keys": stranger.get("keys"),
            "a file": send_file(stranger, project, raw),
            "a batch": send_batch(stranger, project, results),
        }.items():
            assert answer.status_code == 401, f"{what} for {where}: {answer.status_code}"
    assert runs(lead, project) == [], "A refused upload left a run"


def test_only_engineers_and_above_create_keys_of_their_own(project, new_person, someone, as_key):
    target, known = new_person("QA_ENGINEER", [project]), set()
    for role in (*RANKS, *JOBS):
        allowed = role in ("QA_ENGINEER", "QA_LEAD", "ADMIN")
        who = (new_person if allowed else someone)(role, [project])
        for what, body, open_to in (
            ("own", {}, allowed),
            ("bound", {"project_id": project}, role == "ADMIN"),
            ("foreign", {"target_user_id": target.id}, role == "ADMIN"),
            ("bound foreign", {"target_user_id": target.id, "project_id": project}, role == "ADMIN"),
        ):
            answer = who.http.post("keys", json={"name": label(), **body})
            if not open_to:
                assert answer.status_code == 403, f"{role}, {what} key: {answer.status_code}"
                continue
            assert answer.status_code == 201, f"{role}, {what} key: {answer.status_code}"
            key = as_key(answer)
            owner = target if "target_user_id" in body else who
            assert acts_as(key)[0] == owner.id, f"A {what} key has another owner"
            assert key.issued["project_id"] == body.get("project_id"), f"A {what} key is unbound"
            if owner is target:
                known.add(key.key_id)
            else:
                assert key.key_id in listed(owner), f"A {what} key is missing from the owner's list"
        assert set(listed(target)) == known, f"The keys that a {role} asked for are wrong"


def test_a_bound_key_sees_and_changes_only_its_project(admin, lead, new_project, new_person, issue):
    own, other, closed = (new_project() for _ in range(3))
    owner, colleague = new_person("QA_ENGINEER", [own, other]), new_person("TESTER", [own])
    elsewhere = new_person("TESTER", [other])
    raw, expected = report(passed=1, failure=1)
    results, _ = batch(PASSED=1)
    made = {
        p: sent["run_id"]
        for p, sent in zip(
            (own, other, closed), stored_all(lead, [send_file(lead, p, raw) for p in (own, other, closed)]), strict=True
        )
    }
    test = lead.get(f"runs/{made[other]}/tests").json()["items"][0]["id"]
    keys = {
        "full": issue(owner, own),
        "read": issue(owner, own, ["project:read"]),
        "all scopes": issue(owner, own, ["project:read", "project:write", "stream:write"]),
    }
    loose = issue(owner)
    for name, key in keys.items():
        assert outcomes(key, made[own]) == expected, f"A {name} key cannot read its project"
        for path, params in (
            (f"runs/{made[other]}", {}),
            (f"runs/{made[other]}/tests", {}),
            (f"runs/{made[other]}/tests/{test}", {}),
            ("runs", {"project_id": other}),
            (f"projects/{other}", {}),
            (f"projects/{other}/activity", {}),
            (f"projects/{other}/members", {}),
            (f"projects/{other}/timeline-notes", WINDOW),
        ):
            answer = key.get(path, **params).status_code
            place = path.replace(made[other], "ID").replace(other, "ID").replace(test, "ID")
            assert answer in (403, 404), f"A {name} key, {place} of another project: {answer}"
        for what, answer in {
            "file": send_file(key, other, raw),
            "batch": send_batch(key, other, results),
            "note": key.http.post(f"projects/{other}/timeline-notes", json=note()),
        }.items():
            assert answer.status_code == 403, f"A {name} key sent a {what}: {answer.status_code}"
        answers = {path: key.get(path) for path in ("runs", "projects", "auth/users")}
        for path, answer in answers.items():
            assert answer.status_code == 200, f"A {name} key, {path}: {answer.status_code}"
        rows = answers["runs"].json()["items"]
        assert [row["id"] for row in rows] == [made[own]], f"A {name} key lists foreign runs"
        seen = [row["id"] for row in answers["projects"].json()]
        assert seen == [own], f"A {name} key lists other projects than its own"
        people = {row["id"] for row in answers["auth/users"].json()}
        assert {owner.id, colleague.id} <= people, f"A {name} key misses a member"
        assert elsewhere.id not in people, f"A {name} key lists a person of another project"
        assert not {k for k, row in listed(key).items() if row["project_id"] != own}, (
            f"A {name} key lists keys of another project"
        )
        answer = key.get("keys", project_id=other).status_code
        assert answer == 403, f"A {name} key asked for another project's keys: {answer}"
    assert {row["id"] for row in loose.get("projects").json()} == {own, other}, (
        "An unbound key does not list its owner's projects"
    )
    for what, answer in {
        "run list": loose.get("runs", project_id=closed),
        "file": send_file(loose, closed, raw),
        "batch": send_batch(loose, closed, results),
    }.items():
        assert answer.status_code == 403, f"A non-member's key, {what}: {answer.status_code}"
    for project in (other, closed):
        assert runs(lead, project) == [made[project]], "A refused key changed the run list"
        assert notes(lead, project) == 0, "A refused key left a note"


def test_a_key_does_only_what_its_scopes_allow(admin, lead, project, new_person, issue):
    owner, member = new_person("QA_LEAD", [project]), new_person("TESTER", [project])
    raw, _ = report(passed=2, failure=1)
    run = stored(lead, send_file(lead, project, raw))["run_id"]
    made, noted = 1, 0

    for scopes in (["project:read"], ["project:write"], []):
        key = issue(owner, project, scopes)
        reads = not scopes or scopes == ["project:read"]
        writes = not scopes or scopes == ["project:write"]
        name = "+".join(scopes) or "unscoped"
        if reads:
            assert summary(key, run) == summary(lead, run), f"A {name} key reads another run"
        answers = {
            "file": (send_file(key, project, raw), 202),
            "batch": (send_batch(key, project, batch(PASSED=1)[0], build_number=label()), 202),
            "note": (key.http.post(f"projects/{project}/timeline-notes", json=note()), 201),
        }
        for what, (answer, good) in answers.items():
            wanted = good if writes else 403
            assert answer.status_code == wanted, f"A {name} key, {what}: {answer.status_code}"
        if writes:
            for what in ("file", "batch"):
                stored(lead, answers[what][0])
            made, noted = made + 2, noted + 1
        assert len(runs(lead, project)) == made, f"A {name} key left another number of runs"
        assert notes(lead, project) == noted, f"A {name} key left another number of notes"
        answer = key.http.post("stream/ingest", json=event()).status_code
        wanted = 403 if scopes else 202
        assert answer == wanted, f"A {name} key, live events: {answer}"
    streamer = issue(owner, project, ["stream:write"])
    answer = streamer.http.post("stream/ingest", json=event()).status_code
    assert answer == 202, f"A key for live events was refused them: {answer}"
    answer = streamer.http.post(f"projects/{project}/timeline-notes", json=note()).status_code
    assert answer == 403, f"A key for live events only, note: {answer}"
    boss = new_person("ADMIN")
    for scopes in (["project:write"], ["project:read", "project:write", "stream:write"]):
        key = issue(boss, project, scopes)
        for what, path in (("a run", "runs/" + run), ("a member", f"projects/{project}/members/{member.id}")):
            answer = key.http.delete(path).status_code
            assert answer == 403, f"A key without project:admin deleting {what}: {answer}"
    assert summary(lead, run)["total_tests"] == 3, "A refused deletion changed the run"
    members = {row["user_id"] for row in lead.get(f"projects/{project}/members").json()}
    assert member.id in members, "A refused removal took the member away"


def test_a_key_passes_on_no_more_than_it_holds(new_project, new_person, issue, as_key):
    """An administrator owns the bound key, for only they may bind keys at all."""
    own, other = new_project(), new_project()
    boss, engineer = new_person("ADMIN"), new_person("QA_ENGINEER", [own, other])
    held = ["project:read", "stream:write"]
    bound = issue(boss, own, held, expires_days=5)
    loose = issue(engineer, None, held, expires_days=5)
    never = issue(boss, own, ["project:write"])
    for name, key, owner, home in (("bound", bound, boss, {"project_id": own}), ("unbound", loose, engineer, {})):
        before = set(listed(owner)), set(listed(engineer))
        refusals = {
            "a further scope": {**home, "scopes": ["project:write"]},
            "one scope too many": {**home, "scopes": [*held, "project:write"]},
            "project:admin": {**home, "scopes": ["project:admin"]},
            "full access": {**home, "scopes": []},
            "a later end": {**home, "expires_days": 6},
            "a much later end": {**home, "scopes": held, "expires_days": 365},
        }
        if home:
            refusals["another project"] = {"project_id": other, "scopes": ["project:read"]}
            refusals["another owner"] = {**home, "target_user_id": engineer.id}
        for what, body in refusals.items():
            answer = key.http.post("keys", json={"name": label(), **body}).status_code
            assert answer == 403, f"A {name} key asked for {what}: {answer}"
        assert (set(listed(owner)), set(listed(engineer))) == before, (
            f"A request that a {name} key was refused left a key"
        )
        for what, body, scopes, days in (
            ("a name only", {}, held, None),
            ("fewer scopes", {**home, "scopes": ["project:read"]}, ["project:read"], None),
            ("an earlier end", {**home, "expires_days": 2}, held, 2),
        ):
            child = as_key(key.http.post("keys", json={"name": label(), **body}))
            made = child.issued
            assert sorted(made["scopes"]) == sorted(scopes), f"With {what}: other scopes"
            assert made["project_id"] == home.get("project_id"), f"With {what}: other project"
            assert acts_as(child)[0] == owner.id, f"With {what}: other owner"
            assert made["expires_at"], f"With {what}: a key that never ends"
            end, limit = instant(made["expires_at"]), instant(key.issued["expires_at"])
            assert end <= limit, f"With {what}: the new key outlives its maker"
            if days is None:
                assert limit - end < timedelta(seconds=5), f"With {what}: another end"
            else:
                assert limit - end > timedelta(days=2.9), f"With {what}: a later end than asked"
    child = as_key(never.http.post("keys", json={"name": label()}))
    assert child.issued["project_id"] == own, "A key made by a bound key is not bound"
    assert child.issued["scopes"] == ["project:write"], "A key made by a key has other scopes"


def test_each_sees_and_revokes_only_their_own_keys(admin, lead, new_project, new_person, issue, as_key):
    project, second = new_project(), new_project()
    owner, colleague = (new_person("QA_ENGINEER", [project]) for _ in range(2))
    chief = new_person("QA_LEAD", [project])
    raw, _ = report(passed=1)
    mine = [as_key(owner.http.post("keys", json={"name": label()})) for _ in range(3)]
    bound = issue(owner, project)
    theirs = [as_key(colleague.http.post("keys", json={"name": label()})), issue(colleague, project, ["project:read"])]
    elsewhere = issue(colleague, second)
    owned = {key.key_id for key in (*mine, bound)}
    others = {key.key_id for key in (*theirs, elsewhere)}
    assert set(listed(owner)) == owned, "A person's key list is not their own keys"
    assert set(listed(colleague)) == others, "A person's key list is not their own keys"
    assert set(listed(chief)) == set(), "A QA lead is shown other people's keys"
    asked = owner.get("keys", project_id=project)
    assert not others & {row["id"] for row in (asked.json() if asked.is_success else [])}, (
        "Naming a project shows a colleague's keys"
    )
    assert {bound.key_id, theirs[1].key_id} <= set(listed(admin, project_id=project)), (
        "An administrator misses a key bound to a project"
    )
    assert elsewhere.key_id not in listed(admin, project_id=project), "An administrator is shown another project's key"
    assert set(listed(bound)) == {bound.key_id}, "A bound key sees more than its project's keys"
    for who, caller in {"colleague": colleague, "QA lead": chief, "their key": theirs[0]}.items():
        for key in (mine[0], bound):
            answer = caller.http.delete("keys/" + key.key_id).status_code
            assert answer == 403, f"A {who} revoking another person's key: {answer}"
            assert works(key), f"A {who} stopped another person's key"
    answer = bound.http.delete("keys/" + mine[0].key_id).status_code
    assert answer == 403, f"A bound key revoking an unbound one: {answer}"
    assert works(mine[0]), "A bound key stopped an unbound one"

    for by, caller, key in (
        ("owner", owner, mine[0]),
        ("administrator", admin, mine[1]),
        ("administrator", admin, bound),
    ):
        answer = caller.http.delete("keys/" + key.key_id)
        assert answer.status_code == 204, f"The {by} may revoke"
        for what, answer in {
            "auth/me": key.get("auth/me"),
            "runs": key.get("runs"),
            "a run list": key.get("runs", project_id=project),
            "a file": send_file(key, project, raw),
            "keys": key.get("keys"),
            "live events": key.http.post("stream/ingest", json=event()),
        }.items():
            assert answer.status_code == 401, f"A revoked key, {what}: {answer.status_code}"
        assert key.key_id not in listed(owner), "A revoked key is still listed"
        assert works(mine[2]) and works(owner), "Revoking a key stopped another credential"
    assert key.key_id not in listed(admin, project_id=project), "A revoked key is still listed"
    assert all(map(works, theirs)), "Revoking a key stopped a colleague's"
    assert runs(lead, project) == [], "A revoked key left a run"
    events = admin.get("identity/events", event_type="API_KEY_REVOKED", user_id=owner.id)
    assert events.status_code == 200, f"The identity events answered {events.status_code}"
    told = {row["detail"].get("key_id"): row for row in events.json()["items"]}
    boss = admin.get("auth/me").json()["id"]
    for key, by in ((mine[0], owner.id), (mine[1], boss), (bound, boss)):
        assert key.key_id in told, "A revocation is missing from the identity events"
        assert told[key.key_id]["actor_id"] == by, "A revocation names another actor"
        assert told[key.key_id]["user_id"] == owner.id, "A revocation names another owner"


def test_a_key_ends_with_its_owners_place_in_the_project(admin, lead, new_project, new_person, issue):
    project, second = new_project(), new_project()
    owner, stays = (new_person("QA_ENGINEER", [project, second]) for _ in range(2))
    raw, expected = report(passed=1, failure=1)
    run = stored(lead, send_file(lead, project, raw))["run_id"]
    bound, loose, far = issue(owner, project), issue(owner), issue(owner, second)
    other = issue(stays, project)
    for key in (bound, loose, other):
        assert outcomes(key, run) == expected, "A key cannot read its project"

    for role in ("VIEWER", "TESTER"):
        changed = admin.http.patch(f"users/{owner.id}/role", json={"role": role})
        assert changed.status_code == 200, f"Changing a role answered {changed.status_code}"
        for key in (bound, loose, far):
            place = second if key is far else project
            for what, answer in {
                "file": send_file(key, place, raw),
                "batch": send_batch(key, place, batch(PASSED=1)[0]),
            }.items():
                assert answer.status_code == 403, f"A {role}'s key, {what}: {answer.status_code}"
    answer = admin.http.patch(f"users/{owner.id}/role", json={"role": "QA_ENGINEER"})
    assert answer.status_code == 200, "Restore"
    assert (runs(lead, project), runs(lead, second)) == ([run], []), "A lowered owner left a run"

    gone = admin.http.delete(f"projects/{project}/members/{owner.id}").status_code
    assert gone == 204, f"Removing a member answered {gone}"
    for path in ("auth/me", "runs", "runs/" + run):
        answer = bound.get(path).status_code
        assert answer == 401, f"A key bound to a project its owner left: {answer}"
    assert bound.key_id not in listed(owner), "The key of a removed member is still listed"
    assert loose.get("runs/" + run).status_code in (403, 404), "A removed member's key reads"
    assert loose.get("runs", project_id=project).status_code == 403, "A removed member's key lists"
    assert send_file(loose, project, raw).status_code == 403, "A removed member's key uploads"
    assert loose.get("runs", project_id=second).status_code == 200, "Another project was lost"
    assert works(far), "A key bound to another project was stopped"
    assert outcomes(other, run) == expected, "Another member's key was stopped"

    answer = lead.http.delete("projects/" + project)
    assert answer.status_code == 204, "Archiving failed"
    try:
        for path in ("auth/me", "runs", "runs/" + run):
            answer = other.get(path).status_code
            assert answer == 401, f"A key of an archived project answered {answer}"
        assert send_file(other, project, raw).status_code == 401, "An archived project takes files"
    finally:
        restored = admin.http.post(f"projects/{project}/restore").status_code
    assert restored == 200, f"Restoring a project answered {restored}"
    assert outcomes(stays, run) == expected, "A restored project lost its run"
    for key in (other, bound):
        assert key.get("runs").status_code == 401, "Restoring a project brought a key back"
    assert works(far) and works(issue(stays, project)), "A working key was stopped"


def test_a_deactivated_account_gets_nothing_old_back(admin, lead, project, new_person, issue):
    owner, colleague = (new_person("QA_ENGINEER", [project]) for _ in range(2))
    raw, _ = report(passed=1)
    old = {
        "unbound key": issue(owner),
        "bound key": issue(owner, project),
        "scoped key": issue(owner, project, ["project:read", "project:write"]),
    }
    assert works(owner) and all(map(works, old.values())), "A new credential does not work"
    for active in (False, True):
        answer = admin.http.patch(f"users/{owner.id}/status", json={"is_active": active})
        assert answer.status_code == 200, f"Changing an account answered {answer.status_code}"
        when = "after reactivation" if active else "of a deactivated account"
        for what, caller in {"session": owner, **old}.items():
            for path in ("auth/me", "projects", "runs"):
                seen = caller.get(path).status_code
                assert seen == 401, f"A {what} {when} answered {seen}"
            sent = send_file(caller, project, raw).status_code
            assert sent == 401, f"A {what} {when} uploading: {sent}"
        assert works(colleague) and works(admin), "Another person's session was ended"
    assert runs(lead, project) == [], "An ended credential left a run"
    sign_in(owner)
    assert works(owner), "A reactivated account cannot sign in"
    assert listed(owner) == {}, "A reactivated account lists its old keys"
    assert works(issue(owner, project)), "A reactivated account cannot have a new key"


def test_a_key_cannot_do_what_needs_a_signed_in_person(admin, project, new_person, issue):
    boss, owner = new_person("ADMIN"), new_person("QA_ENGINEER", [project])
    robot, key = issue(boss), issue(owner)
    limited = issue(boss, project, ["project:read", "project:write", "project:admin"])
    holds = f"projects/{project}/retention-holds"
    wanted = {"entity_type": "project", "reason": "Synthetic check"}
    placed = boss.http.post(holds, json=wanted)
    assert placed.status_code == 201, f"An administrator placing a hold: {placed.status_code}"
    release = f"{holds}/{placed.json()['id']}/release"
    try:
        for caller in (robot, limited):
            for what, path in (("placing", holds), ("releasing", release)):
                answer = caller.http.post(path, json=wanted).status_code
                assert answer == 403, f"A key {what} a hold answered {answer}"
            rows = caller.get(holds)
            assert rows.status_code == 200, f"A key listing holds answered {rows.status_code}"
            assert [(r["id"], r["state"]) for r in rows.json()["items"]] == [(placed.json()["id"], "live")], (
                "A refused key changed the holds"
            )
    finally:
        done = boss.http.post(release, json=wanted).status_code
    assert done == 200, f"An administrator releasing a hold answered {done}"
    for caller in (key, robot):
        with caller.http.stream("GET", f"projects/{project}/activity/stream") as live:
            assert live.status_code == 403, f"A key on the live activity: {live.status_code}"
        rows = caller.get(f"projects/{project}/activity")
        assert rows.status_code == 200 and rows.json()["items"], "A key cannot read the activity"
        for what, answer in {
            "signing out": caller.http.post("auth/logout"),
            "signing out everywhere": caller.http.post("auth/logout", params={"all": True, "revoke_api_keys": True}),
            "changing the password": caller.http.post(
                "auth/change-password", json={"current_password": owner.secret, "new_password": owner.secret + "x"}
            ),
        }.items():
            assert answer.status_code == 403, f"A key {what} answered {answer.status_code}"
        assert works(caller) and works(owner) and works(boss), "A refused key ended a sign-in"

    bound = issue(owner, project)
    for params, alive in (({}, True), ({"all": True}, True), ({"all": True, "revoke_api_keys": True}, False)):
        answer = owner.http.post("auth/logout", params=params).status_code
        assert answer == 204, f"Signing out answered {answer}"
        assert owner.get("auth/me").status_code == 401, "A signed-out session still works"
        for one in (key, bound):
            assert works(one) == alive, "Signing out left the keys in the wrong state"
        # A new session must begin after the cut-off, which counts whole seconds.
        until(lambda: sign_in(owner) or works(owner))
        assert works(owner), "A person cannot sign in again"
    assert works(robot), "Signing out ended another person's key"
