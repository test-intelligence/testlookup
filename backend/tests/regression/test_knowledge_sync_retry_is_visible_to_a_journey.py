"""A knowledge source reads ``failed`` only when nothing is going to retry it.

Release journey TL-TCM-004 failed once on the hosted disposable stack: one of
its five Jira sources read ``failed`` while the worker's retry of it was
queued, and the journey took that as final. So did a person looking at the
source list. A Jira 429 or 5xx was not retried at all. Neither was one from a
Confluence page or a URL source, until the owner asked for the same rule there.

This file drives the real task (``sync_knowledge_source``), the real sync
(``knowledge_sync_service.run_sync``) and the real Jira, Confluence and URL
connectors through each way a sync can fail, and pins for each one:

* a source whose retry is queued reads ``syncing``, with the reason in
  ``sync_error``; it reads ``failed`` after the last retry, or at once when
  the failure is not worth one;
* which failures are retried, how often (five times by default) and after how
  long;
* a retry that is not coming (queue, offline mode, archived source) ends the
  source as ``failed``;
* the one word the release harness reports for the reason
  (``e2e-runner/source_sync.py``);
* which service a failed store or index step was talking to. TL-TCM-004 was
  later flaky with "connection not opened", and nothing said to what.
"""

from __future__ import annotations

import importlib.util
import json
import socket
import threading
import uuid
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from celery.canvas import Signature
from celery.exceptions import Reject

pytest.importorskip("sqlalchemy")
pytest.importorskip("celery")

from app.core import http_client  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.services import knowledge_source_service, knowledge_sync_service  # noqa: E402
from app.services.connectors import confluence_connector, jira_connector, url_connector  # noqa: E402
from app.worker.celery_app import celery_app  # noqa: E402
from app.worker.tasks import sync_knowledge_source  # noqa: E402

pytestmark = pytest.mark.regression

