"""Reads the whole API as people and keys with no right to a project, and tells what shows of it."""

import re
import uuid
import zlib
from typing import NamedTuple

from api_client import SERVER
from api_routes import ROUTES
from sweep_access_support import (
    FINE,
    FIXED,
    IN_PATH,
    IN_QUERY,
    UUID,
    many,
    names_in_query,
    path_for,
    sent,
    value_of,
)

REFUSED = (401, 403, 404)
#: Who holds the link reads the report. That is what a share link is for.
BY_LINK = ("/api/v1/shared/reports/{token}", "/api/v1/shared/reports/{token}/pdf")
#: It has rules and a test of its own, in test_roles_reading.py.
OWN_TEST = ("/api/v1/audit-dashboard/events",)
READS = [route for route in ROUTES if route["method"] == "GET" and route["path"] not in (*BY_LINK, *OWN_TEST)]
WHEN = re.compile(r"\d{4}-\d\d-\d\d(T[\d:.]+(Z|[+-]\d\d:\d\d)?)?")


#: What a route needs beside a project to give an answer: a fixed value, or "@" and the name of an object.
HELP = {
    "/api/v1/analytics/chart-data": {"group_by": "suite"},
    "/api/v1/analytics/heatmap": {"kind": "suite_day"},
    "/api/v1/analytics/chart-data/rows": {"group_by": "suite", "bucket_suite": "@suite_name"},
    "/api/v1/analytics/execution/suite-history": {"suite_name": "@suite_name"},
    "/api/v1/analytics/kind-evidence": {"test_case_id": "@test"},
    "/api/v1/test-management/cases/evidence-gaps": {"kind": "no_owner"},
    "/api/v1/runs/{run_id}/ai-history/diff": {"from": "@version"},
    "/api/v1/projects/{project_id}/defects/jira/preview": {"cluster_id": "@cluster"},
}


class Asked(NamedTuple):
    route: dict
    who: str
    form: str
    call: dict
    spare: bool = False


class Got(NamedTuple):
    asked: Asked
    status: int
    text: str


def name_of(route):
    return f"{route['method']} {route['path'].removeprefix('/api/v1/')}"


def sources_of(route):
    """The objects in the path that belong to a project; people and fixed names do not."""
    found = [
        next((source for wanted, part, source in IN_PATH if wanted == name and part in route["path"]), None)
        for name in re.findall(r"\{(\w+)\}", route["path"])
    ]
    return [
        source
        for source in found
        if source and source not in FIXED and source not in ("lead", "sign_in", "person_export")
    ]


def query_for(route, filled, project, all_filters=True):
    """Query parameters: the project, and what names something of the filled project."""
    query = {}
    for name, required in names_in_query(route).items():
        value = (
            project
            if name == "project_id"
            else value_of(filled, IN_QUERY[name])
            if name in IN_QUERY and (all_filters or required)
            else None
        )
        if value is not None:
            query[name] = value
    for name, value in HELP.get(route["path"], {}).items():
        query[name] = value_of(filled, value[1:]) if value[0] == "@" else value
    return query


def questions(route, world):
    """Who asks for a route, and how. Project A's IDs are in every path."""
    a, b = world.a.o["project"], world.b.o["project"]
    path = path_for(route, world.a)
    listing = "project_id" in names_in_query(route)
    needed = names_in_query(route).get("project_id")

    def ask(who, form, project, all_filters=True, spare=False):
        return Asked(
            route,
            who,
            form,
            {"method": "GET", "url": path, "params": query_for(route, world.a, project, all_filters)},
            spare,
        )

    member = "member of B " + world.role_for(route)
    if sources_of(route):
        turn = zlib.crc32(route["path"].encode()) % 2
        yield ask("outsider", "A", a, spare=turn == 1)
        yield ask(member, "A", a, spare=turn == 0)
        yield ask("key of B", "A", a)
        yield ask("agent key of B", "A", a, spare=True)
        if listing:
            yield from (ask(who, "B with an object of A", b) for who in (member, "key of B"))
    elif listing:
        yield from (
            ask(who, "A", a, spare=who.startswith("agent")) for who in ("outsider", "key of B", "agent key of B")
        )
        yield ask(member, "B", b, False)
        if {"release_id", "run_id", "test_run_id"} & set(names_in_query(route)):
            yield ask("agent key of B", "B with an object of A", b)
        if not needed:
            yield from (ask(who, "no project", None, False) for who in (member, "key of B"))
    else:
        yield from (ask(who, "no project", None) for who in ("outsider", "key of B"))


def streams(route):
    return route["path"].endswith("/stream") or "/sse/" in route["path"]


