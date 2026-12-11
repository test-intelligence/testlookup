"""What a client reads between a failed knowledge sync and the worker's retry.

Release journey TL-TCM-004 failed once on the hosted disposable stack: one of
its five Jira sources read ``failed`` and the journey took that as final. This
file drives the real task (``sync_knowledge_source``), the real sync
(``knowledge_sync_service.run_sync``) and the real Jira connector through each
way a sync can end ``failed``, and records for each one:

* the source is left ``failed`` with a sentence in ``sync_error``;
* whether the worker asks for another attempt, and after how long;
* the one word the release harness reports for that sentence
  (``e2e-runner/source_sync.py``).

A failed attempt the worker retries reads ``failed`` for the 30 seconds before
the retry. The harness waits for that retry; the first test runs its wait
against the product's own status writes.
"""

from __future__ import annotations

import importlib.util
import socket
import uuid
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("celery")

from app.core import http_client  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.services import knowledge_source_service, knowledge_sync_service  # noqa: E402
from app.services.connectors import jira_connector  # noqa: E402
from app.worker.tasks import sync_knowledge_source  # noqa: E402

pytestmark = pytest.mark.regression

HARNESS = Path(__file__).resolve().parents[3] / "e2e-runner" / "source_sync.py"
ISSUE = {"key": "QA-7", "fields": {
    "summary": "Checkout rule", "project": {"key": "QA"}, "issuetype": {"name": "Story"},
    "description": {"type": "doc", "version": 1, "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": "REQ-11: The cart shows the order total."}]},
    ]},
}}