HARNESS = Path(__file__).resolve().parents[3] / "e2e-runner" / "source_sync.py"
ISSUE = {"key": "QA-7", "fields": {
    "summary": "Checkout rule", "project": {"key": "QA"}, "issuetype": {"name": "Story"},
    "description": {"type": "doc", "version": 1, "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": "REQ-11: The cart shows the order total."}]},
    ]},
}}
RULE = "REQ-11: The cart shows the order total."
PAGE = {
    "id": "4711", "title": "Checkout rule", "space": {"key": "QA"}, "version": {"number": 3},
    "body": {"storage": {"value": f"<p>{RULE}</p>"}},
}
PAGE_URL = "https://wiki.example.test/wiki/spaces/QA/pages/4711"
DOC_URL = "https://docs.example.test/rules"
# What each kind of source is asked for, and what its host answers when it works.
KINDS = {
    "jira_issue": ("https://release-fixture:8443/browse/QA-7", "QA-7", {"json": ISSUE}),
    "confluence_page": (PAGE_URL, "4711", {"json": PAGE}),
    "internal_url": (DOC_URL, None, {"text": RULE, "headers": {"content-type": "text/plain"}}),
    "external_url": (DOC_URL, None, {"text": RULE, "headers": {"content-type": "text/plain"}}),
}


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

    def __init__(self, stack: ExitStack, kind: str = "jira_issue"):
        canonical_url, external_id, body = KINDS[kind]
        self.source = SimpleNamespace(
            id=uuid.uuid4(), project_id=uuid.uuid4(), source_type=kind, title="REQ-11",
            canonical_url=canonical_url, external_id=external_id,
            content_hash=None, sync_status="syncing", sync_error=None,
            last_synced_at=None, storage_path=None, created_at=None, is_archived=False,
        )
        self.answers: list = []          # what the source's host does, one entry per request
        self.countdowns: list[int] = []  # each retry the task asked for
        self.committed: list[str] = []   # sync_status at each commit, in order
        self.requests = 0                # how often the source's host was asked
        self.events: list[str] = []      # the status of each sync event, in order

        found = MagicMock()
        found.scalar_one_or_none.return_value = self.source
        found.scalar.return_value = 0
        db = AsyncMock()
        db.add = MagicMock(side_effect=lambda row: self.events.append(row.status))
        db.begin_nested = MagicMock()  # a savepoint: what is raised inside it comes out
        db.execute = AsyncMock(return_value=found)
        db.get = AsyncMock(return_value=self.source)
        db.commit = AsyncMock(side_effect=lambda: self.committed.append(self.source.sync_status))
        session = MagicMock()
        session.__aenter__ = AsyncMock(return_value=db)
        session.__aexit__ = AsyncMock(return_value=False)

        celery_retry = sync_knowledge_source.retry

        def retry(*args, **kwargs):
            self.countdowns.append(kwargs["countdown"])
            if sync_knowledge_source.request.called_directly:
                return RetryAsked()
            return celery_retry(*args, **kwargs)  # run by Celery: its own retry decides

        def respond(request: httpx.Request) -> httpx.Response:
            self.requests += 1
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return httpx.Response(answer, **body)

        self.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        config = {"domain": "release-fixture:8443", "email": "release-bot@example.test", "api_token": "synthetic"}
        for target, name, value in (
            (settings, "AI_OFFLINE_MODE", False),
            (sync_knowledge_source, "retry", retry),
            (jira_connector, "get_integration_http_client", lambda scope=None: self.client),
            (confluence_connector, "get_integration_http_client", lambda scope=None: self.client),
            (settings, "CONFLUENCE_DOMAIN", "wiki.example.test"),
            (settings, "CONFLUENCE_EMAIL", "release-bot@example.test"),
            (settings, "CONFLUENCE_API_TOKEN", "synthetic"),
            (url_connector, "get_public_http_client", lambda: self.client),
            # The address check asks a name service; these host names have no address.
            (url_connector, "is_safe_public_url", lambda url: (True, "")),
            (knowledge_sync_service, "store_raw_content", AsyncMock(return_value="stored")),
        ):
            stack.enter_context(patch.object(target, name, value))
        self.index = AsyncMock(return_value=1)
        for path, value in (
            ("app.db.postgres.AsyncSessionLocal", MagicMock(return_value=session)),
            ("app.services.defect_jira_service.resolve_jira_config", AsyncMock(return_value=config)),
            ("app.services.defect_jira_service.jira_key_scope", AsyncMock(return_value=SimpleNamespace(project_key=None))),
            ("app.services.knowledge_source_service.confluence_spaces_for_project", AsyncMock(return_value=frozenset({"QA"}))),
            ("app.services.knowledge_source_service.get_domain_allowlist", AsyncMock(return_value=[])),
            ("app.services.knowledge_chunking_service.chunk_and_index", self.index),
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

    def run_by_celery(self):
        """Run the task through Celery, which runs each retry it asks for at once."""
        return sync_knowledge_source.apply(args=(str(self.source.id),))

    def read(self) -> dict:
        return {"sync_status": self.source.sync_status, "sync_error": self.source.sync_error}


@pytest.fixture
def worker():
    with ExitStack() as stack:
        yield Worker(stack)


@pytest.fixture
def worker_of():
    """A worker for one kind of source: ``worker_of("confluence_page")``."""
    with ExitStack() as stack:
        yield lambda kind: Worker(stack, kind)


def test_a_source_reads_syncing_while_its_retry_is_queued(worker, harness):
    worker.answers = [httpx.ConnectError("All connection attempts failed"), 200]

    assert worker.attempt() == "retry"
    # What TL-TCM-004 read on the hosted stack was ``failed``.
    assert worker.read() == {
        "sync_status": "syncing",
        "sync_error": "Failed to fetch Jira issue QA-7: All connection attempts failed",
    }
    assert worker.committed == ["syncing", "syncing"]
    assert worker.events == ["retrying"]
    assert worker.countdowns == [harness.RETRY_DELAYS[0]]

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
    assert seconds[0] == harness.RETRY_DELAYS[0]
    assert "failed" not in worker.committed


def test_a_sync_is_retried_five_times_and_then_reads_failed(worker, harness):
    worker.answers = [503] * 7

    result = worker.run_by_celery()

    assert (result.state, str(result.result)) == ("FAILURE", "Jira API error: HTTP 503")
    assert worker.requests == 6  # the sync and its five retries
    assert worker.committed == ["syncing", "syncing"] * 5 + ["syncing", "failed"]
    assert worker.events == ["retrying"] * 5 + ["failed"]
    assert worker.read() == {"sync_status": "failed", "sync_error": "Jira API error: HTTP 503"}
    # Celery is asked a sixth time and refuses; the first five are the waits.
    assert tuple(worker.countdowns[:5]) == harness.RETRY_DELAYS == (30, 60, 120, 240, 480)


def test_a_sync_that_succeeds_on_its_last_retry_is_synced(worker):
    worker.answers = [429, 500, 502, 503, 504, 200]

    result = worker.run_by_celery()

    assert (result.state, worker.requests) == ("SUCCESS", 6)
    assert worker.read() == {"sync_status": "synced", "sync_error": None}
    assert "failed" not in worker.committed
    assert worker.events == ["retrying"] * 5 + ["synced"]


def test_the_number_of_retries_is_a_setting_and_its_waits_stay_below_the_reaper():
    assert type(settings).model_fields["KNOWLEDGE_SYNC_MAX_RETRIES"].default == 5
    assert sync_knowledge_source.max_retries == settings.KNOWLEDGE_SYNC_MAX_RETRIES

    waits = [knowledge_sync_service.retry_countdown(done) for done in range(10)]
    assert waits == [30, 60, 120, 240, 480, 600, 600, 600, 600, 600]
    # A waiting source is ``syncing``: the reaper must not take it for a dead
    # one, and the broker must not deliver the waiting message a second time.
    assert max(waits) < type(settings).model_fields["KNOWLEDGE_SYNC_STUCK_MINUTES"].default * 60
    assert max(waits) < celery_app.conf.broker_transport_options["visibility_timeout"]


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
    # Jira had too many requests or a fault of its own: the worker retries.
    (429, "Jira API error: HTTP 429", True, "fetch_http_status"),
    (500, "Jira API error: HTTP 500", True, "fetch_http_status"),
    (503, "Jira API error: HTTP 503", True, "fetch_http_status"),
    # Any other status is Jira's answer: final.
    (400, "Jira API error: HTTP 400", False, "fetch_http_status"),
    (410, "Jira API error: HTTP 410", False, "fetch_http_status"),
    (401, "Jira authentication failed — check credentials", False, "fetch_refused"),
    (403, "Access denied to issue QA-7", False, "fetch_refused"),
    (404, "Jira issue QA-7 not found", False, "fetch_refused"),
])
def test_only_a_fetch_failure_nobody_retries_reads_failed(worker, harness, answer, sync_error, retried, word):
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

    status = "syncing" if retried else "failed"
    assert worker.read() == {"sync_status": status, "sync_error": sync_error}
    assert worker.committed == ["syncing", status]
    assert worker.events == ["retrying" if retried else "failed"]
    assert (outcome, worker.countdowns) == (("retry", [30]) if retried else ("failed", []))
    assert harness.category(sync_error) == word


