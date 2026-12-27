"""Assistant reads require complete, correctly bound database results."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.services import assistant_grants as grants
from app.services import global_search_service as search


@pytest.fixture
def binding():
    return grants.Binding(
        user_id=uuid4(),
        link_id=uuid4(),
        issuer="https://issuer.example.test",
        subject="synthetic-subject",
        client_id="synthetic-client",
        resource="https://assistant.example.test/mcp",
        project_id=uuid4(),
        policy_version=1,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [0, 1, 5])
async def test_consent_cleanup_returns_the_bounded_database_count(monkeypatch, count):
    monkeypatch.setattr(grants, "require_storage", AsyncMock())
    db = AsyncMock()
    db.scalar.return_value = count

    assert await grants.purge_expired_consent(db, limit=5) == count


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [None, -1, 6, True, "1"])
async def test_consent_cleanup_refuses_a_missing_or_invalid_count(monkeypatch, count):
    monkeypatch.setattr(grants, "require_storage", AsyncMock())
    db = AsyncMock()
    db.scalar.return_value = count

    with pytest.raises(OSError, match="invalid consent cleanup count"):
        await grants.purge_expired_consent(db, limit=5)


@pytest.mark.asyncio
@pytest.mark.parametrize("result", ["bound", "other", "missing", "text"])
async def test_grant_result_must_match_the_requested_project(monkeypatch, binding, result):
    monkeypatch.setattr(grants, "_authority", AsyncMock())
    monkeypatch.setattr(grants, "require_audit_ready", AsyncMock())
    db = AsyncMock()
    db.scalar.return_value = {
        "bound": binding.project_id,
        "other": uuid4(),
        "missing": None,
        "text": str(binding.project_id),
    }[result]
    proof = dict(grant_id=uuid4(), version=1, provider_binding=uuid4())

    if result == "bound":
        assert await grants.require_grant(db, binding, **proof) == binding.project_id
    else:
        with pytest.raises(grants.Denied):
            await grants.require_grant(db, binding, **proof)


@pytest.mark.asyncio
@pytest.mark.parametrize("counts", [(None,), (50,), (0, None), (0, 50)])
async def test_strict_search_refuses_missing_or_saturated_samples(counts):
    db = AsyncMock()
    db.scalar.side_effect = counts

    with pytest.raises(ValueError, match="incomplete test sample"):
        await search._search_test_cases(db, "synthetic", None, None, require_complete_samples=True)

    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_strict_search_accepts_complete_empty_samples():
    db = AsyncMock()
    db.scalar.side_effect = [0, 0]
    rows = MagicMock()
    rows.all.return_value = []
    db.execute.return_value = rows

    assert await search._search_test_cases(db, "synthetic", None, None, require_complete_samples=True) == []
    assert db.scalar.await_count == 2
    db.execute.assert_awaited_once()
