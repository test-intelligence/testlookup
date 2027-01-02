"""Sweeps over the whole API: nobody reads a project they are not in, and nobody changes what is above their role.

The routes come from the API reference, so a new route is swept as soon as it is there. One project, A, holds one of everything that the API
can make, with a word of its own in every text. While these tests run, knowledge sources are switched
on for the whole instance; the switch is put back at the end.
"""

import re
import zlib
from contextlib import ExitStack

import pytest
from api_client import SetupFailed
from sweep_access_reading_support import READS, marks_for_a_member, streams, sweep, told
from sweep_access_support import FINE, Steady, World, sent
from sweep_access_writes_support import (
    CHANGES,
    FROM_OUTSIDE,
    KEPT,
    KEPT_BY_ADMIN,
    LINES,
    READ_ONLY,
    about_a,
    call_of,
    left_behind,
    let_through,
    snapshot,
    write_sweep,
)

#: Calls that could be judged when this was written.
JUDGED = {
    "people": 575,
    "keys": 508,
    "in the project": 586,
    "instance": 163,
    "from outside": 440,
    "read-only": 240,
    "personal": 75,
}


@pytest.fixture(scope="module")
def world():
    with ExitStack() as stack:
        yield World(Steady(stack))


def conclude(problems, results, kind, about):
    """Fail with every problem in one message, or say that too little could be judged."""
    assert not problems, f"{about}, {len(problems)} in all: " + "; ".join(problems[:10])
    judged = sum(verdict != "not checked" for *_, verdict in results)
    if judged < 0.8 * JUDGED[kind]:
        raise SetupFailed(f"only {judged} calls could be judged")


def nothing_changed(world, results, kind, about, kept=KEPT):
    """No call went through, and project A and the settings read as before."""
    after, text = snapshot(world, kept)
    before, world.before = world.before, {**world.before, **after}
    conclude(let_through(results) + left_behind(world, before, after, text), results, kind, about)


def prepared(world):
    if world.before is None:
        world.settled()
        world.before, _ = snapshot(world)


def test_people_outside_a_project_read_nothing_of_it(world):
    """Every reading route, asked by somebody in no project and by members of another project, one role for each route."""
    results, _ = sweep(world, lambda who: re.match("outsider|member", who))
    seen = marks_for_a_member(
        world, [route for route in READS if zlib.crc32(route["path"].encode()) % 4 == 0 and not streams(route)]
    )
    if sum(found for *_, found in seen) < 40:
        raise SetupFailed("a member of the project does not find its marks either")
    conclude(told(results), results, "people", "People outside project A are answered about it")


def test_keys_of_another_project_read_nothing_of_it(world):
    """Every reading route, asked with a key of B whose owner is in A and B too, and with an agent's key of B."""
    results, _ = sweep(world, lambda who: re.match("key|agent", who))
    conclude(told(results), results, "keys", "Keys bound to project B are answered about A")


def test_project_changes_need_their_role(world):
    """Every change in a project, tried by each member below the role that may, also where only one of the two roles is high."""
    prepared(world)
    results, _ = write_sweep(
        world,
        lambda route, line, who: (
            who not in (*FROM_OUTSIDE, *READ_ONLY) and line["role"] != "OWN" and in_project(world, route, line)
        ),
    )
    nothing_changed(world, results, "in the project", "Members change what is above their role")


def test_instance_changes_need_their_role(world):
    """Every change of the instance itself, tried by each role below the one that may."""
    prepared(world)
    results, _ = write_sweep(
        world, lambda route, line, who: line["role"] != "SELF" and not in_project(world, route, line)
    )
    nothing_changed(world, results, "instance", "The instance is changed from below", KEPT_BY_ADMIN)


def test_nobody_outside_a_project_changes_it(world):
    """Every change in a project, tried by somebody of high rank who is not in it, and with a key of another project."""
    prepared(world)
    results, _ = write_sweep(
        world, lambda route, line, who: who in FROM_OUTSIDE and line["role"] != "OWN" and in_project(world, route, line)
    )
    nothing_changed(world, results, "from outside", "Project A is changed from outside")


def test_a_read_only_key_changes_nothing(world):
    """Every change, tried with a key that may only read; an administrator is its owner, or the person concerned."""
    prepared(world)
    results, _ = write_sweep(
        world, lambda route, line, who: who in READ_ONLY and (line["role"] == "SELF" or in_project(world, route, line))
    )
    nothing_changed(world, results, "read-only", "A read-only key changes something")


def test_personal_things_are_changed_by_nobody_else(world):
    """Views, digests, notification settings, chats, sign-ins and keys, tried by others. Then their owner does the same."""
    prepared(world)
    results, _ = write_sweep(world, lambda route, line, who: line["role"] == "OWN" and who not in READ_ONLY)
    nothing_changed(world, results, "personal", "Personal things are changed by others")
    for route in CHANGES:
        line = LINES.get(f"{route['method']} {route['path']}")
        if line and line["role"] == "OWN" and route["method"] == "PATCH" and results:
            answer = sent(world.lead.http, **call_of(route, line, world.a, "their own"))
            if answer.status_code not in FINE:
                raise SetupFailed("the owner cannot make the call that the others were refused")
    world.before = None


def in_project(world, route, line):
    """Whether the call names something of project A."""
    try:
        return about_a(world, call_of(route, line, world.a, "none"))
    except LookupError:
        world.settled()
        return about_a(world, call_of(route, line, world.a, "none"))
