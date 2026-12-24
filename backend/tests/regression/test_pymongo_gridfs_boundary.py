"""Pin the upstream GridFS filename type boundary without any database writes."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from gridfs import AsyncGridFSBucket, GridFSBucket
from pymongo import AsyncMongoClient, MongoClient


@pytest.mark.parametrize("filename", [None, {"synthetic": "value"}, ["synthetic"]])
def test_gridfs_rejects_non_string_filename_before_database_access(filename):
    with MongoClient(connect=False) as client:
        bucket = GridFSBucket(client["synthetic"])
        bucket._files = Mock()
        bucket._chunks = Mock()
        with pytest.raises(TypeError):
            bucket.delete_by_name(filename)
        with pytest.raises(TypeError):
            bucket.rename_by_name(filename, "renamed")
        assert bucket._files.mock_calls == bucket._chunks.mock_calls == []


@pytest.mark.parametrize("filename", [None, {"synthetic": "value"}, ["synthetic"]])
def test_async_gridfs_rejects_non_string_filename_before_database_access(filename):
    async def check():
        async with AsyncMongoClient(connect=False) as client:
            bucket = AsyncGridFSBucket(client["synthetic"])
            bucket._files = Mock()
            bucket._chunks = Mock()
            with pytest.raises(TypeError):
                await bucket.delete_by_name(filename)
            with pytest.raises(TypeError):
                await bucket.rename_by_name(filename, "renamed")
            assert bucket._files.mock_calls == bucket._chunks.mock_calls == []

    asyncio.run(check())


def test_gridfs_renames_literal_filename():
    with MongoClient(connect=False) as client:
        bucket = GridFSBucket(client["synthetic"])
        bucket._files = Mock()
        bucket._files.update_many.return_value = SimpleNamespace(matched_count=1)
        bucket.rename_by_name("original", "renamed")
        bucket._files.update_many.assert_called_once_with(
            {"filename": {"$eq": "original"}}, {"$set": {"filename": "renamed"}}, session=None,
        )


def test_async_gridfs_renames_literal_filename():
    async def check():
        async with AsyncMongoClient(connect=False) as client:
            bucket = AsyncGridFSBucket(client["synthetic"])
            bucket._files = Mock()
            bucket._files.update_many = AsyncMock(return_value=SimpleNamespace(matched_count=1))
            await bucket.rename_by_name("original", "renamed")
            bucket._files.update_many.assert_awaited_once_with(
                {"filename": {"$eq": "original"}}, {"$set": {"filename": "renamed"}}, session=None,
            )

    asyncio.run(check())
