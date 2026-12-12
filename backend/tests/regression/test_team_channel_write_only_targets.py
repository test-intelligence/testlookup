"""Team webhooks remain usable by the relay without returning their credentials over HTTP."""
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.deps import get_current_active_user
from app.routers import ownership


@pytest.fixture
def team_channel(monkeypatch):
    row = SimpleNamespace(
        id=uuid.uuid4(), project_id=uuid.uuid4(), team_name="payments", channel_type="slack",
        target="https://receiver.example.test/path/opaque", is_active=True,
        created_at=datetime.now(timezone.utc), updated_at=None,
    )
    db = AsyncMock()
    result = Mock()
    result.scalars.return_value.all.return_value = [row]
    result.scalar_one_or_none.return_value = row
    db.execute.return_value = result
    user = SimpleNamespace(id=uuid.uuid4(), is_active=True, role="ADMIN")
    app = FastAPI()
    app.include_router(ownership.router)
    app.dependency_overrides[ownership.get_db] = lambda: db
    app.dependency_overrides[get_current_active_user] = lambda: user
    monkeypatch.setattr(ownership, "record_activity", AsyncMock())
    with TestClient(app) as client:
        yield client, f"/api/v1/projects/{row.project_id}/ownership/team-channels", row, result


@pytest.mark.parametrize("channel_type", ["slack", "teams", "email"])
def test_team_list_hides_webhook_urls_including_mistyped_legacy_targets(team_channel, channel_type):
    client, url, row, _ = team_channel
    row.channel_type = channel_type
    response = client.get(url)
    assert response.status_code == 200
    assert response.json()[0]["target"] is None
    assert row.target not in response.text


def test_existing_webhook_can_be_kept_replaced_or_converted_only_with_an_explicit_target(team_channel):
    client, url, row, result = team_channel
    path = f"{url}/payments"
    saved = row.target
    kept = client.put(path, json={"channel_type": "slack", "is_active": False})
    assert kept.status_code == 200
    assert kept.json()["target"] is None
    assert row.target == saved
    assert row.is_active is False

    replacement = "https://receiver.example.test/path/replacement"
    updated = client.put(path, json={"channel_type": "teams", "target": replacement})
    assert updated.status_code == 200
    assert updated.json()["target"] is None
    assert row.target == replacement
    assert client.put(path, json={"channel_type": "email"}).status_code == 422
    assert row.channel_type == "teams"
    assert row.target == replacement

    address = "payments@example.test"
    converted = client.put(path, json={"channel_type": "email", "target": address})
    assert converted.status_code == 200
    assert converted.json()["target"] == address
    assert client.get(url).json()[0]["target"] == address

    result.scalar_one_or_none.return_value = None
    assert client.put(path, json={"channel_type": "slack"}).status_code == 422