OTHER_KINDS = ("confluence_page", "internal_url", "external_url")
HTTP_STATUS_ERROR = {
    "jira_issue": "Jira API error: HTTP {status}",
    "confluence_page": "Confluence API error: HTTP {status}",
    "internal_url": "HTTP error {status} for URL: " + DOC_URL,
    "external_url": "HTTP error {status} for URL: " + DOC_URL,
}


@pytest.mark.parametrize("kind", OTHER_KINDS)
@pytest.mark.parametrize(("status", "retried"), [
    # Too many requests, or a fault on the host's side: the worker retries.
    (429, True), (500, True), (502, True), (503, True), (504, True),
    # Any other status is the host's answer: final.
    (400, False), (410, False), (422, False),
])
def test_a_confluence_or_url_source_is_retried_on_a_busy_or_broken_host(worker_of, kind, status, retried):
    worker = worker_of(kind)
    worker.answers = [status]

    outcome = worker.attempt()

    state = "syncing" if retried else "failed"
    # Before the rule a 429 or 5xx here read ``failed`` at once.
    assert worker.read() == {"sync_status": state, "sync_error": HTTP_STATUS_ERROR[kind].format(status=status)}
    assert worker.committed == ["syncing", state]
    assert worker.events == ["retrying" if retried else "failed"]
    assert (outcome, worker.countdowns) == (("retry", [30]) if retried else ("failed", []))
    assert worker.requests == 1


