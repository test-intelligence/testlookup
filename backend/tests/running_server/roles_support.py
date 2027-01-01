"""People, projects and runs of their own for the role tests.

The people are real accounts, one for each role, made by the administrator and
switched off again at the end. Anything that goes wrong while preparing them is
raised as SetupFailed, never as a product failure.
"""

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

import httpx
import pytest
from api_client import SERVER, Api, SetupFailed, Wire, dev_session, expect

RANKS = ("VIEWER", "TESTER", "QA_ENGINEER", "QA_LEAD", "ADMIN")
JOBS = ("RELEASE_MANAGER", "PROJECT_MANAGER", "PRODUCT_MANAGER", "DEVELOPER")
ROLES = RANKS + JOBS
REFUSED = (403, 404)


def mark():
    return uuid.uuid4().hex[:12]


def at_least(rank):
    return RANKS[RANKS.index(rank) :]


def below(rank):
    """Every role that is refused where this rank is asked for."""
    return tuple(role for role in ROLES if role not in at_least(rank))


def soon(read, wanted, seconds=60):
    """Read until the answer is wanted or the time is up. Gives the last answer."""
    deadline = time.monotonic() + seconds
    while True:
        value = read()
        if wanted(value) or time.monotonic() > deadline:
            return value
        time.sleep(0.15)


def each(items, check):
    """Check several things at once. The first one that fails is raised."""
    with ThreadPoolExecutor(6) as pool:
        return list(pool.map(check, items))


class Person(Api):
    """A signed-in person. ``id`` and ``name`` are those of the account."""

    def __init__(self, http, account):
        super().__init__(http)
        self.id = account["id"]
        self.name = account["username"]
        self.role = account["role"]

    def send(self, method, path, body=None, **params):
        return self.http.request(method, path, json=body, params=params)

    def batch(self, project, build, results, **more):
        """Send one JSON batch. A 503 asks for the same request again."""
        headers = {"Idempotency-Key": uuid.uuid4().hex}
        body = {"project_id": project, "build_number": build, "results": results, "run_ai": False}
        deadline = time.monotonic() + 30
        while True:
            answer = self.http.post("ingest", json={**body, **more}, headers=headers)
            if answer.status_code != 503 or time.monotonic() > deadline:
                return answer
            time.sleep(1)


class Cast:
    """Makes accounts, projects and memberships, and removes them again."""

    def __init__(self, stack):
        self.stack = stack
        self.admin = self.enter({"role": "admin"})

    def client(self):
        return self.stack.enter_context(
            httpx.Client(
                base_url=SERVER + "/api/v1/",
                timeout=30,
                trust_env=False,
                transport=Wire(),
            )
        )

    def enter(self, who):
        http = self.client()
        session = (
            dev_session(http, who["role"])
            if "role" in who
            else expect(http.post("auth/dev-login", params=who), 200).json()
        )
        http.headers["Authorization"] = "Bearer " + session["access_token"]
        return Person(http, expect(http.get("auth/me"), 200).json())

    def person(self, role, extra=()):
        name = "rl-" + mark()
        made = expect(
            self.admin.send(
                "POST",
                "users",
                {
                    "email": name + "@testlookup.dev",
                    "username": name,
                    "role": role,
                    "additional_roles": list(extra),
                },
            ),
            201,
        ).json()
        self.stack.callback(self.admin.send, "PATCH", f"users/{made['id']}/status", {"is_active": False})
        secret = "Vf1!" + uuid.uuid4().hex
        fresh = self.enter({"username": name})
        expect(fresh.send("POST", "auth/first-time-reset", {"new_password": secret, "confirm_password": secret}), 204)
        return self.enter({"username": name})

    def crowd(self, *wanted):
        """Several people at once, each given by a role or by a role and extra roles."""
        return each(wanted, lambda who: self.person(who) if isinstance(who, str) else self.person(*who))

    def enrol(self, project, staff):
        """Everybody but the lead, who made the project, and the administrator."""
        each(
            [person for role, person in staff.items() if role not in ("QA_LEAD", "ADMIN")],
            lambda person: self.join(project, person),
        )

    def project(self, owner=None, name=None):
        name = name or "roles-" + mark()
        made = expect(
            (owner or self.admin).send("POST", "projects", {"name": name, "slug": "roles-" + mark()}), 201
        ).json()
        self.stack.callback(self.admin.send, "DELETE", "projects/" + made["id"])
        return made["id"]

    def join(self, project, person, role=None, extra=()):
        expect(
            self.admin.send(
                "POST",
                f"projects/{project}/members",
                {
                    "user_id": person.id,
                    "role": role or person.role,
                    "additional_roles": list(extra),
                },
            ),
            201,
        )

    def run(self, sender, project, results, build=None, **more):
        """Store one run and give its ID."""
        receipt = expect(sender.batch(project, build or "b-" + mark(), results, **more), 202).json()
        if sender.settled(receipt) != "succeeded":
            raise SetupFailed("the run was not stored")
        return receipt["run_id"]


@pytest.fixture(scope="module")
def cast():
    with ExitStack() as stack:
        yield Cast(stack)


@pytest.fixture(scope="module")
def staff(cast):
    """One account for each role, by role. They belong to no project yet."""
    roles = [role for role in ROLES if role != "ADMIN"]
    return {**dict(zip(roles, cast.crowd(*roles))), "ADMIN": cast.admin}


def failing(name, suite, **more):
    return {
        "test_name": name,
        "suite_name": suite,
        "class_name": "Checks",
        "status": "FAILED",
        "error_message": "synthetic " + name,
        "duration_ms": 12,
        **more,
    }


def passing(name, suite):
    return {"test_name": name, "suite_name": suite, "class_name": "Checks", "status": "PASSED", "duration_ms": 7}


def only_test(reader, run, status="FAILED"):
    """The ID of the one test of a run that has this outcome."""
    rows = expect(reader.get(f"runs/{run}/tests", size=200), 200).json()["items"]
    found = [row["id"] for row in rows if row["status"] == status]
    if len(found) != 1:
        raise SetupFailed("the run does not hold the one test expected")
    return found[0]


def refused(answer, what, codes=REFUSED):
    got = answer.status_code
    assert got in codes, f"{what} answered {got} instead of a refusal"


def allowed(answer, what, codes=(200, 201, 202, 204)):
    got = answer.status_code
    assert got in codes, f"{what} answered {got} instead of being allowed"
    return answer