def got(world, asked):
    """The answer. Of a stream only the status counts."""
    http = world.readers[asked.who]
    if streams(asked.route):
        with http.stream(**{**asked.call, "url": SERVER + asked.call["url"]}) as answer:
            return Got(asked, answer.status_code, "")
    answer = sent(http, **asked.call)
    return Got(asked, answer.status_code, answer.content.decode("utf-8", "replace"))


def leaves(value):
    """Every text in a JSON value."""
    if isinstance(value, (dict, list)):
        for one in value.values() if isinstance(value, dict) else value:
            yield from leaves(one)
    elif value is not None:
        yield str(value)


def marks_in(world, text, call):
    """The names of what shows of project A in a text, apart from what the caller sent."""
    for piece in (*call["url"].split("/"), *leaves(call.get("params")), *leaves(call.get("json"))):
        if len(piece) > 7:
            text = text.replace(piece, "")
    found = {world.secrets[one] for one in set(UUID.findall(text)) if one in world.secrets}
    if world.a.word in text or world.a.word.upper() in text:
        found.add("text")
    return sorted(found)


def absent(status, text):
    """Whether this build has no such route. A refusal always says more than that."""
    return status == 405 or status == 404 and text.replace(" ", "") == '{"detail":"NotFound"}'


def told_apart(world, reply):
    """Whether an answer about project A differs from what projects that do not exist get, and those get all the same."""

    def plain(status, text, project):
        return status, UUID.sub("", WHEN.sub("", text.replace(project, "")))

    others = []
    for none in (str(uuid.uuid4()), str(uuid.uuid4())):
        call = {**reply.asked.call, "params": {**reply.asked.call["params"], "project_id": none}}
        other = got(world, reply.asked._replace(call=call))
        others.append(plain(other.status, other.text, none))
    return others[0] == others[1] != plain(reply.status, reply.text, world.a.o["project"])


def verdict(world, reply):
    """ "fine", "not checked", or what is wrong with an answer."""
    route, status = reply.asked.route, reply.status
    seen = marks_in(world, reply.text, reply.asked.call)
    if seen:
        return "shows " + ", ".join(seen[:3])
    if absent(status, reply.text):
        return "not checked"
    if status in REFUSED:
        return "fine"
    if status not in FINE:
        return "not checked"
    if sources_of(route) and (reply.asked.form == "A" or set(sources_of(route)) - {"suite_name", "team"}):
        return f"answers {status}"
    if reply.asked.form == "A" and told_apart(world, reply):
        return "tells it from a project that does not exist"
    return "fine"


def in_two_goes(world, routes, make):
    """Do what ``make`` gives for each route: first what is ready, then what waits for the server's work.

    ``make`` gives (spare, callable) pairs, or raises LookupError if an object is missing. What is spare repeats
    a check with one more caller. It is left out unless the world is unhurried. Gives results and the gaps."""
    waiting, gaps, spare, done = [], {}, [], []

    def go(chosen, gap, threads):
        jobs = []
        for route in chosen:
            try:
                jobs += make(route)
            except LookupError as missing:
                gap(route, missing)
        spare.extend(job for extra, job in jobs if extra)
        done.extend(many([job for extra, job in jobs if not extra], threads))

    go(routes, lambda route, _: waiting.append(route), 5)
    world.settled()
    go(waiting, lambda route, missing: gaps.update({name_of(route): f"this instance offers no {missing.args[0]}"}), 6)
    if world.unhurried:
        done.extend(many(spare))
    return done, gaps


def sweep(world, keep):
    """Ask every question whose asker is kept. Gives (asked, status, verdict) for each and the routes without a call."""
    replies, gaps = in_two_goes(
        world,
        READS,
        lambda route: [
            (one.spare, lambda one=one: got(world, one)) for one in questions(route, world) if keep(one.who)
        ],
    )
    return [(reply.asked, reply.status, verdict(world, reply)) for reply in replies], gaps


def told(results):
    """Breaches in a few words: each route with who saw what."""
    wrong = {}
    for asked, _, found in results:
        if found not in ("fine", "not checked"):
            wrong.setdefault((name_of(asked.route), found), []).append(f"{asked.who} ({asked.form})")
    return [f"{route} {found} to {', '.join(who[:2])}" for (route, found), who in wrong.items()]


def marks_for_a_member(world, routes):
    """Each route with the status that a lead of A gets, and whether the answer holds a mark of A."""

    def look(route):
        call = {
            "method": "GET",
            "url": path_for(route, world.a),
            "params": query_for(route, world.a, world.a.o["project"], False),
        }
        return lambda: got(world, Asked(route, "lead of A", "A", call))

    replies, _ = in_two_goes(world, routes, lambda route: [(False, look(route))])
    return [
        (
            name_of(reply.asked.route),
            reply.status,
            bool(reply.status in FINE and marks_in(world, reply.text, reply.asked.call)),
        )
        for reply in replies
    ]
