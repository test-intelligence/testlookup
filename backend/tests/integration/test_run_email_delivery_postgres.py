"""Staged run reports use current role and personal settings at the SMTP boundary."""
from unittest.mock import AsyncMock

import pytest

from tests.integration.defect_w06_world import defect_world

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_policy_changes_after_staging_reach_both_mime_parts(monkeypatch):
    from app.core.config import settings
    from app.models.postgres import NotificationEventType, NotificationPreference, ProjectMember
    from app.services.notification import email_service, manager

    async with defect_world() as w:
        full_address = f"w06a-member-{w.tag}@example.com"
        summary_address = f"summary-{w.tag}@example.com"
        shared = f"shared-{w.tag}@example.com"
        async with w.sessions.begin() as db:
            viewer = await w.user(db, role="VIEWER", email=summary_address)
            db.add(ProjectMember(project_id=w.P, user_id=viewer, role="VIEWER"))
            await w.case(db, test_name="checkout_case", error_message="Checkout timed out")
            for uid, override in ((w.member_id, None), (viewer, None), (w.admin_id, shared)):
                db.add(NotificationPreference(user_id=uid, project_id=w.P, email_override=override,
                                              channel="email", enabled=True, events=["run_failed"]))
            await db.flush()
            await manager.stage_scoped_preference_deliveries(
                db, project_id=w.P, run_id=w.run_r, delivery_scope=f"email-{w.tag}",
                events=[NotificationEventType.RUN_FAILED],
                build_title_fn=lambda _event: ("Legacy mixed title", "Legacy mixed body"),
                metadata={"project_name": f"w06a-p-{w.tag}", "build_number": "build-42",
                          "pass_rate": 0.0, "total_tests": 1, "failed_tests": 1},
            )

        path = f"/api/v1/notifications/projects/{w.P}"
        updated = await w.client.put(f"{path}/email-report-roles", headers=w.admin,
                                     json={"role": "VIEWER", "allowed_sections": ["results"]})
        assert updated.status_code == 200, updated.text
        personal = await w.client.put(f"{path}/email-report-content", headers=w.member,
                                      json={"sections": ["project", "failures"]})
        assert personal.status_code == 200, personal.text

        monkeypatch.setattr(manager, "AsyncSessionLocal", w.sessions)
        monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
        monkeypatch.setattr(email_service, "_get_smtp_cfg", AsyncMock(return_value={
            "enabled": True, "host": "relay.example", "from_address": "qa@example.com",
        }))
        send = AsyncMock()
        monkeypatch.setattr(email_service.aiosmtplib, "send", send)
        await manager.relay_pending_notification_deliveries()
        messages = {call.args[0]["To"]: call.args[0] for call in send.await_args_list}
        for address in (full_address, summary_address, shared):
            msg = messages[address]
            assert "Legacy" not in msg["Subject"]
            parts = [part.get_payload(decode=True).decode() for part in msg.get_payload()]
            assert len(parts) == 2
            for body in parts:
                assert ("checkout_case" in body) == (address == full_address)
                assert ("Checkout timed out" in body) == (address == full_address)
                assert (f"w06a-p-{w.tag}" in body) == (address == full_address)
                assert ("Pass rate" in body) == (address == summary_address)
                assert "Legacy mixed" not in body and "build-42" not in body