@pytest.mark.parametrize(("kind", "status", "sync_error"), [
    ("confluence_page", 401, "Confluence authentication failed — check credentials"),
    ("confluence_page", 403, "Access denied to Confluence page 4711"),
    ("confluence_page", 404, "Confluence page 4711 not found"),
    ("internal_url", 401, f"Access denied to URL (401): {DOC_URL}"),
    ("external_url", 403, f"Access denied to URL (403): {DOC_URL}"),
    ("external_url", 404, f"URL not found (404): {DOC_URL}"),
])
def test_a_refusal_from_confluence_or_a_url_is_still_final(worker_of, kind, status, sync_error):
    worker = worker_of(kind)
    worker.answers = [status]

    assert worker.attempt() == "failed"
    assert worker.read() == {"sync_status": "failed", "sync_error": sync_error}
    assert (worker.countdowns, worker.requests) == ([], 1)


@pytest.mark.parametrize("kind", OTHER_KINDS)
def test_a_confluence_or_url_source_that_answers_on_a_retry_is_synced(worker_of, kind):
    worker = worker_of(kind)
    worker.answers = [503, 429, 200]

    result = worker.run_by_celery()

    assert (result.state, worker.requests) == ("SUCCESS", 3)
    assert worker.read() == {"sync_status": "synced", "sync_error": None}
    assert worker.events == ["retrying", "retrying", "synced"]
    assert "failed" not in worker.committed
    # What was indexed is the text the host sent on the last answer.
    assert RULE in worker.index.await_args.args[2].raw_text


def test_every_http_connector_retries_the_same_statuses(worker_of):
    """One rule for Jira, Confluence and both URL kinds, not four that can drift."""
    statuses = [400, 402, 405, 408, 409, 410, 418, 422, 425, 428, 429, 431, 451, 499,
                500, 501, 502, 503, 504, 507, 511, 599]
    retried = {}
    for kind in KINDS:
        retried[kind] = []
        for status in statuses:
            worker = worker_of(kind)
            worker.answers = [status]
            if worker.attempt() == "retry":
                retried[kind].append(status)
            assert worker.source.sync_error == HTTP_STATUS_ERROR[kind].format(status=status)

    expected = [429, 500, 501, 502, 503, 504, 507, 511, 599]
    assert retried == {kind: expected for kind in KINDS}


def test_a_failure_after_the_fetch_is_retried_too(worker, harness):
    worker.answers = [200]
    with patch.object(knowledge_sync_service, "store_raw_content", AsyncMock(side_effect=OSError("store unreachable"))):
        assert worker.attempt() == "retry"
    assert worker.read() == {"sync_status": "syncing", "sync_error": "store unreachable"}
    assert worker.countdowns == [30]
    assert harness.category(worker.source.sync_error) == "connection_not_opened"


class _ChromaThatGoesAway(BaseHTTPRequestHandler):
    """Answers what ChromaDB's client asks while it is being built, and nothing after that."""

    def do_GET(self):
        identity = {"user_id": "u", "tenant": "default_tenant", "databases": ["default_database"]}
        found = {"id": str(uuid.uuid4()), "name": "default", "tenant": "default_tenant"}
        body = json.dumps(identity if self.path.endswith("/auth/identity") else found).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def _chroma_configured_at(host, port):
    return patch(
        "app.services.storage_config_service.get_effective_storage_config",
        AsyncMock(return_value={"chroma_host": host, "chroma_port": port}),
    )


