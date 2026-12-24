"""A stored document that is not there fails its sync once, on the S3 store too.

``DocumentConnector.fetch_content`` ended a sync with "Document not found in
storage" only for ``FileNotFoundError``, which the filesystem store raises. The
S3 store answers a missing object with its client's own error, so on the
bundled object store the same condition read as a failed download: the worker
retried it five times, over about fifteen minutes, before the source read
``failed``. The existing test of this message runs on the filesystem store.

The S3 provider here is the real one, speaking to the storage test's S3
endpoint over a real socket, so the error is the one aiobotocore raises.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

pytest.importorskip("aiohttp")

from app.core.config import settings  # noqa: E402
from app.db import storage  # noqa: E402
from app.services import knowledge_sync_service as sync  # noqa: E402
from app.services.connectors import document_connector as dc  # noqa: E402
from app.services.connectors.base import ConnectorFetchError  # noqa: E402
from tests.test_storage import _S3Stub  # noqa: E402

PROJECT = uuid.uuid4()
NOT_FOUND = "Document not found in storage"
DOWNLOAD_FAILED = "Failed to download document from storage"


class _Store(_S3Stub):
    """The storage test's endpoint, dating an object as S3 does and refusing one key."""

    async def _handle_object(self, request):
        if request.match_info["key"].endswith("/refused.txt"):
            return self._error("AccessDenied", 403)
        response = await super()._handle_object(request)
        if response.status == 200:
            response.headers["Last-Modified"] = "Mon, 21 Dec 2026 07:28:00 GMT"
        return response


@pytest.fixture
async def s3(monkeypatch):
    monkeypatch.setattr(settings, "MINIO_ACCESS_KEY", "stub-access-key")
    monkeypatch.setattr(settings, "MINIO_SECRET_KEY", "stub-secret-key")
    store = _Store()
    await store.start()
    provider = storage.S3StorageProvider(endpoint=store.endpoint, use_ssl=False)
    monkeypatch.setattr(storage, "get_storage_provider", lambda: provider)
    try:
        yield provider
    finally:
        await store.stop()


def _key(name: str) -> str:
    return f"{PROJECT}/{name}"


async def _fetch(name: str):
    return await dc.DocumentConnector().fetch_content(_key(name), project_id=PROJECT)


@pytest.mark.asyncio
async def test_a_document_in_the_s3_store_is_read(s3) -> None:
    """The control: this rig reads a stored object, so a refusal below is about that object."""
    await s3.put_object(
        key=_key("notes.txt"), content=b"REQ-1: a stored rule", content_type="text/plain",
        bucket=settings.KNOWLEDGE_DOCS_BUCKET,
    )
    fetched = await _fetch("notes.txt")
    assert fetched.raw_text == "REQ-1: a stored rule"


@pytest.mark.asyncio
async def test_a_document_missing_from_the_s3_store_is_final(s3) -> None:
    await s3.put_object(
        key=_key("other.txt"), content=b"another document", content_type="text/plain",
        bucket=settings.KNOWLEDGE_DOCS_BUCKET,
    )
    with pytest.raises(ConnectorFetchError) as refused:
        await _fetch("absent.txt")
    assert str(refused.value) == NOT_FOUND
    assert refused.value.retryable is False


@pytest.mark.asyncio
async def test_a_refused_read_of_the_s3_store_is_still_retried(s3) -> None:
    with pytest.raises(ConnectorFetchError) as refused:
        await _fetch("refused.txt")
    assert str(refused.value) == DOWNLOAD_FAILED
    assert refused.value.retryable is True


@pytest.mark.asyncio
async def test_the_sync_of_a_missing_s3_document_fails_once_and_is_not_raised_for_retry(s3) -> None:
    source = SimpleNamespace(
        id=uuid.uuid4(), project_id=PROJECT, source_type="uploaded_document",
        canonical_url=_key("absent.txt"), external_id=None, content_hash=None,
        sync_status="syncing", sync_error=None, last_synced_at=None, storage_path=None, created_at=None,
    )
    db = AsyncMock()
    db.add = MagicMock()

    result = await sync.run_sync(db, source, trigger="manual")

    assert (result["status"], result["error"]) == ("failed", NOT_FOUND)
    assert (source.sync_status, source.sync_error) == ("failed", NOT_FOUND)
    (attempt,) = [call.args[0] for call in db.add.call_args_list]
    assert (attempt.status, attempt.error_message) == ("failed", NOT_FOUND)


class _S3Error(Exception):
    """An error shaped like botocore's ``ClientError``: a code inside ``response``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code, "Message": code}}


@pytest.mark.asyncio
@pytest.mark.parametrize(("code", "message", "retryable"), [
    ("NoSuchKey", NOT_FOUND, False),
    ("NotFound", NOT_FOUND, False),
    ("404", NOT_FOUND, False),
    # None of these says the object is absent, and each may pass.
    ("NoSuchBucket", DOWNLOAD_FAILED, True),
    ("AccessDenied", DOWNLOAD_FAILED, True),
    ("403", DOWNLOAD_FAILED, True),
    ("SlowDown", DOWNLOAD_FAILED, True),
    ("InternalError", DOWNLOAD_FAILED, True),
    ("", DOWNLOAD_FAILED, True),
])
async def test_only_a_missing_object_ends_the_sync(monkeypatch, code, message, retryable) -> None:
    provider = SimpleNamespace(
        head_object=AsyncMock(return_value=None),
        get_object_content=AsyncMock(side_effect=_S3Error(code)),
    )
    monkeypatch.setattr(storage, "get_storage_provider", lambda: provider)
    with pytest.raises(ConnectorFetchError) as refused:
        await _fetch("notes.txt")
    assert (str(refused.value), refused.value.retryable) == (message, retryable)


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [
    OSError("NoSuchKey"), RuntimeError("404"), TimeoutError(),
    type("Shaped", (Exception,), {"response": "NoSuchKey"})(),
    type("Shaped", (Exception,), {"response": {"Error": "NoSuchKey"}})(),
    type("Shaped", (Exception,), {"response": {"Code": "NoSuchKey"}})(),
])
async def test_an_error_that_only_mentions_a_missing_object_is_still_retried(monkeypatch, error) -> None:
    provider = SimpleNamespace(
        head_object=AsyncMock(return_value=None), get_object_content=AsyncMock(side_effect=error),
    )
    monkeypatch.setattr(storage, "get_storage_provider", lambda: provider)
    with pytest.raises(ConnectorFetchError) as refused:
        await _fetch("notes.txt")
    assert refused.value.retryable is True
