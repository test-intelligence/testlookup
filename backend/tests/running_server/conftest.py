"""Fixtures for tests of a running TestLookup: signed-in people, projects and keys, all removed afterwards."""

import uuid
from contextlib import ExitStack

import httpx
import pytest
from api_client import ROLES, SERVER, Api, Wire, dev_session, expect

#: The helper modules that hold fixtures.
pytest_plugins = ("roles_support", "keys_support", "live_support", "keys_in_depth_support")


@pytest.fixture
def connect():
    with ExitStack() as stack:

        def open_client(headers):
            return stack.enter_context(
                httpx.Client(
                    base_url=SERVER + "/api/v1/",
                    headers=headers,
                    timeout=30,
                    # Never send test credentials through a proxy.
                    trust_env=False,
                    transport=Wire(),
                )
            )

        yield open_client


@pytest.fixture(scope="session", autouse=True)
def standing_accounts():
    """Make the standing accounts before any test makes a person of the same role.

    Later the server would take that person for the standing account.
    """
    with httpx.Client(base_url=SERVER + "/api/v1/", timeout=30, trust_env=False, transport=Wire()) as http:
        for role in ROLES:
            dev_session(http, role)


@pytest.fixture
def person(connect):
    def sign_in(role):
        http = connect({})
        session = dev_session(http, role)
        http.headers["Authorization"] = "Bearer " + session["access_token"]
        return Api(http)

    return sign_in


@pytest.fixture
def admin(person):
    return person("admin")


@pytest.fixture
def lead(person):
    return person("qa_lead")


@pytest.fixture
def new_project(lead):
    """Create projects owned by the QA lead. All are deleted afterwards."""
    with ExitStack() as stack:

        def create():
            name = "server-test-" + uuid.uuid4().hex
            created = expect(lead.http.post("projects", json={"name": name, "slug": name}), 201)
            project = created.json()["id"]
            stack.callback(lambda: expect(lead.http.delete("projects/" + project), 204))
            return project

        yield create


@pytest.fixture
def project(new_project):
    return new_project()


@pytest.fixture
def new_key(admin, lead):
    """Issue one-day project keys that act as the QA lead."""
    with ExitStack() as stack:

        def create(project, scope):
            who = expect(lead.get("auth/me"), 200).json()["id"]
            issued = expect(
                admin.http.post(
                    "keys",
                    json={
                        "name": "server-test-" + uuid.uuid4().hex,
                        "project_id": project,
                        "target_user_id": who,
                        "expires_days": 1,
                        "scopes": [scope],
                    },
                ),
                201,
            ).json()
            # A test may already have revoked it.
            stack.callback(lambda: admin.http.delete("keys/" + issued["id"]))
            http = stack.enter_context(
                httpx.Client(
                    base_url=lead.http.base_url,
                    headers={"X-API-Key": issued["raw_key"]},
                    timeout=30,
                    trust_env=False,
                    transport=Wire(),
                )
            )
            return Api(http, issued["id"])

        yield create