def test_a_chromadb_that_refuses_the_connection_is_named(worker, harness):
    """The real client, connected once, then refused: its own text names nobody."""
    pytest.importorskip("chromadb")  # optional on a developer's machine; CI installs it
    from app.db.chroma import get_chroma_client

    server = HTTPServer(("127.0.0.1", 0), _ChromaThatGoesAway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host, port = server.server_address[:2]
    try:
        client = get_chroma_client(host, port)
    finally:
        server.shutdown()
        server.server_close()

    async def index(*_args):
        client.get_or_create_collection("knowledge_chunks", embedding_function=None)

    worker.answers = [200]
    worker.index.side_effect = index
    with _chroma_configured_at(host, port):
        assert worker.attempt() == "retry"

    assert worker.source.sync_status == "syncing"
    assert worker.source.sync_error.startswith("ChromaDB: [")
    assert "refused" in worker.source.sync_error
    assert harness.category(worker.source.sync_error) == "index_connection_refused"


def _refused(url, *, sent=True):
    return httpx.ConnectError(
        "[Errno 111] Connection refused", request=httpx.Request("POST", url) if sent else None,
    )


def _of_library(module, text):
    return type("LibraryError", (Exception,), {"__module__": module})(text)


@pytest.mark.parametrize(("error", "sync_error", "word"), [
    (_refused("http://CHROMA:8000/api/v2/tenants"),
     "ChromaDB: [Errno 111] Connection refused", "index_connection_refused"),
    # Not ChromaDB's address, or no address at all: unnamed, never guessed at.
    (_refused("http://chroma:9000/x"), "[Errno 111] Connection refused", "connection_not_opened"),
    (_refused("http://other.example.test:8000/x"), "[Errno 111] Connection refused", "connection_not_opened"),
    (_refused("", sent=False), "[Errno 111] Connection refused", "connection_not_opened"),
    (_of_library("chromadb.errors", "Collection [x] does not exist"),
     "ChromaDB: Collection [x] does not exist", "index"),
    (_of_library("openai", "Connection error."), "Embedding model: Connection error.", "embedding"),
    (_of_library("ollama._types", "model not found"), "Embedding model: model not found", "embedding"),
    (_of_library("botocore.exceptions", "An error occurred (AccessDenied)"),
     "Document storage: An error occurred (AccessDenied)", "storage"),
])
def test_a_failed_store_or_index_step_names_its_service(worker, harness, error, sync_error, word):
    worker.answers = [200]
    worker.index.side_effect = error
    with _chroma_configured_at("chroma", 8000):
        assert worker.attempt() == "retry"

    assert worker.read() == {"sync_status": "syncing", "sync_error": sync_error}
    assert harness.category(sync_error) == word


def test_a_retry_the_queue_did_not_take_leaves_the_source_failed(worker, harness):
    worker.answers = [503]
    sync_knowledge_source.push_request(
        id=str(uuid.uuid4()), args=(str(worker.source.id),), kwargs={}, retries=0, called_directly=False,
    )
    try:
        with patch.object(Signature, "apply_async", MagicMock(side_effect=OSError("broker unreachable"))) as queue, \
             pytest.raises(Reject):
            sync_knowledge_source.run(str(worker.source.id))
    finally:
        sync_knowledge_source.pop_request()

    queue.assert_called_once()
    assert worker.read() == {"sync_status": "failed", "sync_error": "Task queue unavailable"}
    assert worker.committed == ["syncing", "syncing", "failed"]
    assert harness.category(worker.source.sync_error) == "queue"


def test_a_retry_that_finds_offline_mode_on_leaves_the_source_failed(worker):
    worker.answers = [503]
    assert worker.attempt() == "retry"
    with patch.object(settings, "AI_OFFLINE_MODE", True):
        assert worker.attempt() == "skipped"

    assert worker.requests == 1
    assert worker.read() == {"sync_status": "failed", "sync_error": "Jira API error: HTTP 503"}


def test_a_source_archived_while_its_retry_waits_is_not_indexed_again(worker):
    worker.answers = [503, 200]
    assert worker.attempt() == "retry"
    worker.source.is_archived = True
    assert worker.attempt() == "skipped"

    assert worker.requests == 1
    worker.index.assert_not_awaited()
    assert worker.read() == {
        "sync_status": "failed", "sync_error": "The source was archived before it was synced",
    }


def test_a_source_another_sync_already_settled_is_left_alone(worker):
    """A second sync finished first; the archived source's late retry must not call it failed."""
    worker.source.sync_status, worker.source.is_archived = "synced", True
    assert worker.attempt() == "skipped"
    assert worker.read() == {"sync_status": "synced", "sync_error": None}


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
