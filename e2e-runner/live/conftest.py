"""Authenticated fixtures restricted to the disposable release-test deployment."""

from contextlib import ExitStack
import os
from pathlib import Path
import sys
import uuid

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from generation_evidence import record  # noqa: E402
from source_sync import PROPERTY, settle  # noqa: E402 - the runner folder is not a package


#: What the API answers, with 401, to a key that was revoked. The API's own copy is
#: ``API_KEY_INACTIVE_DETAIL`` in ``backend/app/core/refusal_wording.py``; a backend test holds the two together.
API_KEY_INACTIVE = (
    "API key is inactive. It was revoked or turned off and cannot be used again. Create a new key under "
    "Admin → Account → My API keys, or ask whoever gave you this one for a new key."
)


def connecting_transport():
    """A transport that tries again when a connection cannot be opened.

    The private network's name service can fail for a moment when a container
    joins or leaves it (a worker hold, a new runner). A failed connect sent
    nothing, so trying again cannot repeat a request.
    """
    return httpx.HTTPTransport(
        retries=5,
        # Native framework runs leave the control client idle while the
        # deployed server and port-forward expire connections.
        limits=httpx.Limits(max_keepalive_connections=0),
    )


@pytest.fixture
def source_synced(request):
    """Wait until a knowledge source is synced, through the worker's own retries.

    A source that needed a retry, or failed, is recorded on the test case by
    category, so the release report shows it.
    """

    def wait(read, what):
        # The report names the last journey line of a failure, not this one.
        __tracebackhide__ = True
        return settle(
            read, what,
            note=lambda kind, word: request.node.user_properties.append((PROPERTY + kind, word)),
        )

    return wait


@pytest.fixture
def role_client(request):
    if os.environ.get("TL_TARGET") != "ephemeral":
        pytest.fail("BLOCKED: disposable target required", pytrace=False)
    with ExitStack() as stack:

        def open_role(role):
            client = stack.enter_context(
                httpx.Client(
                    base_url=os.environ["TL_API"] + "/api/v1/",
                    timeout=30,
                    transport=connecting_transport(),
                    event_hooks={"response": [lambda response: record(response, request.node.user_properties)]},
                )
            )
            token = os.environ.get("TL_TOKEN_" + role)
            if not token:
                auth = client.post("auth/dev-login", params={"role": role.lower()})
                assert auth.status_code == 200
                token = auth.json()["access_token"]
            client.headers["Authorization"] = "Bearer " + token
            me = client.get("auth/me")
            assert me.status_code == 200
            identity = me.json()
            assert (identity["username"], identity["role"]) == (
                os.environ["TL_USER_" + role],
                role,
            )
            return client, identity

        yield open_role


def _owned_project(role_client, suffix=""):
    """Create one project as the QA lead, hand it to the journey, and delete it afterwards."""
    client, _ = role_client("QA_LEAD")
    name = "e2e-" + uuid.uuid4().hex + suffix
    response = client.post("projects", json={"name": name, "slug": name})
    assert response.status_code == 201, f"Create project {response.status_code}"
    owned = response.json()["id"]
    try:
        yield client, owned, name
    finally:
        path = "projects/" + owned
        try:
            response = client.delete(path)
        except httpx.TransportError:
            # The request may have reached the API before the connection broke.
            # Reconnect as the same test principal and reconcile only its own ID.
            fresh, _ = role_client("QA_LEAD")
            response = fresh.delete(path)
            assert response.status_code in (204, 404), (
                f"Cleanup recovery {response.status_code}"
            )
        else:
            assert response.status_code == 204, f"Cleanup {response.status_code}"


@pytest.fixture
def project(role_client):
    yield from _owned_project(role_client)


@pytest.fixture
def second_project(role_client):
    """A second project of the same QA lead, for "the same name in another project" cases.

    The same shape as ``project``: (the lead's client, project id, name). Nobody else is a
    member until a journey adds them, so a person a journey added to ``project`` alone is
    outside this one. Upload the same label to both to get the same test names in each.
    """
    yield from _owned_project(role_client, "-second")