@pytest.fixture(scope="module")
def harness():
    if not HARNESS.exists():
        pytest.skip("the release harness is not in this checkout")
    spec = importlib.util.spec_from_file_location("release_harness_source_sync", HARNESS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RetryAsked(Exception):
    """Stands in for Celery's ``Retry``: the task asked for another attempt."""


class Worker:
    """One knowledge source and the worker task, with the network and stores replaced."""

    def __init__(self, stack: ExitStack):
        self.source = SimpleNamespace(
            id=uuid.uuid4(), project_id=uuid.uuid4(), source_type="jira_issue", title="REQ-11",
            canonical_url="https://release-fixture:8443/browse/QA-7", external_id="QA-7",
            content_hash=None, sync_status="syncing", sync_error=None,
            last_synced_at=None, storage_path=None, created_at=None,
        )
        self.answers: list = []          # what the Jira host does, one entry per request
        self.countdowns: list[int] = []  # each retry the task asked for
        self.committed: list[str] = []   # sync_status at each commit, in order

        found = MagicMock()
        found.scalar_one_or_none.return_value = self.source
        found.scalar.return_value = 0
        db = AsyncMock()
        db.add = MagicMock()
        db.execute = AsyncMock(return_value=found)
        db.commit = AsyncMock(side_effect=lambda: self.committed.append(self.source.sync_status))
        session = MagicMock()
        session.__aenter__ = AsyncMock(return_value=db)
        session.__aexit__ = AsyncMock(return_value=False)

        def retry(exc=None, countdown=None, **_):
            self.countdowns.append(countdown)
            return RetryAsked()

        def respond(request: httpx.Request) -> httpx.Response:
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return httpx.Response(answer, json=ISSUE)

        self.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        config = {"domain": "release-fixture:8443", "email": "release-bot@example.test", "api_token": "synthetic"}
        for target, name, value in (
            (settings, "AI_OFFLINE_MODE", False),
            (sync_knowledge_source, "retry", retry),
            (jira_connector, "get_integration_http_client", lambda scope=None: self.client),
            (knowledge_sync_service, "store_raw_content", AsyncMock(return_value="stored")),
        ):
            stack.enter_context(patch.object(target, name, value))
        for path, value in (
            ("app.db.postgres.AsyncSessionLocal", MagicMock(return_value=session)),
            ("app.services.defect_jira_service.resolve_jira_config", AsyncMock(return_value=config)),
            ("app.services.defect_jira_service.jira_key_scope", AsyncMock(return_value=SimpleNamespace(project_key=None))),
            ("app.services.knowledge_chunking_service.chunk_and_index", AsyncMock(return_value=1)),
            ("app.services.activity.service.record", AsyncMock()),
            ("app.services.rag_staleness_service.mark_cases_stale_for_source", AsyncMock(return_value=0)),
        ):
            stack.enter_context(patch(path, value))

    def attempt(self) -> str:
        """Run the task once. ``retry``: it asked for another attempt; else its result's status."""
        try:
            return sync_knowledge_source.run(str(self.source.id))["status"]
        except RetryAsked:
            return "retry"

    def read(self) -> dict:
        return {"sync_status": self.source.sync_status, "sync_error": self.source.sync_error}


@pytest.fixture
def worker():
    with ExitStack() as stack:
        yield Worker(stack)


def test_a_failed_attempt_reads_failed_until_the_worker_retries_it(worker, harness):
    worker.answers = [httpx.ConnectError("All connection attempts failed"), 200]

    assert worker.attempt() == "retry"
    # What TL-TCM-004 read on the hosted stack: a journey that stops at the
    # first ``synced`` or ``failed`` stops here, on an attempt the worker retries.
    assert worker.read() == {
        "sync_status": "failed",
        "sync_error": "Failed to fetch Jira issue QA-7: All connection attempts failed",
    }
    assert worker.committed == ["syncing", "failed"]
    assert worker.countdowns == [harness.RETRY_SECONDS]
    assert harness.RETRY_SECONDS < harness.RETRY_WAIT

    # The harness reads the source once a second; the worker's retry runs when
    # the countdown it asked for is over.
    seconds, notes = [0], []

    def read():
        if seconds[0] == worker.countdowns[0]:
            assert worker.attempt() == "synced"
        return worker.read()

    synced = harness.settle(
        read, "the REQ-11 source", note=lambda kind, word: notes.append((kind, word)),
        clock=lambda: seconds[0], sleep=lambda step: seconds.__setitem__(0, seconds[0] + step),
    )
    assert synced == {"sync_status": "synced", "sync_error": None}
    assert notes == [("retried", "fetch_connection_not_opened")]
    assert seconds[0] == harness.RETRY_SECONDS
    assert worker.committed == ["syncing", "failed", "syncing", "synced"]


def _no_name(*_args, **_kwargs):
    raise socket.gaierror(-3, "Temporary failure in name resolution")


@pytest.mark.parametrize(("answer", "sync_error", "retried", "word"), [
    # The fetch never got an answer: the worker retries.
    (httpx.ConnectError("All connection attempts failed"),
     "Failed to fetch Jira issue QA-7: All connection attempts failed", True, "fetch_connection_not_opened"),
    (httpx.RemoteProtocolError("Server disconnected without sending a response."),
     "Failed to fetch Jira issue QA-7: Server disconnected without sending a response.", True, "fetch_connection_closed"),
    (httpx.ConnectTimeout("timed out"), "Timeout fetching Jira issue QA-7", True, "fetch_timeout"),
    (httpx.ReadTimeout("timed out"), "Timeout fetching Jira issue QA-7", True, "fetch_timeout"),
    ("name service", "Failed to fetch Jira issue QA-7: target DNS resolution failed (gaierror)",
     True, "fetch_name_resolution"),
    # Jira answered with a status: final, also for 429 and 5xx.
    (429, "Jira API error: HTTP 429", False, "fetch_http_status"),
    (500, "Jira API error: HTTP 500", False, "fetch_http_status"),
    (503, "Jira API error: HTTP 503", False, "fetch_http_status"),
    (401, "Jira authentication failed — check credentials", False, "fetch_refused"),
    (403, "Access denied to issue QA-7", False, "fetch_refused"),
    (404, "Jira issue QA-7 not found", False, "fetch_refused"),
])
def test_each_fetch_failure_leaves_failed_and_only_some_are_retried(worker, harness, answer, sync_error, retried, word):
    with ExitStack() as own_transport:
        if answer == "name service":
            # The product's own transport, with a name service that does not answer.
            own_transport.enter_context(patch.dict(http_client._integration_clients, clear=True))
            own_transport.enter_context(patch.object(
                jira_connector, "get_integration_http_client", http_client.get_integration_http_client,
            ))
            own_transport.enter_context(patch.object(socket, "getaddrinfo", _no_name))
        else:
            worker.answers = [answer]
        outcome = worker.attempt()

    assert worker.read() == {"sync_status": "failed", "sync_error": sync_error}
    assert worker.committed == ["syncing", "failed"]
    assert (outcome, worker.countdowns) == (("retry", [30]) if retried else ("failed", []))
    assert harness.category(sync_error) == word


def test_a_failure_after_the_fetch_leaves_failed_and_is_retried(worker, harness):
    worker.answers = [200]
    with patch.object(knowledge_sync_service, "store_raw_content", AsyncMock(side_effect=OSError("store unreachable"))):
        assert worker.attempt() == "retry"
    assert worker.read() == {"sync_status": "failed", "sync_error": "store unreachable"}
    assert worker.countdowns == [30]
    assert harness.category(worker.source.sync_error) == "connection_not_opened"


@pytest.mark.asyncio
async def test_a_sync_the_queue_refused_is_failed_at_once_and_never_retried(harness):
    source = SimpleNamespace(
        id=uuid.uuid4(), is_archived=False, classification="internal", owner_id=None,
        sync_status="pending", sync_error=None,
    )
    with patch.object(knowledge_source_service, "get_source_or_404", AsyncMock(return_value=source)), \
         patch.object(sync_knowledge_source, "apply_async", MagicMock(side_effect=OSError("broker unreachable"))):
        answer = await knowledge_source_service.trigger_sync(AsyncMock(), source.id, SimpleNamespace(id=uuid.uuid4()))

    # The route answers 200 with this body; nothing is queued, so nothing retries.
    assert (answer["sync_status"], source.sync_error) == ("failed", "Task queue unavailable")
    assert harness.category(source.sync_error) == "queue"
