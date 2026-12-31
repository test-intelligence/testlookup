"""Issue 987: the first-sign-in card on Home is dismissed per user, on the server.

The card's key must be in the closed vocabulary of ``ui_dismissal_service``
(an unknown key is a 422, and the card would come back on every load), and the
web app must send exactly that key.
"""
from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest

from app.services import ui_dismissal_service

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_the_orientation_key_is_a_known_dismissal_key():
    assert ui_dismissal_service.FIRST_SIGN_IN_ORIENTATION == "first_sign_in_orientation"
    assert ui_dismissal_service.FIRST_SIGN_IN_ORIENTATION in ui_dismissal_service.KNOWN_DISMISSAL_KEYS
    # The retention prompt keeps its own key: the two are dismissed separately.
    assert ui_dismissal_service.RETENTION_ACTIVATION_NUDGE in ui_dismissal_service.KNOWN_DISMISSAL_KEYS


@pytest.mark.asyncio
async def test_dismissing_the_orientation_card_stages_one_insert(mocker):
    db = mocker.AsyncMock()

    await ui_dismissal_service.record_dismissal(db, uuid.uuid4(), ui_dismissal_service.FIRST_SIGN_IN_ORIENTATION)

    db.execute.assert_awaited_once()
    db.commit.assert_not_awaited()


def test_the_web_app_sends_the_same_key():
    source = (REPO_ROOT / "frontend" / "src" / "services" / "uiDismissalService.ts").read_text(encoding="utf-8")
    found = re.search(r"FIRST_SIGN_IN_ORIENTATION\s*=\s*'([^']+)'", source)
    assert found, "uiDismissalService.ts no longer declares FIRST_SIGN_IN_ORIENTATION"
    assert found.group(1) == ui_dismissal_service.FIRST_SIGN_IN_ORIENTATION
