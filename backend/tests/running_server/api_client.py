"""Callers of a running TestLookup, and what every test needs to prepare one.

The tests sign in as administrator, switch settings of the whole instance and create data. So they accept only a server
on this machine, and that server should be a throwaway one.
"""

import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx

SERVER = os.environ.get("TESTLOOKUP_TEST_SERVER", "")
if not re.fullmatch(r"http://(127\.0\.0\.1|localhost)(:\d{1,5})?", SERVER):
    raise RuntimeError(
        "Set TESTLOOKUP_TEST_SERVER to a throwaway TestLookup on this machine, such as http://127.0.0.1:8000"
    )
SETTLE_SECONDS = 90
ROLES = (
    "admin",
    "qa_lead",
    "qa_engineer",
    "tester",
    "viewer",
    "release_manager",
    "project_manager",
    "product_manager",
    "developer",
)


def day_before(days):
    """The day so many days before today. No date is fixed here: TestLookup moves a run of more than a year ago to today."""
    return (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()


class Wire(httpx.HTTPTransport):
    """The connections of one or more callers.

    The server closes a connection that was idle for two seconds, so none is used again after one. A read is sent
    again if its connection broke all the same.
    """

    def __init__(self):
        super().__init__(retries=3, limits=httpx.Limits(keepalive_expiry=1))

    def handle_request(self, request):
        try:
            return super().handle_request(request)
        except httpx.TransportError:
            if request.method != "GET":
                raise
            return super().handle_request(request)


class Api:
    """One caller: a signed-in person or a project key."""

    def __init__(self, http, key_id=None):
        self.session = http
        self.key_id = key_id

    @property
    def http(self):
        return self.session

    def get(self, path, **params):
        return self.http.get(path, params=params)

    def upload(self, project, build, report, delivery=None):
        """Send one JUnit report and return the response.

        Every upload carries a delivery key. A 503 means that the server could
        not confirm its queue. The API asks for the same request again, which
        never creates a second upload.
        """
        delivery = delivery or uuid.uuid4().hex
        deadline = time.monotonic() + 30
        while True:
            response = self.http.post(
                "ingest/file",
                data={
                    "project_id": project,
                    "build_number": build,
                    "format": "junit",
                    "run_ai": "false",
                },
                files={"file": ("report.xml", report, "application/xml")},
                headers={"Idempotency-Key": delivery},
            )
            if response.status_code != 503 or time.monotonic() > deadline:
                return response
            time.sleep(1)

    def settled(self, receipt):
        """The final state of an accepted upload."""
        deadline = time.monotonic() + SETTLE_SECONDS
        while True:
            response = self.get("ingest/uploads/" + receipt["task_id"])
            assert response.status_code == 200, f"Upload receipt answered {response.status_code}"
            state = response.json()["state"]
            if state in ("succeeded", "failed"):
                return state
            assert time.monotonic() < deadline, f"Upload unfinished after {SETTLE_SECONDS} s"
            time.sleep(0.5)

    def runs(self, project):
        response = self.get("runs", project_id=project)
        assert response.status_code == 200, f"Run list answered {response.status_code}"
        return [row["id"] for row in response.json()["items"]]

    def outcomes(self, run):
        """Stored outcome by test name."""
        response = self.get(f"runs/{run}/tests")
        assert response.status_code == 200, f"Run tests answered {response.status_code}"
        rows = response.json()["items"]
        stored = {row["test_name"]: row["status"] for row in rows}
        assert len(stored) == len(rows), "A test is listed twice in one run"
        return stored


class SetupFailed(RuntimeError):
    """What a test needs could not be prepared, so it says nothing about what it checks."""


def expect(response, status):
    if response.status_code != status:
        raise SetupFailed(f"HTTP {response.status_code}")
    return response


def dev_session(http, role):
    """Sign in as the standing test account of a role, which is made on first use.

    By role alone the server may pick any active account, also one that another
    test is about to change.
    """
    for _ in range(6):
        known = http.post("auth/dev-login", params={"username": role})
        if known.status_code == 404:
            known = http.post("auth/dev-login", params={"role": role})
        if known.status_code == 200:
            break
        time.sleep(0.5)  # another run may be making the same account at this moment
    return expect(known, 200).json()
